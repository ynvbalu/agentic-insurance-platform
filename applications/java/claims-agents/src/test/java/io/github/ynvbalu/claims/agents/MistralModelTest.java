package io.github.ynvbalu.claims.agents;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.google.adk.models.BaseLlm;
import io.github.ynvbalu.claims.observability.ClaimsTelemetry;
import io.github.ynvbalu.claims.observability.Operation;
import io.opentelemetry.api.common.AttributeKey;
import io.opentelemetry.sdk.trace.data.SpanData;
import io.opentelemetry.sdk.trace.export.SpanExporter;
import io.opentelemetry.sdk.common.CompletableResultCode;
import static org.mockito.Mockito.*;
import com.google.adk.models.LlmRequest;
import com.google.genai.types.Content;
import com.google.genai.types.GenerateContentConfig;
import com.google.genai.types.Part;
import com.sun.net.httpserver.HttpServer;
import dev.langchain4j.model.mistralai.MistralAiChatModel;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import java.util.concurrent.CopyOnWriteArrayList;

import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.*;

class MistralModelTest {
    static final String PROMPT = "Reply with only the word READY.";

    static void assertSettings(com.fasterxml.jackson.databind.JsonNode body) throws java.io.IOException {
        var profile = new ObjectMapper().readTree(
                java.nio.file.Path.of("../../../shared/contracts/mistral-v1.json").toFile());
        for (String key : List.of("model", "temperature", "random_seed", "parallel_tool_calls")) {
            assertEquals(profile.required(key), body.required(key), key);
        }
        assertEquals(profile.required("stream").asBoolean(), body.path("stream").asBoolean(false));
        assertEquals(profile.required("timeout_seconds").asLong(), MistralModel.TIMEOUT.toSeconds());
        assertEquals(1, profile.required("transient_retries").asInt());
        assertFalse(body.hasNonNull("top_p"));
        assertFalse(body.hasNonNull("top_k"));
        assertFalse(body.hasNonNull("max_tokens"));
    }

    @Test
    void runtimeRejectsModelDrift() {
        MistralModel.checkModel(null);
        MistralModel.checkModel(MistralModel.NAME);
        assertThrows(IllegalArgumentException.class, () -> MistralModel.checkModel("other"));
    }

    static String ask(BaseLlm model) {
        return ask(model, false);
    }

    private static String ask(BaseLlm model, boolean conflictingSettings) {
        var request = LlmRequest.builder().model(model.model())
                .contents(List.of(Content.fromParts(Part.fromText(PROMPT))));
        if (conflictingSettings) {
            request.model("override").config(GenerateContentConfig.builder().temperature(0.9f)
                    .topP(0.6f).topK(5f).maxOutputTokens(8).seed(5).build());
        }
        return model.generateContent(request.build(), false).blockingSingle().content().orElseThrow().text();
    }

    @Test
    void rejectsMissingKeyBeforeMakingARequest() {
        assertThrows(IllegalArgumentException.class, () -> MistralModel.create(null));
        assertThrows(IllegalArgumentException.class, () -> MistralModel.create("  "));
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void sendsOneAuthenticatedMistralRequestThroughAdk(boolean conflictingSettings) throws Exception {
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        var calls = new AtomicInteger();
        var body = new AtomicReference<String>();
        var auth = new AtomicReference<String>();
        server.createContext("/", exchange -> {
            try (exchange) {
                calls.incrementAndGet();
                if (!exchange.getRequestMethod().equals("POST")
                        || !exchange.getRequestURI().toString().equals("/v1/chat/completions")) {
                    exchange.sendResponseHeaders(404, -1);
                    return;
                }
                auth.set(exchange.getRequestHeaders().getFirst("Authorization"));
                body.set(new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));
                var response = """
                        {"id":"stub","object":"chat.completion","created":1,
                         "model":"mistral-medium-3-5","choices":[{"index":0,"finish_reason":"stop",
                         "message":{"role":"assistant","content":"READY"}}],
                         "usage":{"prompt_tokens":6,"completion_tokens":1,"total_tokens":7}}
                        """.getBytes(StandardCharsets.UTF_8);
                exchange.getResponseHeaders().set("Content-Type", "application/json");
                exchange.sendResponseHeaders(200, response.length);
                exchange.getResponseBody().write(response);
            }
        });
        server.start();
        try {
            var builder = MistralAiChatModel.builder()
                    .baseUrl("http://127.0.0.1:" + server.getAddress().getPort() + "/v1");
            assertEquals("READY", ask(MistralModel.create("stub-only", builder), conflictingSettings));
            assertEquals(1, calls.get());
            assertEquals("Bearer stub-only", auth.get());
            var json = new ObjectMapper().readTree(body.get());
            assertSettings(json);
            assertEquals(1, json.path("messages").size());
            assertEquals("user", json.at("/messages/0/role").asText());
            var content = json.at("/messages/0/content");
            assertEquals(1, content.size(), content::toString);
            assertEquals("text", content.at("/0/type").asText());
            assertEquals(PROMPT, content.at("/0/text").asText());
            assertFalse(body.get().contains("stub-only"));
        } finally {
            server.stop(0);
        }
    }

