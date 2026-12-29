package io.github.ynvbalu.claims.runtime;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.github.ynvbalu.claims.observability.LangfuseSettings;
import org.junit.jupiter.api.Test;

import java.io.IOException;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Path;
import java.time.Duration;
import java.util.Optional;
import java.util.Properties;
import java.util.UUID;

/** Explicit local connectivity probe only. No SDK, application traffic or model calls. */
class LangfuseConnectionIT {
    private static final String NAME = "insurance-local-connectivity";

    static Optional<HttpRequest> request(Properties config, String override) {
        return LangfuseSettings.parse(config, override).map(LangfuseConnectionIT::request);
    }

    private static HttpRequest request(LangfuseSettings settings) {
        var builder = HttpRequest.newBuilder(settings.endpoint()).timeout(Duration.ofSeconds(15));
        settings.headers().forEach(builder::header);
        return builder.header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString(sample())).build();
    }

    // One OTLP/HTTP JSON fixture. Only identifiers and the timestamp vary.
    static String sample() {
        long now = System.currentTimeMillis() * 1_000_000L;
        String trace = UUID.randomUUID().toString().replace("-", "");
        String span = UUID.randomUUID().toString().replace("-", "").substring(0, 16);
        return """
                {"resourceSpans":[{"resource":{"attributes":[
                  {"key":"service.name","value":{"stringValue":"insurance-local-check"}}
                ]},"scopeSpans":[{"spans":[{
                  "traceId":"%s","spanId":"%s","name":"%s","kind":1,
                  "startTimeUnixNano":"%d","endTimeUnixNano":"%d",
                  "attributes":[
                    {"key":"langfuse.environment","value":{"stringValue":"local"}},
                    {"key":"langfuse.trace.name","value":{"stringValue":"%s"}},
                    {"key":"langfuse.observation.type","value":{"stringValue":"span"}}
                  ]
                }]}]}]}
                """.formatted(trace, span, NAME, now - 1_000_000L, now, NAME);
    }

    @Test
    void checkLocalProject() throws IOException {
        var probe = LangfuseSettings.read(Path.of("../.local/langfuse.env"), System.getenv("LANGFUSE_ENABLED"))
                .map(LangfuseConnectionIT::request);
        if (probe.isEmpty()) {
            System.out.println("Langfuse disabled. No request sent.");
            return;
        }
        try (var client = HttpClient.newBuilder().followRedirects(HttpClient.Redirect.NEVER)
                .connectTimeout(Duration.ofSeconds(8)).build()) {
            var result = client.send(probe.get(), HttpResponse.BodyHandlers.ofString());
            if (result.statusCode() != 200) {
                throw new AssertionError("Langfuse returned HTTP " + result.statusCode());
            }
            var body = new ObjectMapper().readTree(result.body());
            if (!body.isObject() || body.path("partialSuccess").path("rejectedSpans").asLong() != 0) {
                throw new AssertionError("Check the Langfuse ingestion result");
            }
            System.out.println("Langfuse accepted " + NAME + ". Verify it in the local environment.");
        } catch (InterruptedException ex) {
            Thread.currentThread().interrupt();
            throw new AssertionError("Langfuse check interrupted");
        } catch (IOException ex) {
            // Keep request headers, response bodies and remote diagnostics out of reports.
            throw new AssertionError("Langfuse check failed: " + ex.getClass().getSimpleName());
        }
    }
}
