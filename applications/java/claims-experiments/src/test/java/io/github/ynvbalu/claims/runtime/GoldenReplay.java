package io.github.ynvbalu.claims.runtime;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.github.ynvbalu.claims.agents.ClaimsWorkflow;
import io.github.ynvbalu.claims.core.ClaimService;
import io.github.ynvbalu.claims.core.storage.ClaimStorage;
import io.github.ynvbalu.claims.core.storage.DocumentStore;
import io.github.ynvbalu.claims.core.storage.DocumentStore.Key;
import io.github.ynvbalu.claims.customer.OfflineCustomer;
import io.github.ynvbalu.claims.observability.ClaimSpan;
import io.github.ynvbalu.claims.observability.ClaimsTelemetry;
import io.github.ynvbalu.claims.observability.Operation;
import jakarta.servlet.http.Cookie;
import org.springframework.mock.web.MockMultipartFile;
import org.springframework.test.web.servlet.MockMvc;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.time.Clock;
import java.util.*;

import static org.mockito.Mockito.clearInvocations;
import static org.mockito.Mockito.spy;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;

/** One in-process portal and runtime with isolated storage per scenario. */
final class GoldenReplay {
    static final ObjectMapper JSON = new ObjectMapper();
    record Evidence(String owner, String claimRef, ObjectNode observation) {}

    private final Map<String, byte[]> photos;
    private final Map<String, String> names = new HashMap<>();
    private final Map<String, UUID> keys = new HashMap<>();
    private final Cookie cookie = new Cookie("claims_local", UUID.randomUUID().toString());
    private final DocumentStore db;
    private final ScriptedModel model;
    private final ClaimService service;
    private final MockMvc mvc;
    private final UUID session;
    private final String owner;
    private final String claimRef;
    private JsonNode request;

    GoldenReplay(Path root, ClaimStorage storage, Clock clock, ScriptedModel model, Map<String, byte[]> photos)
            throws Exception {
        this.photos = photos;
        this.model = model;
        db = storage.documents();
        service = spy(new ClaimService(db, clock));
        var workflow = ClaimsWorkflow.backedBy(model, model, service, ref -> RuntimeApplication.read(root, ref));
        var turns = new DurableTurns(new DocumentSessions(db, clock), workflow);
        var runtime = new RuntimeController(turns, "s3://local-demo/photos/");
        var wire = new tools.jackson.databind.json.JsonMapper();
        mvc = OfflineCustomer.connect(storage, (id, data) -> {
            request = JSON.readTree(data);
            try (var span = ClaimSpan.child(Operation.RUNTIME)) {
                return runtime.invoke(wire.readTree(data), id.toString());
            }
        });
        for (var photo : photos.entrySet()) names.put(digest(photo.getValue()), photo.getKey());
        owner = "local-" + digest(cookie.getValue().getBytes(StandardCharsets.UTF_8));
        var start = mvc.perform(post("/api/session").cookie(cookie).contentType("application/json").content("{}"))
                .andReturn().getResponse();
        if (start.getStatus() != 200) throw new IllegalStateException("Session setup failed");
        session = UUID.fromString(JSON.readTree(start.getContentAsByteArray()).required("session_id").textValue());
        claimRef = checkpoint().claim().claimId();
    }

