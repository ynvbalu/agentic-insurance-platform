package io.github.ynvbalu.claims.runtime;

import com.fasterxml.jackson.databind.JsonNode;
import io.github.ynvbalu.claims.agents.ClaimsWorkflow;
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
        this.photoRoot = photoRoot;
    }

    record Message(String reply_text, String claim_id, String needs_more_photos,
                   Map<String, String> outcome, boolean rate_limited) {}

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
        for (var names = body.fieldNames(); names.hasNext();) {
            String name = names.next();
            if (!FIELDS.contains(name)) return invalid(name);
        }
        String user = body.get("user_id").textValue();
        String text = body.get("text").textValue();
        if (user == null || user.isEmpty() || user.codePointCount(0, user.length()) > 128) return invalid("user_id");
        if (text == null || text.codePointCount(0, text.length()) > 8000) return invalid("text");
        UUID session = uuid(body.get("session_id"));
        UUID turn = uuid(body.get("turn_id"));
        if (session == null) return invalid("session_id");
        if (turn == null) return invalid("turn_id");
        JsonNode images = body.get("images");
        if (!images.isArray()) return invalid("images");
        for (var pair : images) {
            if (!pair.isArray() || pair.size() != 2 || !pair.get(0).isTextual() || !pair.get(1).isTextual()) {
                return invalid("images");
            }
        }
        if (header != null && !session.toString().equals(header)) return error(400, "Session mismatch");

        var refs = new ArrayList<String>();
        String prefix = photoRoot + session + "/";
        for (var pair : images) {
            String ref = pair.get(0).textValue();
            String ext = TYPES.get(pair.get(1).textValue());
            if (ext == null || !ref.startsWith(prefix)
                    || !ref.substring(prefix.length()).matches("[A-Za-z0-9_-]{1,200}" + Pattern.quote(ext))) {
                return error(400, "Invalid evidence");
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
        try {
            var result = turns.submitMessage(user, session, input, text, photoRoot);
            if (result instanceof ClaimsWorkflow.Waiting waiting) {
                String prompt = waiting.requestId().equals("policy_details") ? "Check your policy number."
                        : "Supply the policy number, incident type, description and photos.";
                return ResponseEntity.ok(new Message(prompt, null, null, null, false));
            }
            var completed = (ClaimsWorkflow.Completed) result;
            String claim = completed.handoffs().getFirst().context().claim().claimId();
            // Keep model summaries and internal recommendations out of the customer response.
            return ResponseEntity.ok(new Message("Your claim is with the claims team for review. "
                    + "An adjuster will review the evidence and any reported damage. "
                    + "No final decision has been made.", claim, null, Map.of("status", "pending_review"), false));
        } catch (SecurityException e) {
            return error(404, "Session not found");
        } catch (DurableTurns.Conflict e) {
            return error(409, e.getMessage());
        } catch (DurableTurns.TooManyPhotos e) {
            return error(400, "At most six photos allowed");
        } catch (IOException | RuntimeException e) {
            for (Throwable cause = e; cause != null; cause = cause.getCause()) {
                if (cause instanceof ClaimsWorkflow.ModelBusy || cause instanceof java.util.concurrent.TimeoutException) {
                    return ResponseEntity.ok(new Message("", null, null, null, true));
                }
            }
            return error(502, "Claims workflow failed");
        }
    }

    private static UUID uuid(JsonNode value) {
        if (!value.isTextual()) return null;
        try {
            UUID id = UUID.fromString(value.textValue());
            return id.toString().equalsIgnoreCase(value.textValue()) ? id : null;
        } catch (IllegalArgumentException e) {
            return null;
        }
    }

    @ExceptionHandler(HttpMessageNotReadableException.class)
    ResponseEntity<?> malformed() {
        return invalid("body");
    }

    private static ResponseEntity<?> invalid(String field) {
        return ResponseEntity.unprocessableEntity().body(Map.of("detail", List.of(Map.of(
                "loc", List.of("body", field), "type", "value_error", "msg", "Invalid input"))));
    }

    private static ResponseEntity<?> error(int status, String message) {
        return ResponseEntity.status(status).body(Map.of("detail", message));
    }
}
