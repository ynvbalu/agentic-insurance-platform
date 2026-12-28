package io.github.ynvbalu.claims.runtime;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.github.ynvbalu.claims.core.storage.DocumentStore;

import java.io.IOException;
import java.time.Clock;
import java.util.UUID;

import static io.github.ynvbalu.claims.core.storage.DocumentStore.Key;

/** Commit by revision under a renewable-on-next-request lease. Never run a model in a DB callback. */
final class DocumentSessions implements DurableTurns.Store {
    private static final ObjectMapper JSON = new ObjectMapper();
    private final DocumentStore store;
    private final Clock clock;

    DocumentSessions(DocumentStore store, Clock clock) {
        this.store = store;
        this.clock = clock;
    }

    @Override
    public DurableTurns.Checkpoint update(UUID id, DurableTurns.Change change) throws IOException {
        var key = new Key("java_sessions", id.toString());
        var clientKey = new Key("client_sessions", id.toString());
        var leaseKey = new Key("java_session_locks", id.toString());
        String token = UUID.randomUUID().toString();
        var prior = store.atomic(tx -> {
            var lease = tx.read(leaseKey);
            if (lease.isPresent() && lease.get().fields().required("until").longValue() > clock.millis()) {
                throw new DurableTurns.Conflict("Session busy");
            }
            // The ADK turn deadline is 240 seconds. A crashed worker cannot hold the lease forever.
            tx.put(leaseKey, JSON.createObjectNode().put("token", token)
                    .put("until", clock.millis() + 300_000L).toString());
            return tx.read(key);
        });
        try {
            var current = prior.isPresent() ? SessionFiles.decode(prior.get().json()) : null;
            if (current == null) {
                var initial = store.read(clientKey);
                if (initial.isPresent()) {
                    var row = initial.get().fields();
                    if (!row.required("transcript").isEmpty() || row.required("photo_count").intValue() != 0
                            || !row.required("claim_id").isNull()) {
                        throw new IllegalStateException("Missing private checkpoint");
                    }
                    String claim = "CLM-" + id.toString().replace("-", "").substring(0, 16)
                            .toUpperCase(java.util.Locale.ROOT);
                    current = DurableTurns.initial(id, row.required("user_id").textValue(), claim);
                }
            }
            var next = change.apply(current);
            if (next != current) {
                next.verify();
                String snapshot = JSON.writeValueAsString(next);
                store.atomic(tx -> {
                    if (!owns(tx, leaseKey, token)) throw new DurableTurns.Conflict("Session lease expired");
                    if (!next.events().isEmpty()) publish(tx, clientKey, next);
                    tx.putIfRevision(key, prior.map(DocumentStore.Document::revision).orElse(0L), snapshot);
                    tx.put(leaseKey, "{\"until\":0}");
                    return null;
                });
            }
            return next;
        } finally {
            store.atomic(tx -> {
                if (owns(tx, leaseKey, token)) tx.put(leaseKey, "{\"until\":0}");
                return null;
            });
        }
    }

    private static void publish(DocumentStore.Transaction tx, Key key, DurableTurns.Checkpoint next) {
        tx.read(key).ifPresent(document -> {
            var state = document.fields();
            if (!next.owner().equals(state.required("user_id").textValue())) throw new SecurityException();
            var event = next.events().getLast();
            var receipt = next.receipts().get(next.lastTurn());
            var transcript = state.withArrayProperty("transcript");
            if (!event.turnId().equals(next.id())) {
                transcript.addObject().put("role", "customer").put("text", event.text())
                        .put("photo_count", event.evidence().size());
            }
            String request = receipt.waiting() == null ? null : receipt.waiting().requestId();
            transcript.addObject().put("role", "assistant").put("text", RuntimeController.reply(request, event.outcome()));
            state.withObjectProperty("turns").put(event.turnId().toString(), true);
            state.put("photo_count", next.claim().evidence().size());
            if (next.claim().policyNumber() != null) state.put("policy_number", next.claim().policyNumber());
            if (receipt.completed() != null) {
                state.put("claim_id", next.claim().claimId());
                state.set("outcome", JSON.valueToTree(event.outcome()));
            }
            tx.put(key, state.toString());
        });
    }

    private static boolean owns(DocumentStore.Transaction tx, Key key, String token) {
        return tx.read(key).map(row -> token.equals(row.fields().path("token").textValue())).orElse(false);
    }
}
