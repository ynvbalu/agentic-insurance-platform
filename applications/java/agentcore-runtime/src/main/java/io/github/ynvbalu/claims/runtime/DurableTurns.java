package io.github.ynvbalu.claims.runtime;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.github.ynvbalu.claims.agents.ClaimsWorkflow;
import io.github.ynvbalu.claims.observability.ClaimSpan;
import io.github.ynvbalu.claims.agents.ClaimsWorkflow.*;

import java.io.IOException;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.*;

/** The caller supplies the authenticated owner and a workflow scoped to that owner. */
public final class DurableTurns {
    static final int FORMAT = 2;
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

    /** Per-turn audit entries contain references only. Final adjuster decisions live in claims_log. */
    public record Event(int version, UUID turnId, String text, List<String> evidence,
                        String state, Map<String, Object> outcome, String recordedAt) {
        public Event {
            evidence = List.copyOf(evidence);
            outcome = Map.copyOf(outcome);
        }
    }

    public record Checkpoint(int format, UUID id, String owner, Claim claim, String sessionJson,
                             UUID lastTurn, Map<UUID, Receipt> receipts, List<Event> events) {
        public Checkpoint {
            receipts = Map.copyOf(receipts);
            events = List.copyOf(events);
        }

        void verify() {
            if (format != FORMAT || events.stream().anyMatch(event -> event.version != 1)) {
                throw new IllegalStateException("Unsupported checkpoint version");
            }
            var turns = new HashSet<UUID>();
            var photos = new LinkedHashSet<String>();
            for (var event : events) {
                var receipt = receipts.get(event.turnId);
                if (!turns.add(event.turnId) || receipt == null
                        || !(receipt.completed == null ? "waiting" : "completed").equals(event.state)) {
                    throw new IllegalStateException("Invalid event history");
                }
                photos.addAll(event.evidence);
            }
            if (events.size() != receipts.size() || !List.copyOf(photos).equals(claim.evidence())
                    || !Objects.equals(lastTurn, events.isEmpty() ? null : events.getLast().turnId)
                    || events.isEmpty() != (sessionJson == null)) {
                throw new IllegalStateException("Invalid checkpoint");
            }
        }
    }

    private final Store store;
    private final ClaimsWorkflow workflow;

    public DurableTurns(Store store, ClaimsWorkflow workflow) {
        this.store = store;
        this.workflow = workflow;
    }

    Map<String, Object> customerOutcome(String owner, String claimId) {
        return workflow.customerOutcome(owner, claimId);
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
            return initial(id, owner, claimId);
        });
        return id;
    }

    static Checkpoint initial(UUID id, String owner, String claimId) {
        return new Checkpoint(FORMAT, id, owner, new Claim(claimId, null, null, null, List.of()),
                null, null, Map.of(), List.of());
    }

    public Result submit(String owner, UUID id, Turn turn) throws IOException {
        return submit(owner, id, turn, fingerprint(turn), true, Objects.toString(turn.description(), ""));
    }

    // The Python wire format carries no revision. Commit against the current locked revision
    // and fingerprint the entire validated message before extracting intake fields.
    Result submitMessage(String owner, UUID id, Turn turn, String text, String root) throws IOException {
        return submit(owner, id, turn, fingerprint(List.of(text, root, turn.evidence())), false, text);
    }

    private Result submit(String owner, UUID id, Turn turn, String fingerprint, boolean checkRevision, String text)
            throws IOException {
        var saved = store.update(id, current -> {
            if (current == null || !id.equals(current.id()) || !current.owner().equals(owner)) {
                throw new SecurityException("Session not found");
            }
            current.verify();
            var prior = current.receipts().get(turn.turnId());
            if (prior != null) {
                if (!prior.fingerprint().equals(fingerprint)) {
                    throw new Conflict("Turn ID already used");
                }
                ClaimSpan.current().retry(ClaimSpan.Retry.RECEIPT_REPLAY);
                return current;
            }
            if (checkRevision && turn.expectedRevision() != current.receipts().size()) {
                throw new IllegalStateException("Stale revision");
            }
            if (current.claim().evidence().size() + turn.evidence().size() > 6) {
                throw new TooManyPhotos();
            }
            Waiting pending = null;
            if (!current.receipts().isEmpty()) {
                pending = current.receipts().get(current.lastTurn()).waiting();
                if (pending == null) {
                    throw new Conflict("Claim already submitted");
                }
            }
            var claim = merge(current.claim(), turn, !checkRevision);
            var next = workflow.turn(owner, id.toString(), claim, current.sessionJson(), pending, turn.turnId());
            var receipts = new HashMap<>(current.receipts());
            receipts.put(turn.turnId(), new Receipt(fingerprint,
                    next.result() instanceof Waiting w ? w : null,
                    next.result() instanceof Completed c ? c : null));
            var events = new ArrayList<>(current.events());
            boolean done = next.result() instanceof Completed;
            events.add(new Event(1, turn.turnId(), text, turn.evidence(), done ? "completed" : "waiting",
                    done ? customerOutcome(owner, claim.claimId()) : Map.of(), java.time.Instant.now().toString()));
            return new Checkpoint(FORMAT, id, owner, claim, next.sessionJson(), turn.turnId(), receipts, events);
        });
        return saved.receipts().get(turn.turnId()).result();
    }

    static final class Conflict extends IllegalStateException {
        Conflict(String message) {
            super(message);
        }
    }

    static final class TooManyPhotos extends IllegalArgumentException {}

    private static Claim merge(Claim claim, Turn turn, boolean conversational) {
        String description = field(turn.description(), claim.description());
        if (conversational && claim.description() != null && turn.description() != null && !turn.description().isBlank()) {
            description = claim.description() + "\n" + turn.description();
        }
        var refs = new LinkedHashSet<>(claim.evidence());
        refs.addAll(turn.evidence());
        return new Claim(claim.claimId(), field(turn.policyNumber(), claim.policyNumber()),
                field(turn.incidentType(), claim.incidentType()), description,
                List.copyOf(refs));
    }

    private static String field(String update, String previous) {
        return update == null || update.isBlank() ? previous : update;
    }

    private static String fingerprint(Object turn) throws IOException {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(JSON.writeValueAsBytes(turn)));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }
}