    @ParameterizedTest
    @ValueSource(ints = {200, 400, 401, 403, 429, 502, 503, 504})
    void runtimeRetriesOnlyTransientServerFailures(int status) throws Exception {
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        var requests = new CopyOnWriteArrayList<com.fasterxml.jackson.databind.node.ObjectNode>();
        server.createContext("/", exchange -> {
            try (exchange) {
                requests.add(new ObjectMapper().readValue(exchange.getRequestBody(),
                        com.fasterxml.jackson.databind.node.ObjectNode.class));
                int code = requests.size() == 1 || status == 503 ? status : 200;
                var bytes = (code == 200 ? """
                        {"id":"stub","object":"chat.completion","created":1,"model":"stub",
                         "choices":[{"index":0,"finish_reason":"stop","message":{"role":"assistant","content":"READY"}}],
                         "usage":{"prompt_tokens":6,"completion_tokens":1,"total_tokens":7}}
                        """ : "{\"message\":\"unavailable\"}").getBytes(StandardCharsets.UTF_8);
                exchange.getResponseHeaders().set("Content-Type", "application/json");
                exchange.sendResponseHeaders(code, bytes.length);
                exchange.getResponseBody().write(bytes);
            }
        });
        server.start();
        try {
            var model = MistralModel.runtime("stub-only", MistralAiChatModel.builder()
                    .baseUrl("http://127.0.0.1:" + server.getAddress().getPort() + "/v1"));
            var captured = new CopyOnWriteArrayList<SpanData>();
            var exporter = mock(SpanExporter.class);
            when(exporter.shutdown()).thenReturn(CompletableResultCode.ofSuccess());
            when(exporter.export(anyCollection())).thenAnswer(invocation -> {
                captured.addAll(invocation.getArgument(0));
                return CompletableResultCode.ofSuccess();
            });
            String parent;
            try (var sdk = ClaimsTelemetry.create(ClaimsTelemetry.Service.RUNTIME, exporter);
                 var scope = sdk.request(Operation.INTAKE)) {
                parent = io.opentelemetry.api.trace.Span.current().getSpanContext().getSpanId();
                if (status == 200 || status == 502 || status == 504) assertEquals("READY", ask(model));
                else assertThrows(RuntimeException.class, () -> ask(model));
            }
            var calls = captured.stream().filter(s -> s.getName().equals("model.text")).toList();
            assertEquals(requests.size(), calls.size());
            var label = "langfuse.observation.";
            var usage = AttributeKey.stringKey(label + "usage_details");
            for (int i = 0; i < calls.size(); i++) {
                assertSettings(requests.get(i));
                var call = calls.get(i);
                assertEquals(parent, call.getParentSpanId());
                var attrs = call.getAttributes();
                assertEquals(MistralModel.NAME,
                        attrs.get(AttributeKey.stringKey(label + "model.name")));
                assertEquals(String.valueOf(i + 1), attrs.get(AttributeKey.stringKey(label + "metadata.attempt")));
                if (i == 0 && status >= 500) {
                    assertEquals("server_error", attrs.get(AttributeKey.stringKey(label + "metadata.retry")));
                }
                if (status == 429) assertEquals("rate_limit", attrs.get(AttributeKey.stringKey(label + "metadata.retry")));
                if (i == 1 && status != 503) {
                    assertEquals("model_retry", attrs.get(AttributeKey.stringKey(label + "metadata.retry")));
                }
                if (status == 200 || i == 1 && status != 503) {
                    assertEquals("{\"input\":6,\"output\":1,\"total\":7}", attrs.get(usage));
                } else {
                    assertNull(attrs.get(usage));
                    assertEquals("ERROR", attrs.get(AttributeKey.stringKey(label + "level")));
                }
            }
            assertEquals(status >= 500 ? 2 : 1, requests.size());
            if (status >= 500) {
                assertEquals(requests.getFirst(), requests.getLast());
            }
        } finally {
            server.stop(0);
        }
    }
}
