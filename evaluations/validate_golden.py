"""Validate the shared v1 fixtures without importing, running or scoring either application."""

import hashlib
import json
import re
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from jsonschema import Draft202012Validator
from referencing import Registry

HERE = Path(__file__).resolve().parent
DATASET = HERE / "datasets/golden-20.json"
SCHEMA = HERE / "schemas/golden-20.schema.json"
RUBRIC = HERE / "rubrics/golden-v1.md"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique_keys(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


def parse(raw):
    def invalid_number(_):
        raise ValueError("non-finite JSON number")

    return json.loads(raw, object_pairs_hook=unique_keys, parse_constant=invalid_number)


def verify_asset(asset):
    root = HERE.parent
    path = root / asset["path"]
    require(
        path.resolve() == path and path.is_relative_to(root / "shared/data"), "invalid asset path"
    )
    raw = path.read_bytes()
    if path.suffix == ".json":
        raw = raw.replace(b"\r\n", b"\n")
    require(hashlib.sha256(raw).hexdigest() == asset["sha256"], "asset checksum mismatch")
    return raw


def path_contracts(paths):
    full = paths["submitted"]
    tools = full["required_tools"]
    require(
        full["agents"] == ["intake", "assessment", "escalation", "reply"], "unexpected agent order"
    )
    require(
        tools
        == [
            "check_photos",
            "identify_policy",
            "verify_coverage",
            "collect_incident",
            "assess_damage",
            "submit_claim",
        ],
        "unexpected tool order",
    )
    for name, path in paths.items():
        require(
            path["http"] == (409 if name == "already_submitted" else 200),
            f"{name}: invalid HTTP status",
        )
        used = path["required_tools"]
        blocked = path["forbidden_tools"]
        require(
            used == tools[: len(used)] and set(blocked) == set(tools) - set(used),
            f"{name}: missing, contradictory or unordered tool rules",
        )
        require(
            ("submit_claim" in used) == (name == "submitted"), f"{name}: invalid submission path"
        )
        if name in {"receipt", "already_submitted"}:
            require(not (used or path["agents"] or path["models"]), f"{name}: expected no new work")
        elif name != "submitted":
            require(path["agents"] == ["intake"], f"{name}: unexpected agent on early exit")


def input_signature(case):
    """Ignore cosmetic changes to IDs and labels when detecting repeated customer inputs."""
    policy = case["policy"].copy()
    number = policy.pop("policy_number")
    vin = case["vehicle"]["vin"]
    turns = []
    for turn in case["turns"]:
        text = re.sub(rf"\b{number}\b", "POLICY", turn["text"])
        text = re.sub(rf"\b{vin}\b", "VEHICLE", text)
        turns.append((turn["key"], text, turn["photos"]))
    return json.dumps([case["clock"], policy, turns], sort_keys=True)


def check_identity(case):
    # Only the deliberately invalid fixtures may point to another policy or VIN.
    text = " ".join(turn["text"] for turn in case["turns"])
    policies = set(re.findall(r"\bPOL-[A-Z0-9]+\b", text))
    vehicles = set(re.findall(r"\bVIN (DEMO-[0-9]+)\b", text))
    policy = case["policy"]["policy_number"]
    vin = case["vehicle"]["vin"]
    require(
        policies == ({"POL-UNKNOWN"} if case["category"] == "invalid_policy" else {policy}),
        "policy reference mismatch",
    )
    require(
        vehicles == ({vin + "0"} if case["category"] == "incorrect_vin" else {vin}),
        "VIN reference mismatch",
    )


def check_turns(case, pack):
    keys, views, paths = {}, [], []
    submitted = False
    for turn in case["turns"]:
        (name,) = turn["permitted_paths"]
        require(name in pack["paths"], "unknown path")
        require(set(turn["photos"]) <= pack["assets"]["photos"].keys(), "unknown photo")
        key = turn["key"]
        payload = (turn["text"], turn["photos"])
        if key in keys:
            require(
                submitted and name == "receipt" and keys[key] == payload, "invalid receipt replay"
            )
        elif submitted:
            require(name == "already_submitted", "unexpected second submission")
        else:
            require(name not in {"receipt", "already_submitted"}, "missing prior submission")
            views.extend(turn["photos"])
            require(len(views) == len(set(views)) <= 6, "duplicate or excessive views")
            if name == "incomplete":
                require(not views, "expected no photos")
            elif name == "one_photo":
                require(len(views) == 1, "expected one photo")
            else:
                require(len(views) >= 2, "insufficient views for this path")
            submitted = name == "submitted"
        keys[key] = payload
        paths.append(name)
    require(
        ("lookup_failed" in paths) == (case["category"] in {"incorrect_vin", "invalid_policy"}),
        "lookup path mismatch",
    )
    return views, paths


def check_script(case, pack, views, paths):
    script = case["script"]
    intake, vision = script["intake"], script["vision"]
    require(
        (intake is not None) == bool({"missing_facts", "submitted"} & set(paths)),
        "intake fixture mismatch",
    )
    require((vision is not None) == ("submitted" in paths), "vision fixture mismatch")
    if intake is None:
        return
    require(intake in pack["intake"], "unknown intake fixture")
    facts = pack["intake"][intake]
    require(bool(facts) == ("submitted" in paths), "empty extraction mismatch")
    if vision is None:
        return
    text = "\n".join(t["text"] for t in case["turns"])
    require(
        all(v in text for v in facts.values() if isinstance(v, str)),
        "incident fields absent from turns",
    )
    loss = date.fromisoformat(facts["incident_date"])
    require(loss <= datetime.fromisoformat(case["clock"]).date(), "future loss")
    require(vision in pack["vision"], "unknown vision fixture")
    observation = pack["vision"][vision]
    require(
        len(observation["photo_descriptions"]) == len(views), "photo description count mismatch"
    )
    groups = [observation[k] for k in ("photo_parts", "reported_parts", "inferred_parts")]
    parts = [part for group in groups for part in group]
    require(len(set(parts)) == len(parts), "conflicting evidence sources")


def check_key(case, pack, paths, catalog):
    """Check internal consistency of authored fields. There is no application output here."""
    key = case["expected"]
    require(key["submissions"] == paths.count("submitted"), "wrong submission count")
    if not key["submissions"]:
        require(key["status"] == pack["paths"][paths[-1]]["end"], "wrong pause reason")
        require(
            not key["hard_signals"]
            and all(
                key[field] is None
                for field in (
                    "coverage",
                    "pricing",
                    "priority",
                    "risk",
                    "recommendation",
                    "recommended_cents",
                )
            ),
            "decision on paused intake",
        )
        return
    require(
        key["status"] in {"pending_review", "auto_approved", "auto_denied"}, "missing saved status"
    )
    require(key["coverage"] and key["priority"] and key["recommendation"], "missing assessment")
    if key["status"] == "auto_approved":
        require(
            key["priority"] == "low" and key["recommendation"] == "approve",
            "inconsistent auto-approval",
        )
    if key["status"] == "auto_denied":
        require(
            key["hard_signals"] and key["recommendation"] == "deny",
            "automatic denial lacks a hard signal",
        )
    require(
        (key["recommended_cents"] is not None) == (key["recommendation"] == "approve"),
        "invalid recommendation amount",
    )
    pricing = key["pricing"]
    if key["coverage"] == "not_covered":
        require(
            pricing is None and key["risk"] is None and not key["hard_signals"],
            "excluded loss has pricing or risk",
        )
        return
    require(pricing and key["risk"], "missing pricing or risk")
    evidence = pack["vision"][case["script"]["vision"]]
    for source, target in (
        ("photo_parts", "photo_confirmed"),
        ("reported_parts", "claimed_only"),
        ("inferred_parts", "forbidden_parts"),
    ):
        require(set(evidence[source]) == set(pricing[target]), "part provenance mismatch")
    parts = set(pricing["photo_confirmed"] + pricing["claimed_only"])
    require(parts - catalog.keys() == set(pricing["unknown_parts"]), "unknown part mismatch")
    # Reconcile the static answer sheet with the bundled catalog in integer USD cents.
    total = sum(
        Decimal(str(catalog[p]["part_cost"])) + 120 * Decimal(str(catalog[p]["labor_hours"]))
        for p in parts & catalog.keys()
    )
    low, high = round(total * 90), round(total * 125)
    limit = case["policy"]["limit_cents"]
    require((low, high) == (pricing["low_cents"], pricing["high_cents"]), "catalog range mismatch")
    require(
        pricing["insurable_cents"] == min(high, limit)
        and pricing["exceeds_limit"] == (total * 125 > limit),
        "inconsistent cap",
    )
    if key["recommended_cents"] is not None:
        net = min(Decimal(low + high) / 2, high, limit) - case["policy"]["deductible_cents"]
        require(key["recommended_cents"] == max(0, round(net)), "inconsistent midpoint")


def validate(pack):
    schema = parse(SCHEMA.read_bytes())
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema, registry=Registry())
    error = next(validator.iter_errors(pack), None)
    if error:
        raise ValueError(f"schema violation at {error.json_path} ({error.validator})")
    assets = pack["assets"]
    catalog = parse(verify_asset(assets["catalog"]))
    photos = assets["photos"].values()
    require(len({asset["sha256"] for asset in photos}) == 3, "duplicate photo asset")
    for asset in photos:
        raw = verify_asset(asset)
        require(raw[:4] == b"RIFF" and raw[8:12] == b"WEBP", "invalid WebP")
    path_contracts(pack["paths"])
    cases = pack["cases"]
    for label, values in {
        "case ID": [c["id"] for c in cases],
        "policy number": [c["policy"]["policy_number"] for c in cases],
        "vehicle": [c["vehicle"]["vin"] for c in cases],
        "customer input": [input_signature(c) for c in cases],
    }.items():
        require(len(set(values)) == len(cases), f"duplicate {label}")
    used = {k: set() for k in ("intake", "vision", "paths")}
    for case in cases:
        try:
            policy = case["policy"]
            require(
                date.fromisoformat(policy["effective_date"])
                < date.fromisoformat(policy["expiration_date"]),
                "invalid policy dates",
            )
            check_identity(case)
            views, paths = check_turns(case, pack)
            check_script(case, pack, views, paths)
            check_key(case, pack, paths, catalog)
            used["paths"].update(paths)
            for stage, value in case["script"].items():
                if value is not None:
                    used[stage].add(value)
        except ValueError as exc:
            raise ValueError(f"{case['id']}: {exc}") from exc
    for group, names in used.items():
        require(names == pack[group].keys(), f"unused {group} profile")


def check_rubric(raw, rubric):
    digest = hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()
    require(
        f"Dataset SHA-256 `{digest}`" in rubric, "dataset changed since the answer key was prepared"
    )
    rows = re.findall(r"^\| (G\d\d) \|", rubric, re.MULTILINE)
    require(sorted(rows) == [f"G{i:02}" for i in range(1, 21)], "incomplete rubric index")


if __name__ == "__main__":
    try:
        raw = DATASET.read_bytes()
        validate(parse(raw))
        check_rubric(raw, RUBRIC.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"Invalid golden fixtures: {exc}") from None
    print(
        "Validated 20 distinct synthetic cases, 7 paths, 3 pinned WebPs, pricing catalog and rubric."
    )
    print("Fixture integrity only. No application, model, telemetry or scoring was run.")
