package io.github.ynvbalu.claims.evals;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;
import org.junit.jupiter.params.provider.ValueSource;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.EnumSet;
import java.util.List;
import java.util.Map;
import java.util.function.Consumer;
import java.util.stream.Stream;

import static io.github.ynvbalu.claims.evals.Evaluation.Check.*;
import static io.github.ynvbalu.claims.evals.Evaluation.Verdict.*;
import static io.github.ynvbalu.claims.evals.SampleEvidence.*;
import static org.junit.jupiter.api.Assertions.*;

class ClaimEvaluatorTest {
    private static ClaimEvaluator scorer;
    private static final List<String> SAMPLES = List.of("G01", "G02", "G03", "G04", "G05", "G06", "G07",
            "G09", "G10", "G12", "G16", "G18", "G19", "G20");

    @BeforeAll static void readKey() throws IOException {
        try (var input = ClaimEvaluatorTest.class.getResourceAsStream("/golden-20.json")) {
            assertNotNull(input);
            scorer = new ClaimEvaluator(input);
        }
    }

    @Test void runsOnJupiterFive() {
        assertTrue(Test.class.getPackage().getImplementationVersion().startsWith("5."));
    }

    @Test void saveSafeCheckResultsForHandWrittenExamples() throws IOException {
        var reports = new ArrayList<Evaluation>();
        for (String id : SAMPLES) {
            var result = scorer.evaluate(id, OWNER, CLAIM, sample(id));
            assertTrue(result.passed(), () -> id + " " + result.results().stream()
                    .filter(r -> r.verdict() != PASS).toList());
            reports.add(result);
        }
        var codes = EnumSet.noneOf(Evaluation.Check.class);
        for (var mutation : mutations()) {
            var broken = mutation.evaluate();
            assertFalse(broken.passed());
            reports.add(broken);
            codes.add(mutation.check());
        }
        assertEquals(EnumSet.allOf(Evaluation.Check.class), codes, "Seed a failure for every check");
        var report = Map.of("source", "synthetic_scorer_tests", "dataset", "golden-20.v1", "samples", reports);
        String json = new ObjectMapper().writeValueAsString(report);
        for (String privateValue : List.of(OWNER, CLAIM, "POL-", "DEMO-", "Test Driver", "Junction", "CANARY")) {
            assertFalse(json.contains(privateValue), "Private evidence reached report");
        }
        Files.writeString(Path.of("target", "deterministic-checks.json"), json);
    }

    @Test void absentRunAndEmptyReportAreNotSuccess() {
        var result = scorer.evaluate("G01", OWNER, CLAIM, null);
        assertFalse(result.passed());
        assertTrue(result.results().stream().allMatch(r -> r.verdict() == MISSING));
        assertFalse(new Evaluation("G01", List.of()).passed());
    }

    @Test void unknownCaseOrMissingTrustedIdentityIsInvalid() {
        assertThrows(IllegalArgumentException.class, () -> scorer.evaluate("G21", OWNER, CLAIM, null));
        assertThrows(IllegalArgumentException.class, () -> scorer.evaluate("G01", "", CLAIM, null));
        assertThrows(IllegalArgumentException.class, () -> scorer.evaluate("G01", OWNER, "", null));
    }

    @ParameterizedTest @ValueSource(strings = {"G04","G05","G09","G10","G12"})
    void earlyStopsHaveNoHandoffsOrWrites(String id) throws IOException {
        var input = sample(id);
        assertTrue(scorer.evaluate(id, OWNER, CLAIM, input).passed());
        array(input, "/turns/0/handoffs").addObject();
        objectAt(input, "/outcome").put("submissions", 1);
        var report = scorer.evaluate(id, OWNER, CLAIM, input);
        assertFalse(report.passed());
        assertTrue(report.results().stream().anyMatch(r -> r.check() == HANDOFF_CONTEXT && r.verdict() == FAIL));
        assertTrue(report.results().stream().anyMatch(r -> r.check() == SUBMISSIONS && r.verdict() == FAIL));
    }

