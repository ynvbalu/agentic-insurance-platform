package io.github.ynvbalu.claims.adjuster;

import io.github.ynvbalu.claims.core.ClaimTrace.Reason;
import io.github.ynvbalu.claims.portal.PortalRejection;
import io.github.ynvbalu.claims.portal.ReviewLinks;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.JsonNodeFactory;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.github.ynvbalu.claims.adjuster.AdjusterService.Problem;
import io.github.ynvbalu.claims.core.DecisionRules;
import io.github.ynvbalu.claims.core.storage.ClaimStorage;
import io.github.ynvbalu.claims.core.storage.DocumentStore;
import io.github.ynvbalu.claims.core.storage.DocumentStore.Key;
import org.springframework.http.*;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.method.annotation.MethodArgumentTypeMismatchException;

import java.io.IOException;
import java.util.*;
import java.util.regex.Pattern;

@RestController
@RequestMapping(value = "/api", produces = MediaType.APPLICATION_JSON_VALUE)
final class AdjusterController {
    private static final Pattern PHOTO = Pattern.compile(
            "evidence://([A-Za-z0-9_-]{1,200})/([A-Za-z0-9_-]{1,200}\\.(jpg|png|webp|heic))");
    private static final Map<String, String> MIME = Map.of("jpg", "image/jpeg", "png", "image/png",
            "webp", "image/webp", "heic", "image/heic");
    private final AdjusterService commands;
    private final ClaimStorage storage;
    private final DocumentStore documents;

    AdjusterController(AdjusterService commands, ClaimStorage storage) {
        this.commands = commands;
        this.storage = storage;
        this.documents = storage.documents();
    }

    @PostMapping(value = "/policies", consumes = MediaType.APPLICATION_JSON_VALUE)
    String createPolicy(@RequestBody AdjusterService.PolicyInput form) {
        return PortalRejection.step("adjuster.policy", () -> commands.create(form).toString());
    }

    @PostMapping(value = "/claims/{id}/decision", consumes = MediaType.APPLICATION_JSON_VALUE)
    String decide(@PathVariable String id, @RequestBody DecisionRules.Decision decision) {
        ReviewLinks.attach(documents, id);
        return PortalRejection.step("adjuster.decision", () -> commands.decide(id, decision).toString());
    }

    @GetMapping("/policies")
    String policies() {
        var result = new ArrayList<ObjectNode>();
        for (var doc : documents.list("policies")) {
            result.add(doc.fields().put("policy_number", doc.key().id()));
        }
        return newestFirst(result, "created_at");
    }

    private static String newestFirst(List<ObjectNode> rows, String field) {
        rows.sort(Comparator.comparing((ObjectNode row) -> row.path(field).asText("")).reversed());
        return JsonNodeFactory.instance.arrayNode().addAll(rows).toString();
    }

    private static ObjectNode summary(String id, JsonNode row) {
        var result = JsonNodeFactory.instance.objectNode().put("claim_id", id);
        result.set("policy_number", row.get("policy_number"));
        result.set("policyholder_name", row.path("policy").get("policyholder_name"));
        result.set("priority", row.path("priority_result").get("priority"));
        return result;
    }

    @GetMapping("/queue")
    String queue(@RequestParam(defaultValue = "") String priority, @RequestParam(defaultValue = "") String q) {
        var result = new ArrayList<ObjectNode>();
        for (var doc : PortalRejection.step("adjuster.queue", () -> documents.list("escalations"))) {
            var row = doc.fields();
            if (!row.path("status").asText().equals("pending_review")) continue;
            var item = summary(doc.key().id(), row);
            if (!priority.isEmpty() && !priority.equals(item.path("priority").asText())) continue;
            String haystack = String.join(" ", doc.key().id(), item.path("policy_number").asText(""),
                    item.path("policyholder_name").asText(""));
            if (!haystack.toLowerCase(Locale.ROOT).contains(q.toLowerCase(Locale.ROOT))) continue;

            item.set("priority_reason", row.path("priority_result").get("reason"));
            item.set("incident_date", row.path("incident").get("incident_date"));
            item.set("incident_description", row.path("incident").get("description"));
            var cost = row.path("cost_estimate");
            item.set("cost_low", cost.get("estimated_cost_low"));
            item.set("cost_high", cost.get("estimated_cost_high"));
            item.put("cost_not_assessed_reason", cost.isObject() ? null :
                    "Not assessed — coverage " + row.path("coverage_result").path("status").asText("not_covered"));
            item.set("queued_at", row.get("queued_at"));
            result.add(item);
        }
        return newestFirst(result, "queued_at");
    }

