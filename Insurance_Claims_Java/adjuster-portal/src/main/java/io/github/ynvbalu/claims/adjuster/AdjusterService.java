package io.github.ynvbalu.claims.adjuster;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.databind.*;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.github.ynvbalu.claims.core.ClaimRules;
import io.github.ynvbalu.claims.core.DecisionRules;
import io.github.ynvbalu.claims.core.storage.DocumentStore;
import io.github.ynvbalu.claims.core.storage.DocumentStore.Key;

import java.math.BigDecimal;
import java.time.Clock;
import java.time.format.DateTimeParseException;
import java.util.*;
import java.util.function.Supplier;

/** Commands are committed as one transaction, including on a retry by DynamoStore. */
final class AdjusterService {
    private static final ObjectMapper JSON = new ObjectMapper()
            .setPropertyNamingStrategy(PropertyNamingStrategies.SNAKE_CASE)
            .setSerializationInclusion(JsonInclude.Include.NON_NULL)
            .disable(DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES)
            .enable(DeserializationFeature.USE_BIG_DECIMAL_FOR_FLOATS);

    private final DocumentStore documents;
    private final boolean bindCustomer;
    private final Clock clock;
    private final Supplier<UUID> identifiers;

    AdjusterService(DocumentStore documents, boolean bindCustomer, Clock clock, Supplier<UUID> identifiers) {
        this.documents = documents;
        this.bindCustomer = bindCustomer;
        this.clock = clock;
        this.identifiers = identifiers;
    }

    static final class Problem extends RuntimeException {
        final int status;

        Problem(int status, String detail) {
            super(detail);
            this.status = status;
        }
    }

    record PolicyInput(String policyholder_name, String vin, List<String> listed_drivers, Boolean collision,
                       Boolean comprehensive, BigDecimal deductible, BigDecimal limits, String effective_date,
                       String expiration_date, List<String> exclusions) {}

    private String identifier(String prefix) {
        return prefix + identifiers.get().toString().substring(0, 8).toUpperCase(Locale.ROOT);
    }

    private static void validateMoney(BigDecimal value) {
        // Check before formatting plain dollar strings or expanding a large JSON exponent.
        if (value.scale() < -308 || value.stripTrailingZeros().scale() > 2
                || !Double.isFinite(value.doubleValue())) {
            throw new Problem(400, "Use finite dollar amounts with at most two decimal places.");
        }
    }

    ObjectNode create(PolicyInput form) {
        if (form.policyholder_name == null || form.vin == null || form.listed_drivers == null
                || form.collision == null || form.comprehensive == null || form.deductible == null || form.limits == null
                || form.effective_date == null || form.expiration_date == null || form.exclusions == null
                || form.listed_drivers.stream().anyMatch(Objects::isNull)
                || form.exclusions.stream().anyMatch(Objects::isNull)) {
            throw new Problem(422, "Invalid request");
        }
        String number = identifier("POL-");
        ClaimRules.Policy policy;
        try {
            var coverage = new ClaimRules.Coverage(form.collision, form.comprehensive, form.deductible, form.limits);
            var terms = new ClaimRules.Terms(identifier("CUST-"), form.policyholder_name, form.listed_drivers, coverage,
                    form.effective_date, form.expiration_date, form.exclusions, clock.instant().toString());
            policy = new ClaimRules.Policy(number, form.vin, terms);
        } catch (DateTimeParseException invalid) {
            throw new Problem(400, "Coverage dates must use YYYY-MM-DD format.");
        } catch (IllegalArgumentException invalid) {
            throw new Problem(400, invalid.getMessage());
        }
        if (!policy.vin().matches("[A-Z0-9_-]{1,64}")) {
            throw new Problem(400, "Enter a VIN with letters, digits, hyphens or underscores.");
        }
        validateMoney(form.limits);
        validateMoney(form.deductible);
        ObjectNode fields = JSON.valueToTree(policy.terms());
        fields.put("vin", policy.vin());
        documents.atomic(tx -> {
            Key key = new Key("policies", number);
            if (tx.read(key).isPresent()) throw new Problem(409, "policy number " + number + " already exists");
            if (bindCustomer) {
                // Policy owners are provisioned by the trusted demo setup, never supplied in the form.
                String subject = tx.read(new Key("demo_identity", "customer"))
                        .map(row -> row.fields().path("subject").textValue()).orElse("");
                if (subject.isBlank()) throw new Problem(400, "Customer binding is unavailable.");
                tx.putIfRevision(new Key("policy_owners", number), 0,
                        JSON.createObjectNode().put("subject", subject).toString());
            }
            tx.putIfRevision(key, 0, fields.toString());
            return null;
        });
        return fields.put("policy_number", number);
    }

    ObjectNode decide(String claimId, DecisionRules.Decision decision) {
        if (!"approve".equals(decision.action()) && !"deny".equals(decision.action())) {
            throw new Problem(422, "Invalid request");
        }
        String now = clock.instant().toString();
        return documents.atomic(tx -> {
            var key = new Key("escalations", claimId);
            var row = tx.read(key).orElseThrow(() -> new Problem(404, "claim not found")).fields();
            String status = row.path("status").asText("unknown");
            if (!status.equals("pending_review")) throw new Problem(409, "claim is already " + status);
            var limit = row.at("/policy/coverage/limits");
            if (!limit.isNumber()) throw new Problem(400, "Policy limit is unavailable.");
            if ("approve".equals(decision.action()) && decision.amount() != null) validateMoney(decision.amount());
            var assessment = JSON.convertValue(row, DecisionRules.Assessment.class);
            var pending = new DecisionRules.Outcome(claimId, row.path("policy_number").asText(), limit.decimalValue(),
                    assessment, status, row.path("queued_at").asText(), null, List.of(), null);
            DecisionRules.Outcome resolved;
            try {
                resolved = DecisionRules.resolve(pending, decision, now);
            } catch (IllegalArgumentException invalid) {
                throw new Problem(400, invalid.getMessage());
            }
            ObjectNode log = JSON.valueToTree(resolved.claimsLog());
            tx.putIfRevision(new Key("claims_log", claimId), 0, log.toString());
            tx.merge(key, JSON.createObjectNode().put("status", resolved.status())
                    .put("resolved_at", resolved.resolvedAt()).toString());
            return log;
        });
    }
}
