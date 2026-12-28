package io.github.ynvbalu.claims.runtime;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.boot.builder.SpringApplicationBuilder;
import org.springframework.boot.web.server.servlet.context.ServletWebServerApplicationContext;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Path;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.*;

class RuntimeApplicationTest {
    @Test
    void bootsWithLocalDefaultsAndAcceptsAnExistingSession(@TempDir Path directory) throws Exception {
        try (var context = (ServletWebServerApplicationContext) new SpringApplicationBuilder(RuntimeApplication.class)
                .run("--claims.directory=" + directory, "--spring.main.banner-mode=off",
                        "--server.port=" + System.getProperty("claims.test.port", "0"))) {
            assertEquals("127.0.0.1", context.getEnvironment().getProperty("server.address"));
            var id = context.getBean(DurableTurns.class).open("customer", "CLM-A1234567");
            var json = new ObjectMapper();
            var body = json.writeValueAsString(Map.of("session_id", id, "turn_id", UUID.randomUUID(),
                    "user_id", "customer", "text", "POL-A1234567 collision", "images", List.of()));
            var url = "http://127.0.0.1:" + context.getWebServer().getPort() + "/invocations";
            var request = HttpRequest.newBuilder(URI.create(url)).timeout(Duration.ofSeconds(15))
                    .header("Content-Type", "application/json").POST(HttpRequest.BodyPublishers.ofString(body)).build();
            var response = HttpClient.newHttpClient().send(request, HttpResponse.BodyHandlers.ofString());
            assertEquals(200, response.statusCode());
            assertTrue(json.readTree(response.body()).get("reply_text").asText().contains("photos"));
        }
    }
}
