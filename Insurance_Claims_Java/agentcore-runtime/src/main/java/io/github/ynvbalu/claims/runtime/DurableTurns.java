package io.github.ynvbalu.claims.runtime;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.github.ynvbalu.claims.agents.ClaimsWorkflow;
import io.github.ynvbalu.claims.agents.ClaimsWorkflow.*;

import java.io.IOException;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.*;

/** The caller supplies the authenticated owner and a workflow scoped to that owner. */
public final class DurableTurns {
    private static final int FORMAT = 1;
    private static final ObjectMapper JSON = new ObjectMapper();

    public interface Store {
        /** Run the change exclusively and publish the returned checkpoint atomically. */
        Checkpoint update(UUID id, Change change) throws IOException;
    }

    public interface Change {
        Checkpoint apply(Checkpoint current);
    }

    public record Turn(UUID turnId, int expectedRevision, String policyNumber, String incidentType,
                       String description, List<String> evidence) {
        public Turn {
            Objects.requireNonNull(turnId);
            evidence = List.copyOf(evidence);
            if (expectedRevision < 0 || evidence.stream().anyMatch(ref ->
                    !ref.matches("evidence://[a-zA-Z0-9_./-]{1,256}") || ref.contains(".."))) {
                throw new IllegalArgumentException("Invalid revision or evidence reference");
            }
        }
    }

    public record Receipt(String fingerprint, Waiting waiting, Completed completed) {
        public Receipt {
            if ((waiting == null) == (completed == null)) {
                throw new IllegalArgumentException("Invalid receipt");
            }
        }

        Result result() {
            return waiting == null ? completed : waiting;
        }
    }

    public record Checkpoint(int format, UUID id, String owner, Claim claim, String sessionJson,
                             UUID lastTurn, Map<UUID, Receipt> receipts) {
        public Checkpoint {
            receipts = Map.copyOf(receipts);
        }
    }

    private final Store store;
    private final ClaimsWorkflow workflow;

    public DurableTurns(Store store, ClaimsWorkflow workflow) {
        this.store = store;
        this.workflow = workflow;
    }

    public UUID open(String owner, String claimId) throws IOException {
        if (owner.isBlank() || claimId.isBlank()) {
            throw new IllegalArgumentException("Missing session identity");
        }
        var id = UUID.randomUUID();
        store.update(id, current -> {
            if (current != null) {
                throw new IllegalStateException("Existing session");
            }
            return new Checkpoint(FORMAT, id, owner, new Claim(claimId, null, null, null, List.of()),
                    null, null, Map.of());
        });
        return id;
    }

    public Result submit(String owner, UUID id, Turn turn) throws IOException {
        String fingerprint = fingerprint(turn);
        var saved = store.update(id, current -> {
            if (current == null || !id.equals(current.id()) || !current.owner().equals(owner)) {
                throw new SecurityException("Session not found");
            }
            if (current.format() != FORMAT) {
                throw new IllegalStateException("Unsupported checkpoint version");
            }
            var prior = current.receipts().get(turn.turnId());
            if (prior != null) {
                if (!prior.fingerprint().equals(fingerprint)) {
                    throw new IllegalStateException("Turn ID already used");
                }
                return current;
            }
            if (turn.expectedRevision() != current.receipts().size()) {
                throw new IllegalStateException("Stale revision");
            }
            Waiting pending = null;
            if (!current.receipts().isEmpty()) {
                pending = current.receipts().get(current.lastTurn()).waiting();
                if (pending == null) {
                    throw new IllegalStateException("Claim already submitted");
                }
            }
            var claim = merge(current.claim(), turn);
            var next = workflow.turn(owner, id.toString(), claim, current.sessionJson(), pending);
            var receipts = new HashMap<>(current.receipts());
            receipts.put(turn.turnId(), new Receipt(fingerprint,
                    next.result() instanceof Waiting w ? w : null,
                    next.result() instanceof Completed c ? c : null));
            return new Checkpoint(FORMAT, id, owner, claim, next.sessionJson(), turn.turnId(), receipts);
        });
        return saved.receipts().get(turn.turnId()).result();
    }

    private static Claim merge(Claim claim, Turn turn) {
        var refs = new LinkedHashSet<>(claim.evidence());
        refs.addAll(turn.evidence());
        if (refs.size() > 6) {
            throw new IllegalArgumentException("At most six photos");
        }
        return new Claim(claim.claimId(), field(turn.policyNumber(), claim.policyNumber()),
                field(turn.incidentType(), claim.incidentType()), field(turn.description(), claim.description()),
                List.copyOf(refs));
    }

    private static String field(String update, String previous) {
        return update == null || update.isBlank() ? previous : update;
    }

    private static String fingerprint(Turn turn) throws IOException {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(JSON.writeValueAsBytes(turn)));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }
}
