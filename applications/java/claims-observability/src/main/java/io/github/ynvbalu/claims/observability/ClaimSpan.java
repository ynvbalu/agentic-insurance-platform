package io.github.ynvbalu.claims.observability;

import io.opentelemetry.api.trace.Span;
import io.opentelemetry.api.trace.StatusCode;
import io.opentelemetry.api.trace.Tracer;
import io.opentelemetry.context.Context;
import io.opentelemetry.context.ContextKey;
import io.opentelemetry.context.Scope;

import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.Supplier;

/** Scoped to one HTTP request. ADK callbacks restore this context, including its order counter. */
public final class ClaimSpan implements AutoCloseable {
    public enum Result {
        OK, WAITING_DETAILS, WAITING_POLICY, FOUND, NOT_FOUND, COVERED, NOT_COVERED,
        VALIDATED, DELIVERED, PENDING_REVIEW, AUTO_APPROVED, AUTO_DENIED, REPLAYED,
        REJECTED, FAILED, BUSY, FALLBACK, UNAVAILABLE, MISSING_OUTPUT
    }

    public enum Retry { TIMEOUT, SERVER_ERROR, RATE_LIMIT, MODEL_FALLBACK, RECEIPT_REPLAY }

    private static final ContextKey<ClaimSpan> ACTIVE = ContextKey.named("claims-step");
    private static final ClaimSpan OFF = new ClaimSpan();
    private final Tracer tracer;
    private final AtomicInteger sequence;
    private final Span span;
    private final Scope scope;

    private ClaimSpan() {
        tracer = null;
        sequence = null;
        span = Span.getInvalid();
        scope = Scope.noop();
    }

    ClaimSpan(Tracer tracer, Operation operation, AtomicInteger sequence) {
        this(tracer, operation, sequence, Context.current(), true);
    }

    private ClaimSpan(Tracer tracer, Operation operation, AtomicInteger sequence, Context parent, boolean scoped) {
        this.tracer = tracer;
        this.sequence = sequence;
        var builder = tracer.spanBuilder(operation.name).setParent(parent);
        if (sequence.get() == 0) builder.setNoParent();
        span = builder.startSpan();
        span.setAttribute("claims.operation", operation.name())
                .setAttribute("claims.order", sequence.incrementAndGet());
        scope = scoped ? Context.current().with(span).with(ACTIVE, this).makeCurrent() : Scope.noop();
    }

    static ClaimSpan disabled() { return OFF; }

    public static ClaimSpan current() {
        var active = Context.current().get(ACTIVE);
        return active == null ? OFF : active;
    }

    public static ClaimSpan child(Operation operation) {
        var active = current();
        return active == OFF ? OFF : new ClaimSpan(active.tracer, operation, active.sequence);
    }

    /** RxJava can terminate on a different thread. Never carry a thread-bound scope across it. */
    public ClaimSpan generation(int photos, String model, int attempt) {
        if (this == OFF) return OFF;
        var call = new ClaimSpan(tracer, photos == 0 ? Operation.TEXT : Operation.VISION,
                sequence, Context.root().with(span), false);
        call.photos(photos);
        call.model(model, attempt);
        if (attempt > 1) call.retry(Retry.MODEL_FALLBACK);
        return call;
    }

    public static <T> T observe(Operation operation, Supplier<T> work) {
        try (var step = child(operation)) {
            try {
                return work.get();
            } catch (RuntimeException | Error failure) {
                step.result(Result.FAILED);
                throw failure;
            }
        }
    }

    public boolean active() { return this != OFF; }

    public String traceId() { return span.getSpanContext().getTraceId(); }

    public void result(Result result) {
        span.setAttribute("claims.result", result.name());
        switch (result) {
            case FAILED, REJECTED, BUSY, UNAVAILABLE, MISSING_OUTPUT -> span.setStatus(StatusCode.ERROR);
            default -> { }
        }
    }

    public void outcome(Object value) {
        if ("pending_review".equals(value)) result(Result.PENDING_REVIEW);
        if ("auto_approved".equals(value)) result(Result.AUTO_APPROVED);
        if ("auto_denied".equals(value)) result(Result.AUTO_DENIED);
    }

    public void http(int status) {
        span.setAttribute("claims.http", status);
        if (status >= 500) result(Result.FAILED);
        else if (status >= 400) result(Result.REJECTED);
    }

    public void photos(int count) { span.setAttribute("claims.photos", count); }
    public void retry(Retry value) { span.setAttribute("claims.retry", value.name()); }
    public void submission(String trace) { span.setAttribute("claims.submission", trace); }
    public void model(String name, int attempt) {
        span.setAttribute("claims.model", name).setAttribute("claims.attempt", attempt);
    }
    public void usage(Integer input, Integer output, Integer total) {
        if (input != null) span.setAttribute("claims.input", input.longValue());
        if (output != null) span.setAttribute("claims.output", output.longValue());
        if (total != null) span.setAttribute("claims.total", total.longValue());
    }

    @Override public void close() {
        try { scope.close(); } finally { span.end(); }
    }
}
