package io.github.ynvbalu.claims.customer;

import io.github.ynvbalu.claims.core.ClaimTrace.Reason;
import io.github.ynvbalu.claims.portal.PortalRejection;
import io.github.ynvbalu.claims.portal.ReviewLinks;
import io.github.ynvbalu.claims.observability.ClaimSpan;
import io.github.ynvbalu.claims.core.ClaimTrace;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.github.ynvbalu.claims.core.storage.DocumentStore;
import io.github.ynvbalu.claims.core.storage.DocumentStore.Key;
import io.github.ynvbalu.claims.core.storage.PhotoStore;
import jakarta.servlet.http.HttpServletResponse;


import org.springframework.web.bind.annotation.*;
import org.springframework.web.multipart.MultipartFile;

import java.io.IOException;
import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.security.Principal;
import java.util.*;

@RestController
@RequestMapping("/api/session")
class CustomerController {
    private static final ObjectMapper JSON = new ObjectMapper();
    private final DocumentStore documents;
    private final PhotoStore photos;
    private final RuntimeClient runtime;
    private final String bucket = System.getenv("CLAIMS_EVIDENCE_BUCKET");
    private final String backend = bucket == null ? "local" : "agentcore";

    CustomerController(DocumentStore documents, PhotoStore photos, RuntimeClient runtime) {
        this.documents = documents;
        this.photos = photos;
        this.runtime = runtime;
    }

    static final class Failure extends PortalRejection {
        Failure(int status, Reason reason, String message) {
            super(status, reason, message);
        }
    }

    private static UUID uuid(String id, int status, String message) {
        try {
            if (id != null && UUID.fromString(id).toString().equalsIgnoreCase(id)) return UUID.fromString(id);
        } catch (IllegalArgumentException ignored) { }
        throw new Failure(status, status == 404 ? Reason.SESSION_NOT_FOUND : Reason.INVALID_REQUEST_ID, message);
    }

