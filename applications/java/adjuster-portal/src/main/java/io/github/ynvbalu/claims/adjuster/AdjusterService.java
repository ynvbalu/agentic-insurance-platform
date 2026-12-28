package io.github.ynvbalu.claims.adjuster;

import io.github.ynvbalu.claims.core.ClaimTrace.Reason;
import io.github.ynvbalu.claims.portal.PortalRejection;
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

    static final class Problem extends PortalRejection {
        Problem(int status, Reason reason, String detail) {
            super(status, reason, detail);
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
            throw new Problem(400, Reason.INVALID_MONEY, "Use finite dollar amounts with at most two decimal places.");
        }
    }

    ObjectNode create(PolicyInput form) {
        if (form.policyholder_name == null || form.vin == null || form.listed_drivers == null
                || form.collision == null || form.comprehensive == null || form.deductible == null || form.limits == null
                || form.effective_date == null || form.expiration_date == null || form.exclusions == null
                || form.listed_drivers.stream().anyMatch(Objects::isNull)
                || form.exclusions.stream().anyMatch(Objects::isNull)) {
            throw new Problem(422, Reason.INVALID_POLICY, "Invalid request");
        }
        String number = identifier("POL-");
        ClaimRules.Policy policy;
        try {
            var coverage = new ClaimRules.Coverage(form.collision, form.comprehensive, form.deductible, form.limits);
            var terms = new ClaimRules.Terms(identifier("CUST-"), form.policyholder_name, form.listed_drivers, coverage,
                    form.effective_date, form.expiration_date, form.exclusions, clock.instant().toString());
            policy = new ClaimRules.Policy(number, form.vin, terms);
        } catch (ClaimRules.Violation invalid) {
            throw new Problem(400, invalid.reason, invalid.getMessage());
        } catch (DateTimeParseException invalid) {
            throw new Problem(400, Reason.INVALID_POLICY_DATES, "Coverage dates must use YYYY-MM-DD format.");
        } catch (IllegalArgumentException invalid) {
            throw new Problem(400, Reason.INVALID_POLICY, invalid.getMessage());
        }
        if (!policy.vin().matches("[A-Z0-9_-]{1,64}")) {
            throw new Problem(400, Reason.INVALID_VIN, "Enter a VIN with letters, digits, hyphens or underscores.");
        }
        validateMoney(form.limits);
        validateMoney(form.deductible);
        ObjectNode fields = JSON.valueToTree(policy.terms());
        fields.put("vin", policy.vin());
        documents.atomic(tx -> {
            Key key = new Key("policies", number);
            if (tx.read(key).isPresent()) throw new Problem(409, Reason.POLICY_ALREADY_EXISTS, "policy number " + number + " already exists");
            if (bindCustomer) {
                // Policy owners are provisioned by the trusted demo setup, never supplied in the form.
                String subject = tx.read(new Key("demo_identity", "customer"))
                        .map(row -> row.fields().path("subject").textValue()).orElse("");
                if (subject.isBlank()) throw new Problem(400, Reason.INVALID_POLICY, "Customer binding is unavailable.");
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
            throw new Problem(422, Reason.INVALID_DECISION, "Invalid request");
        }
        String now = clock.instant().toString();
        return documents.atomic(tx -> {
            var key = new Key("escalations", claimId);
            var row = tx.read(key).orElseThrow(() -> new Problem(404, Reason.CLAIM_NOT_FOUND, "claim not found")).fields();
            String status = row.path("status").asText("unknown");
            if (!status.equals("pending_review")) throw new Problem(409, Reason.DECISION_ALREADY_RECORDED, "claim is already " + status);
            var limit = row.at("/policy/coverage/limits");
            if (!limit.isNumber()) throw new Problem(400, Reason.INVALID_COVERAGE, "Policy limit is unavailable.");
            if ("approve".equals(decision.action()) && decision.amount() != null) validateMoney(decision.amount());
            var assessment = JSON.convertValue(row, DecisionRules.Assessment.class);
            var pending = new DecisionRules.Outcome(claimId, row.path("policy_number").asText(), limit.decimalValue(),
                    assessment, status, row.path("queued_at").asText(), null, List.of(), null);
            DecisionRules.Outcome resolved;
            try {
                resolved = DecisionRules.resolve(pending, decision, now);
            } catch (ClaimRules.Violation invalid) {
                throw new Problem(400, invalid.reason, invalid.getMessage());
            } catch (IllegalArgumentException invalid) {
                throw new Problem(400, Reason.INVALID_DECISION, invalid.getMessage());
            }
            ObjectNode log = JSON.valueToTree(resolved.claimsLog());
            tx.putIfRevision(new Key("claims_log", claimId), 0, log.toString());
            tx.merge(key, JSON.createObjectNode().put("status", resolved.status())
                    .put("resolved_at", resolved.resolvedAt()).toString());
            return log;
        });
    }
}
