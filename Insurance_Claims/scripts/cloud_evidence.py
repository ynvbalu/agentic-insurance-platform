"""Private, allowlisted cloud observations for later offline report generation."""

import json
import os
import re
import tempfile
from datetime import datetime

from demo_evidence import APP, complete_trace, validate

STORE = APP / ".local" / "aws-evidence"


def location(run, mode):
    if not re.fullmatch("[a-f0-9]{16}", run) or mode not in ("api", "browser"):
        raise ValueError("Invalid selector")
    return STORE / f"{run}-{mode}.json"


def save(run, mode, claim, decision, events):
    from report import money

    path = location(run, mode)
    validate(events)
    if (
        not complete_trace(events)
        or decision["final_decision"] != "approved:4859.0"
        or len(claim["evidence"]["photo_refs"]) != 3
        or claim["status"] != "resolved"
        or claim["claim_id"] != decision["claim_id"]
        or claim["policy_number"] != decision["policy_number"]
    ):
        raise ValueError("Incomplete evidence")
    coverage = claim["policy"]["coverage"]
    cost = claim["cost_estimate"]
    amounts = [
        coverage["limits"],
        coverage["deductible"],
        cost["estimated_cost_low"],
        cost["estimated_cost_high"],
    ]
    for amount in amounts:
        money(amount)

    def choice(group, key, allowed):
        value = claim[group][key]
        return value if value in allowed else "unknown"

    suffix = claim["claim_id"][-4:]
    if not re.fullmatch("[A-F0-9]{4}", suffix):
        raise ValueError("Invalid claim")
    facts = dict(
        mode=mode,
        suffix=suffix,
        status=claim["status"],
        decision=decision["final_decision"],
        photo_count=len(claim["evidence"]["photo_refs"]),
        events=events,
        amounts=amounts,
        queued=datetime.fromisoformat(claim["queued_at"]).isoformat(),
        decided=datetime.fromisoformat(decision["logged_at"]).isoformat(),
        priority=choice("priority_result", "priority", ("high", "medium", "low")),
        risk=choice("risk_result", "risk_flag", ("clean", "needs_closer_look")),
        covered=choice("coverage_result", "status", ("covered", "not_covered", "needs_review")),
        action=choice(
            "recommendation", "recommended_action", ("approve", "deny", "needs_manual_review")
        ),
    )
    STORE.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=STORE, mode="w", delete=False) as tmp:
        json.dump(facts, tmp)
    os.replace(tmp.name, path)


def read(run, mode):
    from report import summarize

    facts = json.loads(location(run, mode).read_text())
    if facts["mode"] != mode or not re.fullmatch("[A-F0-9]{4}", facts["suffix"]):
        raise ValueError("Unexpected evidence")
    events = facts["events"]
    validate(events)
    if (
        not complete_trace(events)
        or facts["status"] != "resolved"
        or facts["decision"] != "approved:4859.0"
        or facts["photo_count"] != 3
    ):
        raise ValueError("Incomplete workflow")
    limit, deductible, low, high = facts["amounts"]
    cid = "CLM-" + facts["suffix"]
    claim = dict(
        claim_id=cid,
        status=facts["status"],
        policy_number=None,
        queued_at=facts["queued"],
        policy={"coverage": dict(limits=limit, deductible=deductible)},
        cost_estimate=dict(estimated_cost_low=low, estimated_cost_high=high),
        priority_result=dict(priority=facts["priority"]),
        risk_result=dict(risk_flag=facts["risk"]),
        coverage_result=dict(status=facts["covered"]),
        recommendation=dict(recommended_action=facts["action"]),
        verified_photos=facts["photo_count"],
    )
    log = dict(
        claim_id=cid,
        policy_number=None,
        logged_at=facts["decided"],
        final_decision=facts["decision"],
    )
    return summarize(
        cid,
        dict(
            escalations=claim,
            claims_log=log,
            demo_evidence=dict(claim_id=cid, events=events, confirmed=True),
        ),
        mode,
    )
