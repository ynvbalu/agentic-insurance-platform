package io.github.ynvbalu.claims.runtime;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.google.adk.models.*;
import com.google.genai.types.Content;
import com.google.genai.types.Part;
import io.github.ynvbalu.claims.agents.ClaimsWorkflow;
import io.github.ynvbalu.claims.agents.PolicyTools;
import io.reactivex.rxjava3.core.Flowable;
import io.github.ynvbalu.claims.observability.ClaimsTelemetry;
import io.opentelemetry.api.trace.Span;
import io.opentelemetry.sdk.trace.export.SpanExporter;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.boot.builder.SpringApplicationBuilder;
import org.springframework.boot.web.server.servlet.context.ServletWebServerApplicationContext;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Primary;

import java.net.URI;
import java.net.http.*;
import java.nio.file.Path;
import java.time.Duration;
import java.util.*;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.*;

@TestInstance(TestInstance.Lifecycle.PER_CLASS)
class RuntimeHttpTest {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final String OWNER = "customer";
    private static final String CLAIM = "CLM-A1234567";
    private final HttpClient client = HttpClient.newHttpClient();
    private ServletWebServerApplicationContext app;
    private String base;
    private UUID session;
    private Stub model;
    private DurableTurns turns;

    static class Stub extends BaseLlm {
        final List<String> traceIds = new java.util.concurrent.CopyOnWriteArrayList<>();
        final AtomicInteger calls = new AtomicInteger();
        volatile RuntimeException failure;
        volatile String mime;

        Stub() { super("offline"); }

        @Override
        public Flowable<LlmResponse> generateContent(LlmRequest request, boolean stream) {
            traceIds.add(Span.current().getSpanContext().getTraceId());
            calls.incrementAndGet();
            if (failure != null) return Flowable.error(failure);
            for (var part : request.contents().getFirst().parts().orElseThrow()) {
                part.fileData().ifPresent(file -> mime = file.mimeType().orElseThrow());
            }
            return Flowable.just(LlmResponse.builder()
                    .content(Content.fromParts(Part.fromText("private assessment"))).build());
        }

        @Override
        public BaseLlmConnection connect(LlmRequest request) { throw new UnsupportedOperationException(); }
    }

    static class Fixture {
        @Bean @Primary
        ClaimsTelemetry testTelemetry() {
            return ClaimsTelemetry.create(ClaimsTelemetry.Service.RUNTIME, SpanExporter.noop());
        }

        @Bean Stub model() { return new Stub(); }

        @Bean @Primary
        DurableTurns fixtureTurns(Stub model, @org.springframework.beans.factory.annotation.Value("${claims.directory}") Path dir)
                throws Exception {
            return new DurableTurns(new SessionFiles(dir.resolve("sessions")),
                    new ClaimsWorkflow(model, model, number ->
                            Optional.of(new PolicyTools.Policy(true, Set.of("collision"), 5000))));
        }
    }

    @BeforeAll
    void start(@TempDir Path directory) {
        app = (ServletWebServerApplicationContext) new SpringApplicationBuilder(RuntimeApplication.class, Fixture.class)
                .run("--claims.directory=" + directory, "--server.port=" + System.getProperty("claims.test.port", "0"),
                        "--server.address=127.0.0.1", "--spring.main.banner-mode=off");
        base = "http://127.0.0.1:" + app.getWebServer().getPort();
        turns = app.getBean(DurableTurns.class);
        model = app.getBean(Stub.class);
    }

    @AfterAll
    void stop() {
        if (app != null) app.close();
    }

    @BeforeEach
    void open() throws Exception {
        session = turns.open(OWNER, CLAIM);
        model.failure = null;
        model.calls.set(0);
        model.traceIds.clear();
        model.mime = null;
    }

    private String photo() {
        return "s3://local-demo/photos/" + session + "/front.jpg";
    }

    private ObjectNode body() {
        var data = JSON.createObjectNode().put("user_id", OWNER).put("session_id", session.toString())
                .put("turn_id", UUID.randomUUID().toString()).put("text", "POL-A1234567 collision at junction");
        data.putArray("images").addArray().add(photo()).add("image/jpeg");
        return data;
    }

    private JsonNode post(int status, ObjectNode data, String... header) throws Exception {
        var builder = HttpRequest.newBuilder(URI.create(base + "/invocations")).timeout(Duration.ofSeconds(15))
                .header("Content-Type", "application/json").POST(HttpRequest.BodyPublishers.ofString(data.toString()));
        if (header.length > 0) builder.header(RuntimeController.SESSION_HEADER, header[0]);
        var response = client.send(builder.build(), HttpResponse.BodyHandlers.ofString());
        assertEquals(status, response.statusCode(), response.body());
        assertFalse(response.body().contains("private"));
        return JSON.readTree(response.body());
    }

