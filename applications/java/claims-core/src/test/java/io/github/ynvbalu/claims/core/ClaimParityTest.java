package io.github.ynvbalu.claims.core;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.*;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.junit.jupiter.api.DynamicTest;
import org.junit.jupiter.api.TestFactory;

import java.io.IOException;
import java.util.*;

import static io.github.ynvbalu.claims.core.ClaimRules.*;
import static io.github.ynvbalu.claims.core.DecisionRules.*;
import static io.github.ynvbalu.claims.core.RepairRules.*;
import static org.junit.jupiter.api.Assertions.*;

class ClaimParityTest {
    private static final ObjectMapper JSON = new ObjectMapper()
            .setPropertyNamingStrategy(PropertyNamingStrategies.SNAKE_CASE)
            .enable(DeserializationFeature.USE_BIG_DECIMAL_FOR_FLOATS);

    static {
        for (var type : List.of(CoverageResult.class, History.class, Log.class, Line.class)) {
            JSON.configOverride(type).setInclude(JsonInclude.Value.construct(
                    JsonInclude.Include.NON_NULL, JsonInclude.Include.ALWAYS));
        }
    }

    private static final Comparator<JsonNode> VALUES = (a, b) -> {
        if (a.isNumber() && b.isNumber()) return a.decimalValue().compareTo(b.decimalValue());
        return a.equals(b) ? 0 : 1;
    };

    private static List<String> strings(JsonNode node) {
        return JSON.convertValue(node, new TypeReference<>() {});
    }

    private static String id(JsonNode input, int index) {
        return input.required("ids").get(index).asText().toUpperCase(Locale.ROOT);
    }

    private static Policy policy(JsonNode in) {
        var p = in.required("policy");
        var coverage = new Coverage(p.required("collision").booleanValue(), p.required("comprehensive").booleanValue(),
                p.required("deductible").decimalValue(), p.required("limits").decimalValue());
        var terms = new Terms("CUST-" + id(in, 1), p.required("policyholder_name").asText(),
                strings(p.required("listed_drivers")), coverage, p.required("effective_date").asText(),
                p.required("expiration_date").asText(), strings(p.required("exclusions")), in.at("/clock/created_at").asText());
        return new Policy("POL-" + id(in, 0), p.required("vin").asText(), terms);
    }

    private static ObjectNode evaluate(JsonNode input) {
        var policy = policy(input);
        var incident = JSON.convertValue(input.required("incident"), Incident.class);
        var output = JSON.createObjectNode();
        ObjectNode stored = JSON.valueToTree(policy.terms());
        output.set("policy", stored.put("policy_number", policy.policyNumber()).put("vin", policy.vin()));
        assertTrue(policy.matchesLocal(policy.policyNumber(), strings(input.required("lookup_messages"))));
        output.putObject("lookup").put("policy_number", policy.policyNumber()).put("status", "found");
        String claimId = "CLM-" + id(input, 2);
        output.putObject("intake").put("claim_id", claimId).set("incident", JSON.valueToTree(incident));
        Evidence evidence;
        try {
            evidence = JSON.convertValue(input.required("evidence"), Evidence.class);
        } catch (IllegalArgumentException error) {
            Throwable cause = error;
            while (cause.getCause() != null) cause = cause.getCause();
            output.putObject("evidence").put("error", cause.getMessage());
            return output;
        }
        var claim = new Claim(claimId, policy, incident, evidence, JSON.convertValue(input.required("coverage"), Cause.class));
        ObjectNode recorded = JSON.valueToTree(evidence);
        output.set("evidence", recorded.put("vin_match", claim.vinMatch()));
        var parts = JSON.convertValue(input.required("parts"), Parts.class);
        Map<String, Price> prices = JSON.convertValue(input.required("pricing"), new TypeReference<>() {});
        List<History> history = JSON.convertValue(input.required("history"), new TypeReference<>() {});
        var initial = submit(claim, parts, prices, history, Set.of(), input.at("/clock/queued_at").asText(), null);
        ObjectNode pkg = JSON.valueToTree(initial.assessment());
        pkg.put("claim_id", initial.claimId()).put("policy_number", initial.policyNumber());
        pkg.set("policy", JSON.valueToTree(policy.terms()));
        pkg.set("incident", JSON.valueToTree(incident));
        pkg.set("evidence", recorded);
        pkg.put("queued_at", initial.queuedAt()).put("status", initial.status())
                .put("auto_approved", initial.autoApproved()).put("auto_denied", initial.autoDenied());
        if (initial.resolvedAt() != null) pkg.put("resolved_at", initial.resolvedAt());
        if (initial.autoApproved()) {
            pkg.put("approved_amount", initial.approvedAmount());
            pkg.put("deductible", initial.assessment().coverageResult().deductible());
        }
        if (initial.autoDenied()) pkg.put("denial_reason", initial.denialReason());
        output.set("package", pkg);

        var result = initial;
        if (!input.required("decision").isNull()) {
            var decision = JSON.convertValue(input.required("decision"), Decision.class);
            try {
                result = resolve(initial, decision, input.at("/clock/logged_at").asText());
                output.set("decision", JSON.valueToTree(result.claimsLog()));
            } catch (IllegalArgumentException e) {
                output.putObject("decision").put("error", e.getMessage());
            }
        }
        output.put("final_status", result.status()).put("resolved_at", result.resolvedAt());
        output.set("claims_log", JSON.valueToTree(result.claimsLog()));
        output.set("history", JSON.valueToTree(result.history()));
        // Duplicate delivery must preserve the original outcome, even after manual resolution.
        assertSame(result, submit(claim, parts, prices, result.history(), Set.of(), initial.queuedAt(), result));
        if (result.claimsLog() != null) {
            var finished = result;
            assertThrows(IllegalStateException.class, () ->
                    resolve(finished, new Decision("deny", null, "retry"), initial.queuedAt()));
        }
        return output;
    }

    @TestFactory
    List<DynamicTest> matchesPython() throws IOException {
        var tests = new ArrayList<DynamicTest>();
        try (var stream = getClass().getResourceAsStream("/contracts/claims-v1.json")) {
            for (var item : JSON.readTree(stream).required("cases")) {
                tests.add(DynamicTest.dynamicTest(item.required("name").asText(), () -> {
                    var actual = evaluate(item.required("input"));
                    var expected = item.required("expected");
                    assertTrue(expected.equals(VALUES, actual), () -> "Python: " + expected + "\nJava: " + actual);
                }));
            }
        }
        assertEquals(13, tests.size());
        return tests;
    }
}
