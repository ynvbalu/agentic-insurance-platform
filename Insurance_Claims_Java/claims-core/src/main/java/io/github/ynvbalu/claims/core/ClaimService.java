package io.github.ynvbalu.claims.core;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.*;
import com.fasterxml.jackson.databind.cfg.JsonNodeFeature;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.github.ynvbalu.claims.core.storage.DocumentStore;

import java.time.Clock;
import java.util.*;

import static io.github.ynvbalu.claims.core.ClaimRules.*;
import static io.github.ynvbalu.claims.core.DecisionRules.*;
import static io.github.ynvbalu.claims.core.RepairRules.*;
import static io.github.ynvbalu.claims.core.storage.DocumentStore.*;

/** Owner and customer messages come from the trusted session, never model tool arguments. */
public final class ClaimService {
    private static final ObjectMapper JSON = new ObjectMapper()
            .setPropertyNamingStrategy(PropertyNamingStrategies.SNAKE_CASE)
            .enable(DeserializationFeature.USE_BIG_DECIMAL_FOR_FLOATS)
            .configure(JsonNodeFeature.STRIP_TRAILING_BIGDECIMAL_ZEROES, false)
            .disable(DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES);

    private final DocumentStore store;
    private final Clock clock;

    public ClaimService(DocumentStore store, Clock clock) {
        this.store = Objects.requireNonNull(store);
        this.clock = Objects.requireNonNull(clock);
    }

    public Optional<Policy> identify(String owner, String number, List<String> messages) {
        return store.atomic(tx -> identify(tx, owner, number, messages));
    }

    private static Optional<Policy> identify(Transaction tx, String owner, String number, List<String> messages) {
        if (owner == null || owner.isBlank() || number == null || !number.matches("POL-[A-Z0-9]{1,32}")) {
            return Optional.empty();
        }
        var binding = tx.read(new Key("policy_owners", number));
        if (binding.isPresent() && !owner.equals(binding.get().fields().path("subject").textValue())) {
            return Optional.empty();
        }
        return tx.read(new Key("policies", number)).map(Document::fields)
                .map(row -> new Policy(number, row.required("vin").asText(), JSON.convertValue(row, Terms.class)))
                .filter(policy -> binding.isPresent() || policy.matchesLocal(number, messages));
    }

    /** Never trust model output or legacy session summaries for a customer decision. */
    public Map<String, Object> customerOutcome(String owner, String claimId) {
        var stored = store.read(new Key("escalations", claimId));
        if (stored.isEmpty()) return Map.of("status", "pending_review"); // Earlier PoC receipts.
        var row = fields(stored.get());
        if (!owner.equals(row.required("owner").textValue())) throw new SecurityException("Claim unavailable");
        String status = row.required("status").textValue();
        return switch (status) {
            case "auto_approved" -> Map.of("status", status, "auto_approved", true,
                    "approved_amount", row.requiredAt("/recommendation/recommended_amount").decimalValue(),
                    "deductible", row.requiredAt("/coverage_result/deductible").decimalValue());
            case "auto_denied" -> Map.of("status", status, "auto_denied", true);
            default -> Map.of("status", "pending_review");
        };
    }

