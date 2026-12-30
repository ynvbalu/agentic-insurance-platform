package io.github.ynvbalu.claims.customer;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpServer;
import io.github.ynvbalu.claims.core.storage.DocumentStore;
import io.github.ynvbalu.claims.core.storage.DocumentStore.Key;
import io.github.ynvbalu.claims.observability.ClaimsTelemetry;
import io.opentelemetry.api.trace.Span;
import io.opentelemetry.sdk.trace.export.SpanExporter;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.boot.builder.SpringApplicationBuilder;
import org.springframework.boot.web.server.servlet.context.ServletWebServerApplicationContext;
import software.amazon.awssdk.auth.credentials.AwsBasicCredentials;
import software.amazon.awssdk.auth.credentials.StaticCredentialsProvider;
import software.amazon.awssdk.regions.Region;
import software.amazon.awssdk.services.bedrockagentcore.BedrockAgentCoreClient;

import java.io.ByteArrayOutputStream;
import java.net.InetSocketAddress;
import java.net.URI;
import java.net.http.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.*;

class CustomerHttpTest {
    private static final ObjectMapper JSON = new ObjectMapper();
    private final AtomicReference<String> parent = new AtomicReference<>();
    private final AtomicReference<String> payload = new AtomicReference<>();
    private final AtomicReference<Boolean> extraContext = new AtomicReference<>();
    private final AtomicReference<Boolean> signed = new AtomicReference<>();
    private HttpServer backend;
    private HttpClient client;
    private ServletWebServerApplicationContext app;
    private String base;
    private String cookie;
    private String session;
    private int port;

    @Test
    void loopbackClientForwardsOnlyAnEnabledParent() throws Exception {
        try (var sdk = ClaimsTelemetry.create(ClaimsTelemetry.Service.CUSTOMER, SpanExporter.noop());
             var active = RuntimeClient.local(port, sdk);
             var disabled = RuntimeClient.local(port, ClaimsTelemetry.disabled());
             var scope = sdk.check()) {
            var current = Span.current().getSpanContext();
            active.send(UUID.randomUUID(), new byte[0]);
            assertEquals("00-" + current.getTraceId() + "-" + current.getSpanId() + "-"
                    + current.getTraceFlags().asHex(), parent.get());
            disabled.send(UUID.randomUUID(), new byte[0]);
            assertNull(parent.get());
        }
    }

