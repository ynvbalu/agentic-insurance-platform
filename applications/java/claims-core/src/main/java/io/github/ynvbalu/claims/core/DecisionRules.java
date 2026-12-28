package io.github.ynvbalu.claims.core;

import java.math.BigDecimal;
import java.time.Instant;
import java.util.*;

import static io.github.ynvbalu.claims.core.ClaimRules.*;
import static io.github.ynvbalu.claims.core.RepairRules.*;

/** Deterministic transitions. The caller supplies the current state and owns persistence. */
public final class DecisionRules {
    private DecisionRules() {}

    public record Priority(String priority, String reason) {}
    public record Recommendation(String recommendedAction, BigDecimal recommendedAmount, String reason) {}
    public record Assessment(CoverageResult coverageResult, Risk riskResult, Estimate costEstimate,
                             Priority priorityResult, Recommendation recommendation) {}
    public record Decision(String action, BigDecimal amount, String reason) {}
    public record Log(String claimId, String policyNumber, String systemPriority, String finalDecision,
                      boolean matchedSystemSuggestion, String overrideReason, String adjusterNotes,
                      String loggedAt, Boolean autoApproved, Boolean autoDenied) {}
    public record Outcome(String claimId, String policyNumber, BigDecimal policyLimit, Assessment assessment,
                          String status, String queuedAt, String resolvedAt, List<History> history, Log claimsLog) {
        public Outcome {
            history = List.copyOf(history);
        }

        public boolean autoApproved() {
            return status.equals("auto_approved");
        }

        public boolean autoDenied() {
            return status.equals("auto_denied");
        }

        public BigDecimal approvedAmount() {
            return autoApproved() ? assessment.recommendation.recommendedAmount : null;
        }

        public String denialReason() {
            return autoDenied() ? assessment.recommendation.reason : null;
        }
    }

    // Python's textual decision and reason fields preserve a trailing .0 for whole dollars.
    private static String dollars(BigDecimal amount) {
        String value = amount.stripTrailingZeros().toPlainString();
        return value.contains(".") ? value : value + ".0";
    }

    private static Priority priority(CoverageResult coverage, Risk risk, Estimate cost) {
        if ("not_covered".equals(coverage.status())) {
            return new Priority("high", "Coverage is not covered: " + coverage.reason());
        }
        var reasons = new ArrayList<String>();
        var high = cost.estimatedCostHigh();
        var limit = cost.policyLimit();
        var half = limit.multiply(new BigDecimal("0.50"));
        var tenth = limit.movePointLeft(1);
        if (cost.pricedParts().isEmpty() || !cost.unknownParts().isEmpty()) reasons.add("Incomplete pricing requires adjuster review.");
        if (!"covered".equals(coverage.status())) reasons.add("coverage status is '" + coverage.status() + "'");
        if (!"clean".equals(risk.riskFlag())) reasons.add("risk flag is not clean");
        String amount = "estimated cost high end ($" + dollars(high) + ")";
        if (high.compareTo(half) > 0) {
            reasons.add(amount + String.format(Locale.US, " exceeds 50%% of the policy limit ($%,.2f)", half));
        }
        if (cost.exceedsLimit()) {
            reasons.add(amount + " exceeds the policy's coverage limit ($" + dollars(limit) + ")");
        }
        if (!reasons.isEmpty()) return new Priority("high", String.join("; ", reasons));
        if (high.compareTo(tenth) > 0) {
            return new Priority("medium", "Coverage is clear and risk is clean, but " + amount
                    + String.format(Locale.US, " exceeds 10%% of the policy limit ($%,.2f).", tenth));
        }
        return new Priority("low", "Coverage is clear, no risk flags, and cost is within the low-priority range.");
    }

    private static Recommendation recommend(CoverageResult coverage, Risk risk, Estimate cost, Priority priority) {
        if (!priority.priority.equals("high")) {
            var midpoint = cost.estimatedCostLow().add(cost.estimatedCostHigh()).divide(BigDecimal.valueOf(2));
            var net = midpoint.min(cost.insurableAmount()).subtract(coverage.deductible()).max(BigDecimal.ZERO);
            return new Recommendation("approve", cents(net),
                    "Coverage is covered and risk is clean (priority: " + priority.priority + ").");
        }
        if (coverage.status().equals("not_covered")) return new Recommendation("deny", null, coverage.reason());
        if (!risk.hardFraudSignals().isEmpty()) {
            return new Recommendation("deny", null, "Hard fraud signal(s) " + quoted(risk.hardFraudSignals())
                    + ": " + risk.reason());
        }
        return new Recommendation("needs_manual_review", null, priority.reason);
    }

