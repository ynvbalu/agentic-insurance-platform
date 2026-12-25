"""Simulate browser observations without sending messages or submitting decisions."""

import importlib.util
import json
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from claims_core.claims import NEW_POLICY_WINDOW_DAYS

APP = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("walkthrough", APP / "scripts/walkthrough.py")
walk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(walk)


def events():
    facts = {
        "claim_id": "CLM-A",
        "policy_number": "POL-A",
        "incident": {},
        "policy": {},
        "evidence": {"photo_refs": ["a", "b", "c"]},
    }
    result = []
    for author in walk.AGENTS:
        result.append(SimpleNamespace(author=author, output=None))
        if author == "assessment_agent":
            facts.update(coverage_result={}, risk_result={}, cost_estimate={})
        if author == "escalation_agent":
            facts.update(priority_result={})
        if author != "reply_agent":
            result.append(
                SimpleNamespace(author="workflow", output={"claim_context": facts.copy()})
            )
    return result


def test_requires_all_agents_and_three_handoffs_in_order():
    flow = events()
    assert walk.verified_flow(flow, "CLM-A", "POL-A")
    for i in range(len(flow)):
        assert not walk.verified_flow(flow[:i] + flow[i + 1 :], "CLM-A", "POL-A")
    flow[3].output["claim_context"].pop("risk_result")
    assert not walk.verified_flow(flow, "CLM-A", "POL-A")


@pytest.mark.parametrize("key", ["claim_id", "policy_number", "evidence"])
def test_reject_inconsistent_handoff(key):
    flow = events()
    del flow[5].output["claim_context"][key]
    assert not walk.verified_flow(flow, "CLM-A", "POL-A")


@pytest.mark.parametrize(
    "scenario", ["approved", "other_amount", "duplicate", "auto_denied", "unconfirmed"]
)
def test_guided_run(monkeypatch, capsys, scenario):
    row = {"claim_id": "CLM-A", "policy_number": "POL-A"}
    photos = sorted((APP / "data/seed/photos/CLM-93776584").glob("*.webp"))
    pending = scenario != "auto_denied"
    posts = []

    def handle(request):
        nonlocal pending
        path = request.url.path
        if request.method == "POST":
            posts.append(path)
            assert path == "/api/policies"
            policy = json.loads(request.content)
            loss = date.today() - timedelta(days=1)
            assert (
                loss - date.fromisoformat(policy["effective_date"])
            ).days >= NEW_POLICY_WINDOW_DAYS
            assert policy["limits"] == 5000 and policy["deductible"] == 500
            assert len(policy["vin"]) == 17
            result = row
        elif path == "/api/queue":
            result = [row] if pending else []
        elif path == "/api/walkthrough/check":
            result = {"verified": False}
        elif path == "/api/walkthrough/CLM-A":
            result = {"verified": True, "pending": pending, "approved": not pending}
            pending = False
        elif path == "/api/claims/CLM-A":
            result = dict(
                row,
                status="pending_review",
                coverage_result={"status": "covered"},
                risk_result={"risk_flag": "clean"},
                priority_result={"priority": "high"},
                recommendation={"recommended_action": "needs_manual_review"},
                cost_estimate={"estimated_cost_low": 4770, "estimated_cost_high": 6625},
            )
        elif path.startswith("/api/claims/CLM-A/photos/"):
            return httpx.Response(200, content=photos[int(path[-1])].read_bytes())
        elif path == "/api/history":
            decision = "approved:100.0" if scenario == "other_amount" else "approved:4859.0"
            result = [dict(row, final_decision=decision)] * (2 if scenario == "duplicate" else 1)
        else:
            pytest.fail(path)
        return httpx.Response(200, json=result)

    client = httpx.Client
    monkeypatch.setattr(
        walk.httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(handle), **kw)
    )
    answers = iter(["", "", "", "n" if scenario == "unconfirmed" else "yes"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    args = (APP, "http://customer.test", "http://adjuster.test")
    if scenario == "approved":
        walk.guide(*args)
        output = capsys.readouterr().out
        assert all(f"[{i}/12]" in output for i in range(1, 13))
        assert "approved once" in output
    else:
        with pytest.raises(SystemExit):
            walk.guide(*args)
        assert "approved once" not in capsys.readouterr().out
    assert posts == ["/api/policies"]
