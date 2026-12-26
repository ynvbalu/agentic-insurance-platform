package io.github.ynvbalu.claims.adjuster;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.github.ynvbalu.claims.core.storage.ClaimStorage;
import io.github.ynvbalu.claims.core.storage.DocumentStore.Key;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.boot.builder.SpringApplicationBuilder;
import org.springframework.boot.web.server.servlet.context.ServletWebServerApplicationContext;

import java.net.URI;
import java.net.http.*;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

@TestInstance(TestInstance.Lifecycle.PER_CLASS)
class AdjusterHttpTest {
    private static final String POLICY = """
            {"policyholder_name":"  Alex  ","vin":"test-vin","listed_drivers":[" Alex "],
             "collision":true,"comprehensive":true,"deductible":500,"limits":5000,
             "effective_date":"2026-01-01","expiration_date":"2027-01-01","exclusions":["racing"]}
            """;
    private static final String DECISION = "/api/claims/CLM-1/decision";
    private static final ObjectMapper JSON = new ObjectMapper();
    private final HttpClient client = HttpClient.newHttpClient();
    private String base;
    private ServletWebServerApplicationContext app;
    private ClaimStorage storage;

    @BeforeAll
    void start(@TempDir Path directory) {
        assertNull(System.getenv("CLAIMS_AWS_TABLE"), "Run the offline suite without a cloud table");
        assertNull(System.getenv("CLAIMS_EVIDENCE_BUCKET"), "Run the offline suite without a cloud bucket");
        app = (ServletWebServerApplicationContext) new SpringApplicationBuilder(AdjusterApplication.class)
                .run("--claims.directory=" + directory, "--server.port=0", "--spring.main.banner-mode=off");
        storage = app.getBean(ClaimStorage.class);
        base = "http://127.0.0.1:" + app.getWebServer().getPort();
    }

    @AfterAll
    void stop() {
        client.close();
        if (app != null) app.close();
    }

    private HttpResponse<byte[]> request(String path, String post, int expected) throws Exception {
        var request = HttpRequest.newBuilder(URI.create(base + path)).timeout(Duration.ofSeconds(10));
        if (post != null) {
            request.header("Content-Type", "application/json").header("Origin", base)
                    .POST(HttpRequest.BodyPublishers.ofString(post));
        }
        var response = client.send(request.build(), HttpResponse.BodyHandlers.ofByteArray());
        assertEquals(expected, response.statusCode(), path);
        return response;
    }

    private JsonNode get(String path) throws Exception {
        return JSON.readTree(request(path, null, 200).body());
    }

    @Test
    void usesOriginalPortalAssetsAndLoopback() throws Exception {
        assertEquals("127.0.0.1", app.getEnvironment().getProperty("server.address"));
        for (String path : List.of("/", "/policies.html", "/queue.html", "/claim.html", "/history.html",
                "/js/api.js", "/css/style.css")) {
            assertTrue(request(path, null, 200).body().length > 0);
        }
    }

    @Test
    void validatesPolicyAndReturnsSavedFields() throws Exception {
        request("/api/policies", "{}", 422);
        request("/api/policies", POLICY.replace("2027-01-01", "2025-01-01"), 400);
        request("/api/policies", POLICY.replace("racing", "unknown"), 400);
        request("/api/policies", POLICY.replace("5000", "-1"), 400);
        request("/api/policies", POLICY.replace("5000", "5000.005"), 400);
        request("/api/policies", POLICY.replace("5000", "null"), 422);
        request("/api/policies", POLICY.replace("2027-01-01", "tomorrow"), 400);
        request("/api/policies", POLICY.replace("test-vin", " "), 400);
        var created = JSON.readTree(request("/api/policies", POLICY, 200).body());
        assertTrue(created.required("policy_number").asText().matches("POL-[A-F0-9]{8}"));
        assertEquals("Alex", created.required("policyholder_name").asText());
        assertEquals("Alex", created.requiredAt("/listed_drivers/0").asText());
        assertEquals("TEST-VIN", created.required("vin").asText());
        assertEquals(created, get("/api/policies").required(0));
    }

    @Test
    void queueDetailPhotosAndDecisionsFollowTheBrowserContract() throws Exception {
        byte[] photo = Files.readAllBytes(Path.of("../../Insurance_Claims/data/seed/photos/CLM-93776584/0.webp"));
        storage.photos().save("sample", "front", photo, "image/webp");
        var claim = new Key("escalations", "CLM-1");
        var policy = new Key("policies", "POL-1");
        storage.documents().atomic(tx -> {
            tx.put(claim, AdjusterServiceTest.PENDING);
            tx.merge(claim, """
                    {"owner":"private","evidence":{"photo_refs":["evidence://sample/front.webp",
                      "evidence://sample/../outside.jpg","file:///other.webp","evidence://sample/404.jpg"]}}
                    """);
            tx.put(policy, "{\"policyholder_id\":\"other\",\"vin\":\"UNRELATED\"}");
            return null;
        });
        String detail = "/api/claims/CLM-1";
        assertFalse(get(detail).toString().contains("UNRELATED"));
        storage.documents().atomic(tx -> {
            tx.put(policy, "{\"policyholder_id\":\"CUST-1\",\"vin\":\"STORED\"}");
            return null;
        });
        var queue = get("/api/queue?q=alex&priority=medium");
        assertEquals("CLM-1", queue.requiredAt("/0/claim_id").asText());
        assertFalse(queue.toString().contains("STORED"));
        assertTrue(get("/api/queue?priority=high").isEmpty());
        var data = get(detail);
        assertFalse(data.has("owner") || data.toString().contains("evidence://"));
        assertEquals("STORED", data.requiredAt("/policy/vin").asText());
        assertFalse(storage.documents().read(claim).orElseThrow().fields().required("policy").has("vin"));
        var image = request(detail + "/photos/0", null, 200);
        assertEquals("image/webp", image.headers().firstValue("content-type").orElseThrow());
        assertArrayEquals(photo, image.body());
        for (int index : List.of(-1, 1, 2, 3, 4)) request(detail + "/photos/" + index, null, 404);
        request("/api/claims/missing", null, 404);
        request(DECISION, "{\"action\":\"approve\",\"amount\":5000.01}", 400);
        request(DECISION, "{\"action\":\"approve\",\"amount\":-1}", 400);
        request(DECISION, "{\"action\":\"approve\"}", 400);
        request(DECISION, "{\"action\":\"invalid\"}", 422);
        assertTrue(storage.documents().list("claims_log").isEmpty());
        var denied = JSON.readTree(request(DECISION, "{\"action\":\"deny\",\"reason\":\"Excluded use\"}", 200).body());
        assertEquals("denied", denied.required("final_decision").asText());
        assertTrue(get("/api/queue").isEmpty());
        assertTrue(get(detail).required("is_resolved").asBoolean());
        assertEquals("Excluded use", get("/api/history?override_only=true").requiredAt("/0/override_reason").asText());
        assertTrue(get("/api/history?date_to=2000-01-01").isEmpty());
        request(DECISION, "{\"action\":\"approve\",\"amount\":1}", 409);
        assertEquals(1, get("/api/history").size());
    }
}
