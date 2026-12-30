package io.github.ynvbalu.claims.observability;

import io.opentelemetry.api.common.Attributes;
import io.opentelemetry.api.trace.Span;
import io.opentelemetry.context.Scope;
import io.opentelemetry.exporter.otlp.http.trace.OtlpHttpSpanExporter;
import io.opentelemetry.exporter.otlp.http.trace.OtlpHttpSpanExporterBuilder;
import io.opentelemetry.sdk.common.export.RetryPolicy;
import io.opentelemetry.sdk.resources.Resource;
import io.opentelemetry.sdk.trace.SdkTracerProvider;
import io.opentelemetry.sdk.trace.export.BatchSpanProcessor;
import io.opentelemetry.sdk.trace.export.SpanExporter;

import java.io.IOException;
import java.nio.file.Path;
import java.time.Duration;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

/** One private provider per Spring application. Never register an SDK globally with ADK. */
public final class ClaimsTelemetry implements AutoCloseable {
    public enum Service {
        CUSTOMER("claims-customer"), ADJUSTER("claims-adjuster"), RUNTIME("claims-runtime");
        private final String name;
        Service(String name) { this.name = name; }
    }

    static final String CHECK = "insurance-local-connectivity";
    private final SdkTracerProvider provider;

    private ClaimsTelemetry(SdkTracerProvider provider) { this.provider = provider; }

    public static ClaimsTelemetry disabled() { return new ClaimsTelemetry(null); }

    public static ClaimsTelemetry configured(Service service) {
        var env = System.getenv();
        if (env.containsKey("CLAIMS_AWS_TABLE")) {
            return AwsTracing.configure(service, env, AwsTracing::readSecret, ClaimsTelemetry::exporter);
        }
        if (env.containsKey("LANGFUSE_SECRET_ARN")) return disabled();

        try {
            // Isolated scripted HTTP tests. Never load credentials or forward to the cloud in capture mode.
            String capture = System.getenv("CLAIMS_TRACE_LOOPBACK_PORT");
            if (capture != null) {
                int port = Integer.parseInt(capture);
                if (port < 1024 || port > 65535) return disabled();
                return create(service, httpExporter().setEndpoint("http://127.0.0.1:" + port + "/v1/traces").build());
            }
            if (!"true".equals(System.getenv("LANGFUSE_ENABLED"))) return disabled();
            var settings = LangfuseSettings.read(Path.of(".local/langfuse.env"), "true").orElseThrow();
            return create(service, exporter(settings));
        } catch (IOException | RuntimeException unavailable) {
            System.getLogger(ClaimsTelemetry.class.getName()).log(System.Logger.Level.WARNING,
                    "Local tracing disabled. Check private Langfuse settings.");
            return disabled();
        }
    }

    private static SpanExporter exporter(LangfuseSettings settings) {
        return httpExporter().setEndpoint(settings.endpoint().toString()).setHeaders(settings::headers).build();
    }

    static OtlpHttpSpanExporterBuilder httpExporter() {
        return OtlpHttpSpanExporter.builder()
                .setConnectTimeout(Duration.ofMillis(500))
                .setTimeout(Duration.ofSeconds(2))
                .setRetryPolicy(RetryPolicy.builder().setMaxAttempts(2)
                        .setInitialBackoff(Duration.ofMillis(100))
                        .setMaxBackoff(Duration.ofMillis(200)).build());
    }

    /** Supply an alternate destination without changing privacy or batching rules. */
    public static ClaimsTelemetry create(Service service, SpanExporter exporter) {
        return create(service, exporter, "local");
    }

    static ClaimsTelemetry create(Service service, SpanExporter exporter, String environment) {
        var batch = BatchSpanProcessor.builder(new SafeExporter(exporter, environment))
                .setMaxQueueSize(256)
                .setMaxExportBatchSize(32)
                .setScheduleDelay(Duration.ofMillis(500))
                .setExporterTimeout(Duration.ofSeconds(3))
                .build();
        var resource = Resource.create(Attributes.builder().put("service.name", service.name).build());
        return new ClaimsTelemetry(SdkTracerProvider.builder()
                .setResource(resource).addSpanProcessor(batch).build());
    }

    public boolean enabled() { return provider != null; }

    /** Portals always start fresh. Only the runtime accepts a propagated portal parent. */
    public ClaimSpan request(Operation operation) {
        if (!enabled()) return ClaimSpan.disabled();
        boolean remote = operation == Operation.RUNTIME && Span.current().getSpanContext().isRemote();
        return new ClaimSpan(provider.get("claims"), operation, new AtomicInteger(remote ? 1 : 0));
    }

    /** Explicit connectivity probe, separate from application traffic. */
    public Scope check() {
        if (!enabled()) return Scope.noop();
        Span span = provider.get("claims").spanBuilder(CHECK).startSpan();
        Scope scope = span.makeCurrent();
        return () -> {
            try { scope.close(); } finally { span.end(); }
        };
    }

    @Override public void close() {
        // SDK shutdown drains pending batches and closes the exporter. Bound the caller's wait.
        if (enabled()) provider.shutdown().join(5, TimeUnit.SECONDS);
    }
}
