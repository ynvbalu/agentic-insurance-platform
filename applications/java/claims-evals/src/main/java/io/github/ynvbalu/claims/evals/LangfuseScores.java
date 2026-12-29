package io.github.ynvbalu.claims.evals;

import com.fasterxml.jackson.databind.json.JsonMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import io.github.ynvbalu.claims.observability.LangfuseSettings;

import java.io.IOException;
import java.net.HttpURLConnection;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import java.util.Locale;

import static io.github.ynvbalu.claims.evals.CompletedSubmissions.Submission;

/** A separate scores-only HTTP adapter. It never serializes a claim, a judgment or a trace object. */
final class LangfuseScores {
    enum Delivery { ACCEPTED, PARTIAL, FAILED, ABSTAINED }
    record Result(Delivery delivery, int offered) {}
    interface Post { int send(byte[] body) throws IOException; }
    interface Connect { HttpURLConnection open(URI endpoint) throws IOException; }

    private static final JsonMapper JSON = new JsonMapper();
    static final String VERSION = "claims.java.reply.v1";
    private final Post post;

    LangfuseScores(Post post) {
        this.post = post;
    }

    static LangfuseScores live(LangfuseSettings settings) {
        return new LangfuseScores(body -> send(settings, body,
                uri -> (HttpURLConnection) uri.toURL().openConnection()));
    }

    static String key(String trace, String suffix) {
        try {
            byte[] bytes = (VERSION + "/" + trace + "/" + suffix).getBytes(StandardCharsets.UTF_8);
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));
        } catch (NoSuchAlgorithmException impossible) {
            throw new IllegalStateException(impossible);
        }
    }

    Result publish(Submission submission, Judgment judgment) throws IOException {
        if (submission.skip() != null || !submission.input().reviewId().equals(judgment.reviewId())
                || judgment.origin() != Judgment.Origin.MISTRAL) {
            throw new IllegalArgumentException("Unmatched or scripted judgment");
        }
        var ratings = Judgment.validated(submission.input(), judgment.ratings());
        ArrayNode scores = JSON.createArrayNode();
        for (var metric : Judgment.Metric.values()) {
            Integer score = ratings.get(metric).score();
            if (score == null) continue;
            String name = metric.name().toLowerCase(Locale.ROOT);
            scores.addObject().put("id", key(submission.trace(), name))
                    .put("timestamp", submission.timestamp().toString())
                    .put("traceId", submission.trace()).put("environment", "local")
                    .put("name", VERSION + "." + name).put("dataType", "NUMERIC")
                    .put("value", score.doubleValue());
        }
        if (scores.isEmpty()) return new Result(Delivery.ABSTAINED, 0);
        int status = post.send(JSON.writeValueAsBytes(scores));
        return new Result(switch (status) {
            case 202 -> Delivery.ACCEPTED;
            case 207 -> Delivery.PARTIAL;
            default -> Delivery.FAILED;
        }, scores.size());
    }

    static int send(LangfuseSettings settings, byte[] body, Connect connect) throws IOException {
        var connection = connect.open(settings.endpoint().resolve("/api/public/scores"));
        try {
            connection.setInstanceFollowRedirects(false);
            connection.setUseCaches(false);
            connection.setConnectTimeout(3_000);
            connection.setReadTimeout(5_000);
            connection.setRequestMethod("POST");
            connection.setRequestProperty("Content-Type", "application/json");
            var headers = settings.headers();
            for (var key : new String[]{"Authorization", "langfuse-project-id"}) {
                connection.setRequestProperty(key, headers.get(key));
            }
            connection.setDoOutput(true);
            connection.setFixedLengthStreamingMode(body.length);
            try (var out = connection.getOutputStream()) {
                out.write(body);
            }
            // A 207 may include private diagnostics and already accepted scores. Never replay the batch.
            return connection.getResponseCode();
        } finally {
            connection.disconnect();
        }
    }
}
