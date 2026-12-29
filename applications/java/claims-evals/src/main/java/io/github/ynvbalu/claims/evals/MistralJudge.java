package io.github.ynvbalu.claims.evals;

import com.fasterxml.jackson.core.StreamReadFeature;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.json.JsonMapper;

import java.io.IOException;
import java.net.HttpURLConnection;
import java.net.URI;
import java.net.SocketTimeoutException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.EnumMap;
import java.util.Map;
import java.util.Objects;

import static io.github.ynvbalu.claims.evals.Judgment.*;

/** Standalone text evaluation. No agent tools, claim store, callbacks or telemetry. */
public final class MistralJudge {
    private static final URI ENDPOINT = URI.create("https://api.mistral.ai/v1/chat/completions");
    private static final String MODEL = "mistral-medium-latest";
    private static final String RUBRIC = "judge-v1";
    private static final String PROMPT = "reply-v1";
    private static final int MAX_BYTES = 32 * 1024;
    private static final int MAX_OUTPUT_TOKENS = 800;
    private static final int MAX_ONLINE_REQUEST_BYTES = 4096;
    private static final JsonMapper JSON = JsonMapper.builder()
            .enable(StreamReadFeature.STRICT_DUPLICATE_DETECTION)
            .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS).build();
    private static final String INSTRUCTIONS = instructions();

    @FunctionalInterface
    interface Transport {
        byte[] post(byte[] request) throws IOException, Failure;
    }

    public static final class Failure extends Exception {
        private Failure(String code) { super(code); }
    }

    private final Origin origin;
    private final Transport transport;

    private MistralJudge(Origin origin, Transport transport) {
        this.origin = origin;
        this.transport = Objects.requireNonNull(transport);
    }

    static MistralJudge scripted(Transport stub) {
        return new MistralJudge(Origin.SCRIPTED, stub);
    }

    /** Call explicitly, only after permission to send these synthetic excerpts and use quota. */
    public static MistralJudge live() {
        return live(System.getenv());
    }

    static MistralJudge live(Map<String, String> environment) {
        return live(environment, endpoint -> (HttpURLConnection) endpoint.toURL().openConnection(), false);
    }

    interface Connect { HttpURLConnection open(URI endpoint) throws IOException; }

    static MistralJudge live(Map<String, String> environment, Connect connect, boolean online) {
        if (!"true".equals(environment.get("CLAIMS_MISTRAL_JUDGE_ENABLED"))) {
            throw new IllegalStateException("Live judge disabled");
        }
        String key = environment.get("MISTRAL_API_KEY");
        if (key == null || !key.matches("[!-~]{1,256}")) {
            throw new IllegalStateException("Missing or invalid private Mistral credential");
        }
        return new MistralJudge(Origin.MISTRAL, request -> {
            if (online && request.length > MAX_ONLINE_REQUEST_BYTES) throw new Failure("INPUT_LIMIT");
            return send(connect.open(ENDPOINT), key, request);
        });
    }

    public Judgment evaluate(JudgeInput input) throws Failure {
        Objects.requireNonNull(input);
        var body = JSON.createObjectNode();
        body.put("model", MODEL).put("temperature", 0).put("stream", false).put("max_tokens", MAX_OUTPUT_TOKENS);
        var format = body.putObject("response_format").put("type", "json_schema");
        var schema = format.putObject("json_schema").put("name", "reply").put("strict", true);
        schema.set("schema", JudgeSchema.build(input.excerpts().keySet()));
        var messages = body.putArray("messages");
        messages.addObject().put("role", "system").put("content", INSTRUCTIONS);
        byte[] response;
        try {
            messages.addObject().put("role", "user").put("content", JSON.writeValueAsString(input.excerpts()));
            response = transport.post(JSON.writeValueAsBytes(body));
        } catch (SocketTimeoutException timeout) {
            throw new Failure("TIMEOUT");
        } catch (IOException | RuntimeException unavailable) {
            throw new Failure("UNAVAILABLE");
        }
        try {
            var ratings = parse(response);
            ratings.forEach((metric, rating) -> {
                if (rating.score() != null) require(metric.citations(input.excerpts().keySet()).contains(rating.refs()));
            });
            return new Judgment(input.reviewId(), origin, MODEL, PROMPT, RUBRIC, validated(input, ratings));
        } catch (IOException | RuntimeException malformed) {
            // Parser exceptions and provider errors can contain raw model text.
            throw new Failure("INVALID_RESPONSE");
        }
    }

    private static Map<Metric, Rating> parse(byte[] bytes) throws IOException {
        require(bytes != null && bytes.length <= MAX_BYTES);
        var choices = JSON.readTree(bytes).path("choices");
        require(choices.isArray() && choices.size() == 1);
        var choice = choices.get(0);
        var message = choice.path("message");
        var tools = message.path("tool_calls");
        require("stop".equals(choice.path("finish_reason").textValue())
                && "assistant".equals(message.path("role").textValue())
                && (!message.hasNonNull("tool_calls") || (tools.isArray() && tools.isEmpty()))
                && !message.hasNonNull("function_call")
                && !message.hasNonNull("refusal") && message.path("content").isTextual());
        var content = JSON.readTree(message.get("content").textValue());
        require(content.isObject() && content.size() == Metric.values().length);
        var ratings = new EnumMap<Metric, Rating>(Metric.class);
        for (var metric : Metric.values()) {
            var item = content.path(metric.name());
            var score = item.path("score");
            var refs = item.path("refs");
            require(item.isObject() && item.size() == 2 && refs.isArray()
                    && (score.isNull() || (score.isIntegralNumber() && score.canConvertToInt())));
            var sources = new ArrayList<JudgeInput.Source>();
            for (JsonNode ref : refs) {
                require(ref.isTextual());
                sources.add(JudgeInput.Source.valueOf(ref.textValue()));
            }
            ratings.put(metric, new Rating(score.isNull() ? null : score.intValue(), sources));
        }
        return ratings;
    }

    private static void require(boolean valid) {
        if (!valid) throw new IllegalArgumentException("Invalid judge response");
    }

    private static String instructions() {
        try (var stream = MistralJudge.class.getResourceAsStream("/" + RUBRIC + ".md")) {
            if (stream == null) throw new IllegalStateException("Missing judge rubric");
            return new String(stream.readAllBytes(), StandardCharsets.UTF_8);
        } catch (IOException unavailable) {
            throw new IllegalStateException("Unreadable judge rubric");
        }
    }

    static byte[] send(HttpURLConnection connection, String key, byte[] request) throws IOException, Failure {
        try {
            connection.setInstanceFollowRedirects(false);
            connection.setUseCaches(false);
            connection.setConnectTimeout(5_000);
            connection.setReadTimeout(30_000);
            connection.setRequestMethod("POST");
            connection.setRequestProperty("Content-Type", "application/json");
            connection.setRequestProperty("Authorization", "Bearer " + key);
            connection.setDoOutput(true);
            connection.setFixedLengthStreamingMode(request.length);
            try (var output = connection.getOutputStream()) {
                output.write(request);
            }
            if (connection.getResponseCode() != 200) throw new Failure("PROVIDER_ERROR");
            try (var input = connection.getInputStream()) {
                return input.readNBytes(MAX_BYTES + 1);
            }
        } finally {
            connection.disconnect();
        }
    }
}
