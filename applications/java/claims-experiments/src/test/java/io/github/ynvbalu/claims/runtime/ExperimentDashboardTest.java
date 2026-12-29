package io.github.ynvbalu.claims.runtime;

import com.fasterxml.jackson.databind.node.ObjectNode;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;

import static io.github.ynvbalu.claims.runtime.GoldenReplay.JSON;
import static org.junit.jupiter.api.Assertions.*;

class ExperimentDashboardTest {
    @TempDir Path dir;

    private final ObjectNode run = JSON.createObjectNode().put("mode", "offline").put("implementation", "java")
            .put("dataset", "pack").put("baseline_sha256", "same").put("rubric", "golden-v1").put("judge", "disabled")
            .put("export", false).put("code_revision", "a".repeat(40)).put("prompt_source_sha256", "fixed")
            .put("model", "stub").put("passed", 1).put("failed", 0);
    private final ObjectNode result = run.putObject("cases").putObject("G01").put("passed", true)
            .put("status", "pending_review");
    private final ExperimentDashboard view;

    ExperimentDashboardTest() {
        run.putObject("verified_totals").put("checks", 1).put("handoffs", 0).put("tools", 1);
        result.putObject("evaluation").putArray("results").addObject().put("verdict", "PASS");
        var turn = result.putArray("turns").addObject().put("http", 200).put("end", "submitted").put("handoffs", 0);
        turn.putArray("agents").add("intake");
        turn.putArray("tools").add("check_photos");
        var cases = JSON.createArrayNode();
        cases.addObject().put("id", "G01").put("category", "valid_collision").put("title", "Three sample photos");
        view = new ExperimentDashboard(run, cases);
        var observation = JSON.createObjectNode();
        observation.putArray("turns").addObject().putArray("tools").addObject().put("duration_ns", 1234000)
                .put("args", "PRIVATE_CANARY");
        view.timeTools("G01", observation);
    }

    private void compare(ObjectNode old) throws IOException {
        view.compareWith(Files.writeString(dir.resolve("previous.json"), old.toString()));
    }

    @Test void displaysOnlySelectedLabelsAndTimes() throws IOException {
        String single = view.render();
        assertTrue(single.contains("Single run"));
        assertTrue(single.contains("Three sample photos"));
        assertTrue(single.contains("1.234 ms"));
        assertFalse(single.contains("PRIVATE_CANARY"));
        assertFalse(single.contains("<script"));
        assertTrue(single.contains("unavailable"));
        compare(run.deepCopy().put("code_revision", "b".repeat(40)));
        assertTrue(view.render().contains("bbbbbbb · 1/1 matched"));
    }

    @Test void unchangedOutcomeCannotHideDifferentToolCallsOrChecks() throws IOException {
        var old = run.deepCopy().put("code_revision", "<script>PRIVATE_CANARY</script>");
        old.withArray("/cases/G01/turns/0/tools").add("PRIVATE_CANARY");
        compare(old);
        assertTrue(view.render().contains("Path changed"));
        assertFalse(view.render().contains("PRIVATE_CANARY"));
        old = run.deepCopy();
        old.withArray("/cases/G01/evaluation/results").addObject().put("verdict", "PASS");
        compare(old);
        assertTrue(view.render().contains("Checks changed"));
    }

    @Test void failureShowsCheckCodeAndWithholdsUnverifiedPath() throws IOException {
        compare(run);
        result.put("passed", false).put("status", "PRIVATE_CANARY");
        result.withObject("/evaluation").withArray("results").addObject().put("verdict", "FAIL").put("check", "TOOL_ORDER");
        String page = view.render();
        assertTrue(page.contains("New failure"));
        assertTrue(page.contains("TOOL ORDER"));
        assertFalse(page.contains("PRIVATE_CANARY"));
        assertFalse(page.contains("check photos"));
    }

    @Test void reportsChangedOutcomesAndRecoveryAndRejectsUnsafeLabels() throws IOException {
        var prior = run.deepCopy();
        prior.withObject("/cases/G01").put("status", "auto_denied");
        compare(prior);
        assertTrue(view.render().contains("Outcome changed"));
        prior.withObject("/cases/G01").put("passed", false);
        compare(prior);
        assertTrue(view.render().contains("Recovered"));
        result.put("status", "<script>private</script>");
        assertThrows(IllegalArgumentException.class, view::render);
    }

    @Test void refusesMissingMixedIncompleteOrDuplicateBaselines() throws IOException {
        assertThrows(IOException.class, () -> view.compareWith(dir.resolve("missing")));
        assertThrows(IOException.class, () -> compare(run.deepCopy().put("implementation", "python")));
        assertThrows(IOException.class, () -> compare(run.deepCopy().put("baseline_sha256", "different")));
        assertThrows(IOException.class, () -> compare(run.deepCopy().put("rubric", "next")));
        assertThrows(IOException.class, () -> compare(run.deepCopy().putNull("cases")));
        var corrupt = Files.writeString(dir.resolve("duplicate.json"), "{\"cases\":{},\"cases\":{}}");
        assertThrows(IOException.class, () -> view.compareWith(corrupt));
    }
}
