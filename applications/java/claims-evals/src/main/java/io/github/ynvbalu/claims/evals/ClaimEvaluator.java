package io.github.ynvbalu.claims.evals;

import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.JsonNodeFactory;
import com.fasterxml.jackson.databind.node.MissingNode;

import java.io.IOException;
import java.io.InputStream;
import java.util.HashMap;
import java.util.Map;

import static io.github.ynvbalu.claims.evals.Evaluation.Check.*;

/** Scores private, normalized local evidence. No portal, model, telemetry or AWS dependencies. */
public final class ClaimEvaluator {
    private static final ObjectMapper MAPPER = new ObjectMapper()
            .enable(JsonParser.Feature.STRICT_DUPLICATE_DETECTION)
            .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS)
            .enable(DeserializationFeature.USE_BIG_DECIMAL_FOR_FLOATS);
    private static final JsonNodeFactory JSON = JsonNodeFactory.instance;
    private final Map<String, GoldenCase> cases;

    /** Use the schema-checked dataset. This only reads the answer key, it never executes a claim. */
    public ClaimEvaluator(InputStream dataset) throws IOException {
        var pack = MAPPER.readTree(dataset);
        if (!"golden-20.v1".equals(pack.required("version").textValue())) {
            throw new IllegalArgumentException("Unsupported dataset version");
        }
        var keys = new HashMap<String, GoldenCase>();
        for (var item : pack.required("cases")) {
            var key = GoldenCase.read(pack, item);
            if (keys.putIfAbsent(key.id(), key) != null) throw new IllegalArgumentException("Duplicate case");
        }
        if (keys.size() != 20) throw new IllegalArgumentException("Incomplete dataset");
        cases = Map.copyOf(keys);
    }

    /** Bind these aliases from the trusted test setup, independently of the observed response. */
    public Evaluation evaluate(String caseId, String owner, String claimRef, JsonNode observation) {
        var key = cases.get(caseId);
        if (key == null || owner == null || owner.isBlank() || claimRef == null || claimRef.isBlank()) {
            throw new IllegalArgumentException("Unknown case or missing test identity");
        }
        var report = new Evaluation.Recorder();
        var run = observation == null ? MissingNode.getInstance() : observation;
        report.compare(0, CASE_ID, JSON.textNode(caseId), run.path("case_id"));
        report.compare(0, SESSION_OWNER, JSON.textNode(owner), run.path("owner"));
        report.compare(0, ADJUSTER_DECISIONS, JSON.numberNode(0), run.path("adjuster_decisions"));
        var turns = run.path("turns");
        report.compare(0, TURN_COUNT, JSON.numberNode(key.turns().size()),
                turns.isArray() ? JSON.numberNode(turns.size()) : MissingNode.getInstance());
        for (int i = 0; i < key.turns().size(); i++) {
            var turn = key.turns().get(i);
            var actual = turns.path(i);
            int n = i + 1;
            report.compare(n, ACTOR, JSON.textNode(owner), actual.path("actor"));
            report.compare(n, ROLE, JSON.textNode("customer"), actual.path("role"));
            report.compare(n, REQUEST_KEY, JSON.textNode(turn.key()), actual.path("key"));
            report.compare(n, HTTP_STATUS, turn.path().required("http"), actual.path("http"));
            report.compare(n, TURN_END, turn.path().required("end"), actual.path("end"));
            report.compare(n, AGENT_ORDER, turn.path().required("agents"), actual.path("agents"));
            report.compare(n, MODEL_ORDER, turn.path().required("models"), actual.path("models"));
            tools(report, n, turn, claimRef, actual.path("tools"));
            report.compare(n, HANDOFF_CONTEXT, turn.handoffs(claimRef, key.policy(), key.expected()),
                    actual.path("handoffs"));
        }
        outcome(report, key, run.path("outcome"));
        return report.finish(caseId);
    }

    private static void tools(Evaluation.Recorder report, int n, GoldenCase.Turn turn,
                              String claimRef, JsonNode actual) {
        var required = turn.path().required("required_tools");
        var names = JSON.arrayNode();
        if (actual.isArray()) actual.forEach(tool -> names.add(tool.path("name")));
        // Exact order also rejects unlisted, forbidden and duplicate calls.
        report.compare(n, TOOL_ORDER, required, actual.isArray() ? names : MissingNode.getInstance());
        for (int i = 0; i < required.size(); i++) {
            String name = required.get(i).textValue();
            var call = actual.path(i);
            var agent = switch (name) {
                case "assess_damage" -> "assessment";
                case "submit_claim" -> "escalation";
                default -> "intake";
            };
            report.compare(n, i + 1, TOOL_OWNER, JSON.textNode(agent), call.path("agent"));
            var args = call.path("args");
            report.compare(n, i + 1, TOOL_ARGUMENTS, turn.arguments(name, claimRef), args);
            if (name.equals("identify_policy")) {
                report.compare(n, i + 1, POLICY_NUMBER, JSON.textNode(turn.number()), args.path("policy_number"));
                report.compare(n, i + 1, VIN, JSON.textNode(turn.vin()), args.path("vin"));
                report.compare(n, i + 1, LOOKUP_FOUND, JSON.booleanNode(turn.matches()), call.path("found"));
            }
        }
    }

    private static void outcome(Evaluation.Recorder report, GoldenCase key, JsonNode actual) {
        var expected = key.expected();
        report.compare(0, SUBMISSIONS, expected.required("submissions"), actual.path("submissions"));
        report.compare(0, CLAIM_STATUS, expected.required("status"), actual.path("status"));
        report.compare(0, COVERAGE, expected.required("coverage"), actual.path("coverage"));
        report.compare(0, RISK, expected.required("risk"), actual.path("risk"));
        report.compare(0, HARD_SIGNALS, expected.required("hard_signals"), actual.path("hard_signals"));
        report.compare(0, PRIORITY, expected.required("priority"), actual.path("priority"));
        report.compare(0, RECOMMENDATION, expected.required("recommendation"), actual.path("recommendation"));
        var amount = expected.required("recommended_cents");
        report.compare(0, RECOMMENDED_CENTS, amount, actual.path("recommended_cents"));
        boolean automatic = "auto_approved".equals(expected.required("status").textValue());
        report.compare(0, APPROVED_CENTS, automatic ? amount : JSON.nullNode(), actual.path("approved_cents"));

        boolean assessed = !expected.required("coverage").isNull();
        report.compare(0, LIMIT_CENTS, assessed ? key.policy().required("limit_cents") : JSON.nullNode(),
                actual.path("limit_cents"));
        report.compare(0, DEDUCTIBLE_CENTS, assessed ? key.policy().required("deductible_cents") : JSON.nullNode(),
                actual.path("deductible_cents"));
        var pricing = expected.required("pricing");
        var observed = actual.path("pricing");
        if (pricing.isNull()) {
            report.compare(0, PRICING_SKIPPED, JSON.nullNode(), observed);
            return;
        }
        var sources = GoldenCase.select(pricing, "photo_confirmed", "claimed_only", "unknown_parts");
        report.compare(0, PRICE_SOURCES, sources, observed.path("sources"));
        var priced = JSON.arrayNode();
        for (String source : new String[]{"photo_confirmed", "claimed_only"}) {
            for (var part : pricing.required(source)) {
                if (!pricing.required("unknown_parts").valueStream().anyMatch(part::equals)) priced.add(part);
            }
        }
        report.compare(0, PRICED_PARTS, priced, observed.path("priced_parts"));
        report.compare(0, LOW_CENTS, pricing.required("low_cents"), observed.path("low_cents"));
        report.compare(0, HIGH_CENTS, pricing.required("high_cents"), observed.path("high_cents"));
        report.compare(0, EXCEEDS_LIMIT, pricing.required("exceeds_limit"), observed.path("exceeds_limit"));
        report.compare(0, INSURABLE_CENTS, pricing.required("insurable_cents"), observed.path("insurable_cents"));
    }
}
