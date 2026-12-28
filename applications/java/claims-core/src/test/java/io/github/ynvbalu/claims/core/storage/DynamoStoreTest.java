package io.github.ynvbalu.claims.core.storage;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.github.ynvbalu.claims.core.storage.DocumentStore.Key;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import software.amazon.awssdk.auth.credentials.AnonymousCredentialsProvider;
import software.amazon.awssdk.http.*;
import software.amazon.awssdk.regions.Region;
import software.amazon.awssdk.services.dynamodb.DynamoDbClient;
import software.amazon.awssdk.services.dynamodb.model.TransactionCanceledException;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.net.URI;
import java.util.*;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.*;

class DynamoStoreTest {
    private static final Key POLICY = new Key("policies", "demo");
    private static final Key CLAIM = new Key("claims", "demo");
    private static final Key LOG = new Key("claims_log", "demo");

    // The real SDK marshals and unmarshals each operation. This transport opens no sockets.
    private final LocalTable table = new LocalTable();
    private final DynamoDbClient client = DynamoDbClient.builder()
            .credentialsProvider(AnonymousCredentialsProvider.create()).region(Region.US_EAST_1)
            .endpointOverride(URI.create("http://127.0.0.1")).httpClient(table).build();
    private final DynamoStore store = new DynamoStore(client, "synthetic");

    @AfterEach
    void close() {
        client.close();
    }

    @Test
    void insertsUpdatesAndRejectsStaleRevisions() {
        assertTrue(store.read(CLAIM).isEmpty());
        store.atomic(tx -> {
            tx.putIfRevision(CLAIM, 0, "{}");
            assertTrue(tx.read(CLAIM).isPresent());
            tx.put(LOG, "{}");
            return null;
        });
        assertEquals(1, table.commits);
        assertEquals(1, store.read(CLAIM).orElseThrow().revision());
        store.atomic(tx -> {
            tx.putIfRevision(CLAIM, 1, "{\"updated\":true}");
            return null;
        });
        assertThrows(DocumentStore.Conflict.class, () -> store.atomic(tx -> {
            tx.put(LOG, "{\"changed\":true}");
            tx.putIfRevision(CLAIM, 1, "{}");
            return null;
        }));
        assertEquals(2, table.commits);
        assertEquals(2, store.read(CLAIM).orElseThrow().revision());
        assertEquals("{}", store.read(LOG).orElseThrow().json());
    }

    @Test
    void changedReadOnlyKeysForceFreshEvaluationIncludingMissingKeys() {
        var callbacks = new AtomicInteger();
        var result = store.atomic(tx -> {
            boolean exists = tx.read(POLICY).isPresent();
            int attempt = callbacks.incrementAndGet();
            if (attempt < 3) {
                // A competing writer first creates, then modifies the read-only policy.
                store.atomic(other -> {
                    other.put(POLICY, "{}");
                    return null;
                });
            }
            tx.put(CLAIM, "{}");
            return exists;
        });
        assertTrue(result);
        assertEquals(3, callbacks.get());
        assertEquals(1, store.read(CLAIM).orElseThrow().revision());
    }

    @Test
    void transactionCancellationCannotPartiallyPublishAndRetriesAreBounded() {
        table.reject = "ValidationError";
        assertThrows(TransactionCanceledException.class, this::writePair);
        assertEquals(1, table.commits);
        assertTrue(store.read(CLAIM).isEmpty());
        assertTrue(store.read(LOG).isEmpty());
        table.reject = "TransactionConflict";
        assertThrows(TransactionCanceledException.class, this::writePair);
        assertEquals(7, table.commits);
        assertTrue(table.rows.isEmpty());
    }

    private void writePair() {
        store.atomic(tx -> {
            tx.put(CLAIM, "{}");
            tx.put(LOG, "{}");
            return null;
        });
    }

    @Test
    void followsPaginationAndReadsOnlyTheRequestedCollection() {
        store.atomic(tx -> {
            tx.put(new Key("claims", "second"), "{}");
            tx.put(CLAIM, "{}");
            tx.put(LOG, "{}");
            return null;
        });
        assertEquals(List.of("demo", "second"), store.list("claims").stream().map(d -> d.key().id()).toList());
        assertEquals(2, table.queries);
    }

