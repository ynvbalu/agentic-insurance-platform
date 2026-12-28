"""Capture the synthetic claims-core contract. Check by default, regenerate only on request."""

import argparse
import json
import sys
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import UUID

MODULE = Path(__file__).resolve().parent
PYTHON = MODULE.parents[1] / "Insurance_Claims"
FIXTURE = MODULE.parents[1] / "shared/contracts/claims-v1.json"
sys.path.insert(0, str(PYTHON / "packages/claims_core/src"))

from claims_core import aws, claims, decisions, policies
from claims_core.storage import LocalStore


def scenarios():
    prices = json.loads((PYTHON.parent / "shared/data/seed/parts_pricing.json").read_text())
    visible = ["hood", "front_bumper", "headlight", "fender"]
    policy = {
        "policyholder_name": " Demo Driver ",
        "vin": " demo-vin-01 ",
        "listed_drivers": [" Demo Driver "],
        "collision": True,
        "comprehensive": False,
        "deductible": 500.0,
        "limits": 5000.0,
        "effective_date": "2026-01-01",
        "expiration_date": "2026-12-31",
        "exclusions": ["unlisted_driver"],
    }
    incident = {
        "incident_date": "2026-06-01",
        "incident_time": "09:15",
        "location": "Demo Junction",
        "description": "Front impact at low speed.",
        "driver_name": "Demo Driver",
        "is_drivable": True,
        "anyone_injured": False,
        "other_party_involved": False,
        "other_party_info": "",
        "police_report_filed": False,
    }
    approve = {
        "action": "approve",
        "amount": 4859.0,
        "reason": "Synthetic adjuster review",
    }
    deny = {"action": "deny", "amount": None, "reason": "Synthetic denial"}

    def case(
        name,
        *,
        terms=None,
        loss=None,
        parts=None,
        score=0.9,
        decision=None,
        history=None,
        incident_type="collision",
        pricing=None,
        count=3,
        vin="DEMO-VIN-01",
    ):
        damage = parts if parts is not None else visible
        report = (
            "Suspension noise after impact."
            if parts is None
            else "No further damage reported."
        )
        descriptions = [
            f"Visible damage to {', '.join(damage)}.",
            "Second view.",
            "Close-up.",
        ][:count]
        return {
            "name": name,
            "input": {
                "ids": ["a1234567", "b1234567", "c1234567"],
                "clock": {
                    "created_at": "2026-01-01T12:00:00+00:00",
                    "queued_at": "2026-06-02T12:01:02.123456+00:00",
                    "logged_at": "2026-06-02T13:00:00+00:00",
                },
                "policy": policy | (terms or {}),
                "incident": incident | (loss or {}),
                "lookup_messages": ["My identifier is DEMO-VIN-01."],
                "evidence": {
                    "photo_descriptions": descriptions,
                    "customer_damage_description": report,
                    "consistency_score": score,
                    "consistency_note": "Synthetic photo assessment",
                    "vin": vin,
                    "photo_refs": [f"evidence://sample/{i}" for i in range(count)],
                },
                "coverage": {
                    "incident_type": incident_type,
                    "cause_covered": True,
                    "coverage_confidence": 0.95,
                    "coverage_reasoning": "No exclusion reported",
                },
                "history": history or [],
                "parts": {
                    "photo_parts": damage,
                    "reported_parts": ["radiator", "airbag_system"],
                },
                "pricing": pricing
                or {p: prices[p] for p in [*damage, "suspension"] if p in prices},
                "decision": decision,
            },
        }

    return [
        case("manual_4859", decision=approve),
        case("expired", terms={"expiration_date": "2026-05-31"}, decision=deny),
        case("missing_coverage", incident_type="comprehensive"),
        case("policy_cap", terms={"limits": 3000.0}, decision=approve),
        case("deductible_floor", parts=["headlight"]),
        case("low_boundary", parts=["hood"], terms={"limits": 12000.0}),
        case(
            "medium_boundary", parts=["hood"], terms={"limits": 2400.0}, decision=deny
        ),
        case(
            "hard_risk",
            history=[
                {"date": "2025-06-01", "claim_id": "CLM-PRIOR1"},
                {"date": "2026-01-15", "claim_id": "CLM-PRIOR2"},
            ],
        ),
        case("soft_risk", score=0.69),
        case("vin_mismatch", vin="DEMO-VIN-02"),
        case("insufficient_photos", count=1),
        case("unknown_part", parts=["mirror_cover"]),
        case(
            "rounding",
            parts=["hood", "fender"],
            terms={"deductible": 0.0},
            pricing={
                p: {"part_cost": 100.10, "labor_hours": 0} for p in ["hood", "fender"]
            },
        ),
    ]


