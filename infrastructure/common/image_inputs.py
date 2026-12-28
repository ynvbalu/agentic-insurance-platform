"""Build image inputs locally. No AWS clients, shell calls or secret values."""

import json
import re
from pathlib import Path

from inventory import require

ROOT = Path(__file__).resolve().parents[2] / "applications/python"
PORTALS = ("customer", "adjuster")
BOOTSTRAP = "https://bootstrap.invalid"


def pricing():
    # Never import the rest of the seed directory or a developer database.
    rows = json.loads(
        (ROOT.parent.parent / "shared/data/seed/parts_pricing.json").read_text()
    )
    require(isinstance(rows, dict) and rows, "Missing parts pricing")
    for fields in rows.values():
        require(
            isinstance(fields, dict)
            and set(fields) == {"part_cost", "labor_hours"}
            and all(
                type(v) in (int, float) and 0 <= v < float("inf")
                for v in fields.values()
            ),
            "Unexpected pricing data",
        )
    return {"parts_pricing": rows}


def origins(endpoints):
    require(set(endpoints) == set(PORTALS), "Need both portal endpoints")
    result = {}
    for role, endpoint in endpoints.items():
        host = endpoint.removeprefix("https://").removesuffix("/")
        require(
            re.fullmatch(r"[a-z0-9-]+\.ecs\.us-east-2\.on\.aws", host),
            "Unexpected Express Mode endpoint",
        )
        result[role] = "https://" + host
    require(len(set(result.values())) == 2, "Portals need distinct origins")
    return result


def image_builds(foundation, revision, implementation="python"):
    """Return argv for review only. Never include build secrets or a push flag."""
    require(re.fullmatch("[0-9a-f]{40}", revision), "Expected a full commit SHA")
    require(implementation in ("python", "java"), "Invalid implementation")
    for name, arch, target in (
        ("Portal", "amd64", "aws-portal"),
        ("Runtime", "arm64", "agentcore"),
    ):
        image = foundation[name + "Repository"] + ":" + revision
        args = [
            "docker",
            "buildx",
            "build",
            "--platform",
            "linux/" + arch,
            "--target",
            target,
        ]
        if implementation == "python":
            args.extend(["--file", "applications/python/Dockerfile"])
        if name == "Portal" and implementation == "python":
            args.extend(["--build-arg", "AGENT_EXTRA="])
        yield args + ["--provenance=false", "--load", "-t", image, "."]
