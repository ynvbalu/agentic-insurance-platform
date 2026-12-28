package io.github.ynvbalu.claims.core.storage;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.DriverManager;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Map;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

import static io.github.ynvbalu.claims.core.storage.DocumentStore.*;
import static org.junit.jupiter.api.Assertions.*;

class SqliteStoreTest {
    private static final Key CLAIM = new Key("escalations", "demo");
    private static final Key LOG = new Key("claims_log", "demo");
    private static final String PENDING = "{\"status\":\"pending_review\"}";

    @TempDir Path root;

    private SqliteStore pending() throws IOException {
        var store = new SqliteStore(root);
        store.atomic(tx -> {
            tx.putIfRevision(CLAIM, 0, PENDING);
            return null;
        });
        return store;
    }

    @Test
    void reopensOnlyItsOwnDatabaseAndRejectsStaleWrites() throws Exception {
        var python = Files.writeString(root.resolve("claims.sqlite3"), "untouched");
        pending();
        var store = new SqliteStore(root);
        assertEquals(PENDING, store.read(CLAIM).orElseThrow().json());
        assertTrue(new SqliteStore(root.resolve("other data")).read(CLAIM).isEmpty());
        assertEquals("untouched", Files.readString(python));
        store.atomic(tx -> {
            tx.putIfRevision(CLAIM, 1, "{\"status\":\"resolved\"}");
            tx.putIfRevision(LOG, 0, "{\"decision\":\"approve\"}");
            return null;
        });
        for (long stale : List.of(0L, 1L)) {
            assertThrows(Conflict.class, () -> store.atomic(tx -> {
                tx.put(LOG, "{}");
                tx.putIfRevision(CLAIM, stale, PENDING);
                return null;
            }));
        }
        assertEquals(2, store.read(CLAIM).orElseThrow().revision());
        assertEquals("approve", store.read(LOG).orElseThrow().fields().get("decision").asText());
    }

    @Test
    void databaseFailureOnSecondWriteRollsBackFirstWrite() throws Exception {
        var store = pending();
        try (var connection = DriverManager.getConnection("jdbc:sqlite:" + root.resolve("claims-java.sqlite3"));
             var sql = connection.createStatement()) {
            sql.execute("""
                    CREATE TRIGGER reject_log BEFORE INSERT ON documents
                    WHEN NEW.collection = 'claims_log'
                    BEGIN SELECT RAISE(ABORT, 'synthetic log failure'); END
                    """);
        }
        var failure = assertThrows(IllegalStateException.class, () -> store.atomic(tx -> {
            tx.put(CLAIM, "{\"status\":\"resolved\"}");
            tx.put(LOG, "{\"decision\":\"deny\"}");
            return null;
        }));
        assertTrue(failure.getCause().getMessage().contains("synthetic log failure"));
        assertEquals(new Document(CLAIM, 1, PENDING), new SqliteStore(root).read(CLAIM).orElseThrow());
        assertTrue(store.read(LOG).isEmpty());
    }

    @Test
    void malformedDocumentsAndCallbackFailureNeverCommit() throws Exception {
        var store = pending();
        for (String json : List.of("null", "[]", "{}", "{} {}", "{\"a\":1,\"a\":2}", "broken")) {
            assertThrows(IllegalArgumentException.class, () -> store.atomic(tx -> {
                tx.put(CLAIM, "{}");
                tx.put(LOG, json);
                if ("{}".equals(json)) throw new IllegalArgumentException("caller aborted");
                return null;
            }));
        }
        assertEquals(new Document(CLAIM, 1, PENDING), store.read(CLAIM).orElseThrow());
        assertTrue(store.read(LOG).isEmpty());
        assertThrows(IllegalArgumentException.class, () -> new Key(".", "invalid"));
        assertThrows(IllegalArgumentException.class, () -> new Key("claims", "../outside"));
    }

    @Test
    void concurrentReadModifyWriteLosesNoIncrements() throws Exception {
        var one = new SqliteStore(root);
        var two = new SqliteStore(root);
        var tasks = new ArrayList<Future<?>>();
        try (var pool = Executors.newFixedThreadPool(4)) {
            for (int i = 0; i < 30; i++) {
                var store = i % 2 == 0 ? one : two;
                tasks.add(pool.submit(() -> store.atomic(tx -> {
                    int count = tx.read(CLAIM).map(d -> d.fields().get("count").intValue()).orElse(0);
                    tx.put(CLAIM, "{\"count\":" + (count + 1) + "}");
                    return null;
                })));
            }
            for (var task : tasks) task.get(40, TimeUnit.SECONDS);
        }
        assertEquals(new Document(CLAIM, 30, "{\"count\":30}"), one.read(CLAIM).orElseThrow());
    }

    @Test
    void mergesNestedFieldsAndAppendsOnlyNewHistoryEntries() throws Exception {
        var store = new SqliteStore(root);
        var result = store.atomic(tx -> {
            tx.put(CLAIM, "{\"claims\":[{\"id\":1}],\"policy\":{\"limit\":20,\"deductible\":1}}");
            tx.merge(CLAIM, "{\"policy\":{\"limit\":30}}");
            tx.appendUnique(CLAIM, "claims", List.of(Map.of("id", 1), Map.of("id", 2)));
            return tx.read(CLAIM).orElseThrow();
        });
        assertEquals(1, result.revision());
        assertEquals(result, store.read(CLAIM).orElseThrow());
        var fields = result.fields();
        assertEquals(2, fields.get("claims").size());
        assertEquals(30, fields.at("/policy/limit").intValue());
        assertEquals(1, fields.at("/policy/deductible").intValue());
    }

    @Test
    void filtersNestedQueueFieldsBeforeSortingAndLimiting() throws Exception {
        var store = pending();
        store.atomic(tx -> {
            for (String id : List.of("C2", "C1")) {
                tx.put(new Key("escalations", id),
                        "{\"status\":\"pending_review\",\"priority_result\":{\"priority\":\"high\"}}");
            }
            return null;
        });
        var rows = store.query("escalations", d -> "pending_review".equals(d.fields().path("status").asText())
                        && "high".equals(d.fields().at("/priority_result/priority").asText()),
                Comparator.comparing((Document d) -> d.key().id()).reversed(), 1);
        assertEquals(List.of("C2"), rows.stream().map(d -> d.key().id()).toList());
    }
}
