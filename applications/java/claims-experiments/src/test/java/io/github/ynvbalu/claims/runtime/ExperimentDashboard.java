package io.github.ynvbalu.claims.runtime;

import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.util.*;

import static java.util.Locale.ROOT;

/** Offline, test-only projection. Never render tool arguments, model messages or previous report text. */
final class ExperimentDashboard {
    private final JsonNode report;
    private final Map<String, List<String>> groups = new LinkedHashMap<>();
    private final Map<String, String> titles = new HashMap<>();
    private final Map<String, List<Long>> timings = new HashMap<>();
    private JsonNode previous;

    ExperimentDashboard(JsonNode report, JsonNode cases) {
        this.report = report;
        for (var example : cases) {
            String category = example.required("category").asText();
            String id = example.required("id").asText();
            groups.computeIfAbsent(category, ignored -> new ArrayList<>()).add(id);
            // The experiment verifies the dataset digest before handing us any display labels.
            String title = example.required("title").asText();
            if (!title.matches("[A-Za-z0-9 ,.$%()-]{1,140}")) throw new IllegalArgumentException("Invalid scenario title");
            titles.put(id, title);
        }
    }

    void compareWith(Path file) throws IOException {
        if (!Files.isRegularFile(file, LinkOption.NOFOLLOW_LINKS) || Files.size(file) > 2_000_000) {
            throw new IOException("Run the experiment once before comparing with its previous local report");
        }
        var other = new ObjectMapper().enable(DeserializationFeature.FAIL_ON_READING_DUP_TREE_KEY)
                .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS).readTree(Files.readAllBytes(file));
        for (String field : List.of("mode", "implementation", "dataset", "baseline_sha256", "rubric", "judge", "export")) {
            if (!report.required(field).equals(other.path(field))) throw new IOException("Incompatible experiment");
        }
        var cases = other.path("cases");
        if (!cases.isObject() || cases.size() != titles.size()
                || !titles.keySet().stream().allMatch(id -> complete(cases.path(id)))) {
            throw new IOException("Incomplete comparison cases");
        }
        previous = other;
    }

    private static boolean complete(JsonNode item) {
        if (!item.path("passed").isBoolean()) return false;
        if (!item.get("passed").asBoolean()) return true; // Failed cases omit unverified paths.
        return item.path("turns").isArray() && !item.get("turns").isEmpty()
                && item.path("status").isTextual() && item.at("/evaluation/results").isArray()
                && !item.at("/evaluation/results").isEmpty();
    }

    // Keep elapsed time outside the deterministic results used for equality.
    void timeTools(String id, JsonNode observation) {
        var samples = new ArrayList<Long>();
        for (var turn : observation.required("turns")) {
            for (var tool : turn.required("tools")) {
                long nanos = tool.required("duration_ns").asLong(-1);
                if (nanos < 0) throw new IllegalArgumentException("Invalid duration");
                samples.add(nanos);
            }
        }
        timings.put(id, samples);
    }

    private static String label(String value) {
        if (!value.matches("[A-Za-z0-9_.-]{1,70}")) throw new IllegalArgumentException("Invalid display label");
        return value.replace('_', ' ');
    }

    private static String revision(JsonNode source) {
        String revision = source.path("code_revision").asText();
        if (!revision.matches("[a-f0-9]{40}(-dirty)?")) return "unavailable";
        return revision.substring(0, 7) + (revision.endsWith("-dirty") ? " + local edits" : "");
    }

    private String comparison(String id, JsonNode current) {
        if (previous == null) return "";
        var prior = previous.required("cases").required(id);
        if (!prior.get("passed").asBoolean()) return current.get("passed").asBoolean() ? "Recovered" : "Both failed";
        if (!current.get("passed").asBoolean()) return "New failure";
        if (!prior.path("status").equals(current.path("status"))) return "Outcome changed";
        if (!prior.path("turns").equals(current.path("turns"))) return "Path changed";
        if (!prior.path("evaluation").equals(current.path("evaluation"))) return "Checks changed";
        return "Matched";
    }

    private String detail(String id, JsonNode item) {
        if (!item.required("passed").booleanValue()) {
            var failures = new LinkedHashSet<String>();
            for (var check : item.at("/evaluation/results")) {
                if (!check.path("verdict").asText().equals("PASS")) failures.add(label(check.required("check").asText()));
            }
            return "<p>Failed checks · " + (failures.isEmpty() ? "Execution failed" : String.join(", ", failures)) + "</p>";
        }
        var html = new StringBuilder();
        var times = timings.get(id).iterator();
        int turnNumber = 0;
        for (var turn : item.required("turns")) {
            html.append("<section><b>Turn ").append(++turnNumber).append(" · HTTP ").append(turn.required("http").intValue())
                    .append(" · ").append(label(turn.required("end").asText())).append("</b>");
            var agents = turn.required("agents").valueStream().map(a -> label(a.asText())).toList();
            html.append("<p>").append(agents.isEmpty() ? "No agent activity" : String.join(" → ", agents))
                    .append(" · ").append(turn.required("handoffs").intValue()).append(" handoffs</p>");
            for (var tool : turn.required("tools")) {
                html.append("<code>").append(label(tool.asText())).append(" ")
                        .append(String.format(ROOT, "%.3f ms", times.next() / 1_000_000.0)).append("</code> ");
            }
            html.append("</section>");
        }
        if (times.hasNext()) throw new IllegalStateException("Unmatched tool measurements");
        return html.toString();
    }

    String render() throws IOException {
        String template;
        try (var input = ExperimentDashboard.class.getResourceAsStream("/golden-dashboard.html")) {
            template = new String(Objects.requireNonNull(input).readAllBytes(), StandardCharsets.UTF_8);
        }
        int matched = 0;
        var html = new StringBuilder();
        var cases = report.required("cases");
        for (var group : groups.entrySet()) {
            html.append("<h3>").append(label(group.getKey())).append("</h3>");
            for (var id : group.getValue()) {
                var item = cases.required(id);
                boolean pass = item.required("passed").asBoolean();
                String delta = comparison(id, item);
                if (delta.equals("Matched")) matched++;
                html.append("<details").append(pass && (delta.isEmpty() || delta.equals("Matched")) ? "" : " open")
                        .append("><summary><b>").append(label(id)).append("</b> ")
                        .append(pass ? label(item.required("status").asText()) : "<strong>Failed</strong>")
                        .append("<span>").append(delta).append("</span><small>").append(titles.get(id))
                        .append("</small></summary>")
                        .append(detail(id, item)).append("</details>");
            }
        }
        String comparison = "Single run · Use --compare for a paired replay.";
        if (previous != null) {
            comparison = "Compared with " + revision(previous) + " · " + matched + "/" + cases.size()
                    + " matched on outcome, ordered steps and checks. "
                    + (report.required("prompt_source_sha256").equals(previous.path("prompt_source_sha256"))
                       && report.required("model").equals(previous.path("model")) ? "Same script and prompt source."
                       : "Script or prompt source differs or is unknown.");
        }
        var totals = report.required("verified_totals");
        return template.replace("@revision@", revision(report))
                .replace("@dataset@", label(report.required("dataset").asText()))
                .replace("@rubric@", label(report.required("rubric").asText()))
                .replace("@cases@", Integer.toString(cases.size()))
                .replace("@passed@", Integer.toString(report.required("passed").intValue()))
                .replace("@failed@", Integer.toString(report.required("failed").intValue()))
                .replace("@tools@", Integer.toString(totals.required("tools").intValue()))
                .replace("@checks@", Integer.toString(totals.required("checks").intValue()))
                .replace("@handoffs@", Integer.toString(totals.required("handoffs").intValue()))
                .replace("@control@", report.at("/negative_control/detected").asBoolean() ? "Detected" : "Missed")
                .replace("@comparison@", comparison).replace("@rows@", html);
    }
}