    @Test
    void traceparentReachesAllFourAdkCallbacks() throws Exception {
        String trace = UUID.randomUUID().toString().replace("-", "");
        var request = HttpRequest.newBuilder(URI.create(base + "/invocations"))
                .header("Content-Type", "application/json")
                .header("traceparent", "00-" + trace + "-1234567890abcdef-01")
                .POST(HttpRequest.BodyPublishers.ofString(body().toString())).build();
        var response = client.send(request, HttpResponse.BodyHandlers.ofString());
        assertEquals(200, response.statusCode());
        assertEquals("pending_review", JSON.readTree(response.body()).at("/outcome/status").asText());
        assertEquals(Collections.nCopies(4, trace), model.traceIds);
    }

    @Test
    void health() throws Exception {
        var response = client.send(HttpRequest.newBuilder(URI.create(base + "/ping")).GET().build(),
                HttpResponse.BodyHandlers.ofString());
        assertEquals(200, response.statusCode());
        assertEquals(JSON.readTree("{\"status\":\"Healthy\"}"), JSON.readTree(response.body()));
    }

    @Test
    void resumeAndReplay() throws Exception {
        var initial = body();
        initial.putArray("images");
        var waiting = post(200, initial, session.toString());
        assertTrue(waiting.get("claim_id").isNull());
        assertTrue(waiting.get("outcome").isNull());
        assertEquals(0, model.calls.get());
        var upload = body().put("text", "");
        var completed = post(200, upload);
        assertEquals(5, completed.size());
        assertEquals(CLAIM, completed.get("claim_id").asText());
        assertTrue(completed.get("needs_more_photos").isNull());
        assertFalse(completed.get("rate_limited").asBoolean());
        assertEquals(JSON.readTree("{\"status\":\"pending_review\"}"), completed.get("outcome"));
        assertTrue(completed.get("reply_text").asText().contains("No final decision"));
        assertEquals("image/jpeg", model.mime);
        assertEquals(completed, post(200, upload));
        assertEquals(waiting, post(200, initial));
        assertEquals("Turn ID already used", post(409, upload.put("text", " ")).get("detail").asText());
        assertEquals("Claim already submitted", post(409, body()).get("detail").asText());
        assertEquals(4, model.calls.get());
    }

    @Test
    void rejectsUntrustedSessions() throws Exception {
        var data = body();
        assertEquals("Session mismatch", post(400, data, "wrong").get("detail").asText());
        post(200, data);
        assertEquals("Session not found", post(404, data.put("user_id", "other")).get("detail").asText());
        data.putArray("images");
        post(404, data.put("session_id", UUID.randomUUID().toString()));
        assertEquals(4, model.calls.get());
    }

    @Test
    void rejectsInvalidEvidence() throws Exception {
        for (String ref : List.of(photo().replace("local-demo", "wrong"), photo().replace("front", "../front"),
                photo().replace(session.toString(), UUID.randomUUID().toString()), photo() + ".png",
                "data:image/jpeg;base64,AA", "file:///front.jpg")) {
            var data = body();
            data.putArray("images").addArray().add(ref).add("image/jpeg");
            assertEquals("Invalid evidence", post(400, data).get("detail").asText());
        }
        var data = body();
        var images = data.putArray("images");
        for (int i = 0; i < 7; i++) images.addArray().add(photo()).add("image/jpeg");
        assertEquals("At most six photos allowed", post(400, data).get("detail").asText());
        assertEquals(0, model.calls.get());
    }

    @Test
    void rejectsInvalidSchema() throws Exception {
        var malformed = body();
        malformed.putArray("images").addArray().add(photo());
        for (var data : List.of(malformed, body().put("turn_id", "bad"), body().put("user_id", ""),
                body().put("extra", true), body().put("text", "x".repeat(8001)), body().put("text", 0),
                body().put("user_id", false), body().put("session_id", 1))) {
            assertTrue(post(422, data).get("detail").isArray());
        }
        assertEquals(0, model.calls.get());
    }

    @Test
    void rejectsDuplicateKeysAndTrailingDocuments() throws Exception {
        String valid = body().toString();
        for (String json : List.of("{\"text\":\"duplicate\"," + valid.substring(1), valid + "{}")) {
            var request = HttpRequest.newBuilder(URI.create(base + "/invocations")).timeout(Duration.ofSeconds(15))
                    .header("Content-Type", "application/json").POST(HttpRequest.BodyPublishers.ofString(json)).build();
            assertEquals(422, client.send(request, HttpResponse.BodyHandlers.discarding()).statusCode());
        }
        assertEquals(0, model.calls.get());
    }

    @Test
    void unavailableModelDoesNotConsumeTurn() throws Exception {
        var data = body();
        model.failure = new dev.langchain4j.exception.RateLimitException("private");
        assertEquals(JSON.readTree("""
                {"reply_text":"","claim_id":null,"needs_more_photos":null,"outcome":null,"rate_limited":true}
                """), post(200, data));
        model.failure = new dev.langchain4j.exception.TimeoutException("private");
        assertTrue(post(200, data).get("rate_limited").asBoolean());
        model.failure = new IllegalStateException("private");
        assertEquals("Claims workflow failed", post(502, data).get("detail").asText());
        model.failure = null;
        assertEquals(CLAIM, post(200, data).get("claim_id").asText());
    }
}