    public static Outcome submit(Claim claim, Parts proposed, Map<String, Price> pricing, List<History> history,
                                 Set<String> vinHolders, String queuedAt, Outcome existing) {
        if (existing != null) {
            if (!existing.claimId.equals(claim.claimId()) || !existing.policyNumber.equals(claim.policy().policyNumber())) {
                throw new IllegalArgumentException("Existing claim identity mismatch");
            }
            return existing;
        }
        Instant.parse(queuedAt);
        var coverage = coverage(claim);
        boolean excluded = coverage.status().equals("not_covered");
        var risk = excluded ? null : risk(claim, history, vinHolders);
        var cost = excluded ? null : estimate(claim, proposed, pricing);
        var priority = priority(coverage, risk, cost);
        var rec = recommend(coverage, risk, cost, priority);
        var assessment = new Assessment(coverage, risk, cost, priority, rec);
        boolean approve = priority.priority.equals("low") && rec.recommendedAction.equals("approve");
        boolean deny = rec.recommendedAction.equals("deny") && risk != null && !risk.hardFraudSignals().isEmpty();
        String status = approve ? "auto_approved" : deny ? "auto_denied" : "pending_review";
        var entries = new ArrayList<>(history);
        if (entries.stream().noneMatch(h -> claim.claimId().equals(h.claimId()))) {
            entries.add(new History(claim.claimId(), claim.incident().incidentDate(), claim.cause().incidentType(),
                    cost == null ? BigDecimal.ZERO : cost.insurableAmount()));
        }
        Log log = null;
        if (approve || deny) {
            String decision = approve ? "approved:" + (rec.recommendedAmount.signum() == 0
                    ? "0" : dollars(rec.recommendedAmount)) : "denied";
            log = new Log(claim.claimId(), claim.policy().policyNumber(), priority.priority, decision,
                    true, "", null, queuedAt, approve ? true : null, deny ? true : null);
        }
        return new Outcome(claim.claimId(), claim.policy().policyNumber(), claim.policy().terms().coverage().limits(),
                assessment, status, queuedAt,
                log == null ? null : queuedAt, entries, log);
    }

    public static Outcome resolve(Outcome current, Decision decision, String loggedAt) {
        if (!current.status.equals("pending_review")) throw new IllegalStateException("Claim already resolved");
        Instant.parse(loggedAt);
        String action = decision.action;
        if (!"approve".equals(action) && !"deny".equals(action)) {
            throw new IllegalArgumentException("Action must be approve or deny.");
        }
        String result = "denied";
        if (action.equals("approve")) {
            var amount = decision.amount;
            if (amount == null) {
                throw new Violation(ClaimTrace.Reason.APPROVAL_AMOUNT_REQUIRED, "An approval amount is required and must be finite.");
            }
            if (amount.signum() < 0) throw new Violation(ClaimTrace.Reason.NEGATIVE_APPROVAL_AMOUNT, "Approval amount cannot be negative.");
            var limit = current.policyLimit;
            if (amount.compareTo(limit) > 0) {
                throw new Violation(ClaimTrace.Reason.APPROVAL_EXCEEDS_POLICY_LIMIT, "Approval amount cannot exceed the policy limit of " + cents(limit) + ".");
            }
            result = "approved:" + dollars(amount);
        }
        var rec = current.assessment.recommendation.recommendedAction;
        boolean match = rec.equals("needs_manual_review") || rec.equals(action);
        String notes = Objects.requireNonNullElse(decision.reason, "");
        var log = new Log(current.claimId, current.policyNumber, current.assessment.priorityResult.priority,
                result, match, match ? "" : notes, notes, loggedAt, null, null);
        return new Outcome(current.claimId, current.policyNumber, current.policyLimit, current.assessment, "resolved",
                current.queuedAt, loggedAt, current.history, log);
    }
}
