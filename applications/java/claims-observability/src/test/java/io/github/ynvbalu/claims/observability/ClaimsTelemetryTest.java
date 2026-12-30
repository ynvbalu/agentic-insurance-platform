package io.github.ynvbalu.claims.observability;

import com.sun.net.httpserver.HttpServer;
import io.opentelemetry.api.common.Attributes;
import io.opentelemetry.api.trace.Span;
import io.opentelemetry.api.trace.StatusCode;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.EnumSource;

import java.net.InetSocketAddress;
import java.net.URI;
import java.net.http.HttpRequest;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

import static io.github.ynvbalu.claims.observability.ClaimsTelemetry.Service.RUNTIME;
import static org.junit.jupiter.api.Assertions.*;

class ClaimsTelemetryTest {
    private HttpServer server;
    private String endpoint;

    @BeforeEach void start() throws Exception {
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.start();
        endpoint = "http://127.0.0.1:" + server.getAddress().getPort() + "/api/public/otel/v1/traces";
    }

    @AfterEach void stop() { server.stop(0); }

    private ClaimsTelemetry capture() {
        return ClaimsTelemetry.create(RUNTIME, ClaimsTelemetry.httpExporter().setEndpoint(endpoint).build());
    }

    @Test void shutdownDrainsOneSanitizedProtobufBatch() {
        var wire = new AtomicReference<String>();
        var type = new AtomicReference<String>();
        var count = new AtomicInteger();
        server.createContext("/api/public/otel/v1/traces", exchange -> {
            try (exchange) {
                count.incrementAndGet();
                type.set(exchange.getRequestHeaders().getFirst("Content-Type"));
                // ISO-8859-1 maps bytes one-to-one. Protobuf stores UTF-8 strings verbatim.
                wire.set(new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.ISO_8859_1));
                exchange.sendResponseHeaders(200, -1);
            }
        });
        try (var telemetry = capture(); var scope = telemetry.check()) {
            Span current = Span.current();
            current.updateName("CANARY-claim")
                    .setAttribute("prompt", "CANARY-vin")
                    .setAttribute("langfuse.trace.name", "CANARY-prompt")
                    .setAttribute("authorization", "CANARY-secret")
                    .setAttribute("photo", "CANARY-image")
                    .setAttribute("response", "CANARY-answer")
                    .setStatus(StatusCode.ERROR, "CANARY-description")
                    .addEvent("CANARY-event")
                    .recordException(new IllegalStateException("CANARY-exception"))
                    .addLink(current.getSpanContext(), Attributes.builder().put("link", "CANARY-link").build());
        }
        assertEquals(1, count.get());
        assertEquals("application/x-protobuf", type.get());
        assertTrue(wire.get().contains("claims-runtime"));
        assertTrue(wire.get().contains("insurance-local-connectivity"));
        assertTrue(wire.get().contains("langfuse.environment"));
        assertFalse(wire.get().contains("CANARY"));
        assertFalse(Span.current().getSpanContext().isValid());
    }

    @Test void rebuildsClaimFieldsAndDiscardsInjectedSpanDataOnTheWire() {
        var wire = new StringBuffer();
        server.createContext("/", exchange -> {
            try (exchange) {
                wire.append(new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.ISO_8859_1));
                exchange.sendResponseHeaders(200, -1);
            }
        });
        try (var sdk = capture(); var root = sdk.request(Operation.RUNTIME);
             var agent = ClaimSpan.child(Operation.ASSESSMENT)) {
            Span.current().updateName("CANARY-url").setAttribute("claims.result", "CANARY-text")
                    .setAttribute("langfuse.observation.input", "CANARY-image")
                    .setAttribute("langfuse.observation.output", "CANARY-claim")
                    .setAttribute("langfuse.trace.public", true)
                    .setAttribute("langfuse.session.id", "CANARY-session")
                    .setAttribute("claims.submission", "CANARY-id")
                    .addEvent("CANARY-event").setStatus(StatusCode.ERROR, "CANARY-message");
            try (var model = agent.generation(3, "CANARY-model", 1)) {
                model.usage(11, null, -1);
            }
        }
        var bytes = wire.toString();
        assertFalse(bytes.contains("CANARY"));
        assertFalse(bytes.contains("langfuse.trace.public"));
        assertFalse(bytes.contains("langfuse.session.id"));
        assertTrue(bytes.contains("model.vision"));
        assertTrue(bytes.contains("{\"input\":11}"));
        assertTrue(bytes.contains("assessment"));
        assertTrue(bytes.contains("ERROR"));
        assertFalse(ClaimSpan.current().active());
    }

    @Test void newPortalRequestsNeverReuseAmbientParents() {
        try (var sdk = capture(); var scope = TraceHeaders.receive(
                "00-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-bbbbbbbbbbbbbbbb-01")) {
            server.createContext("/", exchange -> {
                try (exchange) {
                    exchange.getRequestBody().readAllBytes();
                    exchange.sendResponseHeaders(200, -1);
                }
            });
            var parent = Span.current().getSpanContext().getTraceId();
            try (var first = sdk.request(Operation.MESSAGE)) {
                assertNotEquals(parent, first.traceId());
                assertThrows(IllegalStateException.class, () -> ClaimSpan.observe(Operation.IDENTIFY,
                        () -> { throw new IllegalStateException("private"); }));
                assertSame(first, ClaimSpan.current());
            }
            assertEquals(parent, Span.current().getSpanContext().getTraceId());
        }
    }

    @Test void retriesOneTransientFailureOffThreadAndBoundsQueue() throws Exception {
        var started = new CountDownLatch(1);
        var release = new CountDownLatch(1);
        var calls = new AtomicInteger();
        server.createContext("/", exchange -> {
            try (exchange) {
                exchange.getRequestBody().readAllBytes();
                if (calls.incrementAndGet() == 1) {
                    started.countDown();
                    try { release.await(5, TimeUnit.SECONDS); }
                    catch (InterruptedException e) { Thread.currentThread().interrupt(); }
                    exchange.sendResponseHeaders(503, -1);
                } else {
                    exchange.sendResponseHeaders(200, -1);
                }
            }
        });
        try (var telemetry = capture()) {
            try {
                telemetry.check().close();
                assertTrue(started.await(4, TimeUnit.SECONDS));
                for (int i = 0; i < 512; i++) telemetry.check().close();
                assertEquals(1, calls.get());
            } finally {
                release.countDown();
            }
        }
        // One original batch and one retry, plus 256 queued spans in batches of 32.
        assertEquals(10, calls.get());
    }

    @Test void persistentFailureStopsAfterTwoAttempts() {
        var calls = new AtomicInteger();
        server.createContext("/", exchange -> {
            try (exchange) {
                calls.incrementAndGet();
                exchange.getRequestBody().readAllBytes();
                exchange.sendResponseHeaders(503, -1);
            }
        });
        try (var telemetry = capture()) { telemetry.check().close(); }
        assertEquals(2, calls.get());
    }

    @ParameterizedTest
    @EnumSource(ClaimsTelemetry.Service.class)
    void retriesOnlyTheSanitizedPayloadAfterCollectorFailure(ClaimsTelemetry.Service service) {
        var attempts = new CopyOnWriteArrayList<byte[]>();
        server.createContext("/", exchange -> {
            try (exchange) {
                attempts.add(exchange.getRequestBody().readAllBytes());
                exchange.sendResponseHeaders(attempts.size() == 1 ? 503 : 200, -1);
            }
        });
        var operation = switch (service) {
            case CUSTOMER -> Operation.MESSAGE;
            case RUNTIME -> Operation.RUNTIME;
            case ADJUSTER -> Operation.REVIEW;
        };
        try (var sdk = ClaimsTelemetry.create(service, ClaimsTelemetry.httpExporter().setEndpoint(endpoint).build());
             var request = sdk.request(operation)) {
            request.http(200);
            Span.current().updateName("CANARY-name")
                    .setAttribute("claims.submission", "CANARY-reference")
                    .setAttribute("langfuse.observation.input", "CANARY-request")
                    .setAttribute("langfuse.observation.output", "CANARY-response")
                    .setAttribute("langfuse.trace.metadata.customer", "CANARY-owner")
                    .recordException(new IllegalArgumentException("CANARY-exception"));
        }
        assertEquals(2, attempts.size());
        for (var request : attempts) {
            var wire = new String(request, StandardCharsets.ISO_8859_1);
            assertFalse(wire.contains("CANARY"));
            assertTrue(wire.contains(operation.name));
            assertTrue(wire.contains("langfuse.trace.metadata.implementation"));
        }
        // A mismatch must never cause a test runner to dump the bytes.
        assertTrue(Arrays.equals(attempts.getFirst(), attempts.getLast()));
    }

    @Test void propagatesOnlyTraceparentAndRestoresCallingThread() {
        try (var telemetry = ClaimsTelemetry.create(RUNTIME, io.opentelemetry.sdk.trace.export.SpanExporter.noop());
             var outer = telemetry.check()) {
            var context = Span.current().getSpanContext();
            var request = HttpRequest.newBuilder(URI.create(endpoint));
            TraceHeaders.inject(request);
            var headers = request.build().headers();
            assertEquals(1, headers.map().size());
            try (var remote = TraceHeaders.receive(headers.firstValue("traceparent").orElseThrow())) {
                var parent = Span.current().getSpanContext();
                assertTrue(parent.isRemote());
                assertEquals(context.getTraceId(), parent.getTraceId());
                assertEquals(context.getSpanId(), parent.getSpanId());
            }
            try (var malformed = TraceHeaders.receive("x".repeat(55))) {
                assertFalse(Span.current().getSpanContext().isValid());
            }
            assertEquals(context, Span.current().getSpanContext());
        }
    }

    @Test void disabledCreatesNoSpan() {
        try (var telemetry = ClaimsTelemetry.disabled(); var scope = telemetry.check()) {
            assertFalse(telemetry.enabled());
            try (var request = telemetry.request(Operation.MESSAGE); var child = ClaimSpan.child(Operation.INTAKE)) {
                assertFalse(request.active());
                assertFalse(child.active());
                assertEquals(42, ClaimSpan.observe(Operation.IDENTIFY, () -> 42));
            }
            assertFalse(Span.current().getSpanContext().isValid());
        }
    }
}