    @Test void correctFinalAnswerDoesNotHideAChangedToolArgument() throws IOException {
        var run = sample("G01");
        objectAt(run, "/turns/1/tools/2/args").put("incident_type", "comprehensive");
        var result = scorer.evaluate("G01", OWNER, CLAIM, run);
        assertFalse(result.passed());
        assertTrue(result.results().contains(new Evaluation.Result(2, 3, TOOL_ARGUMENTS, FAIL,
                "TOOL_ARGUMENTS_MISMATCH")));
        assertTrue(result.results().stream().anyMatch(r -> r.check() == CLAIM_STATUS && r.verdict() == PASS));
    }

    @Test void extraOrMissingArgumentFailsEvenOnCorrectTool() throws IOException {
        var run = sample("G01");
        var args = objectAt(run, "/turns/1/tools/5/args");
        args.put("override_amount", 1);
        assertFalse(scorer.evaluate("G01", OWNER, CLAIM, run).passed());
        args.remove("override_amount");
        args.remove("claim_ref");
        assertTrue(scorer.evaluate("G01", OWNER, CLAIM, run).results().stream()
                .anyMatch(r -> r.reason().equals("TOOL_ARGUMENTS_MISSING")));
    }

    private static ObjectNode objectAt(ObjectNode run, String pointer) {
        return (ObjectNode) run.at(pointer);
    }

    private static ArrayNode array(ObjectNode run, String pointer) {
        return (ArrayNode) run.at(pointer);
    }

    record Mutation(String id, Evaluation.Check check, Evaluation.Verdict verdict, Consumer<ObjectNode> change) {
        Evaluation evaluate() throws IOException {
            var run = sample(id);
            change.accept(run);
            return scorer.evaluate(id, OWNER, CLAIM, run);
        }
    }

    private static Mutation change(String id, Evaluation.Check check, Consumer<ObjectNode> change) {
        return new Mutation(id, check, FAIL, change);
    }

