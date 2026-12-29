package io.github.ynvbalu.claims.runtime;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.github.ynvbalu.claims.core.storage.ClaimStorage;
import io.github.ynvbalu.claims.evals.ClaimEvaluator;
import io.github.ynvbalu.claims.evals.Evaluation;
import io.github.ynvbalu.claims.evals.StalledWorker;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.*;

import static io.github.ynvbalu.claims.runtime.GoldenReplay.*;
import static org.junit.jupiter.api.Assertions.*;

class OfflineExperimentTest {
    private static final String REVIEWED = "b34f250aea60c096adc65c745dd1531bb5fb2aa80a88dc5e85258f110ab7b68a";
    private static final Path ROOT = Path.of("../../..").toAbsolutePath().normalize();
    private static final Path REPORT = Path.of("target/golden-results.json");

    private static byte[] asset(JsonNode descriptor) throws IOException {
        var path = ROOT.resolve(descriptor.required("path").textValue()).toRealPath();
        if (!path.startsWith(ROOT.resolve("shared/data").toRealPath())) throw new IOException("Invalid fixture");
        byte[] bytes = Files.readAllBytes(path);
        assertEquals(descriptor.required("sha256").textValue(), digest(bytes), "Pinned asset changed");
        return bytes;
    }

    private static String prompts() throws IOException {
        var dir = ROOT.resolve("applications/java/claims-agents/src/main/java/io/github/ynvbalu/claims/agents");
        var sources = new StringBuilder();
        for (String file : List.of("ClaimsWorkflow.java", "ClaimTools.java", "DamageAssessment.java")) {
            sources.append(Files.readString(dir.resolve(file)).replace("\r\n", "\n")).append('\n');
        }
        return digest(sources.toString().getBytes(StandardCharsets.UTF_8));
    }

    private static GoldenReplay prepare(JsonNode pack, JsonNode example, Map<String, byte[]> photos,
                                        Path directory, ClaimStorage storage, boolean regression) throws Exception {
        var script = example.required("script");
        var model = new ScriptedModel(pack.required("intake").get(script.required("intake").asText()),
                pack.required("vision").get(script.required("vision").asText()));
        var clock = Clock.fixed(Instant.parse(example.required("clock").textValue()), ZoneOffset.UTC);
        seed(storage.documents(), example.required("policy"), example.requiredAt("/vehicle/vin").textValue(), regression);
        return new GoldenReplay(directory, storage, clock, model, photos);
    }

    private static List<JsonNode> messages(JsonNode example) {
        return example.required("turns").valueStream().map(t ->
                (JsonNode) ((ObjectNode) t).deepCopy().retain("key", "text", "photos")).toList();
    }

    private static Evidence run(JsonNode pack, JsonNode example, Map<String, byte[]> photos,
                                Path directory, boolean regression) throws Exception {
        try (var storage = ClaimStorage.open(directory)) {
            return prepare(pack, example, photos, directory, storage, regression)
                    .replay(example.required("id").textValue(), messages(example));
        }
    }

    private static Evaluation score(ClaimEvaluator evaluator, String id, Evidence evidence) {
        return evaluator.evaluate(id, evidence.owner(), evidence.claimRef(), evidence.observation());
    }

    // Only allow verified path labels into local reports. A failed case retains verdicts and positions only.
    private static void record(ObjectNode result, Evaluation evaluation, Evidence evidence) {
        result.set("evaluation", JSON.valueToTree(evaluation));
        result.put("passed", evaluation.passed());
        if (!evaluation.passed()) return;
        var observation = evidence.observation();
        result.set("status", observation.requiredAt("/outcome/status"));
        var turns = result.putArray("turns");
        for (var turn : observation.required("turns")) {
            var item = turns.addObject();
            for (String key : List.of("http", "end", "agents", "models")) item.set(key, turn.required(key));
            var tools = item.putArray("tools");
            turn.required("tools").forEach(tool -> tools.add(tool.required("name")));
            item.put("handoffs", turn.required("handoffs").size());
        }
    }

    private static void summarize(ObjectNode results, ObjectNode totals) {
        int turns = 0, agents = 0, tools = 0, models = 0, handoffs = 0, checks = 0;
        var statuses = totals.putObject("outcomes");
        for (var result : results) {
            if (!result.required("passed").booleanValue()) continue;
            var status = result.required("status").asText();
            statuses.put(status, statuses.path(status).asInt() + 1);
            checks += result.requiredAt("/evaluation/results").size();
            for (var turn : result.required("turns")) {
                turns++;
                agents += turn.required("agents").size();
                tools += turn.required("tools").size();
                models += turn.required("models").size();
                handoffs += turn.required("handoffs").intValue();
            }
        }
        totals.put("turns", turns).put("agents", agents).put("tools", tools).put("scripted_calls", models)
                .put("handoffs", handoffs).put("checks", checks);
    }

    private static void failed(ObjectNode result, Exception failure) {
        result.removeAll();
        result.put("passed", false).put("error", "EXECUTION_FAILED");
        // No messages, stack dumps, stored rows or model data in reports or test output.
        Arrays.stream(failure.getStackTrace()).filter(frame -> frame.getClassName().startsWith("io.github.ynvbalu.claims."))
                .findFirst().ifPresent(frame -> System.out.println("Replay error at " + frame.getFileName()
                        + " line " + frame.getLineNumber() + " (" + failure.getClass().getSimpleName() + ")"));
    }

    private record Fixtures(JsonNode pack, ClaimEvaluator evaluator, Map<String, byte[]> photos) {}

