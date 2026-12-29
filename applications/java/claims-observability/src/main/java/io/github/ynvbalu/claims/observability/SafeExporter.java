package io.github.ynvbalu.claims.observability;

import io.opentelemetry.api.common.Attributes;
import io.opentelemetry.api.trace.SpanContext;
import io.opentelemetry.api.trace.TraceState;
import io.opentelemetry.sdk.common.CompletableResultCode;
import io.opentelemetry.sdk.trace.data.*;
import io.opentelemetry.sdk.trace.export.SpanExporter;

import java.util.Collection;
import java.util.List;

/** Export only fixed labels, timing, trace relationships and status codes. */
final class SafeExporter implements SpanExporter {
    private final SpanExporter delegate;
    private static final Attributes LABELS = Attributes.builder()
            .put("langfuse.environment", "local")
            .put("langfuse.trace.name", ClaimsTelemetry.CHECK)
            .put("langfuse.observation.type", "span").build();

    SafeExporter(SpanExporter delegate) { this.delegate = delegate; }

    @Override public CompletableResultCode export(Collection<SpanData> spans) {
        return delegate.export(spans.stream().map(SafeExporter::safe).toList());
    }

    private static SpanContext withoutState(SpanContext context) {
        return SpanContext.create(context.getTraceId(), context.getSpanId(),
                context.getTraceFlags(), TraceState.getDefault());
    }

    private static SpanData safe(SpanData span) {
        // A third-party library may update the current span, even with a private provider.
        return new DelegatingSpanData(span) {
            @Override public String getName() { return ClaimsTelemetry.CHECK; }
            @Override public Attributes getAttributes() { return LABELS; }
            @Override public List<EventData> getEvents() { return List.of(); }
            @Override public List<LinkData> getLinks() { return List.of(); }
            @Override public int getTotalRecordedEvents() { return 0; }
            @Override public int getTotalRecordedLinks() { return 0; }
            @Override public int getTotalAttributeCount() { return LABELS.size(); }
            @Override public StatusData getStatus() {
                return StatusData.create(span.getStatus().getStatusCode(), "");
            }
            @Override public SpanContext getSpanContext() { return withoutState(span.getSpanContext()); }
            @Override public SpanContext getParentSpanContext() { return withoutState(span.getParentSpanContext()); }
        };
    }

    @Override public CompletableResultCode flush() { return delegate.flush(); }
    @Override public CompletableResultCode shutdown() { return delegate.shutdown(); }
}
