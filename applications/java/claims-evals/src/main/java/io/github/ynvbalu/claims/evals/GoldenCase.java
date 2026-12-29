package io.github.ynvbalu.claims.evals;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.JsonNodeFactory;
import com.fasterxml.jackson.databind.node.ObjectNode;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.regex.Pattern;

/** Expand only the validated golden-20.v1 key. Never derive expectations from the observed run. */
record GoldenCase(String id, List<Turn> turns, JsonNode policy, JsonNode expected) {
    private static final Pattern NUMBER = Pattern.compile("\\bPOL-[A-Z0-9]+\\b");
    private static final Pattern VIN = Pattern.compile("\\bVIN (DEMO-[0-9]+)\\b");
    private static final Pattern TYPE = Pattern.compile("\\b(collision|comprehensive)\\b", Pattern.CASE_INSENSITIVE);
    private static final JsonNodeFactory JSON = JsonNodeFactory.instance;

    static GoldenCase read(JsonNode pack, JsonNode scenario) {
        var policy = scenario.required("policy");
        var expected = scenario.required("expected");
        var script = scenario.required("script");
        var incident = pack.required("intake").path(script.required("intake").asText());
        var vision = pack.required("vision").path(script.required("vision").asText());
        var turns = new ArrayList<Turn>();
        var views = JSON.arrayNode();
        StringBuilder transcript = new StringBuilder();
        for (JsonNode message : scenario.required("turns")) {
            var names = message.required("permitted_paths");
            if (names.size() != 1) throw new IllegalArgumentException("Expected one deterministic path");
            var path = pack.required("paths").required(names.required(0).textValue());
            if (!path.required("agents").isEmpty()) {
                transcript.append(message.required("text").textValue()).append('\n');
                message.required("photos").forEach(views::add);
            }
            String number = token(NUMBER, transcript);
            String vin = token(VIN, transcript);
            boolean matches = number.equals(policy.required("policy_number").textValue())
                    && vin.equals(scenario.required("vehicle").required("vin").textValue());
            turns.add(new Turn(message.required("key").textValue(), path, number, vin, matches,
                    token(TYPE, transcript).toLowerCase(Locale.ROOT), views.deepCopy(), incident, vision));
        }
        return new GoldenCase(scenario.required("id").textValue(), List.copyOf(turns), policy, expected);
    }

    private static String token(Pattern pattern, CharSequence text) {
        var matcher = pattern.matcher(text);
        return matcher.find() ? matcher.group(matcher.groupCount()) : "";
    }

    static ObjectNode select(JsonNode source, String... keys) {
        var selected = JSON.objectNode();
        for (String key : keys) selected.set(key, source.required(key));
        return selected;
    }

    record Turn(String key, JsonNode path, String number, String vin, boolean matches, String type,
                ArrayNode views, JsonNode incident, JsonNode vision) {
        // Project structured facts only. Free-text explanations are outside deterministic scoring.
        private ObjectNode damage() {
            return select(vision, "photo_parts", "reported_parts", "inferred_parts",
                    "consistency_score", "cause_covered", "coverage_confidence");
        }

        ObjectNode arguments(String tool, String claimRef) {
            ObjectNode args = JSON.objectNode();
            return switch (tool) {
                case "check_photos" -> args.set("photos", views);
                case "identify_policy" -> args.put("policy_number", number).put("vin", vin);
                case "verify_coverage" -> args.put("incident_type", type);
                case "collect_incident" -> args.set("incident", incident);
                case "assess_damage" -> args.put("photo_count", views.size()).set("observations", damage());
                case "submit_claim" -> {
                    var parts = select(vision, "photo_parts", "reported_parts");
                    yield parts.put("claim_ref", claimRef).put("policy_number", number).put("vin", vin);
                }
                default -> throw new IllegalArgumentException("Unknown golden tool");
            };
        }

        ArrayNode handoffs(String claimRef, JsonNode policy, JsonNode expected) {
            var edges = JSON.arrayNode();
            var agents = path.required("agents");
            if (agents.size() < 2) return edges;
            // The intake context precedes the final exclusion/risk assessment.
            var loss = LocalDate.parse(incident.required("incident_date").textValue());
            boolean included = policy.required(type).booleanValue()
                    && !loss.isBefore(LocalDate.parse(policy.required("effective_date").textValue()))
                    && !loss.isAfter(LocalDate.parse(policy.required("expiration_date").textValue()));
            var context = JSON.objectNode().put("claim_ref", claimRef).put("policy_number", number)
                    .put("incident_type", type).put("covered", included)
                    .put("limit_cents", included ? policy.required("limit_cents").intValue() : 0);
            context.set("photos", views);
            for (int i = 1; i < agents.size(); i++) {
                String from = agents.get(i - 1).textValue();
                var edge = edges.addObject().put("from", from).put("to", agents.get(i).textValue());
                edge.set("context", context);
                ObjectNode payload = switch (from) {
                    case "intake" -> select(incident, "description").put("incident_type", type)
                            .set("exclusions", policy.required("exclusions"));
                    case "assessment" -> damage();
                    case "escalation" -> JSON.objectNode().put("outcome", expected.required("status").textValue())
                            .put("summary_present", true);
                    default -> throw new IllegalArgumentException("Unknown golden handoff");
                };
                edge.set("payload", payload);
            }
            return edges;
        }
    }
}
