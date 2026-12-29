package io.github.ynvbalu.claims.runtime;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.github.ynvbalu.claims.core.storage.DocumentStore;

import java.util.List;

/** Project the committed assessment and customer-visible decision without reimplementing the rules. */
final class SavedOutcome {
    private SavedOutcome() {}

    static void append(ObjectNode run, DocumentStore db, DurableTurns.Checkpoint state, JsonNode history) {
        var claims = db.list("escalations");
        var logs = db.list("claims_log");
        long decisions = logs.stream().map(DocumentStore.Document::fields)
                .filter(log -> !log.path("auto_approved").asBoolean() && !log.path("auto_denied").asBoolean()).count();
        run.put("adjuster_decisions", decisions);
        var out = run.putObject("outcome").put("submissions", claims.size());
        var last = run.required("turns").required(run.get("turns").size() - 1);
        out.put("status", last.required("end").asText());
        out.putArray("hard_signals");
        for (var key : List.of("coverage", "risk", "priority", "recommendation", "recommended_cents",
                "approved_cents", "deductible_cents", "limit_cents", "pricing")) out.putNull(key);
        if (claims.isEmpty()) {
            if (!history.required("claim_id").isNull() || !logs.isEmpty()) throw new IllegalStateException("Orphan decision");
            return;
        }
        var row = claims.getFirst().fields();
        var visible = history.required("outcome");
        if (!state.owner().equals(row.required("owner").asText())
                || !state.claim().claimId().equals(row.required("claim_id").asText())
                || !history.required("claim_id").equals(row.get("claim_id"))
                || !visible.required("status").equals(row.required("status"))) {
            throw new IllegalStateException("Customer and store disagree");
        }
        out.set("status", row.required("status"));
        out.set("coverage", row.requiredAt("/coverage_result/status"));
        var risk = row.required("risk_result");
        if (!risk.isNull()) {
            out.set("risk", risk.required("risk_flag"));
            out.set("hard_signals", risk.required("hard_fraud_signals"));
        }
        out.set("priority", row.requiredAt("/priority_result/priority"));
        out.set("recommendation", row.requiredAt("/recommendation/recommended_action"));
        money(out, "recommended_cents", row.requiredAt("/recommendation/recommended_amount"));
        money(out, "approved_cents", visible.path("approved_amount"));
        money(out, "deductible_cents", row.requiredAt("/coverage_result/deductible"));
        money(out, "limit_cents", row.requiredAt("/policy/coverage/limits"));
        var cost = row.required("cost_estimate");
        if (cost.isNull()) return;

        var price = out.putObject("pricing");
        var sources = price.putObject("sources");
        sources.putArray("photo_confirmed");
        sources.putArray("claimed_only");
        sources.set("unknown_parts", cost.required("unknown_parts"));
        price.set("priced_parts", cost.required("priced_parts"));
        var lines = cost.required("part_provenance");
        int count = 0;
        for (String list : List.of("priced_parts", "unknown_parts")) {
            for (var part : cost.required(list)) {
                var source = lines.required(part.textValue()).required("provenance").textValue();
                sources.withArrayProperty(source).add(part);
                count++;
            }
        }
        if (lines.size() != count) throw new IllegalStateException("Unaccounted price source");
        price.set("exceeds_limit", cost.required("exceeds_limit"));
        money(price, "low_cents", cost.required("estimated_cost_low"));
        money(price, "high_cents", cost.required("estimated_cost_high"));
        money(price, "insurable_cents", cost.required("insurable_amount"));
    }

    private static void money(ObjectNode out, String key, JsonNode value) {
        if (value.isNull() || value.isMissingNode()) return;
        if (!value.isNumber()) throw new IllegalStateException("Invalid amount");
        out.put(key, value.decimalValue().movePointRight(2).longValueExact());
    }
}
