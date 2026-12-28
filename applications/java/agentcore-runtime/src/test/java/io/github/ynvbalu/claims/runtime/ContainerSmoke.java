package io.github.ynvbalu.claims.runtime;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.google.adk.models.*;
import com.google.genai.types.Content;
import com.google.genai.types.Part;
import io.github.ynvbalu.claims.agents.ClaimsWorkflow;
import io.github.ynvbalu.claims.agents.PolicyTools;
import io.github.ynvbalu.claims.core.storage.DocumentStore.Key;
import io.github.ynvbalu.claims.core.storage.LocalPhotoStore;
import io.github.ynvbalu.claims.core.storage.SqliteStore;
import io.reactivex.rxjava3.core.Flowable;
import org.springframework.boot.builder.SpringApplicationBuilder;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Primary;

import java.io.IOException;
import java.net.URI;
import java.net.http.*;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.*;
import java.util.concurrent.atomic.AtomicInteger;

/** Copied into disposable test containers only. Never included in the executable JAR. */
public final class ContainerSmoke {
    private static final Path DATA = Path.of("/data");
    private static final String CLAIM = "CLM-A1234567";
    private static final String OWNER = "synthetic";
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final HttpClient HTTP = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(2)).build();
    private static final AtomicInteger CALLS = new AtomicInteger();
    private static final AtomicInteger PHOTOS = new AtomicInteger();

    static class Offline {
        @Bean @Primary
        DurableTurns offlineTurns() throws IOException {
            var model = new BaseLlm("offline") {
                @Override
                public Flowable<LlmResponse> generateContent(LlmRequest request, boolean stream) {
                    int call = CALLS.incrementAndGet();
                    for (var part : request.contents().getFirst().parts().orElseThrow()) {
                        part.fileData().ifPresent(file -> {
                            check(call == 2 && file.mimeType().orElseThrow().equals("image/webp"), "image route");
                            String ref = file.fileUri().orElseThrow();
                            check(ref.endsWith("/" + PHOTOS.getAndIncrement() + ".webp"), "photo order");
                            check(RuntimeApplication.read(DATA, ref).length > 0, "WebP decoding");
                        });
                    }
                    return Flowable.just(LlmResponse.builder()
                            .content(Content.fromParts(Part.fromText("Synthetic summary " + call))).build());
                }

                @Override
                public BaseLlmConnection connect(LlmRequest request) {
                    throw new UnsupportedOperationException();
                }
            };
            return new DurableTurns(new DocumentSessions(new SqliteStore(DATA), java.time.Clock.systemUTC()),
                    new ClaimsWorkflow(model, model, number -> "POL-A1234567".equals(number)
                            ? Optional.of(new PolicyTools.Policy(true, Set.of("collision"), 5000)) : Optional.empty()));
        }
    }

    private static void check(boolean ok, String step) {
        if (!ok) throw new IllegalStateException(step);
    }

    private static void health() throws Exception {
        var ping = HttpRequest.newBuilder(URI.create("http://127.0.0.1:8080/ping"))
                .timeout(Duration.ofSeconds(3)).GET().build();
        for (int i = 0; i < 60; i++) {
            try {
                var response = HTTP.send(ping, HttpResponse.BodyHandlers.ofString());
                check(response.statusCode() == 200 && "Healthy".equals(JSON.readTree(response.body())
                        .path("status").asText()), "health");
                return;
            } catch (java.net.ConnectException e) {
                Thread.sleep(500);
            }
        }
        throw new IllegalStateException("Runtime startup timeout");
    }

    private static JsonNode invoke(String id, boolean first) throws Exception {
        var images = new ArrayList<List<String>>();
        for (int i = 0; first && i < 3; i++) {
            images.add(List.of("s3://local-demo/photos/" + id + "/" + i + ".webp", "image/webp"));
        }
        var body = JSON.writeValueAsString(Map.of("user_id", OWNER, "session_id", id,
                "turn_id", new UUID(0, first ? 1 : 2), "images", images,
                "text", first ? "POL-A1234567" : "Collision at a junction"));
        var request = HttpRequest.newBuilder(URI.create("http://127.0.0.1:8080/invocations"))
                .header("Content-Type", "application/json").header(RuntimeController.SESSION_HEADER, id)
                .timeout(Duration.ofSeconds(30)).POST(HttpRequest.BodyPublishers.ofString(body)).build();
        var response = HTTP.send(request, HttpResponse.BodyHandlers.ofString());
        check(response.statusCode() == 200, "invocation HTTP " + response.statusCode());
        var message = JSON.readTree(response.body());
        check(!message.required("rate_limited").asBoolean() && !message.required("reply_text").asText().isBlank(),
                "invocation response");
        return message;
    }

    // Test the packaged native JDBC driver and photo store independently of the workflow.
    private static void storage(String phase) throws IOException {
        var directory = DATA.resolve("storage-check");
        var documents = new SqliteStore(directory);
        var photos = new LocalPhotoStore(directory);
        var key = new Key("evidence", "first");
        if (phase.equals("start")) {
            String ref = photos.save("fixture", "first", Files.readAllBytes(Path.of("/smoke/0.webp")), "image/webp");
            String json = JSON.writeValueAsString(Map.of("ref", ref));
            documents.atomic(tx -> {
                tx.putIfRevision(key, 0, json);
                return null;
            });
        } else {
            var row = documents.read(key).orElseThrow();
            byte[] bytes = photos.load("fixture", row.fields().required("ref").asText(), "image/webp");
            check(row.revision() == 1 && Arrays.equals(bytes, Files.readAllBytes(Path.of("/smoke/0.webp"))),
                    "SQLite and photo recovery");
        }
    }

    public static void main(String[] args) throws Exception {
        check("aarch64".equals(System.getProperty("os.arch")), "ARM64 JVM");
        check(System.getenv("MISTRAL_API_KEY") == null, "unexpected key");
        storage(args[0]);
        Path identity = DATA.resolve("session-id");
        if (args[0].equals("resume")) {
            try (var app = new SpringApplicationBuilder(RuntimeApplication.class, Offline.class).run()) {
                health();
                String id = Files.readString(identity);
                var completed = invoke(id, false);
                check(CLAIM.equals(completed.path("claim_id").asText())
                        && "pending_review".equals(completed.at("/outcome/status").asText()), "claim recovery");
                check(CALLS.get() == 4 && PHOTOS.get() == 3, "four roles and three photos");
                Files.writeString(DATA.resolve("reply.json"), completed.toString());
            }
        } else {
            health();
            if (args[0].equals("start")) {
                var turns = new DurableTurns(new DocumentSessions(new SqliteStore(DATA), java.time.Clock.systemUTC()), null);
                String id = turns.open(OWNER, CLAIM).toString();
                Files.writeString(identity, id);
                Path photos = Files.createDirectories(DATA.resolve("photos").resolve(id));
                for (int i = 0; i < 3; i++) {
                    String name = i + ".webp";
                    Files.copy(Path.of("/smoke", name), photos.resolve(name));
                }
                check(invoke(id, true).required("outcome").isNull(), "waiting for incident");
            } else {
                String id = Files.readString(identity);
                check(invoke(id, false).equals(JSON.readTree(DATA.resolve("reply.json").toFile())), "exact replay");
                check(invoke(id, true).required("outcome").isNull(), "earlier turn replay");
            }
        }
        System.out.println("ARM64 smoke passed " + args[0]);
    }
}
