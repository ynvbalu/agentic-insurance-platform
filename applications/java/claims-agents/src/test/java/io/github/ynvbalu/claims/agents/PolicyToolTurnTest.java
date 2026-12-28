package io.github.ynvbalu.claims.agents;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.sun.net.httpserver.HttpServer;
import dev.langchain4j.model.mistralai.MistralAiChatModel;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.*;

class PolicyToolTurnTest {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final String NUMBER = "POL-A1234567";
    private static final String FIRST = "lookup001";
    private static final String SECOND = "verify002";
    private final List<JsonNode> requests = new CopyOnWriteArrayList<>();
    private final ConcurrentLinkedQueue<String> replies = new ConcurrentLinkedQueue<>();
    private final AtomicInteger lookups = new AtomicInteger();
    private HttpServer server;
    private MistralAiChatModel.MistralAiChatModelBuilder builder;

    @BeforeEach
    void start() throws IOException {
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/v1/chat/completions", exchange -> {
            try (exchange) {
                requests.add(JSON.readTree(exchange.getRequestBody()));
                String next = replies.remove();
                if (next.equals("timeout")) {
                    try {
                        Thread.sleep(750);
                    } catch (InterruptedException e) {
                        Thread.currentThread().interrupt();
                    }
                    return;
                }
                boolean busy = next.equals("429");
                byte[] body = busy ? JSON.writeValueAsBytes(Map.of("message", "busy"))
                        : JSON.writeValueAsBytes(Map.of("id", "stub", "model", requests.getLast().path("model").asText(),
                        "choices", List.of(Map.of("index", 0, "message", JSON.readTree(next),
                                "finish_reason", next.contains("tool_calls") ? "tool_calls" : "stop"))));
                exchange.getResponseHeaders().set("Content-Type", "application/json");
                exchange.sendResponseHeaders(busy ? 429 : 200, body.length);
                exchange.getResponseBody().write(body);
            }
        });
        server.start();
        builder = MistralAiChatModel.builder().baseUrl("http://127.0.0.1:" + server.getAddress().getPort() + "/v1");
    }

    @AfterEach
    void stop() {
        server.stop(0);
    }

    private String call(String id, String name, String arguments) throws IOException {
        var function = Map.of("name", name, "arguments", arguments);
        return JSON.writeValueAsString(Map.of("role", "assistant", "content", "",
                "tool_calls", List.of(Map.of("type", "function", "id", id, "function", function))));
    }

    private String lookup() throws IOException {
        return call(FIRST, "identify_policy", JSON.writeValueAsString(Map.of("policy_number", NUMBER)));
    }

    private String verify(String id) throws IOException {
        return call(id, "verify_coverage", JSON.writeValueAsString(Map.of("incident_type", "collision")));
    }

    private Optional<PolicyTools.Policy> find(String number) {
        lookups.incrementAndGet();
        assertEquals(NUMBER, number);
        return Optional.of(new PolicyTools.Policy(true, Set.of("collision"), 5000));
    }

    private PolicyToolTurn.Result run() {
        return new PolicyToolTurn(MistralModel.create("stub-only", builder), this::find)
                .run(NUMBER, "collision", List.of());
    }

    @Test
    void sendsPhotosAndConsumesBothResultsWithOriginalIds() throws Exception {
        replies.addAll(List.of(lookup(), verify(SECOND), """
                {"role":"assistant","content":"covered 5000"}
                """));
        var photos = SamplePhotos.read();
        var model = MistralModel.withPhotos("stub-only", photos::get, builder);
        var result = new PolicyToolTurn(model, this::find).run(NUMBER, "collision",
                List.of(SamplePhotos.photo(0), SamplePhotos.photo(1), SamplePhotos.photo(2)));
        assertEquals(List.of(FIRST, SECOND), result.callIds());
        assertEquals("covered 5000", result.reply());
        assertEquals(3, requests.size());
        assertEquals(1, lookups.get());
        assertEquals("identify_policy", requests.getFirst().at("/tools/0/function/name").asText());
        assertEquals("verify_coverage", requests.get(1).at("/tools/0/function/name").asText());
        assertEquals(0, requests.getLast().path("tools").size());
        var messages = requests.getLast().path("messages");
        for (JsonNode request : requests) {
            assertEquals("mistral-medium-latest", request.path("model").asText());
            var parts = request.at("/messages/0/content");
            assertEquals(5, parts.size());
            for (int i = 0; i < 3; i++) {
                assertEquals("image_url", parts.get(i + 2).path("type").asText());
            }
        }
        assertEquals(FIRST, messages.at("/1/tool_calls/0/id").asText());
        assertEquals(FIRST, messages.at("/2/tool_call_id").asText());
        assertEquals(SECOND, messages.at("/3/tool_calls/0/id").asText());
        assertEquals(SECOND, messages.at("/4/tool_call_id").asText());
        assertTrue(messages.at("/2/content").toString().contains("found"));
        assertTrue(messages.at("/4/content").toString().contains("5000"));
    }

    @ParameterizedTest
    @ValueSource(strings = {"{}", "{\"policy_number\":1}", "{\"policy_number\":\"POL-000000\"}",
            "{\"policy_number\":\"POL-A1234567\",\"extra\":true}", "{"})
    void invalidArgumentsCannotReachLookup(String args) throws IOException {
        replies.add(call(FIRST, "identify_policy", args));
        assertThrows(RuntimeException.class, this::run);
        assertEquals(0, lookups.get());
        assertEquals(1, requests.size());
    }

    @Test
    void invalidInputNeverReachesModel() {
        var turn = new PolicyToolTurn(MistralModel.create("stub-only", builder), this::find);
        assertThrows(IllegalArgumentException.class, () -> turn.run("invalid", "collision", List.of()));
        assertThrows(IllegalArgumentException.class, () -> turn.run(NUMBER, "invalid", List.of()));
        assertTrue(requests.isEmpty());
        assertEquals(0, lookups.get());
    }

    @Test
    void refusesOutOfOrderCall() throws IOException {
        replies.add(verify(FIRST));
        assertThrows(IllegalArgumentException.class, this::run);
        assertEquals(0, lookups.get());
    }

    @Test
    void refusesReusedId() throws IOException {
        replies.addAll(List.of(lookup(), verify(FIRST)));
        assertThrows(IllegalArgumentException.class, this::run);
        assertEquals(1, lookups.get());
    }

    @ParameterizedTest
    @ValueSource(strings = {"timeout", "429"})
    void retriesOnlyTheBusyRequest(String failure) throws IOException {
        builder.timeout(Duration.ofMillis(400));
        replies.addAll(List.of(lookup(), failure, verify(SECOND), """
                {"role":"assistant","content":"covered 5000"}
                """));
        assertEquals("covered 5000", run().reply());
        assertEquals(1, lookups.get());
        assertEquals(4, requests.size());
        assertTrue(requests.get(1).equals(requests.get(2)));
    }

    @Test
    void stopsAfterOneRetry() {
        replies.addAll(List.of("429", "429"));
        assertThrows(IllegalStateException.class, this::run);
        assertEquals(2, requests.size());
        assertEquals(0, lookups.get());
    }

    @Test
    void missingPolicySkipsVerification() throws IOException {
        replies.addAll(List.of(lookup(), """
                {"role":"assistant","content":"policy not found"}
                """));
        var result = new PolicyToolTurn(MistralModel.create("stub-only", builder), n -> Optional.empty())
                .run(NUMBER, "collision", List.of());
        assertEquals(List.of(FIRST), result.callIds());
        assertEquals(0, requests.getLast().path("tools").size());
        assertEquals("policy not found", result.reply());
    }

    @Test
    void rejectsBatchBeforeExecutingEitherCall() throws IOException {
        var reply = JSON.readTree(lookup());
        ((ArrayNode) reply.path("tool_calls"))
                .add(JSON.readTree(verify(SECOND)).at("/tool_calls/0"));
        replies.add(reply.toString());
        assertThrows(IllegalArgumentException.class, this::run);
        assertEquals(0, lookups.get());
    }

    @Test
    void rejectsMissingIdBeforeAdkCanGenerateOne() throws IOException {
        var reply = JSON.readTree(lookup());
        ((ObjectNode) reply.at("/tool_calls/0")).remove("id");
        replies.add(reply.toString());
        assertThrows(IllegalStateException.class, this::run);
        assertEquals(0, lookups.get());
    }

    @Test
    void rejectsChangedIncidentType() throws IOException {
        replies.addAll(List.of(lookup(), verify(SECOND).replace("collision", "comprehensive")));
        assertThrows(IllegalArgumentException.class, this::run);
        assertEquals(1, lookups.get());
        assertEquals(2, requests.size());
    }

    @Test
    void noCoverageWithoutLookupOrForInactiveOrExcludedPolicies() {
        var tools = new PolicyTools(n -> Optional.of(new PolicyTools.Policy(false, Set.of("collision"), 5000)));
        assertThrows(IllegalStateException.class, () -> tools.verifyCoverage("collision"));
        tools.identifyPolicy(NUMBER);
        assertEquals(false, tools.verifyCoverage("collision").get("covered"));
        var active = new PolicyTools(this::find);
        active.identifyPolicy(NUMBER);
        assertEquals(false, active.verifyCoverage("comprehensive").get("covered"));
    }
}
