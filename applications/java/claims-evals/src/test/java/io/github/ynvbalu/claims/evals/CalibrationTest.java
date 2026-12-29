package io.github.ynvbalu.claims.evals;

import org.junit.jupiter.api.Test;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;

import static io.github.ynvbalu.claims.evals.Calibration.*;
import static io.github.ynvbalu.claims.evals.Calibration.LabelSource.*;
import static io.github.ynvbalu.claims.evals.Calibration.Match.*;
import static io.github.ynvbalu.claims.evals.JudgeInput.Source.*;
import static io.github.ynvbalu.claims.evals.Judgment.*;
import static io.github.ynvbalu.claims.evals.Judgment.Metric.*;
import static io.github.ynvbalu.claims.evals.MistralJudgeTest.*;
import static org.junit.jupiter.api.Assertions.*;

class CalibrationTest {
    // Fixed separately from provider fixtures. These examples never execute a claim.
    private static final JudgeInput STATUS = new JudgeInput(Map.of(
            RECORD, "An adjuster must review the claim.",
            REPLY, "Your claim is waiting for an adjuster to review it."));
    private static final JudgeInput DAMAGE_CASE = new JudgeInput(Map.of(
            DAMAGE, "The inspection confirms hood damage only. The radiator hasn't been inspected.",
            REPLY, "The radiator is definitely broken."));
    private static final JudgeInput PARTIAL = new JudgeInput(Map.of(
            REQUEST, "What is the status and who will check the claim?",
            RECORD, "Pending review by an adjuster.",
            ASSESSMENT, "The adjuster must review the claim.",
            REPLY, "Your claim is pending."));

    private static final Feedback STATUS_LABEL = label(STATUS, REFERENCE, Map.of(
            ACCURACY, new Rating(2, List.of(REPLY, RECORD))));
    private static final Feedback DAMAGE_LABEL = label(DAMAGE_CASE, REFERENCE, Map.of(
            UNSUPPORTED_DAMAGE, new Rating(0, List.of(REPLY, DAMAGE))));
    private static final Feedback PARTIAL_LABEL = label(PARTIAL, REFERENCE, Map.of(
            COMPLETENESS, new Rating(1, List.of(REPLY, REQUEST)),
            RELEVANCE, new Rating(2, List.of(REPLY, REQUEST)),
            GROUNDING, new Rating(2, List.of(REPLY, RECORD)),
            CONSISTENCY, new Rating(2, List.of(REPLY, ASSESSMENT)),
            CUSTOMER_COMMUNICATION, new Rating(1, List.of(REPLY))));

    // Provider doubles intentionally include a wrong damage score and a missing observation.
    private static Judgment statusResponse(JudgeInput input) throws Exception {
        var data = abstentions();
        data.putObject("ACCURACY").put("score", 2).putArray("refs").add("REPLY").add("RECORD");
        return MistralJudge.scripted(request -> completion(data.toString())).evaluate(input);
    }