    @BeforeEach
    void start(@TempDir Path directory) throws Exception {
        backend = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        backend.createContext("/", request -> {
            try (request) {
                parent.set(request.getRequestHeaders().getFirst("traceparent"));
                extraContext.set(request.getRequestHeaders().containsKey("tracestate")
                        || request.getRequestHeaders().containsKey("baggage"));
                String auth = request.getRequestHeaders().getFirst("Authorization");
                signed.set(auth != null && auth.startsWith("AWS4-HMAC-SHA256 "));
                payload.set(new String(request.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));
                byte[] body = """
                        {"reply_text":"Please continue","outcome":null,"claim_id":null,"needs_more_photos":null,
                         "rate_limited":false,"hidden":"private"}
                        """.getBytes(StandardCharsets.UTF_8);
                request.getResponseHeaders().set("Content-Type", "application/json");
                request.sendResponseHeaders(200, body.length);
                request.getResponseBody().write(body);
            }
        });
        backend.start();
        port = backend.getAddress().getPort();
        app = (ServletWebServerApplicationContext) new SpringApplicationBuilder(CustomerApplication.class)
                .run("--server.port=0", "--claims.runtime-port=" + port, "--claims.directory=" + directory,
                        "--spring.main.banner-mode=off");
        base = "http://127.0.0.1:" + app.getWebServer().getPort();
        client = HttpClient.newHttpClient();
        var example = JSON.readTree(Files.readString(Path.of("../../../shared/contracts/portal-v1.json")))
                .required("session");
        var response = send(request(example.required("path").asText()).header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString(example.required("request").toString())), 200);
        cookie = response.headers().firstValue("Set-Cookie").orElseThrow().split(";")[0];
        var actual = JSON.readTree(response.body());
        session = actual.required("session_id").asText();
        UUID.fromString(session);
        assertEquals(example.required("response"), ((com.fasterxml.jackson.databind.node.ObjectNode) actual)
                .put("session_id", example.at("/response/session_id").asText()));
    }

    @AfterEach
    void stop() {
        if (app != null) app.close();
        if (client != null) client.close();
        if (backend != null) backend.stop(0);
    }

    private HttpRequest.Builder request(String path) {
        return HttpRequest.newBuilder(URI.create(base + path)).timeout(Duration.ofSeconds(20));
    }

    private HttpResponse<String> send(HttpRequest.Builder request, int status) throws Exception {
        var result = client.send(request.build(), HttpResponse.BodyHandlers.ofString());
        assertEquals(status, result.statusCode(), result.body());
        return result;
    }

    private HttpRequest.Builder message(byte[] image, int count) throws Exception {
        String boundary = UUID.randomUUID().toString();
        var body = new ByteArrayOutputStream();
        for (int i = 0; i < count; i++) {
            body.write(("--" + boundary + "\r\nContent-Disposition: form-data; name=\"images\"; filename=\"test.webp\""
                    + "\r\nContent-Type: image/webp\r\n\r\n").getBytes(StandardCharsets.UTF_8));
            body.write(image);
            body.write("\r\n".getBytes(StandardCharsets.UTF_8));
        }
        body.write(("--" + boundary + "--\r\n").getBytes(StandardCharsets.UTF_8));
        return request("/api/session/" + session + "/message")
                .header("Content-Type", "multipart/form-data; boundary=" + boundary)
                .POST(HttpRequest.BodyPublishers.ofByteArray(body.toByteArray()));
    }

    @Test
    void oversizedMultipartIsRejectedBeforeRuntime() throws Exception {
        String initial = payload.get();
        var response = send(message(new byte[10 * 1024 * 1024 + 1], 1)
                .header("Origin", base).header("Cookie", cookie), 413);
        assertEquals("Photo exceeds the 10 MB limit", JSON.readTree(response.body()).required("detail").asText());
        assertEquals(initial, payload.get());
    }

    @Test
    void validatesEveryPhotoBeforeWritingAndChecksOwner() throws Exception {
        send(request("/chat.html"), 200);
        String other = "claims_local=" + UUID.randomUUID();
        send(request("/api/session/" + session + "/history").header("Cookie", other), 404);
        send(message(new byte[12], 1).header("Cookie", other), 404);
        send(request("/api/claims/CLM-X/photos/0").header("Cookie", cookie), 403);
        send(message(new byte[21], 1).header("Cookie", cookie), 400);
        send(message(new byte[21], 7).header("Cookie", cookie), 400);
        var photo = Files.readAllBytes(Path.of("../../../shared/data/sample-photos/CLM-93776584/0.webp"));
        var response = send(message(photo, 1).header("Cookie", cookie), 200);
        assertFalse(response.body().contains("private"));
        assertTrue(JSON.readTree(payload.get()).at("/images/0/0").asText().startsWith("s3://local-demo/photos/" + session + "/"));
        assertEquals(Boolean.FALSE, signed.get());
    }

    @Test
    void refreshReturnsOnlyPublicAdjusterDecision() throws Exception {
        var store = app.getBean(DocumentStore.class);
        var key = new Key("client_sessions", session);
        store.atomic(tx -> {
            var state = tx.read(key).orElseThrow().fields();
            var row = JSON.createObjectNode().put("owner", state.required("user_id").asText()).put("status", "resolved");
            tx.put(new Key("escalations", "CLM-X"), row.toString());
            tx.put(new Key("claims_log", "CLM-X"), """
                    {"final_decision":"approved:4859.00","adjuster_notes":"private"}
                    """);
            tx.merge(key, """
                    {"claim_id":"CLM-X","outcome":{"status":"pending_review"}}
                    """);
            return null;
        });
        var response = send(request("/api/session/" + session + "/history").header("Cookie", cookie), 200);
        assertFalse(response.body().contains("private") || response.body().contains("user_id"));
        assertEquals(4859, JSON.readTree(response.body()).at("/outcome/approved_amount").intValue());
    }

    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(booleans = {true, false})
    void sdkSignsTheRequestAgainstALoopbackDouble(boolean enabled) throws Exception {
        var sdk = BedrockAgentCoreClient.builder().region(Region.US_EAST_2)
                .endpointOverride(URI.create("http://127.0.0.1:" + port))
                .credentialsProvider(StaticCredentialsProvider.create(AwsBasicCredentials.create("synthetic", "fixture")))
                .build();
        try (var telemetry = ClaimsTelemetry.create(ClaimsTelemetry.Service.CUSTOMER, SpanExporter.noop());
             var scope = telemetry.check();
             var runtime = RuntimeClient.signed(sdk, "arn:aws:bedrock-agentcore:us-east-2:"
                + "0".repeat(12) + ":runtime/fixture", enabled ? telemetry : ClaimsTelemetry.disabled())) {
            assertEquals(200, runtime.send(UUID.fromString(session), "{}".getBytes(StandardCharsets.UTF_8)).status());
            assertEquals(Boolean.TRUE, signed.get());
            assertEquals(Boolean.FALSE, extraContext.get());
            var current = Span.current().getSpanContext();
            assertEquals(enabled ? "00-" + current.getTraceId() + "-" + current.getSpanId() + "-"
                    + current.getTraceFlags().asHex() : null, parent.get());
            assertEquals("{}", payload.get());
        }
    }
}