    private static String digest(String value) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException impossible) {
            throw new IllegalStateException(impossible);
        }
    }

    private String owner(Principal principal, String cookie) {
        if (bucket != null) {
            if (principal == null) throw new Failure(401, Reason.SIGN_IN_REQUIRED, "Sign-in required");
            return principal.getName();
        }
        return "local-" + digest(uuid(cookie, 404, "session not found").toString());
    }

    @PostMapping
    Map<String, String> start(@RequestBody Map<String, Object> input, Principal principal,
                              @CookieValue(value = "claims_local", required = false) String cookie,
                              @RequestHeader(value = "Idempotency-Key", required = false) String requestId,
                              HttpServletResponse response) {
        if (!(input.getOrDefault("policy_number", "") instanceof String policy) || policy.length() > 128) {
            throw new Failure(422, Reason.INVALID_POLICY, "Invalid policy number");
        }
        if (bucket == null && cookie == null) {
            cookie = UUID.randomUUID().toString();
            response.addHeader("Set-Cookie", "claims_local=" + cookie + "; Path=/api/session; HttpOnly; SameSite=Strict");
        }
        String owner = owner(principal, cookie);
        UUID id = requestId == null ? UUID.randomUUID() : UUID.fromString(digest(owner + ":"
                + uuid(requestId, 400, "Invalid request ID")).substring(0, 32)
                .replaceFirst("(.{8})(.{4})(.{4})(.{4})(.{12})", "$1-$2-$3-$4-$5"));
        var key = new Key("client_sessions", id.toString());
        boolean open = documents.atomic(tx -> {
            var existing = tx.read(key);
            if (existing.isPresent()) {
                var original = existing.get().fields();
                if (!owner.equals(original.path("user_id").textValue())
                        || !backend.equals(original.path("backend").textValue())
                        || !policy.equals(original.path("initial_policy").textValue())) {
                    throw new Failure(409, Reason.REQUEST_CONFLICT, "Request ID already used");
                }
                return original.required("transcript").isEmpty();
            }
            var state = JSON.createObjectNode().put("user_id", owner).put("backend", backend)
                    .put("policy_number", policy).put("initial_policy", policy).putNull("claim_id").putNull("outcome").put("photo_count", 0);
            state.putArray("transcript");
            tx.putIfRevision(key, 0, state.toString());
            return true;
        });
        if (open) {
            String greeting = "Hi, I'd like to file a claim." + (policy.isBlank() ? "" : " My policy number is " + policy.strip() + ".");
            var result = invoke(owner, id, id, greeting, List.of());
            if (Boolean.TRUE.equals(result.get("rate_limited"))) throw new Failure(503, Reason.MODEL_BUSY, "Claims assistant is busy");
        }
        return Map.of("session_id", id.toString(), "policy_number", policy);
    }

    private ObjectNode load(UUID id, String owner) {
        return documents.read(new Key("client_sessions", id.toString())).map(DocumentStore.Document::fields)
                .filter(row -> backend.equals(row.path("backend").textValue()) && owner.equals(row.path("user_id").textValue()))
                .orElseThrow(() -> new Failure(404, Reason.SESSION_NOT_FOUND, "session not found"));
    }

    @GetMapping("/{session}/history")
    Map<String, Object> history(@PathVariable String session, Principal principal,
                                 @CookieValue(value = "claims_local", required = false) String cookie) {
        var id = uuid(session, 404, "session not found");
        String owner = owner(principal, cookie);
        var state = load(id, owner);
        String claim = state.path("claim_id").textValue();
        if (claim != null && "pending_review".equals(state.at("/outcome/status").textValue())) {
            var row = documents.read(new Key("escalations", claim)).map(DocumentStore.Document::fields)
                    .filter(record -> owner.equals(record.path("owner").textValue()))
                    .orElseThrow(() -> new Failure(404, Reason.CLAIM_NOT_FOUND, "Claim not found"));
            if ("resolved".equals(row.path("status").textValue())) {
                String decision = documents.read(new Key("claims_log", claim))
                        .map(record -> record.fields().path("final_decision").asText()).orElse("");
                if (decision.startsWith("approved:")) {
                    state.putObject("outcome").put("status", "approved")
                            .put("approved_amount", new BigDecimal(decision.substring("approved:".length())));
                } else if (decision.equals("denied")) {
                    state.putObject("outcome").put("status", "denied");
                }
            }
        }
        state.retain("policy_number", "claim_id", "transcript", "outcome", "photo_count");
        return JSON.convertValue(state, new com.fasterxml.jackson.core.type.TypeReference<>() {});
    }

    @PostMapping("/{session}/message")
    Map<String, Object> send(@PathVariable String session, Principal principal,
                              @CookieValue(value = "claims_local", required = false) String cookie,
                              @RequestHeader(value = "Idempotency-Key", required = false) String requestId,
                              @RequestParam(defaultValue = "") String text,
                              @RequestParam(required = false) List<MultipartFile> images) throws IOException {
        var id = uuid(session, 404, "session not found");
        String owner = owner(principal, cookie);
        var state = load(id, owner);
        if (text.codePointCount(0, text.length()) > 8000) throw new Failure(422, Reason.MESSAGE_TOO_LONG, "Invalid text");
        UUID turn = requestId == null ? UUID.randomUUID() : uuid(requestId, 400, "Invalid request ID");
        if (turn.equals(id)) throw new Failure(409, Reason.REQUEST_CONFLICT, "Request ID already used");
        if (images == null) images = List.of();
        var retry = state.path("turns").has(turn.toString());
        ClaimSpan.current().photos(images.size());
        if (retry) ClaimSpan.current().retry(ClaimSpan.Retry.RECEIPT_REPLAY);
        if (!retry && !state.path("claim_id").isNull()) throw new Failure(409, Reason.CLAIM_ALREADY_SUBMITTED, "Claim already submitted");
        if (images.size() > 6 || (!retry && state.required("photo_count").intValue() + images.size() > 6)) {
            throw new Failure(400, Reason.TOO_MANY_PHOTOS, "At most six photos allowed");
        }
        var batch = new ArrayList<Upload>();
        for (var image : images) batch.add(Upload.validate(turn, batch.size(), image));
        var refs = new ArrayList<List<String>>();
        for (var upload : batch) {
            String file = upload.filename();
            if (!retry) {
                photos.save(id.toString(), file.substring(0, file.lastIndexOf('.')), upload.bytes(), upload.mime());
            }
            refs.add(List.of("s3://" + (bucket == null ? "local-demo" : bucket) + "/photos/" + id + "/" + file,
                    upload.mime()));
        }
        var result = invoke(owner, id, turn, text, refs);
        if (Boolean.TRUE.equals(result.get("rate_limited"))) ClaimSpan.current().result(ClaimSpan.Result.BUSY);
        else if (retry) ClaimSpan.current().result(ClaimSpan.Result.REPLAYED);
        else if (result.get("claim_id") instanceof String claim) {
            ReviewLinks.remember(documents, claim);
            if (result.get("outcome") instanceof Map<?, ?> outcome) ClaimSpan.current().outcome(outcome.get("status"));
        }
        return result;
    }

    private Map<String, Object> invoke(String owner, UUID id, UUID turn, String text, List<List<String>> images) {
        var trace = new ClaimTrace(turn);
        trace.photos("customer.invoke", images.size());
        long start = System.nanoTime();
        try {
            var payload = Map.of("user_id", owner, "session_id", id, "turn_id", turn, "text", text, "images", images);
            var response = runtime.send(id, JSON.writeValueAsBytes(payload));
            if (response.status() == 409) throw new Failure(409, Reason.REQUEST_CONFLICT, "Session busy or request ID already used");
            if (response.status() != 200) throw new IOException();
            var data = JSON.readTree(response.json());
            if (!(data instanceof ObjectNode result) || !result.path("reply_text").isTextual()
                    || !result.path("rate_limited").isBoolean()) throw new IOException();
            result.retain("reply_text", "claim_id", "needs_more_photos", "outcome", "rate_limited");
            trace.finish("customer.invoke", result.path("rate_limited").asBoolean() ? "busy" : "ok", start, null);
            return JSON.convertValue(result, new com.fasterxml.jackson.core.type.TypeReference<>() {});
        } catch (Failure error) {
            error.record(trace, "customer.invoke", start);
            throw error;
        } catch (InterruptedException error) {
            trace.finish("customer.invoke", "failed", start, error);
            Thread.currentThread().interrupt();
            throw new Failure(502, Reason.RUNTIME_UNAVAILABLE, "Claims assistant unavailable");
        } catch (IOException | RuntimeException error) {
            trace.finish("customer.invoke", "failed", start, error);
            throw new Failure(502, Reason.RUNTIME_UNAVAILABLE, "Claims assistant unavailable");
        }
    }
}