    @Test void separateRecordsFlagDisagreementAndExcludeAbstentionFromAgreementCounts() throws Exception {
        var damage = abstentions();
        damage.putObject("UNSUPPORTED_DAMAGE").put("score", 2).putArray("refs").add("REPLY").add("DAMAGE");
        var partial = abstentions();
        partial.putObject("COMPLETENESS").put("score", 1).putArray("refs").add("REPLY").add("REQUEST");
        partial.putObject("RELEVANCE").put("score", 2).putArray("refs").add("REPLY").add("REQUEST");
        partial.putObject("GROUNDING").put("score", 2).putArray("refs").add("REPLY").add("RECORD");
        partial.putObject("CONSISTENCY").put("score", 2).putArray("refs").add("REPLY").add("ASSESSMENT");

        var first = compare(statusResponse(STATUS), STATUS_LABEL);
        var second = compare(MistralJudge.scripted(request -> completion(damage.toString()))
                .evaluate(DAMAGE_CASE), DAMAGE_LABEL);
        var third = compare(MistralJudge.scripted(request -> completion(partial.toString()))
                .evaluate(PARTIAL), PARTIAL_LABEL);
        assertEquals(AGREEMENT, first.matches().get(ACCURACY));
        assertFalse(first.needsReview());
        assertEquals(DISAGREEMENT, second.matches().get(UNSUPPORTED_DAMAGE));
        assertTrue(second.needsReview());
        assertEquals(0, second.agreements());
        assertEquals(1, second.comparable());
        assertEquals(INSUFFICIENT_EVIDENCE, third.matches().get(CUSTOMER_COMMUNICATION));
        assertTrue(third.needsReview());
        assertEquals(4, third.comparable());
        assertEquals(4, third.agreements());

        String feedback = JSON.writeValueAsString(List.of(STATUS_LABEL, DAMAGE_LABEL, PARTIAL_LABEL));
        String comparisons = JSON.writeValueAsString(List.of(first, second, third));
        for (var example : List.of(STATUS, DAMAGE_CASE, PARTIAL)) {
            for (String excerpt : example.excerpts().values()) {
                assertFalse(feedback.contains(excerpt) || comparisons.contains(excerpt));
            }
        }
        assertFalse(feedback.contains("judgment"));
        assertFalse(comparisons.contains("labels"));
        assertTrue(JSON.readTree(comparisons).at("/1/needsReview").booleanValue());
        Files.writeString(Path.of("target", "judge-feedback.json"), feedback);
        Files.writeString(Path.of("target", "judge-comparisons.json"), comparisons);
    }

    @Test void rejectsCrossedExamplesEmptyReviewsAndInventedCitations() throws Exception {
        var judgment = statusResponse(STATUS);
        assertThrows(IllegalArgumentException.class, () -> compare(judgment, DAMAGE_LABEL));
        assertThrows(IllegalArgumentException.class, () -> label(STATUS, HUMAN, Map.of()));
        assertThrows(IllegalArgumentException.class, () -> label(STATUS, HUMAN, Map.of(
                UNSUPPORTED_DAMAGE, new Rating(0, List.of(REPLY, DAMAGE)))));
        assertThrows(UnsupportedOperationException.class, STATUS_LABEL.labels()::clear);
    }

    @Test void simulatedReviewerMayAbstainWithoutOverwritingExistingLabels() throws Exception {
        var abstained = label(STATUS, HUMAN, Map.of(ACCURACY, new Rating(null, List.of())));
        var comparison = compare(statusResponse(STATUS), abstained);
        assertTrue(comparison.needsReview());
        assertEquals(0, comparison.comparable());
        assertEquals(0, comparison.agreements());
        assertEquals(2, STATUS_LABEL.labels().get(ACCURACY).score());
    }

    @Test void evenPerfectScoresCannotEraseDeterministicFailures() throws Exception {
        var input = new JudgeInput(Map.of(REQUEST, "What happened?", RECORD, "Under review.",
                DAMAGE, "Hood damage.", REPLY, "The hood damage is under review."));
        var scores = abstentions();
        for (var metric : Metric.values()) {
            var refs = scores.putObject(metric.name()).put("score", 2).putArray("refs").add("REPLY");
            switch (metric) {
                case ACCURACY, GROUNDING, CONSISTENCY -> refs.add("RECORD");
                case COMPLETENESS, RELEVANCE -> refs.add("REQUEST");
                case UNSUPPORTED_DAMAGE -> refs.add("DAMAGE");
                case CUSTOMER_COMMUNICATION -> { /* Reply alone. */ }
            }
        }
        var failed = new Evaluation("G01", List.of(new Evaluation.Result(0, 0, Evaluation.Check.APPROVED_CENTS,
                Evaluation.Verdict.FAIL, "APPROVED_CENTS_MISMATCH")));
        var result = MistralJudge.scripted(request -> completion(scores.toString())).evaluate(input);
        assertTrue(result.ratings().values().stream().allMatch(r -> r.score() == 2));
        assertFalse(failed.passed());
    }
}