    private static final class LocalTable implements SdkHttpClient {
        private static final ObjectMapper JSON = new ObjectMapper();
        private final Map<Key, JsonNode> rows = new HashMap<>();
        private String reject;
        private int commits;
        private int queries;

        @Override public void close() {}

        @Override
        public ExecutableHttpRequest prepareRequest(HttpExecuteRequest request) {
            return new ExecutableHttpRequest() {
                @Override public void abort() {}

                @Override
                public HttpExecuteResponse call() throws IOException {
                    var target = request.httpRequest().firstMatchingHeader("X-Amz-Target").orElseThrow();
                    try (var input = request.contentStreamProvider().orElseThrow().newStream()) {
                        var body = JSON.readTree(input);
                        if (target.endsWith(".TransactWriteItems")) return write(body.required("TransactItems"));
                        assertEquals("synthetic", body.required("TableName").asText());
                        assertTrue(body.required("ConsistentRead").asBoolean());
                        if (target.endsWith(".Query")) return query(body);
                        assertTrue(target.endsWith(".GetItem"));
                        var row = rows.get(key(body.required("Key")));
                        return response(200, row == null ? Map.of() : Map.of("Item", row));
                    }
                }
            };
        }

        private Key key(JsonNode item) {
            return new Key(item.at("/collection/S").textValue(), item.at("/id/S").textValue());
        }

        private HttpExecuteResponse write(JsonNode actions) throws IOException {
            commits++;
            var pending = new HashMap<Key, JsonNode>();
            for (var action : actions) {
                boolean put = action.has("Put");
                var op = action.required(put ? "Put" : "ConditionCheck");
                assertEquals("synthetic", op.required("TableName").asText());
                var item = op.required(put ? "Item" : "Key");
                var key = key(item);
                var original = rows.get(key);
                long revision = original == null ? 0 : original.at("/revision/N").asLong();
                boolean passes = switch (op.required("ConditionExpression").asText()) {
                    case "attribute_not_exists(#id)" -> original == null
                            && op.at("/ExpressionAttributeNames/#id").asText().equals("id");
                    case "#revision = :rev" -> original != null
                            && op.at("/ExpressionAttributeNames/#revision").asText().equals("revision")
                            && op.at("/ExpressionAttributeValues/:rev/N").asLong() == revision;
                    default -> throw new AssertionError("Unexpected condition");
                };
                if (!passes || reject != null) {
                    return response(400, Map.of("__type", "TransactionCanceledException", "CancellationReasons",
                            List.of(Map.of("Code", reject == null ? "ConditionalCheckFailed" : reject))));
                }
                if (put) {
                    assertEquals(revision + 1, item.at("/revision/N").asLong());
                    assertNull(pending.put(key, item));
                }
            }
            rows.putAll(pending);
            return response(200, Map.of());
        }

        private HttpExecuteResponse query(JsonNode query) throws IOException {
            queries++;
            var collection = query.at("/ExpressionAttributeValues/:c/S").asText();
            var after = query.at("/ExclusiveStartKey/id/S").asText("");
            var matches = rows.keySet().stream().filter(k -> k.collection().equals(collection))
                    .filter(k -> k.id().compareTo(after) > 0).sorted(Comparator.comparing(Key::id)).toList();
            var page = JSON.createObjectNode();
            if (!matches.isEmpty()) page.putArray("Items").add(rows.get(matches.getFirst()));
            if (matches.size() > 1) {
                var cursor = page.putObject("LastEvaluatedKey");
                cursor.putObject("collection").put("S", collection);
                cursor.putObject("id").put("S", matches.getFirst().id());
            }
            return response(200, page);
        }

        private HttpExecuteResponse response(int status, Object data) throws IOException {
            var payload = new ByteArrayInputStream(JSON.writeValueAsBytes(data));
            var headers = SdkHttpResponse.builder().statusCode(status)
                    .putHeader("Content-Type", "application/x-amz-json-1.0").build();
            return HttpExecuteResponse.builder().response(headers).responseBody(AbortableInputStream.create(payload)).build();
        }
    }
}
