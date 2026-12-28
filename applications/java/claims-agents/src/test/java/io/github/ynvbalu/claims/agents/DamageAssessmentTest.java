package io.github.ynvbalu.claims.agents;

import org.junit.jupiter.api.Test;

import java.math.BigDecimal;
import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

class DamageAssessmentTest {
    private static final String VALID = """
            {"photo_descriptions":["Front bumper dent","Cracked headlight"],
             "consistency_score":1,"consistency_note":"",
             "photo_parts":["front_bumper","headlight"],"reported_parts":["suspension"],
             "inferred_parts":["radiator"],"cause_covered":true,
             "coverage_confidence":0.87,"coverage_reasoning":"Collision is covered."}
            """;

    @Test
    void photoEvidenceWinsOverRepeatedCustomerReportsWithoutDoubleCharging() {
        var raw = VALID.replace("front_bumper\",\"headlight", "front_bumper\",\"hood\",\"headlight")
                .replace("[\"suspension\"]", "[\"hood\",\"headlight\",\"front_bumper\",\"suspension\"]");
        var result = DamageAssessment.parse(raw, 2);
        assertEquals(List.of("front_bumper", "hood", "headlight"), result.photoParts());
        assertEquals(List.of("suspension"), result.reportedParts());
        assertThrows(IllegalArgumentException.class, () -> DamageAssessment.parse(
                raw.replace("\"hood\",\"headlight\",\"front_bumper\"", "\"hood\",\"hood\",\"front_bumper\""), 2));
    }

    @Test
    void keepsPhotoOrderAndSeparatesHypotheses() {
        var result = DamageAssessment.parse(VALID, 2);
        assertEquals(List.of("Front bumper dent", "Cracked headlight"), result.photoDescriptions());
        assertEquals(List.of("front_bumper", "headlight"), result.photoParts());
        assertEquals(List.of("suspension"), result.reportedParts());
        assertEquals(List.of("radiator"), result.inferredParts());
        assertTrue(result.causeCovered());
        assertEquals(new BigDecimal("0.87"), result.coverageConfidence());
        assertThrows(UnsupportedOperationException.class, () -> result.photoParts().add("radiator"));
        String prompt = DamageAssessment.prompt(2);
        assertTrue(prompt.contains("2 nonempty strings"));
        assertTrue(prompt.contains("fender") && prompt.contains("wheel_rim") && prompt.contains("wheel_hub"));
        assertFalse(prompt.contains("labor_hours") || prompt.contains("part_cost"));
    }

    @Test
    void rejectsMalformedOrAmbiguousResponsesWithoutEchoingContent() {
        for (String invalid : List.of("", "null", "[]", "{}", VALID + VALID, VALID + "extra",
                VALID.replace("{", "{\"cause_covered\":false,"),
                VALID.replace("{", "{\"vin\":\"private\","),
                VALID.replace("consistency_note", "customer_quote"),
                VALID.replace("true", "\"true\""), VALID.replace("0.87", "\"0.87\""),
                VALID.replace("0.87", "1.001"), VALID.replace(":1,", ":-0.01,"),
                VALID.replace("\"\"", "null"), VALID.replace("Front bumper dent", " "),
                VALID.replace("Collision is covered.", ""), VALID.replace("\"radiator\"", "42"),
                VALID.replace("radiator", "suspension"), VALID.replace("headlight", "front_bumper"),
                VALID.replace("radiator", "hidden damage"), VALID.replace("[\"radiator\"]", "null"))) {
            var error = assertThrows(IllegalArgumentException.class, () -> DamageAssessment.parse(invalid, 2));
            assertFalse(error.getMessage().contains("private"));
            assertNull(error.getCause());
        }
    }

    @Test
    void requiresOneDescriptionPerPhotoWithinIntakeLimits() {
        assertThrows(IllegalArgumentException.class, () -> DamageAssessment.parse(VALID, 3));
        assertThrows(IllegalArgumentException.class, () -> DamageAssessment.prompt(1));
        assertThrows(IllegalArgumentException.class, () -> DamageAssessment.prompt(7));
    }
}
