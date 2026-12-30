package io.github.ynvbalu.claims.observability;

import io.opentelemetry.sdk.trace.export.SpanExporter;
import software.amazon.awssdk.regions.Region;
import software.amazon.awssdk.services.secretsmanager.SecretsManagerClient;

import java.io.IOException;
import java.time.Duration;
import java.util.Map;
import java.util.function.Function;
import java.util.regex.Pattern;

/** One optional lookup per JVM. Never use the local file or fall back to another project. */
final class AwsTracing {
    private static final Pattern SECRET = Pattern.compile(
            "arn:aws:secretsmanager:us-east-2:[0-9]{12}:secret:claims-demo/([0-9a-f]{16})/langfuse-[A-Za-z0-9]{6}");

    private AwsTracing() {}

    static String readSecret(String arn) {
        try (var client = SecretsManagerClient.builder().region(Region.US_EAST_2)
                .overrideConfiguration(c -> c.apiCallTimeout(Duration.ofSeconds(3))
                        .apiCallAttemptTimeout(Duration.ofSeconds(1))).build()) {
            return client.getSecretValue(request -> request.secretId(arn)).secretString();
        }
    }

    static ClaimsTelemetry configure(ClaimsTelemetry.Service service, Map<String, String> env,
            Function<String, String> read, Function<LangfuseSettings, SpanExporter> exporter) {
        if (!"true".equals(env.get("LANGFUSE_ENABLED"))) return ClaimsTelemetry.disabled();
        try {
            var arn = env.getOrDefault("LANGFUSE_SECRET_ARN", "");
            var match = SECRET.matcher(arn);
            if (!match.matches() || !("claims-demo-" + match.group(1) + "-records").equals(env.get("CLAIMS_AWS_TABLE"))
                    || env.containsKey("CLAIMS_TRACE_LOOPBACK_PORT") || env.containsKey("LANGFUSE_SECRET_KEY")) {
                throw new IllegalArgumentException();
            }
            var settings = LangfuseSettings.aws(read.apply(arn));
            return ClaimsTelemetry.create(service, exporter.apply(settings), "aws");
        } catch (IOException | RuntimeException unavailable) {
            // Do not include SDK messages, ARNs or the configuration in logs.
            System.getLogger(AwsTracing.class.getName()).log(System.Logger.Level.WARNING,
                    "AWS tracing disabled. Check the tracing secret and role.");
            return ClaimsTelemetry.disabled();
        }
    }
}
