package io.github.ynvbalu.claims.observability;

/** The complete export vocabulary. No URL, prompt, tool payload or free-form output. */
public enum Operation {
    START("customer.start", "span", "new_session"),
    MESSAGE("customer.message", "span", "customer_turn"),
    HISTORY("customer.history", "span", "session_lookup"),
    POLICY("adjuster.policy", "span", "policy_request"),
    QUEUE("adjuster.queue", "span", "review_queue"),
    REVIEW("adjuster.review", "span", "review_request"),
    DECISION("adjuster.decision", "span", "decision_request"),
    PHOTO("adjuster.photo", "span", "evidence_request"),
    AUDIT("adjuster.history", "span", "history_request"),
    RUNTIME("runtime.invoke", "chain", "claim_turn"),
    INTAKE("intake", "agent", "claim_details"),
    ASSESSMENT("assessment", "agent", "intake_context"),
    ESCALATION("escalation", "agent", "assessment_context"),
    REPLY("reply", "agent", "recorded_outcome"),
    TO_ASSESSMENT("handoff.intake.assessment", "event", "intake_context"),
    TO_ESCALATION("handoff.assessment.escalation", "event", "assessment_context"),
    TO_REPLY("handoff.escalation.reply", "event", "recorded_outcome"),
    PHOTOS("check_photos", "tool", "evidence_references"),
    IDENTIFY("identify_policy", "tool", "policy_lookup"),
    COVERAGE("verify_coverage", "tool", "incident_type"),
    COLLECT("collect_incident", "tool", "extracted_fields"),
    DAMAGE("assess_damage", "tool", "damage_observations"),
    SUBMIT("submit_claim", "tool", "validated_assessment"),
    TEXT("model.text", "generation", "text"),
    VISION("model.vision", "generation", "text_and_photos");

    final String name;
    final String type;
    final String input;

    Operation(String name, String type, String input) {
        this.name = name;
        this.type = type;
        this.input = input;
    }
}
