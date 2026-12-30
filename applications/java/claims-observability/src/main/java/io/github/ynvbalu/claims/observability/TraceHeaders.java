package io.github.ynvbalu.claims.observability;

import io.opentelemetry.api.trace.propagation.W3CTraceContextPropagator;
import io.opentelemetry.context.Context;
import io.opentelemetry.context.Scope;
import io.opentelemetry.context.propagation.TextMapGetter;

import java.net.http.HttpRequest;
import java.util.List;

/** Only between the customer portal and the runtime. Never forward baggage or tracestate. */
public final class TraceHeaders {
    private TraceHeaders() {}
    public static final String PARENT = "traceparent";
    private static final W3CTraceContextPropagator W3C = W3CTraceContextPropagator.getInstance();
    private static final TextMapGetter<String> ONLY_PARENT = new TextMapGetter<>() {
        @Override public Iterable<String> keys(String carrier) { return List.of(PARENT); }
        @Override public String get(String carrier, String key) { return PARENT.equals(key) ? carrier : null; }
    };

    public static void inject(HttpRequest.Builder request) {
        inject(value -> request.setHeader(PARENT, value));
    }

    public static void inject(java.util.function.Consumer<String> setParent) {
        W3C.inject(Context.current(), setParent, (setter, key, value) -> {
            if (PARENT.equals(key)) setter.accept(value);
        });
    }

    public static Scope receive(String parent) {
        var root = Context.root();
        if (parent == null || parent.length() != 55) return root.makeCurrent();
        return W3C.extract(root, parent, ONLY_PARENT).makeCurrent();
    }
}
