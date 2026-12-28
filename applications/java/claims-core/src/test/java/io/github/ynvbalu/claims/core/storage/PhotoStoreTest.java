package io.github.ynvbalu.claims.core.storage;

import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import software.amazon.awssdk.auth.credentials.AnonymousCredentialsProvider;
import software.amazon.awssdk.core.checksums.RequestChecksumCalculation;
import software.amazon.awssdk.http.urlconnection.UrlConnectionHttpClient;
import software.amazon.awssdk.regions.Region;
import software.amazon.awssdk.services.s3.S3Client;

import java.io.FileNotFoundException;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.URI;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.*;

class PhotoStoreTest {
    private static final byte[] DATA = {0, 42, -1, 10};
    private static final String TYPE = "image/webp";

    private static void rejectInvalid(PhotoStore store, String reference) {
        assertThrows(IllegalArgumentException.class, () -> store.load("other", reference, TYPE));
        assertThrows(IllegalArgumentException.class, () -> store.load("session", reference, "image/png"));
        assertThrows(IllegalArgumentException.class, () -> store.save("session", "a", DATA, "text/html"));
        for (String invalid : List.of("..", "../outside", "sub/dir", "%2e%2e", "a?b", "")) {
            assertThrows(IllegalArgumentException.class, () -> store.save(invalid, "front", DATA, TYPE));
            assertThrows(IllegalArgumentException.class, () -> store.save("session", invalid, DATA, TYPE));
            assertThrows(IllegalArgumentException.class,
                    () -> store.load("session", reference.replace("front.webp", invalid + ".webp"), TYPE));
        }
    }

    @Test
    void localPhotosAreScopedAndSurviveReopening(@TempDir Path root) throws IOException {
        var store = new LocalPhotoStore(root);
        String ref = store.save("session", "front", DATA, TYPE);
        assertEquals(root.toRealPath().resolve("photos/session/front.webp"), Path.of(ref));
        assertArrayEquals(DATA, new LocalPhotoStore(root).load("session", ref, TYPE));
        rejectInvalid(store, ref);
        store.save("session", "front", new byte[]{7}, TYPE);
        assertArrayEquals(new byte[]{7}, store.load("session", ref, TYPE));
        assertThrows(IOException.class, () -> store.load("session", ref.replace("front", "missing"), TYPE));
    }

    @Test
    void cannotReadOrOverwriteThroughLinks(@TempDir Path root) throws IOException {
        var store = new LocalPhotoStore(root.resolve("store"));
        var outside = Files.write(root.resolve("outside.webp"), DATA);
        var photos = root.toRealPath().resolve("store/photos");
        Files.createSymbolicLink(photos.resolve("linked"), root);
        assertThrows(IllegalArgumentException.class, () -> store.save("linked", "outside", DATA, TYPE));
        var file = Files.createSymbolicLink(Files.createDirectory(photos.resolve("session")).resolve("front.webp"), outside);
        assertThrows(IllegalArgumentException.class, () -> store.load("session", file.toString(), TYPE));
        assertThrows(IllegalArgumentException.class, () -> store.save("session", "front", new byte[]{1}, TYPE));
        assertArrayEquals(DATA, Files.readAllBytes(outside));
    }

    @Test
    void sdkUsesOnlyTheConfiguredBucketAndSession() throws IOException {
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        Map<String, byte[]> objects = new ConcurrentHashMap<>();
        Map<String, String> types = new ConcurrentHashMap<>();
        var requests = new AtomicInteger();
        server.createContext("/", exchange -> {
            try (exchange) {
                requests.incrementAndGet();
                String path = exchange.getRequestURI().getPath();
                if (exchange.getRequestMethod().equals("PUT")) {
                    objects.put(path, exchange.getRequestBody().readAllBytes());
                    types.put(path, exchange.getRequestHeaders().getFirst("Content-Type"));
                    exchange.sendResponseHeaders(200, -1);
                } else if (objects.containsKey(path)) {
                    byte[] data = objects.get(path);
                    exchange.getResponseHeaders().set("Content-Type", types.get(path));
                    exchange.sendResponseHeaders(200, data.length);
                    exchange.getResponseBody().write(data);
                } else {
                    exchange.getResponseHeaders().set("Content-Type", "application/xml");
                    byte[] error = "<Error><Code>NoSuchKey</Code></Error>".getBytes(java.nio.charset.StandardCharsets.UTF_8);
                    exchange.sendResponseHeaders(404, error.length);
                    exchange.getResponseBody().write(error);
                }
            }
        });
        server.start();
        try (var client = S3Client.builder()
                .endpointOverride(URI.create("http://127.0.0.1:" + server.getAddress().getPort()))
                .forcePathStyle(true).region(Region.US_EAST_1)
                .credentialsProvider(AnonymousCredentialsProvider.create())
                .httpClientBuilder(UrlConnectionHttpClient.builder())
                .requestChecksumCalculation(RequestChecksumCalculation.WHEN_REQUIRED).build()) {
            var store = new S3PhotoStore(client, "demo-bucket", "/test/run/");
            String ref = store.save("session", "front", DATA, TYPE);
            String key = "/demo-bucket/test/run/photos/session/front.webp";
            assertEquals("s3:/" + key, ref);
            assertEquals(TYPE, types.get(key));
            assertArrayEquals(DATA, objects.get(key));
            assertArrayEquals(DATA, store.load("session", ref, TYPE));
            assertThrows(FileNotFoundException.class, () -> store.load("session", ref.replace("front", "missing"), TYPE));
            int before = requests.get();
            rejectInvalid(store, ref);
            assertThrows(IllegalArgumentException.class, () -> store.load("session", ref.replace("demo-bucket", "other"), TYPE));
            assertThrows(IllegalArgumentException.class, () -> store.load("session", ref.replace("test/run", "test/other"), TYPE));
            assertEquals(before, requests.get());
        } finally {
            server.stop(0);
        }
    }
}
