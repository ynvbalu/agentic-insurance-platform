package io.github.ynvbalu.claims.evals;

import com.fasterxml.jackson.annotation.JsonProperty;
import com.fasterxml.jackson.databind.JsonNode;

import java.util.ArrayList;
import java.util.List;

/** Persist only a trusted case ID, one-based turn numbers (zero for the whole claim) and codes. */
public record Evaluation(String caseId, List<Result> results) {
    public enum Check {
        CASE_ID, TURN_COUNT, SESSION_OWNER, ADJUSTER_DECISIONS, ACTOR, ROLE, REQUEST_KEY,
        HTTP_STATUS, TURN_END, AGENT_ORDER, MODEL_ORDER, TOOL_ORDER, TOOL_OWNER, TOOL_ARGUMENTS,
        POLICY_NUMBER, VIN, LOOKUP_FOUND, HANDOFF_CONTEXT, COVERAGE, RISK, HARD_SIGNALS,
        PRIORITY, RECOMMENDATION, RECOMMENDED_CENTS, PRICE_SOURCES, PRICED_PARTS, LOW_CENTS,
        HIGH_CENTS, LIMIT_CENTS, DEDUCTIBLE_CENTS, EXCEEDS_LIMIT, INSURABLE_CENTS,
        PRICING_SKIPPED, SUBMISSIONS, CLAIM_STATUS, APPROVED_CENTS
    }
    public enum Verdict { PASS, FAIL, MISSING }
    public record Result(int turn, int toolPosition, Check check, Verdict verdict, String reason) {}

    public Evaluation {
        if (!caseId.matches("G(0[1-9]|1[0-9]|20)")) throw new IllegalArgumentException("Invalid case ID");
        results = List.copyOf(results);
    }

    // Every deterministic check is mandatory. No average can hide a safety or money failure.
    @JsonProperty("passed")
    public boolean passed() {
        return !results.isEmpty() && results.stream().allMatch(r -> r.verdict() == Verdict.PASS);
    }

    static final class Recorder {
        private final List<Result> results = new ArrayList<>();

        void compare(int turn, Check check, JsonNode expected, JsonNode actual) {
            compare(turn, 0, check, expected, actual);
        }

        void compare(int turn, int toolPosition, Check check, JsonNode expected, JsonNode actual) {
            var verdict = match(expected, actual);
            String reason = switch (verdict) {
                case PASS -> "MATCH";
                case FAIL -> check.name() + "_MISMATCH";
                case MISSING -> check.name() + "_MISSING";
            };
            results.add(new Result(turn, toolPosition, check, verdict, reason));
        }

        Evaluation finish(String id) { return new Evaluation(id, results); }
    }

    // An explicit null means a known absence, such as a claim with no payout.
    // A missing property is never evidence, even when the answer key says null.
    private static Verdict match(JsonNode expected, JsonNode actual) {
        if (actual == null || actual.isMissingNode() || (actual.isNull() && !expected.isNull())) {
            return Verdict.MISSING;
        }
        if (expected.isObject() && actual.isObject()) {
            for (var field : expected.properties()) {
                var result = match(field.getValue(), actual.path(field.getKey()));
                if (result != Verdict.PASS) return result;
            }
            return expected.size() == actual.size() ? Verdict.PASS : Verdict.FAIL;
        }
        if (expected.isArray() && actual.isArray()) {
            for (int i = 0; i < expected.size(); i++) {
                var result = match(expected.get(i), actual.path(i));
                if (result != Verdict.PASS) return result;
            }
            return expected.size() == actual.size() ? Verdict.PASS : Verdict.FAIL;
        }
        if (expected.isIntegralNumber() && actual.isIntegralNumber()) {
            return expected.bigIntegerValue().equals(actual.bigIntegerValue()) ? Verdict.PASS : Verdict.FAIL;
        }
        if (expected.isFloatingPointNumber() && actual.isNumber() && Double.isFinite(actual.doubleValue())) {
            return expected.decimalValue().compareTo(actual.decimalValue()) == 0 ? Verdict.PASS : Verdict.FAIL;
        }
        return expected.equals(actual) ? Verdict.PASS : Verdict.FAIL;
    }
}