    private ObjectNode claim(String id) {
        return documents.read(new Key("escalations", id)).orElseThrow(() ->
                new Problem(404, Reason.CLAIM_NOT_FOUND, "claim not found")).fields();
    }

    @GetMapping("/claims/{id}")
    String detail(@PathVariable String id) {
        var row = claim(id);
        ReviewLinks.attach(documents, id);
        row.remove("owner");
        // Never put session IDs, storage paths or the policy VIN in a queue or a saved handoff.
        if (row.get("evidence") instanceof ObjectNode evidence) {
            int count = evidence.path("photo_refs").size();
            var refs = evidence.putArray("photo_refs");
            for (int i = 0; i < count; i++) refs.add("/api/claims/" + id + "/photos/" + i);
        }
        if (row.get("policy") instanceof ObjectNode policy && policy.hasNonNull("policyholder_id")
                && !policy.hasNonNull("vin") && row.hasNonNull("policy_number")) {
            documents.read(new Key("policies", row.path("policy_number").asText()))
                    .map(DocumentStore.Document::fields)
                    .filter(original -> original.path("policyholder_id").equals(policy.get("policyholder_id")))
                    .ifPresent(original -> policy.set("vin", original.get("vin")));
        }
        String status = row.path("status").asText();
        return row.put("is_auto_approved", status.equals("auto_approved"))
                .put("is_auto_denied", status.equals("auto_denied"))
                .put("is_resolved", status.equals("resolved")).toString();
    }

    @GetMapping(value = "/claims/{id}/photos/{index}", produces = "image/*")
    ResponseEntity<byte[]> photo(@PathVariable String id, @PathVariable int index) {
        String ref = claim(id).path("evidence").path("photo_refs").path(index).asText("");
        var match = PHOTO.matcher(ref);
        if (!match.matches()) throw new Problem(404, Reason.PHOTO_NOT_FOUND, "photo not found");
        String mime = MIME.get(match.group(3));
        try {
            String canonical = storage.reference(match.group(1), match.group(2));
            byte[] bytes = storage.photos().load(match.group(1), canonical, mime);
            return ResponseEntity.ok().cacheControl(CacheControl.noStore())
                    .contentType(MediaType.parseMediaType(mime)).body(bytes);
        } catch (IOException | IllegalArgumentException absent) {
            throw new Problem(404, Reason.PHOTO_NOT_FOUND, "photo not found");
        }
    }

    @GetMapping("/history")
    String history(@RequestParam(name = "date_from", defaultValue = "") String from,
                   @RequestParam(name = "date_to", defaultValue = "") String to,
                   @RequestParam(name = "override_only", defaultValue = "false") boolean overrideOnly) {
        Map<String, ObjectNode> logs = new HashMap<>();
        var claims = documents.list("escalations");
        for (var entry : documents.list("claims_log")) logs.put(entry.key().id(), entry.fields());
        var result = new ArrayList<ObjectNode>();
        for (var doc : claims) {
            var row = doc.fields();
            String status = row.path("status").asText();
            if (!Set.of("resolved", "auto_approved", "auto_denied").contains(status)) continue;
            String id = doc.key().id();
            var log = logs.getOrDefault(id, JsonNodeFactory.instance.objectNode());
            String time = row.path("resolved_at").asText(log.path("logged_at").asText(""));
            boolean matched = log.path("matched_system_suggestion").asBoolean(true);
            if ((overrideOnly && matched) || time.compareTo(from) < 0 || (!to.isEmpty() && time.compareTo(to) > 0)) {
                continue;
            }
            var item = summary(id, row);
            item.set("final_decision", log.get("final_decision"));
            item.put("matched_system_suggestion", matched)
                    .put("override_reason", log.path("override_reason").asText(""))
                    .put("adjuster_notes", log.path("adjuster_notes").asText(""))
                    .put("resolved_at", time).put("is_auto_approved", status.equals("auto_approved"))
                    .put("is_auto_denied", status.equals("auto_denied"));
            result.add(item);
        }
        return newestFirst(result, "resolved_at");
    }

    @ExceptionHandler(Problem.class)
    ResponseEntity<?> error(Problem error) {
        error.record("adjuster.request");
        return ResponseEntity.status(error.status).contentType(MediaType.APPLICATION_JSON)
                .body(Map.of("detail", error.getMessage()));
    }

    @ExceptionHandler({HttpMessageNotReadableException.class, MethodArgumentTypeMismatchException.class})
    ResponseEntity<?> invalid() {
        return error(new Problem(422, Reason.INVALID_REQUEST, "Invalid request"));
    }

    @ExceptionHandler(DocumentStore.Conflict.class)
    ResponseEntity<?> conflict() {
        return error(new Problem(409, Reason.REQUEST_CONFLICT, "record already exists"));
    }
}
