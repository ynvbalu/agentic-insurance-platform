package io.github.ynvbalu.claims.observability;

import java.io.IOException;
import java.net.URI;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Map;
import java.util.Optional;
import java.util.Properties;
import java.util.Set;

import static java.nio.file.LinkOption.NOFOLLOW_LINKS;
import static java.nio.file.attribute.PosixFilePermission.OWNER_READ;
import static java.nio.file.attribute.PosixFilePermission.OWNER_WRITE;

/** Separate local and AWS configuration. Never log headers or forward credentials to another region. */
public final class LangfuseSettings {
    private static final Set<String> HOSTS = Set.of("https://us.cloud.langfuse.com",
            "https://cloud.langfuse.com", "https://jp.cloud.langfuse.com");
    private final URI endpoint;
    private final String project;
    private final String secret;

    private LangfuseSettings(String host, String project, String secret) {
        this.endpoint = URI.create(host + "/api/public/otel/v1/traces");
        this.project = project;
        this.secret = secret;
    }

    public static Optional<LangfuseSettings> read(Path file, String override) throws IOException {
        if ("false".equals(override)) return Optional.empty();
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
        return parse(config, override);
    }

    public static Optional<LangfuseSettings> parse(Properties config, String override) {
        String flag = override == null ? config.getProperty("LANGFUSE_ENABLED", "false") : override;
        if ("false".equals(flag)) return Optional.empty();
        if (!"true".equals(flag)) throw new IllegalArgumentException("Invalid enable flag");
        return Optional.of(validated(config, "local"));
    }

    static LangfuseSettings aws(String value) throws IOException {
        Properties settings = new Properties();
        if (value == null || value.length() > 2048 || value.lines().count() != 4) {
            throw new IllegalArgumentException("Invalid tracing configuration");
        }
        settings.load(new java.io.StringReader(value));
        return validated(settings, "aws");
    }

    private static LangfuseSettings validated(Properties config, String environment) {
        String host = config.getProperty("LANGFUSE_BASE_URL", "");
        String project = config.getProperty("LANGFUSE_PROJECT_ID", "");
        String key = config.getProperty("LANGFUSE_SECRET_KEY", "");
        if (!HOSTS.contains(host) || !environment.equals(config.getProperty("LANGFUSE_TRACING_ENVIRONMENT"))
                || !project.matches("[A-Za-z0-9_-]{1,128}") || !key.matches("sk-lf-[A-Za-z0-9_-]+")) {
            throw new IllegalArgumentException("Check Langfuse region, environment and project credentials");
        }
        return new LangfuseSettings(host, project, key);
    }

    public URI endpoint() { return endpoint; }

    public Map<String, String> headers() {
        return Map.of("Authorization", "Bearer " + secret, "langfuse-project-id", project,
                "x-langfuse-ingestion-version", "4");
    }
}