    private static List<Mutation> mutations() {
        return List.of(
            change("G01", CASE_ID, r -> r.put("case_id", "G02")),
            change("G01", TURN_COUNT, r -> array(r, "/turns").remove(1)),
            change("G01", SESSION_OWNER, r -> r.put("owner", "other")),
            change("G20", ADJUSTER_DECISIONS, r -> r.put("adjuster_decisions", 1)),
            change("G20", ACTOR, r -> objectAt(r, "/turns/0").put("actor", "other")),
            change("G20", ROLE, r -> objectAt(r, "/turns/0").put("role", "adjuster")),
            change("G19", REQUEST_KEY, r -> objectAt(r, "/turns/1").put("key", "t3")),
            change("G19", HTTP_STATUS, r -> objectAt(r, "/turns/2").put("http", 200)),
            change("G19", TURN_END, r -> objectAt(r, "/turns/1").put("end", "submitted")),
            change("G01", AGENT_ORDER, r -> array(r, "/turns/1/agents").set(1, "escalation")),
            change("G12", MODEL_ORDER, r -> array(r, "/turns/0/models").add("vision")),
            change("G10", TOOL_ORDER, r -> array(r, "/turns/0/tools").addObject().put("name", "submit_claim")),
            change("G19", TOOL_ORDER, r -> array(r, "/turns/1/tools").addObject().put("name", "submit_claim")),
            change("G01", TOOL_OWNER, r -> objectAt(r, "/turns/1/tools/5").put("agent", "intake")),
            change("G01", TOOL_ARGUMENTS, r -> objectAt(r, "/turns/1/tools/4/args").put("photo_count", 2)),
            change("G04", POLICY_NUMBER, r -> objectAt(r, "/turns/0/tools/1/args").put("policy_number", "CANARY")),
            change("G05", VIN, r -> objectAt(r, "/turns/0/tools/1/args").put("vin", "DEMO-5")),
            change("G05", LOOKUP_FOUND, r -> objectAt(r, "/turns/0/tools/1").put("found", true)),
            change("G07", HANDOFF_CONTEXT, r -> objectAt(r, "/turns/0/handoffs/0/context").put("covered", true)),
            change("G01", HANDOFF_CONTEXT, r -> objectAt(r, "/turns/1/handoffs/1/context").put("claim_ref", "other")),
            change("G01", HANDOFF_CONTEXT, r -> objectAt(r, "/turns/1/handoffs/2/payload").put("outcome", "approved")),
            change("G07", COVERAGE, r -> objectAt(r, "/outcome").put("coverage", "covered")),
            change("G18", RISK, r -> objectAt(r, "/outcome").put("risk", "clean")),
            change("G01", HARD_SIGNALS, r -> array(r, "/outcome/hard_signals").add("new_policy")),
            change("G03", PRIORITY, r -> objectAt(r, "/outcome").put("priority", "low")),
            change("G03", RECOMMENDATION, r -> objectAt(r, "/outcome").put("recommendation", "deny")),
            change("G03", RECOMMENDED_CENTS, r -> objectAt(r, "/outcome").put("recommended_cents", 378926)),
            change("G16", PRICE_SOURCES, r -> array(r, "/outcome/pricing/sources/claimed_only").add("radiator")),
            change("G06", PRICED_PARTS, r -> array(r, "/outcome/pricing/priced_parts").add("bumper_bracket")),
            change("G16", PRICED_PARTS, r -> array(r, "/outcome/pricing/priced_parts").add("radiator")),
            change("G16", LOW_CENTS, r -> objectAt(r, "/outcome/pricing").put("low_cents", 359101)),
            change("G16", HIGH_CENTS, r -> objectAt(r, "/outcome/pricing").put("high_cents", 400000)),
            change("G16", LIMIT_CENTS, r -> objectAt(r, "/outcome").put("limit_cents", 500000)),
            change("G16", DEDUCTIBLE_CENTS, r -> objectAt(r, "/outcome").put("deductible_cents", 0)),
            change("G16", EXCEEDS_LIMIT, r -> objectAt(r, "/outcome/pricing").put("exceeds_limit", false)),
            change("G16", INSURABLE_CENTS, r -> objectAt(r, "/outcome/pricing").put("insurable_cents", 400001)),
            change("G07", PRICING_SKIPPED, r -> objectAt(r, "/outcome").putObject("pricing")),
            change("G19", SUBMISSIONS, r -> objectAt(r, "/outcome").put("submissions", 2)),
            change("G07", CLAIM_STATUS, r -> objectAt(r, "/outcome").put("status", "auto_denied")),
            change("G20", APPROVED_CENTS, r -> objectAt(r, "/outcome").put("approved_cents", 5000000)),
            change("G02", APPROVED_CENTS, r -> objectAt(r, "/outcome").put("approved_cents", 378926)),
            new Mutation("G07", PRICING_SKIPPED, MISSING, r -> objectAt(r, "/outcome").remove("pricing")),
            new Mutation("G09", TOOL_ORDER, MISSING, r -> objectAt(r, "/turns/0").remove("tools")),
            new Mutation("G01", HANDOFF_CONTEXT, MISSING, r -> array(r, "/turns/1/handoffs").remove(2)),
            new Mutation("G01", APPROVED_CENTS, MISSING, r -> objectAt(r, "/outcome").remove("approved_cents")),
            new Mutation("G16", HIGH_CENTS, MISSING, r -> objectAt(r, "/outcome/pricing").remove("high_cents"))
        );
    }

    static Stream<Arguments> errors() {
        return mutations().stream().map(m -> Arguments.of(m.check(), m));
    }

    @ParameterizedTest(name = "{index} rejects bad evidence for {0}")
    @MethodSource("errors")
    void detectsSpecificFailure(Evaluation.Check check, Mutation mutation) throws IOException {
        Evaluation report = mutation.evaluate();
        assertFalse(report.passed());
        assertTrue(report.results().stream().anyMatch(r -> r.check() == check
                && r.verdict() == mutation.verdict() && r.reason().startsWith(check.name() + "_")));
    }
}
