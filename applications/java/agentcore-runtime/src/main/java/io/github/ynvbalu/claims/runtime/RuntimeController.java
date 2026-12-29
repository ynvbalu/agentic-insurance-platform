package io.github.ynvbalu.claims.runtime;

import io.github.ynvbalu.claims.core.ClaimTrace.Reason;
import io.github.ynvbalu.claims.core.ClaimTrace;
import tools.jackson.databind.JsonNode;
import io.github.ynvbalu.claims.agents.ClaimsWorkflow;
import io.github.ynvbalu.claims.observability.ClaimSpan;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.web.bind.annotation.*;

import java.io.IOException;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Pattern;

@RestController
public class RuntimeController {
    static final String SESSION_HEADER = "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id";
    private static final Set<String> FIELDS = Set.of("user_id", "session_id", "turn_id", "text", "images");
    private static final Map<String, String> TYPES = Map.of("image/jpeg", ".jpg", "image/png", ".png",
            "image/webp", ".webp", "image/heic", ".heic");
    private static final Pattern POLICY = Pattern.compile("(?i)\\bPOL-[A-Z0-9]+\\b");
    private static final Pattern INCIDENT = Pattern.compile("(?i)\\b(collision|comprehensive)\\b");

    private final DurableTurns turns;
    private final String photoRoot;

    RuntimeController(DurableTurns turns, @Value("${claims.evidence-root:s3://local-demo/photos/}") String photoRoot) {
        this.turns = turns;
        if (!photoRoot.startsWith("s3://") || !photoRoot.endsWith("/photos/")) {
            throw new IllegalArgumentException("Expected an evidence root ending in /photos/");
        }
        String bucket = System.getenv("CLAIMS_EVIDENCE_BUCKET");
        this.photoRoot = bucket == null ? photoRoot : "s3://" + bucket + "/photos/";
    }

    record Message(String reply_text, String claim_id, String needs_more_photos,
                   Map<String, Object> outcome, boolean rate_limited) {}

    @GetMapping("/ping")
    Map<String, String> ping() {
        return Map.of("status", "Healthy");
    }

