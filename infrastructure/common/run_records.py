"""Local checkpoint resolution. Never infer a target from a CLI selector alone."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REGION = "us-east-2"


def resolve(run_id, root=ROOT):
    if not re.fullmatch("[a-f0-9]{16}", run_id):
        raise ValueError("Invalid run ID")
    locations = [
        (
            "cloudformation",
            root / "applications/python/.local/aws-runs" / (run_id + ".json"),
        ),
        (
            "cloudformation",
            root / "Insurance_Claims/.local/aws-runs" / (run_id + ".json"),
        ),
        ("terraform", root / ".local/terraform-runs" / run_id / "checkpoint.json"),
    ]
    matches = [(engine, p) for engine, p in locations if p.exists() or p.is_symlink()]
    if len(matches) != 1:
        raise ValueError("Missing or ambiguous checkpoint")
    engine, path = matches[0]
    if path.resolve() != path or not path.is_file() or path.stat().st_mode & 0o077:
        raise ValueError("Unsafe checkpoint path or permissions")
    record = json.loads(path.read_text())
    cf = engine == "cloudformation"
    if not isinstance(record, dict) or record.get("infra", engine) != engine:
        raise ValueError("Engine mismatch")
    key = "run" if cf else "run_id"
    revision = record.get("commit" if cf else "revision", "")
    implementation = record.get("implementation", "python" if cf else "java")
    if (
        record.get(key) != run_id
        or record.get("region") != REGION
        or implementation not in ("python", "java")
        or not re.fullmatch("[0-9]{12}", record.get("account", ""))
        or not re.fullmatch("[a-f0-9]{40}", revision)
        or ("run_id" if cf else "run") in record
    ):
        raise ValueError("Incomplete or inconsistent run identity")
    return dict(
        run_id=run_id,
        account=record["account"],
        implementation=implementation,
        infra=engine,
        revision=revision,
        directory=path.parent,
    )
