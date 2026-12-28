package io.github.ynvbalu.claims.runtime;

import io.github.ynvbalu.claims.agents.ClaimsWorkflow;
import io.github.ynvbalu.claims.core.storage.DocumentStore.Key;
import io.github.ynvbalu.claims.core.storage.SqliteStore;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.nio.file.Path;
import java.time.Clock;
import java.util.Optional;

import static io.github.ynvbalu.claims.runtime.DurableTurnsTest.*;
import static org.junit.jupiter.api.Assertions.*;

class DocumentSessionsTest {
    @Test
    void persistsOrderedTurnsAndRejectsForeignEventFormats(@TempDir Path root) throws Exception {
        var store = new SqliteStore(root);
        var model = new ClaimsWorkflow(null, null, number -> Optional.empty());
        var worker = new DurableTurns(new DocumentSessions(store, Clock.systemUTC()), model);
        var id = worker.open(OWNER, CLAIM);
        var key = new Key("java_sessions", id.toString());
        var waiting = worker.submit(OWNER, id, FIRST);
        var restart = new DurableTurns(new DocumentSessions(new SqliteStore(root), Clock.systemUTC()), model);
        assertEquals(waiting, restart.submit(OWNER, id, FIRST));
        restart.submit(OWNER, id, SECOND);
        var doc = store.read(key).orElseThrow();
        assertEquals(3, doc.revision());
        var cp = SessionFiles.decode(doc.json());
        assertEquals(REFS, cp.events().getFirst().evidence());
        assertEquals(SECOND.turnId(), cp.events().getLast().turnId());
        assertTrue(cp.events().getLast().outcome().isEmpty());
        var fields = doc.fields();
        ((com.fasterxml.jackson.databind.node.ObjectNode) fields.at("/events/0")).put("version", 99);
        store.atomic(tx -> { tx.put(key, fields.toString()); return null; });
        assertThrows(IllegalStateException.class, () -> restart.submit(OWNER, id, SECOND));
    }

    @Test
    void competingTurnDoesNotEnterWorkflowAndFailureReleasesLease(@TempDir Path root) throws Exception {
        var store = new SqliteStore(root);
        var sessions = new DocumentSessions(store, Clock.systemUTC());
        var worker = new DurableTurns(sessions, new ClaimsWorkflow(null, null, number -> Optional.empty()));
        var id = worker.open(OWNER, CLAIM);
        assertThrows(IllegalArgumentException.class, () -> sessions.update(id, state -> {
            assertThrows(DurableTurns.Conflict.class, () -> worker.submit(OWNER, id, FIRST));
            throw new IllegalArgumentException("failed invocation");
        }));
        assertInstanceOf(ClaimsWorkflow.Waiting.class, worker.submit(OWNER, id, FIRST));
    }
}
