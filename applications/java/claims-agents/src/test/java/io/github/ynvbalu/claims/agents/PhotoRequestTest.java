package io.github.ynvbalu.claims.agents;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.google.genai.types.Content;
import com.google.genai.types.Part;
import com.sun.net.httpserver.HttpServer;
import dev.langchain4j.model.mistralai.MistralAiChatModel;
import org.junit.jupiter.api.Test;

import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;
import java.util.concurrent.ConcurrentLinkedQueue;

import static io.github.ynvbalu.claims.agents.SamplePhotos.photo;
import static org.junit.jupiter.api.Assertions.*;

class PhotoRequestTest {
    @Test
    void preservesOriginalTurnOrderAndLoadsEachReferenceOnce() throws Exception {
        var photos = SamplePhotos.read();
        var loaded = new ArrayList<String>();
        var request = SamplePhotos.request().toBuilder().contents(List.of(
                Content.fromParts(photo(2)),
                Content.fromParts(Part.fromText("first"), photo(1), photo(0)),
                Content.builder().role("model").parts(Part.fromText("more?")).build(),
                Content.fromParts(photo(1), Part.fromText("last"), photo(2)))).build();
        var copy = PhotoRequest.prepare(request, ref -> {
            loaded.add(ref);
            return photos.get(ref);
        });
        assertEquals(SamplePhotos.REFS, loaded);
        assertEquals(3, copy.contents().size());
        assertEquals("first", copy.contents().getFirst().text());
        assertEquals("model", copy.contents().get(1).role().orElseThrow());
        assertEquals("more?", copy.contents().get(1).text());
        assertEquals("last", copy.contents().getLast().parts().orElseThrow().get(1).text().orElseThrow());
        assertEquals(4, request.contents().size());
    }

    @Test
    void rejectsMissingPhotosAndInlineSessionData() {
        var request = SamplePhotos.request();
        assertThrows(IllegalArgumentException.class, () -> PhotoRequest.prepare(request, ref -> null));
        var inline = request.toBuilder().contents(List.of(
                Content.fromParts(Part.fromBytes(new byte[]{1}, "image/webp")))).build();
        assertThrows(IllegalArgumentException.class, () -> PhotoRequest.prepare(inline, ref -> fail()));
    }

    @Test
    void replaySendsEachOriginalWebpOnceWithoutChangingHistory() throws Exception {
        var photos = SamplePhotos.read();
        var request = SamplePhotos.request();
        var history = request.toJson();
        var bodies = new ConcurrentLinkedQueue<String>();
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/v1/chat/completions", exchange -> {
            try (exchange) {
                bodies.add(new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));
                byte[] reply = """
                        {"id":"stub","model":"mistral-medium-latest","choices":[{"index":0,
                         "finish_reason":"stop","message":{"role":"assistant","content":"OK"}}]}
                        """.getBytes(StandardCharsets.UTF_8);
                exchange.getResponseHeaders().set("Content-Type", "application/json");
                exchange.sendResponseHeaders(200, reply.length);
                exchange.getResponseBody().write(reply);
            }
        });
        server.start();
        try {
            var client = MistralAiChatModel.builder()
                    .baseUrl("http://127.0.0.1:" + server.getAddress().getPort() + "/v1");
            var model = MistralModel.withPhotos("stub-only", photos::get, client);
            assertEquals("mistral-medium-latest", model.model());
            assertEquals(model.model(), request.model().orElseThrow());
            for (int i = 0; i < 2; i++) {
                var reply = model.generateContent(request, false).blockingSingle();
                assertEquals("OK", reply.content().orElseThrow().text());
            }
        } finally {
            server.stop(0);
        }
        assertEquals(2, bodies.size());
        assertTrue(history.equals(request.toJson()), "Session history changed");
        assertFalse(history.contains("inlineData"));
        for (byte[] bytes : photos.values()) {
            assertFalse(history.contains(Base64.getEncoder().encodeToString(bytes)));
        }
        for (String body : bodies) {
            assertFalse(body.contains("evidence://"));
            var payload = new ObjectMapper().readTree(body);
            assertEquals("mistral-medium-latest", payload.path("model").asText());
            assertEquals(0.0, payload.path("temperature").asDouble(Double.NaN));
            var messages = payload.path("messages");
            assertEquals(1, messages.size());
            var parts = messages.at("/0/content");
            assertEquals(4, parts.size());
            assertEquals(SamplePhotos.PROMPT, parts.at("/0/text").asText());
            for (int i = 0; i < 3; i++) {
                var part = parts.get(i + 1);
                assertEquals("image_url", part.path("type").asText());
                String uri = part.path("image_url").asText();
                String prefix = "data:image/webp;base64,";
                assertTrue(uri.startsWith(prefix), "Incorrect WebP media type");
                assertArrayEquals(photos.get(SamplePhotos.REFS.get(i)),
                        Base64.getDecoder().decode(uri.substring(prefix.length())));
            }
        }
    }
}
