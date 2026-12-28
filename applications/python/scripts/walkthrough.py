"""Interactive, synthetic local claim. The adjuster alone submits the decision."""

import secrets
from datetime import date, timedelta

import httpx

AGENTS = ["intake_agent", "assessment_agent", "escalation_agent", "reply_agent"]
AMOUNT = 4859


def verified_flow(events, claim_id, policy_number):
    """Check actual ADK events in order without exposing prompts or tool payloads."""
    if not claim_id or not policy_number:
        return False
    stage = 0
    needed = {"incident", "policy", "evidence"}
    for event in events:
        if stage % 2 == 0:
            if event.author == AGENTS[stage // 2]:
                stage += 1
                if stage == 2 * len(AGENTS) - 1:
                    return True
            continue
        output = event.output
        facts = output.get("claim_context") if isinstance(output, dict) else None
        if not facts:
            continue
        if (
            facts.get("claim_id") != claim_id
            or facts.get("policy_number") != policy_number
            or not needed.issubset(facts)
            or len((facts.get("evidence") or {}).get("photo_refs", [])) != 3
        ):
            return False
        if stage == 1:
            needed.update(("coverage_result", "risk_result", "cost_estimate"))
        elif stage == 3:
            needed.add("priority_result")
        stage += 1
    return False


def register_progress():
    """Add a read-only check to the managed loopback customer portal only."""
    from claims_core.storage import get_store
    from client_portal import routers, runner_service
    from demo_evidence import capture
    from fastapi import Request

    @routers.router.get("/walkthrough/{claim_id}", include_in_schema=False)
    async def progress(claim_id: str, request: Request):
        sessions = (
            get_store()
            .collection("client_sessions")
            .query(
                filters=[
                    ("claim_id", "==", claim_id),
                    ("local_instance", "==", runner_service.LOCAL_SESSION_INSTANCE),
                ]
            )
        )
        if len(sessions) != 1:
            return {"verified": False}
        sid, state = next(iter(sessions.items()))
        session = await runner_service._get_local_runner().session_service.get_session(
            app_name=runner_service.APP_NAME, user_id=state["user_id"], session_id=sid
        )
        claim = get_store().read("escalations", claim_id) or {}
        if not session or not verified_flow(session.events, claim_id, claim.get("policy_number")):
            return {"verified": False}
        history = routers.get_history(request, sid)
        outcome = history.get("outcome") or {}
        return {
            "verified": True,
            "events": capture(session.events),
            "pending": outcome.get("status") == "pending_review",
            "approved": outcome.get("status") == "approved"
            and outcome.get("approved_amount") == AMOUNT,
        }


def step(number, text):
    print(f"\n[{number}/12] {text}")


def get(client, path):
    return client.get(path).raise_for_status().json()


def guide(app, customer_url, adjuster_url, *, record=None):
    photos = sorted((app.parent.parent / "shared/data/sample-photos/CLM-93776584").glob("*.webp"))
    if len(photos) != 3:
        raise SystemExit("Restore all three bundled WebP files before starting.")
    print("Use synthetic details only. Live chat sends text and photos to Mistral and uses quota.")
    print("Mistral may ask follow-up questions or give a different estimate. No money moves.")
    with (
        httpx.Client(base_url=customer_url, trust_env=False) as customer,
        httpx.Client(base_url=adjuster_url, trust_env=False) as adjuster,
    ):
        if customer.get("/api/walkthrough/check").status_code != 200:
            raise SystemExit("Restart both managed portals to load the walkthrough.")
        step(1, "Create Taylor Demo’s collision policy with a $5,000 limit and $500 deductible.")
        input("Press Enter to create one new synthetic policy, or Ctrl+C to cancel. ")
        today = date.today()
        # Separate synthetic vehicles keep repeat demos independent of VIN history.
        vin = f"5YJSA1E26HF{secrets.randbelow(1_000_000):06d}"
        policy = (
            adjuster.post(
                "/api/policies",
                json={
                    "policyholder_name": "Taylor Demo",
                    "listed_drivers": ["Taylor Demo"],
                    "vin": vin,
                    "collision": True,
                    "comprehensive": True,
                    "limits": 5000,
                    "deductible": 500,
                    "exclusions": [],
                    "effective_date": (today - timedelta(days=180)).isoformat(),
                    "expiration_date": (today + timedelta(days=185)).isoformat(),
                },
            )
            .raise_for_status()
            .json()
        )
        number = policy["policy_number"]
        print(f"Your new policy is {number}. Use it throughout this demonstration.")
        step(2, f"Open {customer_url} in Chrome. Sign in as client and start a new claim.")
        print("Keep the chat open. Wait for the greeting before sending the incident.")
        step(3, "Copy this incident into chat and send it. Expect a request for evidence.")
        print(
            f"I am Taylor Demo. My policy is {number}. My VIN is {vin}. On {today - timedelta(days=1)} "
            "at 2 PM on Kirk Street in Springfield I hit a stationary pole while driving "
            "for personal use. My car cannot be driven. No injuries or other parties. "
            "I filed a police report. I confirm these details are correct. Please open my claim."
        )
        step(
            4,
            "When asked for damage details, use + to select all three photos and send this message.",
        )
        print(photos[0].parent)
        print(
            f"My VIN is {vin}. The front bumper is torn, the hood is bent, the left "
            "headlight is broken and the front suspension makes a grinding noise. "
            "Here are three photos of the damage."
        )
        print(
            "If asked to confirm the summary, check it before replying. Wait for the review message."
        )
        while True:
            input("Press Enter to check the claim after the assistant finishes. ")
            rows = [r for r in get(adjuster, "/api/queue") if r["policy_number"] == number]
            if not rows:
                if any(r["policy_number"] == number for r in get(adjuster, "/api/history")):
                    raise SystemExit(
                        "This policy already has a decision. Check Resolved for the outcome. Do not submit another decision."
                    )
                print("No pending claim yet. Check the policy number and the latest chat question.")
                continue
            if len(rows) != 1:
                raise SystemExit("Multiple claims match this policy. Review the queue manually.")
            cid = rows[0]["claim_id"]
            trace = f"/api/walkthrough/{cid}"
            progress = get(customer, trace)
            if progress["verified"] and progress["pending"]:
                break
            print(
                "The four agents and three handoffs are not yet verified. Wait for the reply, or Ctrl+C to exit if chat expired."
            )

        path = f"/api/claims/{cid}"
        claim = get(adjuster, path)
        if claim["policy_number"] != number or claim["status"] != "pending_review":
            raise SystemExit("The claim no longer matches this pending review.")
        received = [adjuster.get(f"{path}/photos/{i}").raise_for_status().content for i in range(3)]
        if sorted(received) != sorted(photo.read_bytes() for photo in photos):
            raise SystemExit("Unexpected evidence. Check the photos before deciding.")

        if record:
            record(cid, progress["events"], False)
        step(
            5,
            f"Intake opened {cid} and passed the incident, policy {number} and three photos to assessment.",
        )
        cost = claim["cost_estimate"]
        step(
            6,
            f"Assessment checked coverage ({claim['coverage_result']['status']}) and history "
            f"({claim['risk_result']['risk_flag']}). It passed an estimated "
            f"${cost['estimated_cost_low']:,.2f}–${cost['estimated_cost_high']:,.2f} to escalation.",
        )
        recommendation = claim["recommendation"]["recommended_action"].replace("_", " ")
        step(
            7,
            f"Escalation assigned {claim['priority_result']['priority']} priority, "
            f"reported “{recommendation}” and passed the priority to the reply agent.",
        )
        step(8, "Reply told the customer the claim is pending review. No decision has been made.")
        print(f"Verified four agents and three handoffs for {cid}.")
        step(9, f"Open {adjuster_url} in a second Chrome tab. Sign in as adjuster.")
        step(
            10,
            f"Open {cid} in the queue. Compare all three photos, policy limit, "
            "deductible, estimate and recommendation. Check the reported suspension noise.",
        )
        step(
            11,
            f"As the adjuster, click Approve, replace the amount with {AMOUNT}, "
            "click Submit decision and Confirm once. You choose the amount. No money moves.",
        )
        while True:
            input("Press Enter once the claim appears in Resolved. ")
            result = get(customer, trace)
            if result.get("pending"):
                print("Still pending. Check the adjuster page before submitting again.")
                continue
            break
        records = [r for r in get(adjuster, "/api/history") if r["claim_id"] == cid]
        if (
            not result.get("approved")
            or len(records) != 1
            or records[0]["final_decision"] != f"approved:{AMOUNT:.1f}"
            or any(r["claim_id"] == cid for r in get(adjuster, "/api/queue"))
        ):
            raise SystemExit("The saved decision differs from the sample. Do not submit again.")
        step(
            12,
            f"Refresh the original customer chat for {cid}. Look for “Your claim was approved” and $4,859.00.",
        )
        if input("Do you see that approval? [y/N] ").strip().lower() not in {"y", "yes"}:
            raise SystemExit(
                "Approval saved. Customer display unconfirmed. Reload the original chat."
            )
        if record:
            record(cid, progress["events"], True)
        print(f"Complete — {cid} approved once for $4,859 and confirmed in both portals.")