    public Outcome submit(String owner, Claim claim, Parts parts, List<String> messages) {
        String now = clock.instant().toString();
        return store.atomic(tx -> {
            var policy = claim.policy();
            identify(tx, owner, policy.policyNumber(), messages).filter(policy::equals)
                    .orElseThrow(() -> new IllegalArgumentException("Policy unavailable or changed"));
            var key = new Key("escalations", claim.claimId());
            var historyKey = new Key("claim_history", policy.terms().policyholderId());
            var logKey = new Key("claims_log", claim.claimId());
            var existing = tx.read(key);
            if (existing.isPresent()) {
                return replay(tx, existing.get(), owner, policy, historyKey, logKey);
            }

            var vin = claim.evidence().vin();
            boolean excluded = coverage(claim).status().equals("not_covered");
            var supported = excluded ? null : RepairRules.supported(parts, claim.evidence().photoDescriptions(), messages);
            var outcome = DecisionRules.submit(claim, supported, excluded ? Map.of() : pricing(tx, supported),
                    excluded ? List.of() : history(tx, historyKey), excluded ? Set.of() : holders(tx, vin), now, null);

            // Administrative history is still recorded for excluded claims, after the assessment.
            var entry = outcome.history().stream().filter(h -> claim.claimId().equals(h.claimId())).findFirst().orElseThrow();
            tx.appendUnique(historyKey, "claims", List.of(JSON.<ObjectNode>valueToTree(entry)));
            if (!excluded && !vin.isEmpty()) {
                tx.appendUnique(new Key("vin_claims", vin), "claims", List.of(Map.of(
                        "claim_id", claim.claimId(), "policyholder_id", historyKey.id(), "date", entry.date())));
            }
            tx.putIfRevision(key, 0, escalation(owner, claim, outcome).toString());
            if (outcome.claimsLog() != null) {
                tx.putIfRevision(logKey, 0, JSON.valueToTree(outcome.claimsLog()).toString());
            }
            return outcome;
        });
    }

    private static Map<String, Price> pricing(Transaction tx, Parts parts) {
        var names = new LinkedHashSet<>(parts.photoParts());
        names.addAll(parts.reportedParts());
        var prices = new HashMap<String, Price>();
        for (String name : names) {
            tx.read(new Key("parts_pricing", name)).ifPresent(row ->
                    prices.put(name, JSON.convertValue(row.fields(), Price.class)));
        }
        return prices;
    }

    private static Set<String> holders(Transaction tx, String vin) {
        var holders = new HashSet<String>();
        if (!vin.isEmpty()) {
            tx.read(new Key("vin_claims", vin)).ifPresent(doc -> doc.fields().path("claims")
                    .forEach(row -> holders.add(row.required("policyholder_id").asText())));
        }
        return holders;
    }

    private static List<History> history(Transaction tx, Key key) {
        return tx.read(key).map(doc -> fields(doc).path("claims").valueStream()
                .map(row -> JSON.convertValue(row, History.class)).toList()).orElse(List.of());
    }

    // Preserve monetary scale when replaying an already committed result.
    private static JsonNode fields(Document doc) {
        try {
            return JSON.readTree(doc.json());
        } catch (JsonProcessingException invalid) {
            throw new IllegalStateException("Invalid claim document");
        }
    }

    private static Outcome replay(Transaction tx, Document existing, String owner, Policy policy, Key historyKey, Key logKey) {
        var row = fields(existing);
        if (!owner.equals(row.path("owner").textValue())
                || !policy.policyNumber().equals(row.path("policy_number").textValue())
                || !policy.terms().policyholderId().equals(row.path("policy").path("policyholder_id").textValue())) {
            throw new IllegalArgumentException("Claim unavailable");
        }
        var assessment = JSON.convertValue(row, Assessment.class);
        var log = tx.read(logKey).map(doc -> JSON.convertValue(doc.fields(), Log.class)).orElse(null);
        var history = history(tx, historyKey);
        if (assessment.coverageResult().status().equals("not_covered")) {
            history = history.stream().filter(h -> existing.key().id().equals(h.claimId())).toList();
        }
        return new Outcome(existing.key().id(), policy.policyNumber(), policy.terms().coverage().limits(),
                assessment, row.required("status").asText(), row.required("queued_at").asText(),
                row.path("resolved_at").textValue(), history, log);
    }

    private static ObjectNode escalation(String owner, Claim claim, Outcome outcome) {
        ObjectNode row = JSON.valueToTree(outcome.assessment());
        row.put("owner", owner).put("claim_id", claim.claimId()).put("policy_number", outcome.policyNumber())
                .put("status", outcome.status()).put("queued_at", outcome.queuedAt());
        if (outcome.resolvedAt() != null) row.put("resolved_at", outcome.resolvedAt());
        row.set("incident", JSON.valueToTree(claim.incident()));
        row.set("policy", JSON.valueToTree(claim.policy().terms()));
        ObjectNode evidence = JSON.valueToTree(claim.evidence());
        row.set("evidence", evidence.put("vin_match", claim.vinMatch()));
        return row;
    }
}