    static String digest(byte[] bytes) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));
        } catch (java.security.NoSuchAlgorithmException impossible) {
            throw new IllegalStateException(impossible);
        }
    }

    private DurableTurns.Checkpoint checkpoint() throws IOException {
        return SessionFiles.decode(db.read(new Key("java_sessions", session.toString())).orElseThrow().json());
    }

    private Map<String, String> references(DurableTurns.Checkpoint state) {
        var aliases = new HashMap<String, String>();
        for (var ref : state.claim().evidence()) {
            String hash = ref.substring(ref.lastIndexOf('-') + 1, ref.lastIndexOf('.'));
            aliases.put(ref, Objects.requireNonNull(names.get(hash)));
        }
        return aliases;
    }

    Evidence replay(String id, List<JsonNode> messages) throws Exception {
        var run = JSON.createObjectNode().put("case_id", id);
        var turns = run.putArray("turns");
        for (var message : messages) send(message, turns.addObject());
        var state = checkpoint();
        run.put("owner", state.owner());
        var history = mvc.perform(get("/api/session/{session}/history", session).cookie(cookie))
                .andReturn().getResponse();
        if (history.getStatus() != 200) throw new IllegalStateException("Customer history unavailable");
        SavedOutcome.append(run, db, state, JSON.readTree(history.getContentAsByteArray()));
        return new Evidence(owner, claimRef, run);
    }

    private void send(JsonNode message, ObjectNode turn) throws Exception {
        UUID key = keys.computeIfAbsent(message.required("key").textValue(), ignored -> UUID.randomUUID());
        var form = multipart("/api/session/{session}/message", session);
        for (JsonNode view : message.required("photos")) {
            form.file(new MockMultipartFile("images", "photo.webp", "image/webp", photos.get(view.textValue())));
        }
        form.cookie(cookie).header("Idempotency-Key", key.toString()).param("text", message.required("text").textValue());
        var before = checkpoint();
        request = null;
        model.resetTurn();
        clearInvocations(service);
        var trace = new TurnTrace();
        int status;
        try (var sdk = ClaimsTelemetry.create(ClaimsTelemetry.Service.CUSTOMER, trace);
             var root = sdk.request(Operation.MESSAGE)) {
            status = mvc.perform(form).andReturn().getResponse().getStatus();
            root.http(status);
        }
        var state = checkpoint();
        boolean prior = before.receipts().containsKey(key);
        boolean written = state.events().size() == before.events().size() + 1;
        List<ClaimsWorkflow.Handoff> edges = List.of();
        String end;
        if (status == 409 && request == null && !prior && !written && before.equals(state)) {
            end = "rejected";
        } else if (status == 200 && prior && !written && before.equals(state)) {
            end = "replayed";
        } else if (status == 200 && !prior && written && key.equals(state.lastTurn())) {
            var receipt = state.receipts().get(key);
            if (receipt.completed() != null) {
                edges = receipt.completed().handoffs();
                end = "submitted";
            } else {
                end = switch (receipt.waiting().requestId()) {
                    case "policy_details" -> "waiting_policy";
                    case "claim_details" -> "waiting_details";
                    default -> throw new IllegalStateException("Unknown pause");
                };
            }
        } else throw new IllegalStateException("Unexpected portal response or session transition");

        var client = db.read(new Key("client_sessions", session.toString())).orElseThrow().fields();
        // An accepted turn has a transcript entry. A retry or rejection has only the authenticated route.
        var transcript = client.required("transcript");
        String role = written ? transcript.required(transcript.size() - 2).required("role").textValue() : "customer";
        var actualKey = request == null ? key : UUID.fromString(request.required("turn_id").asText());
        String alias = keys.entrySet().stream().filter(e -> e.getValue().equals(actualKey))
                .map(Map.Entry::getKey).findFirst().orElseThrow();
        turn.put("actor", (request == null ? client : request).required("user_id").asText())
                .put("role", role).put("key", alias).put("http", status).put("end", end);
        trace.append(turn, state, references(state), service, model, edges);
    }

    static void seed(DocumentStore db, JsonNode policy, String vin, boolean perturbPrice) {
        var row = ((ObjectNode) policy).deepCopy();
        row.put("policyholder_id", "fixture").put("vin", vin).put("created_at", policy.required("effective_date").asText() + "T00:00:00Z");
        var coverage = row.putObject("coverage");
        for (var type : List.of("collision", "comprehensive")) coverage.set(type, row.remove(type));
        coverage.put("limits", row.remove("limit_cents").decimalValue().movePointLeft(2));
        coverage.put("deductible", row.remove("deductible_cents").decimalValue().movePointLeft(2));
        var policyKey = new Key("policies", row.remove("policy_number").textValue());
        db.atomic(tx -> {
            tx.putIfRevision(policyKey, 0, row.toString());
            if (perturbPrice) tx.merge(new Key("parts_pricing", "hood"), "{\"part_cost\":601}");
            return null;
        });
    }
}