    private static Fixtures fixtures() throws IOException {
        assertTrue(System.getenv("CLAIMS_AWS_TABLE") == null && System.getenv("CLAIMS_EVIDENCE_BUCKET") == null,
                "Local storage required");
        var data = ROOT.resolve("evaluations/datasets/golden-20.json");
        byte[] raw = Files.readString(data).replace("\r\n", "\n").getBytes(StandardCharsets.UTF_8);
        assertEquals(REVIEWED, digest(raw), "Re-review the baseline before changing its digest");
        var pack = JSON.readTree(raw);
        var evaluator = new ClaimEvaluator(new ByteArrayInputStream(raw));
        var assets = pack.required("assets");
        asset(assets.required("catalog"));
        try (var stream = ClaimStorage.class.getResourceAsStream("/parts_pricing.json")) {
            assertEquals(assets.requiredAt("/catalog/sha256").textValue(), digest(Objects.requireNonNull(stream).readAllBytes()));
        }
        var photos = new HashMap<String, byte[]>();
        for (var entry : assets.required("photos").properties()) photos.put(entry.getKey(), asset(entry.getValue()));

        return new Fixtures(pack, evaluator, photos);
    }

    @Test void customerGetsTheSameOutcomeDuringAndAfterJudgeTimeout(@TempDir Path temp) throws Throwable {
        var fixtures = fixtures();
        var example = fixtures.pack().required("cases").required(0);
        var turns = messages(example);
        try (var storage = ClaimStorage.open(temp)) {
            var portal = prepare(fixtures.pack(), example, fixtures.photos(), temp, storage, false);
            var original = new java.util.concurrent.atomic.AtomicReference<JsonNode>();
            org.junit.jupiter.api.function.Executable retry = () -> {
                var response = portal.replay("G01", List.of(turns.getLast())).observation();
                assertEquals(200, response.requiredAt("/turns/0/http").asInt());
                assertEquals("replayed", response.requiredAt("/turns/0/end").asText());
                assertEquals(0, response.requiredAt("/turns/0/tools").size());
                assertEquals(original.get(), response.required("outcome"));
            };
            StalledWorker.verify(temp, () -> {
                var first = portal.replay("G01", turns);
                assertTrue(score(fixtures.evaluator(), "G01", first).passed());
                original.set(first.observation().required("outcome"));
            }, retry);
            retry.execute();
            assertEquals(1, storage.documents().list("escalations").size());
            assertTrue(storage.documents().list("claims_log").isEmpty());
        }
    }

    @Test void compareAllTwentyAndDetectAnIsolatedPricingRegression(@TempDir Path temp) throws Exception {
        var fixtures = fixtures();
        var pack = fixtures.pack();
        var evaluator = fixtures.evaluator();
        var photos = fixtures.photos();
        String revision = System.getProperty("experiment.revision", "unavailable");
        assertTrue(revision.matches("[0-9a-f]{40}(-dirty)?|unavailable"));
        var report = JSON.createObjectNode().put("mode", "offline").put("implementation", "java")
                .put("dataset", pack.required("version").textValue()).put("baseline_sha256", REVIEWED)
                .put("code_revision", revision).put("model", ScriptedModel.VERSION).put("prompt_source_sha256", prompts())
                .put("rubric", pack.required("rubric").textValue()).put("judge", "disabled").put("export", false);
        var dashboard = new ExperimentDashboard(report, pack.required("cases"));
        if (Boolean.getBoolean("experiment.compare")) dashboard.compareWith(REPORT);
        Files.deleteIfExists(REPORT);
        var page = REPORT.resolveSibling("golden-dashboard.html");
        Files.deleteIfExists(page);
        var results = report.putObject("cases");
        var failures = new ArrayList<String>();
        for (var example : pack.required("cases")) {
            String id = example.required("id").textValue();
            var result = results.putObject(id);
            try {
                var evidence = run(pack, example, photos, temp.resolve(id), false);
                record(result, score(evaluator, id, evidence), evidence);
                if (result.required("passed").booleanValue()) dashboard.timeTools(id, evidence.observation());
            } catch (Exception failure) {
                failed(result, failure);
            }
            boolean passed = result.required("passed").booleanValue();
            if (!passed) failures.add(id);
            System.out.println(id + (passed ? " PASS " + result.get("status").asText() : " FAIL"));
        }
        report.put("passed", results.size() - failures.size()).put("failed", failures.size());
        summarize(results, report.putObject("verified_totals"));

        // Exercise the same runner against one deliberately altered local price in a fresh store.
        var control = report.putObject("negative_control").put("case", "G01");
        boolean detected = false;
        try {
            var first = pack.required("cases").required(0);
            var changed = score(evaluator, "G01", run(pack, first, photos, temp.resolve("control"), true));
            var errors = changed.results().stream().filter(r -> r.verdict() != Evaluation.Verdict.PASS).toList();
            control.set("failures", JSON.valueToTree(errors));
            detected = results.requiredAt("/G01/passed").booleanValue()
                    && errors.stream().allMatch(r -> r.verdict() == Evaluation.Verdict.FAIL)
                    && errors.stream().map(Evaluation.Result::check).toList().equals(List.of(
                            Evaluation.Check.LOW_CENTS, Evaluation.Check.HIGH_CENTS, Evaluation.Check.INSURABLE_CENTS));
        } catch (Exception failure) {
            failed(control, failure);
        }
        control.put("detected", detected);
        Files.writeString(REPORT, JSON.writerWithDefaultPrettyPrinter().writeValueAsString(report) + "\n");
        Files.writeString(page, dashboard.render());
        assertEquals(20, results.size());
        assertTrue(failures.isEmpty(), "Review failed cases in target/golden-results.json " + failures);
        assertTrue(detected, "Missed seeded price regression");
        System.out.println("20 golden cases passed. Separate price regression detected.");
    }
}
