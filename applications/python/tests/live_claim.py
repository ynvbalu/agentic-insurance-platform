"""Run from applications/python with .venv/bin/python tests/live_claim.py.

Uses live Mistral quota and bundled demo images. All records are temporary.
"""

import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient


def main(directory):
    os.environ.update(
        CLAIMS_STORE="local",
        AGENT_BACKEND="local",
        CLAIMS_DATA_DIR=directory,
        CLAIMS_EVIDENCE_BUCKET="",
        CLAIMS_GCS_BUCKET="",
        LITELLM_LOCAL_MODEL_COST_MAP="True",
    )
    from adjuster_portal.app import app as adjuster
    from client_portal import runner_service
    from client_portal.app import app
    from insurance_claim_agent import agent

    if not os.getenv("MISTRAL_API_KEY", "").strip():
        sys.exit("Missing MISTRAL_API_KEY")
    subprocess.run(
        [
            str(Path(sys.executable).with_name("claims-data")),
            "seed",
            "--source",
            "../../shared/data/seed",
            "--apply",
        ],
        check=True,
        stdout=subprocess.DEVNULL,
    )
    handoffs = []
    authors = []
    original_events = runner_service._events

    async def observe(*args, **kwargs):
        async for event in original_events(*args, **kwargs):
            name = event.get("author", "")
            if name in agents and name not in authors:
                print("Agent", name)
                authors.append(name)
            yield event

    agents = [
        a.name
        for a in (
            agent.intake_agent,
            agent.assessment_agent,
            agent.escalation_agent,
            agent.reply_agent,
        )
    ]
    runner_service._events = observe

    # Observe the actual ADK node outputs in this test process only.
    def watch(node):
        original = node._func

        def capture(ctx, node_input):
            output = original(ctx, node_input)
            facts = output["claim_context"]
            print(node.name, sorted(facts))
            handoffs.append((facts.get("claim_id"), set(facts)))
            return output

        node._func = capture

    for node in (agent.assessment_context, agent.escalation_context, agent.reply_context):
        watch(node)

    def show(response):
        response.raise_for_status()
        return response.json()

    with TestClient(app) as c, TestClient(adjuster) as a:
        new = show(
            a.post(
                "/api/policies",
                json=dict(
                    policyholder_name="Taylor Demo",
                    vin="5YJSA1E26HF000789",
                    listed_drivers=["Taylor Demo"],
                    collision=True,
                    comprehensive=True,
                    deductible=500,
                    limits=5000,
                    effective_date="2026-01-01",
                    expiration_date="2027-12-15",
                    exclusions=[],
                ),
            )
        )
        sid = show(c.post("/api/session", json={"policy_number": new["policy_number"]}))[
            "session_id"
        ]
        u = "/api/session/" + sid
        assert show(c.get(u + "/history"))["transcript"]
        first = show(
            c.post(
                u + "/message",
                data={
                    "text": "I am Taylor Demo. My VIN is 5YJSA1E26HF000789. On December 20 2026 at 2 PM on Kirk Street in Springfield I drove into a stationary pole. The car cannot be driven. No injuries, no other party, police report filed. I was driving for personal use. "
                },
            )
        )
        files = [
            ("images", (f.name, f.read_bytes(), "image/webp"))
            for f in sorted(Path("../../shared/data/sample-photos/CLM-93776584").glob("*.webp"))
        ]
        r = show(
            c.post(
                u + "/message",
                data={
                    "text": "My VIN is 5YJSA1E26HF000789. The front bumper is torn, hood bent, left headlight broken and there is a grinding noise from the front suspension. Here are three damage photos."
                },
                files=files,
            )
        )
        cid = r.get("claim_id") or first.get("claim_id")
        assert cid and authors == agents, (
            "Incomplete workflow. Check if Mistral requested more information."
        )
        assert len(handoffs) == 3
        expected = {"claim_id", "incident", "policy_number", "policy", "evidence"}
        for (received, fields), added in zip(
            handoffs,
            [set(), {"coverage_result", "risk_result", "cost_estimate"}, {"priority_result"}],
            strict=True,
        ):
            expected.update(added)
            assert received == cid and expected <= fields
        url = "/api/claims/" + cid
        claim = show(a.get(url))
        assert claim["status"] == "pending_review" and "No final decision" in r["reply_text"]
        assert claim["policy_number"] == new["policy_number"]
        for i, (_, file) in enumerate(files):
            assert a.get(url + "/photos/" + str(i)).content == file[1]
        assert len(files) == 3

        def queued():
            return any(row["claim_id"] == cid for row in show(a.get("/api/queue")))

        assert queued()
        print(cid, "pending review, 3 photos verified")
        decision = {"action": "approve", "amount": 4859, "reason": "Synthetic end-to-end test"}
        assert a.post(url + "/decision", json={**decision, "amount": 5001}).status_code == 400
        assert queued()
        show(a.post(url + "/decision", json=decision))
        assert a.post(url + "/decision", json=decision).status_code == 409
        assert not queued() and show(a.get(url))["status"] == "resolved"
        history = [row for row in show(a.get("/api/history")) if row["claim_id"] == cid]
        assert len(history) == 1 and history[0]["final_decision"] == "approved:4859.0"
        print("PASS: $4,859 recorded once. Over-limit and duplicate approvals rejected.")


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Run without Python optimization so checks are enabled.")
    with TemporaryDirectory() as directory:
        main(directory)
