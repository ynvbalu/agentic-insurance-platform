package io.github.ynvbalu.claims.core;

import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;

import java.io.IOException;
import java.math.BigDecimal;
import java.time.LocalDate;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.HashMap;
import java.util.Map;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.*;

/** Validate the Python capture as test data. No Java claims rules run here. */
class PythonContractTest {
    private static Map<String, JsonNode> cases() throws IOException {
        var mapper = new ObjectMapper().enable(JsonParser.Feature.STRICT_DUPLICATE_DETECTION)
                .enable(DeserializationFeature.USE_BIG_DECIMAL_FOR_FLOATS)
                .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS);
        try (var stream = PythonContractTest.class.getResourceAsStream("/contracts/claims-v1.json")) {
            assertNotNull(stream);
            var root = mapper.readTree(stream);
            assertEquals(1, root.required("version").intValue());
            var cases = new HashMap<String, JsonNode>();
            for (var item : root.required("cases")) {
                String name = item.required("name").textValue();
                assertNull(cases.put(name, item.required("expected")), name);
                var input = item.required("input");
                LocalDate.parse(input.at("/incident/incident_date").textValue());
                for (var time : input.required("clock")) {
                    assertEquals(ZoneOffset.UTC, OffsetDateTime.parse(time.textValue()).getOffset());
                }
            }
            return cases;
        }
    }

    @Test
    void everyScenarioHasLinkedRecordsAndRecognizedStates() throws IOException {
        var cases = cases();
        assertEquals(Set.of("manual_4859", "expired", "missing_coverage", "policy_cap",
                "deductible_floor", "low_boundary", "medium_boundary", "hard_risk", "soft_risk",
                "vin_mismatch", "insufficient_photos", "unknown_part", "rounding"), cases.keySet());
        for (var entry : cases.entrySet()) {
            var output = entry.getValue();
            assertEquals("found", output.at("/lookup/status").textValue());
            assertEquals(output.at("/policy/policy_number"), output.at("/lookup/policy_number"));
            if (entry.getKey().equals("insufficient_photos")) {
                assertTrue(output.at("/evidence/error").isTextual());
                assertFalse(output.has("package"));
                continue;
            }
            var pkg = output.required("package");
            assertEquals(output.at("/intake/claim_id"), pkg.required("claim_id"));
            assertEquals(output.at("/lookup/policy_number"), pkg.required("policy_number"));
            assertEquals(output.required("evidence"), pkg.required("evidence"));
            assertFalse(pkg.required("policy").has("vin"));
            assertTrue(Set.of("covered", "not_covered", "needs_review")
                    .contains(pkg.at("/coverage_result/status").asText()));
            assertTrue(Set.of("low", "medium", "high").contains(pkg.at("/priority_result/priority").asText()));
            assertTrue(Set.of("approve", "deny", "needs_manual_review")
                    .contains(pkg.at("/recommendation/recommended_action").asText()));
            assertTrue(Set.of("pending_review", "auto_approved", "auto_denied")
                    .contains(pkg.required("status").asText()));
            assertTrue(Set.of("pending_review", "auto_approved", "auto_denied", "resolved")
                    .contains(output.required("final_status").asText()));
            assertEquals(ZoneOffset.UTC, OffsetDateTime.parse(pkg.required("queued_at").textValue()).getOffset());
            if (!output.required("claims_log").isNull()) {
                assertEquals(pkg.required("claim_id"), output.at("/claims_log/claim_id"));
                assertEquals(output.required("resolved_at"), output.at("/claims_log/logged_at"));
            }
        }
    }

    @Test
    void preservesEvidenceAndManualDecision() throws IOException {
        var demo = cases().get("manual_4859");
        var estimate = demo.at("/package/cost_estimate");
        var parts = estimate.required("part_provenance");
        assertEquals("photo_confirmed", parts.at("/hood/provenance").asText());
        assertEquals("claimed_only", parts.at("/suspension/provenance").asText());
        assertFalse(parts.has("radiator") || parts.has("airbag_system"));
        money("3591.00", estimate.required("estimated_cost_low"));
        money("4987.50", estimate.required("estimated_cost_high"));
        assertEquals("pending_review", demo.at("/package/status").asText());
        assertEquals("resolved", demo.required("final_status").asText());
        assertEquals("approved:4859.0", demo.at("/decision/final_decision").asText());
        assertEquals(demo.required("decision"), demo.required("claims_log"));
    }

    @Test
    void preservesBoundaryResultsAndAbsentAssessments() throws IOException {
        var cases = cases();
        for (String name : Set.of("expired", "missing_coverage")) {
            var pkg = cases.get(name).required("package");
            assertTrue(pkg.required("risk_result").isNull());
            assertTrue(pkg.required("cost_estimate").isNull());
        }
        assertEquals("auto_denied", cases.get("hard_risk").path("final_status").asText());
        assertEquals("pending_review", cases.get("soft_risk").path("final_status").asText());
        assertTrue(cases.get("policy_cap").at("/decision/error").isTextual());
        var rounding = cases.get("rounding").required("package");
        money("125.12", rounding.at("/cost_estimate/part_provenance/hood/estimated_cost_high"));
        money("250.25", rounding.at("/cost_estimate/estimated_cost_high"));
        money("215.22", rounding.at("/approved_amount"));
    }

    private static void money(String expected, JsonNode actual) {
        assertTrue(actual.isNumber());
        assertEquals(0, new BigDecimal(expected).compareTo(actual.decimalValue()));
    }
}