    @PostMapping("/invocations")
    ResponseEntity<?> invoke(@RequestBody JsonNode body,
                             @RequestHeader(value = SESSION_HEADER, required = false) String header) {
        if (!body.isObject()) return invalid("body");
        for (var field : FIELDS) {
            if (!body.hasNonNull(field)) return invalid(field);
        }
        for (String name : body.propertyNames()) {
            if (!FIELDS.contains(name)) return invalid(name);
        }
        String user = body.get("user_id").stringValue(null);
        String text = body.get("text").stringValue(null);
        if (user == null || user.isEmpty() || user.codePointCount(0, user.length()) > 128) return invalid("user_id");
        if (text == null || text.codePointCount(0, text.length()) > 8000) return invalid("text");
        UUID session = uuid(body.get("session_id"));
        UUID turn = uuid(body.get("turn_id"));
        if (session == null) return invalid("session_id");
        if (turn == null) return invalid("turn_id");
        JsonNode images = body.get("images");
        if (!images.isArray()) return invalid("images");
        for (var pair : images) {
            if (!pair.isArray() || pair.size() != 2 || !pair.get(0).isString() || !pair.get(1).isString()) {
                return invalid("images");
            }
        }
        if (header != null && !session.toString().equals(header)) return reject(Reason.SESSION_MISMATCH, "Session mismatch");

        var refs = new ArrayList<String>();
        String prefix = photoRoot + session + "/";
        for (var pair : images) {
            String ref = pair.get(0).stringValue();
            String ext = TYPES.get(pair.get(1).stringValue());
            if (ext == null || !ref.startsWith(prefix)
                    || !ref.substring(prefix.length()).matches("[A-Za-z0-9_-]{1,200}" + Pattern.quote(ext))) {
                return reject(Reason.INVALID_EVIDENCE, "Invalid evidence");
            }
            refs.add("evidence://" + session + "/" + ref.substring(prefix.length()));
        }

        // Extract the PoC intake fields from the portal's single text field.
        var policy = POLICY.matcher(text);
        var incident = INCIDENT.matcher(text);
        var input = new DurableTurns.Turn(turn, 0,
                policy.find() ? policy.group().toUpperCase(Locale.ROOT) : null,
                incident.find() ? incident.group().toLowerCase(Locale.ROOT) : null,
                POLICY.matcher(text).replaceAll("").strip(), refs);
        var trace = new ClaimTrace(turn);
        trace.photos("runtime", refs.size());
        ClaimSpan.current().photos(refs.size());
        long start = System.nanoTime();
        try {
            var result = turns.submitMessage(user, session, input, text, photoRoot);
            if (result instanceof ClaimsWorkflow.Waiting waiting) {
                boolean policyNeeded = "policy_details".equals(waiting.requestId());
                ClaimSpan.current().result(policyNeeded ? ClaimSpan.Result.WAITING_POLICY : ClaimSpan.Result.WAITING_DETAILS);
                trace.finish("runtime", policyNeeded ? "policy_details_required" : "claim_details_required",
                        start, null, policyNeeded ? Reason.POLICY_DETAILS_REQUIRED : Reason.CLAIM_DETAILS_REQUIRED, 200);
                return ResponseEntity.ok(new Message(reply(waiting.requestId(), null), null, null, null, false));
            }
            var completed = (ClaimsWorkflow.Completed) result;
            String claim = completed.handoffs().getFirst().context().claim().claimId();
            var outcome = turns.customerOutcome(user, claim);
            ClaimSpan.current().outcome(outcome.get("status"));
            trace.finish("runtime", "completed", start, null);
            return ResponseEntity.ok(new Message(reply(null, outcome), claim, null, outcome, false));
        } catch (SecurityException e) {
            trace.finish("runtime", "forbidden", start, e, Reason.SESSION_NOT_FOUND, 404);
            return error(404, "Session not found");
        } catch (DurableTurns.Conflict e) {
            trace.finish("runtime", "conflict", start, e, Reason.REQUEST_CONFLICT, 409);
            return error(409, e.getMessage());
        } catch (DurableTurns.TooManyPhotos e) {
            trace.finish("runtime", "too_many_photos", start, e, Reason.TOO_MANY_PHOTOS, 400);
            return error(400, "At most six photos allowed");
        } catch (IOException | RuntimeException e) {
            for (Throwable cause = e; cause != null; cause = cause.getCause()) {
                if (cause instanceof ClaimsWorkflow.ModelBusy || cause instanceof java.util.concurrent.TimeoutException) {
                    ClaimSpan.current().result(ClaimSpan.Result.BUSY);
                    trace.finish("runtime", "busy", start, e, Reason.MODEL_BUSY, 200);
                    return ResponseEntity.ok(new Message("", null, null, null, true));
                }
            }
            trace.finish("runtime", "failed", start, e, Reason.RUNTIME_UNAVAILABLE, 502);
            return error(502, "Claims workflow failed");
        }
    }

    // Build the public transcript from trusted tool state, never from private model summaries.
    static String reply(String request, Map<String, Object> outcome) {
        if (request != null) {
            return request.equals("policy_details") ? "Check your policy number and VIN."
                    : "Supply your policy number, VIN, incident type, date, location, driver, damage, drivability, "
                    + "injury, other party and police report details, and at least two photos.";
        }
        if (Boolean.TRUE.equals(outcome.get("auto_approved"))) return "Your claim was approved.";
        if (Boolean.TRUE.equals(outcome.get("auto_denied"))) return "Your claim was denied.";
        return "Your claim is with the claims team for review. "
                + "An adjuster will review the evidence and any reported damage. No final decision has been made.";
    }

    private static UUID uuid(JsonNode value) {
        if (!value.isString()) return null;
        try {
            UUID id = UUID.fromString(value.stringValue());
            return id.toString().equalsIgnoreCase(value.stringValue()) ? id : null;
        } catch (IllegalArgumentException e) {
            return null;
        }
    }

    @ExceptionHandler(HttpMessageNotReadableException.class)
    ResponseEntity<?> malformed() {
        return invalid("body");
    }

    private static ResponseEntity<?> reject(Reason reason, String detail) {
        ClaimTrace.rejected("runtime.request", 400, reason);
        return error(400, detail);
    }

    private static ResponseEntity<?> invalid(String field) {
        ClaimTrace.rejected("runtime.request", 422, Reason.INVALID_REQUEST);
        return ResponseEntity.unprocessableEntity().body(Map.of("detail", List.of(Map.of(
                "loc", List.of("body", field), "type", "value_error", "msg", "Invalid input"))));
    }

    private static ResponseEntity<?> error(int status, String message) {
        return ResponseEntity.status(status).body(Map.of("detail", message));
    }
}
