package io.github.ynvbalu.claims.observability;

import io.opentelemetry.api.common.AttributeKey;
import io.opentelemetry.api.common.Attributes;
import io.opentelemetry.api.common.AttributesBuilder;
import io.opentelemetry.api.trace.TraceId;
import io.opentelemetry.api.trace.StatusCode;
import io.opentelemetry.api.trace.SpanContext;
import io.opentelemetry.api.trace.TraceState;
import io.opentelemetry.sdk.common.CompletableResultCode;
import io.opentelemetry.sdk.trace.data.*;
import io.opentelemetry.sdk.trace.export.SpanExporter;

import java.util.Collection;
import java.util.List;
import java.util.Locale;
import java.util.Set;

/** Export only fixed labels, timing, trace relationships and status codes. */
final class SafeExporter implements SpanExporter {
    private final SpanExporter delegate;
    private final String environment;

    SafeExporter(SpanExporter delegate, String environment) {
        if (!Set.of("local", "aws").contains(environment)) throw new IllegalArgumentException();
        this.environment = environment;
        this.delegate = delegate;
    }

    @Override public CompletableResultCode export(Collection<SpanData> spans) {
        return delegate.export(spans.stream().map(this::safe).toList());
    }

    private static SpanContext withoutState(SpanContext context) {
        return SpanContext.create(context.getTraceId(), context.getSpanId(),
                context.getTraceFlags(), TraceState.getDefault());
    }

    private static final String OBS = "langfuse.observation.";
    private static final String META = OBS + "metadata.";
    private static final Set<String> MODELS = Set.of("mistral-small-latest", "mistral-medium-latest",
            "offline-three-photo-fixture");

    private static <E extends Enum<E>> E code(Attributes attrs, String field, Class<E> type, E fallback) {
        String value = attrs.get(AttributeKey.stringKey("claims." + field));
        if (value == null) return fallback;
        try { return Enum.valueOf(type, value); }
        catch (IllegalArgumentException unknown) { return fallback; }
    }

    private static Long number(Attributes attrs, String key, long min, long max) {
        var value = attrs.get(AttributeKey.longKey("claims." + key));
        return value != null && value >= min && value <= max ? value : null;
    }

    private static void metadata(Attributes attrs, AttributesBuilder out, String key, long min, long max) {
        var value = number(attrs, key, min, max);
        if (value != null) out.put(META + key, value.toString());
    }

    private static void generation(Attributes attrs, AttributesBuilder out) {
        var model = attrs.get(AttributeKey.stringKey("claims.model"));
        if (model != null && MODELS.contains(model)) out.put(OBS + "model.name", model);
        metadata(attrs, out, "attempt", 1, 2);
        var usage = new java.util.StringJoiner(",", "{", "}");
        for (String field : List.of("input", "output", "total")) {
            Long count = number(attrs, field, 0, 10_000_000);
            if (count != null) usage.add("\"" + field + "\":" + count);
        }
        // Langfuse can estimate cost for priced models with usage. Missing counts stay absent.
        if (usage.length() > 2) out.put(OBS + "usage_details", usage.toString());
    }

    private Attributes labels(SpanData span, Operation operation) {
        if (operation == null) return Attributes.builder().put("langfuse.environment", environment)
                .put("langfuse.trace.name", ClaimsTelemetry.CHECK)
                .put("langfuse.observation.type", "span").build();
        var attrs = span.getAttributes();
        var result = code(attrs, "result", ClaimSpan.Result.class,
                span.getStatus().getStatusCode() == StatusCode.ERROR ? ClaimSpan.Result.FAILED : ClaimSpan.Result.OK);
        var out = Attributes.builder().put("langfuse.environment", environment)
                .put("langfuse.trace.name", operation.name.startsWith("adjuster.") ? operation.name : "insurance-claim")
                .put("langfuse.trace.metadata.implementation", "java")
                .put(OBS + "type", operation.type)
                .put(OBS + "input", operation.input)
                .put(OBS + "output", result.name().toLowerCase(Locale.ROOT));
        if (span.getStatus().getStatusCode() == StatusCode.ERROR) out.put(OBS + "level", "ERROR");
        var retry = code(attrs, "retry", ClaimSpan.Retry.class, null);
        if (retry != null) out.put(META + "retry", retry.name().toLowerCase(Locale.ROOT));
        metadata(attrs, out, "order", 1, 10_000);
        metadata(attrs, out, "http", 100, 599);
        metadata(attrs, out, "photos", 0, 6);
        if (operation.type.equals("generation")) generation(attrs, out);
        if (operation == Operation.REVIEW || operation == Operation.DECISION) {
            var previous = attrs.get(AttributeKey.stringKey("claims.submission"));
            if (previous != null && TraceId.isValid(previous)) {
                out.put("langfuse.trace.metadata.submission_trace_id", previous);
            }
        }
        return out.build();
    }

    private SpanData safe(SpanData span) {
        var operation = code(span.getAttributes(), "operation", Operation.class, null);
        var labels = labels(span, operation);
        // A third-party library may update the current span, even with a private provider.
        return new DelegatingSpanData(span) {
            @Override public String getName() { return operation == null ? ClaimsTelemetry.CHECK : operation.name; }
            @Override public Attributes getAttributes() { return labels; }
            @Override public List<EventData> getEvents() { return List.of(); }
            @Override public List<LinkData> getLinks() { return List.of(); }
            @Override public int getTotalRecordedEvents() { return 0; }
            @Override public int getTotalRecordedLinks() { return 0; }
            @Override public int getTotalAttributeCount() { return labels.size(); }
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
