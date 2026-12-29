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

    public static ClaimsTelemetry local(Service service) {
        if (System.getenv("CLAIMS_AWS_TABLE") != null || !"true".equals(System.getenv("LANGFUSE_ENABLED"))) {
            return disabled();
        }
        try {
            var settings = LangfuseSettings.read(Path.of(".local/langfuse.env"), "true").orElseThrow();
            var exporter = httpExporter().setEndpoint(settings.endpoint().toString())
                    .setHeaders(settings::headers).build();
            return create(service, exporter);
        } catch (IOException | RuntimeException unavailable) {
            System.getLogger(ClaimsTelemetry.class.getName()).log(System.Logger.Level.WARNING,
                    "Local tracing disabled. Check private Langfuse settings.");
            return disabled();
        }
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
        var batch = BatchSpanProcessor.builder(new SafeExporter(exporter))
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

    /** Explicit connectivity scope only. No automatic request, agent or tool spans. */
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
