"""Capture only the event types observed in this local ADK session."""

import os
import re
from datetime import UTC, datetime
from pathlib import Path

from dotenv import dotenv_values

APP = Path(__file__).resolve().parents[1]
AGENTS = {
    "intake_agent": "Intake",
    "assessment_agent": "Assessment",
    "escalation_agent": "Escalation",
    "reply_agent": "Reply",
}
TOOLS = {
    "start_claim_intake": "Incident",
    "identify_policy": "Policy lookup",
    "record_damage_evidence": "Damage evidence",
    "verify_coverage": "Coverage check",
    "check_claim_history": "Claim history",
    "estimate_repair_cost": "Repair estimate",
    "classify_claim_priority": "Priority classification",
    "recommend_decision": "Recommendation",
    "package_for_adjuster": "Review package",
    "finish_task": "Task completion",
    "log_outcome": "Outcome record",
}
HANDOFFS = {
    "assessment": "To assessment / incident, policy and photos",
    "escalation": "To escalation / coverage, risk and repair estimate",
    "reply": "To reply / claim assessment and priority",
}
ACTIONS = {
    "message": "Message received",
    "response": "Agent response",
    "error": "Tool returned an error",
}


def data_dir():
    source = Path(os.getenv("CLAIMS_ENV_FILE") or APP / ".env").expanduser()
    configured = os.getenv("CLAIMS_DATA_DIR")
    if configured is None and source.is_file():
        configured = dotenv_values(source, interpolate=False).get("CLAIMS_DATA_DIR")
    return (APP / (configured or ".local/data")).resolve()


def capture(events):
    """Collapse each ADK event into allowlisted codes. Never serialize the raw event."""
    rows = []
    callers = {}
    for event in events:
        when = datetime.fromtimestamp(event.timestamp, UTC).strftime("%H:%M:%S")
        author = event.author
        output = event.output
        facts = output.get("claim_context") if isinstance(output, dict) else None
        if facts:
            target = (
                "reply"
                if "priority_result" in facts
                else "escalation"
                if "cost_estimate" in facts
                else "assessment"
            )
            rows.append([when, "workflow", "handoff", target])
            continue
        parts = getattr(event.content, "parts", None) or []
        if author == "user" and not any(p.function_response for p in parts):
            rows.append([when, "user", "message", ""])
            continue
        for part in parts:
            if part.function_call and author in AGENTS:
                call = part.function_call
                if call.name in TOOLS:
                    callers[call.name] = author
                    rows.append([when, author, "call", call.name])
            elif part.function_response:
                result = part.function_response
                if result.name in callers:
                    action = "error" if (result.response or {}).get("error") else "return"
                    rows.append([when, callers[result.name], action, result.name])
            elif author in AGENTS and part.text and not part.thought:
                rows.append([when, author, "response", ""])
    return rows


def validate(rows):
    if not isinstance(rows, list):
        raise ValueError("Expected a list of events")
    for when, author, action, code in rows:
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d", when, re.ASCII):
            raise ValueError("Invalid time")
        if author == "workflow" and action == "handoff" and code in HANDOFFS:
            continue
        if author == "user" and action == "message" and code == "":
            continue
        if author in AGENTS and (
            (action == "response" and code == "")
            or (action in ("call", "return", "error") and code in TOOLS)
        ):
            continue
        raise ValueError("Unexpected event")


def complete_trace(rows):
    """Do not promote a partial trace to a passing four-agent check."""
    stages = []
    for _, author, action, code in rows:
        if action == "handoff":
            stages.append(code)
        elif author in AGENTS and author not in stages:
            stages.append(author)
    return stages == [
        "intake_agent",
        "assessment",
        "assessment_agent",
        "escalation",
        "escalation_agent",
        "reply",
        "reply_agent",
    ]


def save(cid, rows, confirmed):
    """Bind sanitized observations to this claim, independently of portal lifetime."""
    validate(rows)
    from claims_core.storage import LocalStore

    directory = data_dir()
    if not (directory / "claims.sqlite3").is_file():
        raise SystemExit("Use the same CLAIMS_DATA_DIR as the running portals.")
    store = LocalStore(directory)
    if not store.read("escalations", cid):
        raise SystemExit("The selected data directory does not contain this walkthrough.")
    store.collection("demo_evidence").document(cid).set(
        {"claim_id": cid, "events": rows, "confirmed": confirmed}
    )


def source_label(run):
    return {"local": "LOCAL", "api": "AWS API", "browser": "AWS BROWSER"}[run.get("mode", "local")]
