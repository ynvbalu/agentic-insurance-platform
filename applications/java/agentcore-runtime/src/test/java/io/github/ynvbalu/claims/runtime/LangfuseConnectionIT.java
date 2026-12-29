package io.github.ynvbalu.claims.runtime;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.Optional;
import java.util.Properties;
import java.util.Set;
import java.util.UUID;

import static java.nio.file.LinkOption.NOFOLLOW_LINKS;
import static java.nio.file.attribute.PosixFilePermission.OWNER_READ;
import static java.nio.file.attribute.PosixFilePermission.OWNER_WRITE;

/** Explicit local connectivity probe only. No SDK, application traffic or model calls. */
class LangfuseConnectionIT {
    private static final Set<String> HOSTS = Set.of("https://us.cloud.langfuse.com",
            "https://cloud.langfuse.com", "https://jp.cloud.langfuse.com");
    private static final String NAME = "insurance-local-connectivity";

    static Optional<HttpRequest> request(Properties config, String override) {
        String flag = override == null ? config.getProperty("LANGFUSE_ENABLED", "false") : override;
        if (!Set.of("true", "false").contains(flag)) throw new IllegalArgumentException("Invalid enable flag");
        boolean enabled = Boolean.parseBoolean(flag);
        if (!enabled) return Optional.empty();

        String host = config.getProperty("LANGFUSE_BASE_URL", "");
        String project = config.getProperty("LANGFUSE_PROJECT_ID", "");
        String key = config.getProperty("LANGFUSE_SECRET_KEY", "");
        if (!HOSTS.contains(host) || !"local".equals(config.getProperty("LANGFUSE_TRACING_ENVIRONMENT"))
                || !project.matches("[A-Za-z0-9_-]{1,128}") || !key.matches("sk-lf-[A-Za-z0-9_-]+")) {
            throw new IllegalArgumentException("Check Langfuse region, local environment and project credentials");
        }
        return Optional.of(HttpRequest.newBuilder(URI.create(host + "/api/public/otel/v1/traces"))
                .timeout(Duration.ofSeconds(15))
                .header("Authorization", "Bearer " + key)
                .header("langfuse-project-id", project)
                .header("x-langfuse-ingestion-version", "4")
                .header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString(sample()))
                .build());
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
        Path file = Path.of("../.local/langfuse.env");
        Properties config = new Properties();
        if (Files.exists(file, NOFOLLOW_LINKS)) {
            if (!Files.isRegularFile(file, NOFOLLOW_LINKS)
                    || !Set.of(OWNER_READ, OWNER_WRITE).containsAll(Files.getPosixFilePermissions(file))) {
                throw new IOException("Use a private regular file with mode 600 for langfuse.env");
            }
            try (var input = Files.newInputStream(file, NOFOLLOW_LINKS)) {
                config.load(input);
            }
        }
        var probe = request(config, System.getenv("LANGFUSE_ENABLED"));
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
