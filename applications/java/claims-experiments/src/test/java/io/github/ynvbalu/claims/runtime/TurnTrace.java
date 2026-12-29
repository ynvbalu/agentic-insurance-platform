package io.github.ynvbalu.claims.runtime;

import com.fasterxml.jackson.databind.node.ObjectNode;
import io.github.ynvbalu.claims.agents.ClaimsWorkflow.Handoff;
import io.github.ynvbalu.claims.core.ClaimRules;
import io.github.ynvbalu.claims.core.ClaimService;
import io.github.ynvbalu.claims.core.RepairRules;
import io.opentelemetry.api.common.AttributeKey;
import io.opentelemetry.sdk.common.CompletableResultCode;
import io.opentelemetry.sdk.trace.data.SpanData;
import io.opentelemetry.sdk.trace.export.SpanExporter;
import org.mockito.invocation.Invocation;

import java.io.IOException;
import java.util.*;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.regex.Pattern;

import static io.github.ynvbalu.claims.runtime.GoldenReplay.JSON;
import static org.mockito.Mockito.mockingDetails;

/** Per-request in-memory collector. Only the sanitized local SDK spans supply order and parents.
 * Join arguments from the private receipt, service calls and scripted extraction in memory. */
final class TurnTrace implements SpanExporter {
    private static final Pattern VIN = Pattern.compile("\\bVIN (DEMO-[0-9]+)\\b");
    private final List<SpanData> spans = new CopyOnWriteArrayList<>();

    @Override public CompletableResultCode export(Collection<SpanData> batch) {
        spans.addAll(batch);
        return CompletableResultCode.ofSuccess();
    }

    @Override public CompletableResultCode flush() { return CompletableResultCode.ofSuccess(); }
    @Override public CompletableResultCode shutdown() { return CompletableResultCode.ofSuccess(); }

    private static String label(SpanData span, String key) {
        return span.getAttributes().get(AttributeKey.stringKey("langfuse.observation." + key));
    }

    private static Invocation invocation(ClaimService service, String name) {
        var calls = mockingDetails(service).getInvocations().stream()
                .filter(i -> name.equals(i.getMethod().getName())).toList();
        if (calls.size() != 1) throw new IllegalStateException("Missing or repeated service call");
        return calls.getFirst();
    }

    private static ObjectNode damage(Handoff edge) throws IOException {
        var raw = JSON.readTree(edge.previousAgentResult());
        var facts = JSON.createObjectNode();
        for (String key : List.of("photoParts", "reportedParts", "inferredParts", "consistencyScore",
                "causeCovered", "coverageConfidence")) {
            facts.set(key.replaceAll("([A-Z])", "_$1").toLowerCase(Locale.ROOT), raw.required(key));
        }
        return facts;
    }

    private static ObjectNode payload(Handoff edge) throws IOException {
        if ("assessment".equals(edge.from())) return damage(edge);
        var raw = JSON.readTree(edge.previousAgentResult());
        if ("intake".equals(edge.from())) return (ObjectNode) raw;
        if (!"escalation".equals(edge.from())) throw new IllegalStateException("Unknown handoff");
        return JSON.createObjectNode().put("outcome", raw.required("outcome").textValue())
                .put("summary_present", raw.required("summary").isTextual() && !raw.get("summary").asText().isBlank());
    }

    private static List<String> aliases(List<String> refs, Map<String, String> photos) {
        return refs.stream().map(ref -> Objects.requireNonNull(photos.get(ref))).toList();
    }

    private static void tool(ObjectNode tool, SpanData span, ClaimService service, ScriptedModel model,
                             DurableTurns.Checkpoint state, List<Handoff> edges, Map<String, String> photos)
            throws IOException {
        var args = tool.putObject("args");
        switch (span.getName()) {
            case "check_photos" -> args.set("photos", JSON.valueToTree(aliases(state.claim().evidence(), photos)));
            case "identify_policy" -> {
                var call = invocation(service, "identify");
                var token = VIN.matcher(call.getArgument(2, List.class).getFirst().toString());
                args.put("policy_number", call.getArgument(1, String.class)).put("vin", token.find() ? token.group(1) : "");
                String output = label(span, "output");
                if (!Set.of("found", "not_found").contains(output)) throw new IllegalStateException("Missing lookup");
                tool.put("found", "found".equals(output));
            }
            case "verify_coverage" -> args.put("incident_type", state.claim().incidentType());
            case "collect_incident" -> args.set("incident", Objects.requireNonNull(model.extraction()));
            case "assess_damage" -> {
                args.put("photo_count", Integer.parseInt(label(span, "metadata.photos")));
                args.set("observations", damage(edges.get(1)));
            }
            case "submit_claim" -> {
                var call = invocation(service, "submit");
                var claim = call.getArgument(1, ClaimRules.Claim.class);
                var parts = call.getArgument(2, RepairRules.Parts.class);
                args.put("claim_ref", claim.claimId()).put("policy_number", claim.policy().policyNumber())
                        .put("vin", claim.evidence().vin());
                args.set("photo_parts", JSON.valueToTree(parts.photoParts()));
                args.set("reported_parts", JSON.valueToTree(parts.reportedParts()));
            }
            default -> throw new IllegalStateException("Unknown tool");
        }
    }

    void append(ObjectNode turn, DurableTurns.Checkpoint state, Map<String, String> photos,
                ClaimService service, ScriptedModel model, List<Handoff> edges) throws IOException {
        var agents = turn.putArray("agents");
        var models = turn.putArray("models");
        var tools = turn.putArray("tools");
        var transfers = turn.putArray("handoffs");
        var parents = new HashMap<String, String>();
        var ordered = spans.stream().sorted(Comparator.comparingInt(s ->
                Integer.parseInt(label(s, "metadata.order")))).toList();
        int position = 0;
        for (var span : ordered) {
            if (++position != Integer.parseInt(label(span, "metadata.order"))) {
                throw new IllegalStateException("Incomplete span sequence");
            }
            String name = span.getName();
            switch (label(span, "type")) {
                case "agent" -> {
                    agents.add(name);
                    parents.put(span.getSpanId(), name);
                }
                case "generation" -> models.add(name.substring("model.".length()));
                case "tool" -> {
                    var item = tools.addObject().put("name", name)
                            .put("agent", parents.get(span.getParentSpanId()))
                            .put("duration_ns", span.getEndEpochNanos() - span.getStartEpochNanos());
                    tool(item, span, service, model, state, edges, photos);
                }
                case "event" -> {
                    var edge = edges.get(transfers.size());
                    if (!"delivered".equals(label(span, "output")) || !name.startsWith("handoff." + edge.from() + ".")) {
                        throw new IllegalStateException("Missing transfer");
                    }
                    var event = transfers.addObject().put("from", edge.from()).put("to", name.substring(name.lastIndexOf('.') + 1));
                    var ctx = edge.context();
                    var claim = ctx.claim();
                    var context = event.putObject("context").put("claim_ref", claim.claimId())
                            .put("policy_number", claim.policyNumber()).put("incident_type", claim.incidentType())
                            .put("covered", ctx.covered()).put("limit_cents", ctx.limitDollars().movePointRight(2).intValueExact());
                    context.set("photos", JSON.valueToTree(aliases(claim.evidence(), photos)));
                    event.set("payload", payload(edge));
                }
            }
        }
        if (ordered.isEmpty() || edges.size() != transfers.size() || !models.equals(JSON.valueToTree(model.calls()))) {
            throw new IllegalStateException("Incomplete telemetry");
        }
    }
}
