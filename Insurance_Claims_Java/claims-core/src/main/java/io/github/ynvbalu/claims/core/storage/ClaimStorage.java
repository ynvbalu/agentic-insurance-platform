package io.github.ynvbalu.claims.core.storage;

import com.fasterxml.jackson.databind.ObjectMapper;
import software.amazon.awssdk.services.dynamodb.DynamoDbClient;
import software.amazon.awssdk.services.s3.S3Client;

import java.io.IOException;
import java.nio.file.Path;
import java.util.Objects;

/** Both portals and the runtime must see the same store. Never mix local and AWS data. */
public final class ClaimStorage implements AutoCloseable {
    private final DocumentStore documents;
    private final PhotoStore photos;
    private final String root;
    private final Runnable close;

    public static ClaimStorage open(Path directory) throws IOException {
        return open(directory, System.getenv("CLAIMS_AWS_TABLE"), System.getenv("CLAIMS_EVIDENCE_BUCKET"));
    }

    static ClaimStorage open(Path directory, String table, String bucket) throws IOException {
        if (table == null && bucket == null) {
            var documents = new SqliteStore(directory);
            var photos = new LocalPhotoStore(directory);
            try (var input = ClaimStorage.class.getResourceAsStream("/parts_pricing.json")) {
                var prices = new ObjectMapper().readTree(Objects.requireNonNull(input));
                documents.atomic(tx -> {
                    prices.properties().forEach(entry -> {
                        var key = new DocumentStore.Key("parts_pricing", entry.getKey());
                        if (tx.read(key).isEmpty()) tx.put(key, entry.getValue().toString());
                    });
                    return null;
                });
            }
            return new ClaimStorage(documents, photos, directory.toRealPath().resolve("photos") + "/", () -> {});
        }
        if (table == null || table.isBlank() || bucket == null || bucket.isBlank()) {
            throw new IllegalArgumentException("Table and evidence bucket must be set together");
        }
        var db = DynamoDbClient.create();
        try {
            var s3 = S3Client.create();
            try {
                return new ClaimStorage(new DynamoStore(db, table), new S3PhotoStore(s3, bucket, ""),
                        "s3://" + bucket + "/photos/", () -> {
                            try { s3.close(); } finally { db.close(); }
                        });
            } catch (RuntimeException failure) {
                s3.close();
                throw failure;
            }
        } catch (RuntimeException failure) {
            db.close();
            throw failure;
        }
    }

    private ClaimStorage(DocumentStore documents, PhotoStore photos, String root, Runnable close) {
        this.documents = documents;
        this.photos = photos;
        this.root = root;
        this.close = close;
    }

    public DocumentStore documents() { return documents; }
    public PhotoStore photos() { return photos; }

    public String reference(String session, String filename) {
        if (!filename.matches("[A-Za-z0-9_-]{1,200}\\.(jpg|png|webp|heic)")) {
            throw new IllegalArgumentException("Invalid photo filename");
        }
        return root + PhotoKeys.id(session) + "/" + filename;
    }

    @Override
    public void close() { close.run(); }
}