def capture(data):
    # Replace only external inputs. All rule outputs come from the Python implementation.
    with TemporaryDirectory() as tmp, ExitStack() as stack:
        store = LocalStore(tmp)
        stack.enter_context(patch.object(aws, "aws_mode", return_value=False))
        ids = [UUID(hex=prefix.ljust(32, "0")) for prefix in data["ids"]]
        stack.enter_context(patch.object(policies.uuid, "uuid4", side_effect=ids))
        for module, field in (
            (policies, "created_at"),
            (claims, "queued_at"),
            (decisions, "logged_at"),
        ):
            stack.enter_context(patch.object(module, "get_store", return_value=store))
            clock = stack.enter_context(patch.object(module, "datetime"))
            clock.now.return_value = datetime.fromisoformat(data["clock"][field])
        return evaluate(data, store)


def evaluate(data, store):
    state = {}
    policy = policies.create_policy(**data["policy"])
    for part, price in data["pricing"].items():
        store.collection("parts_pricing").document(part).set(price)
    holder = policy["policyholder_id"]
    store.collection("claim_history").document(holder).set({"claims": data["history"]})
    intake = claims.start_claim_intake(**data["incident"], state=state)
    lookup = claims.identify_policy(
        policy["policy_number"], state, subject="", messages=data["lookup_messages"]
    )
    evidence = claims.record_damage_evidence(**data["evidence"], state=state)
    output = {
        "policy": policy,
        "intake": intake,
        "lookup": lookup,
        "evidence": evidence,
    }
    if "error" in evidence:
        return output

    coverage = claims.verify_coverage(**data["coverage"], state=state)
    if coverage["status"] != "not_covered":
        claims.check_claim_history(state)
        visible, reported = claims.supported_parts(
            **data["parts"],
            descriptions=evidence["photo_descriptions"],
            messages=[evidence["customer_damage_description"]],
        )
        claims.estimate_repair_cost(visible, reported, state)
    claims.classify_claim_priority(state)
    claims.recommend_decision(state)
    package = claims.package_for_adjuster(state)
    claim_id = intake["claim_id"]
    output["package"] = package
    if data["decision"]:
        try:
            output["decision"] = decisions.submit_decision(claim_id, **data["decision"])
        except decisions.DecisionValidationError as exc:
            output["decision"] = {"error": exc.message}
    saved = store.read("escalations", claim_id)
    output["final_status"] = saved["status"]
    output["resolved_at"] = saved.get("resolved_at")
    output["claims_log"] = store.read("claims_log", claim_id)
    output["history"] = store.read("claim_history", holder)["claims"]
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    cases = scenarios()
    for case in cases:
        case["expected"] = capture(case["input"])
    rendered = (
        json.dumps(
            {"version": 1, "cases": cases}, indent=2, sort_keys=True, allow_nan=False
        )
        + "\n"
    )
    if args.write:
        FIXTURE.write_text(rendered, encoding="utf-8")
    elif FIXTURE.read_bytes() != rendered.encode():
        raise SystemExit(
            "Python contract drift. Review before regenerating claims-v1.json."
        )
    print(
        f"{len(cases)} synthetic Python scenarios {'captured' if args.write else 'verified'}"
    )


if __name__ == "__main__":
    main()
