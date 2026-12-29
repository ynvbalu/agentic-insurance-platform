package io.github.ynvbalu.claims.evals;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;

import java.io.IOException;

/**
 * Hand-written private evidence, independent of the golden reader and scorer.
 * No calls to the application. The aliases stand in for an isolated runner's identifiers.
 */
final class SampleEvidence {
    static final String OWNER = "owner-a";
    static final String CLAIM = "claim-a";
    private static final ObjectMapper JSON = new ObjectMapper();

    private SampleEvidence() {}

    static ObjectNode object(String json) throws IOException {
        return (ObjectNode) JSON.readTree(json);
    }

    private static ObjectNode message(String key, String end) {
        var turn = JSON.createObjectNode().put("actor", OWNER).put("role", "customer")
                .put("key", key).put("http", 200).put("end", end);
        turn.putArray("agents");
        turn.putArray("models");
        turn.putArray("tools");
        turn.putArray("handoffs");
        return turn;
    }

    private static ObjectNode call(ObjectNode turn, String agent, String name, ObjectNode args) {
        var entry = turn.withArray("tools").addObject().put("agent", agent).put("name", name);
        entry.set("args", args);
        return entry;
    }

    static ObjectNode sample(String id) throws IOException {
        var run = JSON.createObjectNode().put("case_id", id).put("owner", OWNER).put("adjuster_decisions", 0);
        var turns = run.putArray("turns");
        String number = id.equals("G04") ? "POL-UNKNOWN" : "POL-EVAL00" + id.substring(1);
        String vin = id.equals("G05") ? "DEMO-50" : "DEMO-" + Integer.parseInt(id.substring(1));
        if (id.equals("G01")) {
            var pause = message("t1", "waiting_details");
            pause.withArray("agents").add("intake");
            turns.add(pause);
        }
        var turn = message(id.equals("G01") ? "t2" : "t1", "waiting_details");
        turn.withArray("agents").add("intake");
        turns.add(turn);
        var outcome = object("""
                {"submissions":0,"status":"waiting_details","coverage":null,"risk":null,"hard_signals":[],
                 "priority":null,"recommendation":null,"recommended_cents":null,"approved_cents":null,
                 "limit_cents":null,"deductible_cents":null,"pricing":null}
                """);
        run.set("outcome", outcome);
        if (id.equals("G09")) return run;
        var uploads = JSON.createObjectNode();
        var photos = uploads.putArray("photos").add("front");
        call(turn, "intake", "check_photos", uploads);
        if (id.equals("G10")) return run;
        photos.add("detail").add("side");
        var lookup = call(turn, "intake", "identify_policy",
                JSON.createObjectNode().put("policy_number", number).put("vin", vin));
        if (id.equals("G04") || id.equals("G05")) {
            lookup.put("found", false);
            turn.put("end", "waiting_policy");
            outcome.put("status", "waiting_policy");
            return run;
        }
        lookup.put("found", true);
        call(turn, "intake", "verify_coverage", object("""
                {"incident_type":"collision"}
                """));
        turn.withArray("models").add("text");
        if (id.equals("G12")) {
            call(turn, "intake", "collect_incident", object("{\"incident\":{}}"));
            return run;
        }
        var incident = object("""
                {"incident":{"incident_date":"2026-09-03","incident_time":"","location":"Junction",
                 "description":"Front impact with suspension noise.","driver_name":"Test Driver",
                 "is_drivable":false,"anyone_injured":false,"other_party_involved":false,
                 "other_party_info":"","police_report_filed":false}}
                """);
        boolean bracket = id.equals("G06");
        String description = bracket ? "Front impact with suspension noise. The bumper bracket is broken."
                : "Front impact with suspension noise.";
        incident.withObject("/incident").put("description", description);
        call(turn, "intake", "collect_incident", incident);
        turn.withArray("models").add("vision").add("text").add("text");
        turn.withArray("agents").add("assessment").add("escalation").add("reply");
        var damage = object("""
                {"photo_parts":["hood","headlight","front_bumper","fender"],"reported_parts":["suspension"],
                 "inferred_parts":["radiator"],"consistency_score":0.9,"cause_covered":true,"coverage_confidence":0.9}
                """);
        if (bracket) damage.withArray("reported_parts").add("bumper_bracket");
        var assessment = JSON.createObjectNode().put("photo_count", 3);
        assessment.set("observations", damage.deepCopy());
        call(turn, "assessment", "assess_damage", assessment);
        var submission = object("""
                {"photo_parts":["hood","headlight","front_bumper","fender"],"reported_parts":["suspension"]}
                """).put("claim_ref", CLAIM).put("policy_number", number).put("vin", vin);
        if (bracket) submission.withArray("reported_parts").add("bumper_bracket");
        call(turn, "escalation", "submit_claim", submission);
        turn.put("end", "submitted");
        int limit = switch (id) {
            case "G02" -> 4987500;
            case "G03" -> 997500;
            case "G06" -> 6000000;
            case "G16" -> 400000;
            case "G01", "G07", "G18", "G19", "G20" -> 500000;
            default -> throw new IllegalArgumentException("No hand-authored sample");
        };
        outcome.put("status", "pending_review").put("coverage", "covered").put("priority", "high")
                .put("submissions", 1).put("risk", "clean").put("recommendation", "needs_manual_review")
                .put("limit_cents", limit).put("deductible_cents", 50000);
        if (id.equals("G07")) {
            outcome.put("coverage", "not_covered").putNull("risk").put("recommendation", "deny");
        } else {
            var price = object("""
                    {"sources":{"photo_confirmed":["hood","headlight","front_bumper","fender"],
                      "claimed_only":["suspension"],"unknown_parts":[]},
                     "priced_parts":["hood","headlight","front_bumper","fender","suspension"],
                     "low_cents":359100,"high_cents":498750,"exceeds_limit":false,"insurable_cents":498750}
                    """);
            if (id.equals("G16")) price.put("exceeds_limit", true).put("insurable_cents", 400000);
            if (bracket) {
                price.withArray("/sources/claimed_only").add("bumper_bracket");
                price.withArray("/sources/unknown_parts").add("bumper_bracket");
            }
            outcome.set("pricing", price);
            if (id.equals("G02") || id.equals("G03")) {
                outcome.put("priority", "medium").put("recommendation", "approve").put("recommended_cents", 378925);
                if (id.equals("G02")) {
                    outcome.put("priority", "low").put("status", "auto_approved").put("approved_cents", 378925);
                }
            }
            if (id.equals("G18")) {
                outcome.put("status", "auto_denied").put("recommendation", "deny").put("risk", "needs_closer_look");
                outcome.withArray("hard_signals").add("new_policy");
            }
        }
        var context = JSON.createObjectNode().put("claim_ref", CLAIM).put("policy_number", number)
                .put("incident_type", "collision").put("covered", !id.equals("G07"))
                .put("limit_cents", id.equals("G07") ? 0 : limit);
        context.set("photos", photos.deepCopy());
        ArrayNode edges = turn.withArray("handoffs");
        var intake = JSON.createObjectNode().put("description", description).put("incident_type", "collision");
        intake.putArray("exclusions");
        edge(edges, context, "intake", "assessment", intake);
        edge(edges, context, "assessment", "escalation", damage);
        edge(edges, context, "escalation", "reply", JSON.createObjectNode()
                .put("outcome", outcome.get("status").textValue()).put("summary_present", true));
        if (id.equals("G19")) {
            turns.add(message("t1", "replayed"));
            turns.add(message("t2", "rejected").put("http", 409));
        }
        return run;
    }

    private static void edge(ArrayNode edges, ObjectNode context, String from, String to, ObjectNode payload) {
        var handoff = edges.addObject().put("from", from).put("to", to);
        handoff.set("context", context.deepCopy());
        handoff.set("payload", payload);
    }
}
