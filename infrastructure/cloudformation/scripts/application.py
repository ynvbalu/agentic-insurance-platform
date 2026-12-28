"""Build application stack inputs locally. No AWS clients, shell calls or secret values."""

import json
import re
from pathlib import Path

from inventory import require

ROOT = Path(__file__).resolve().parents[3] / "applications/python"
PORTALS = ("customer", "adjuster")
BOOTSTRAP = "https://bootstrap.invalid"


def pricing():
    # Never import the rest of the seed directory or a developer database.
    rows = json.loads((ROOT.parent.parent / "shared/data/seed/parts_pricing.json").read_text())
    require(isinstance(rows, dict) and rows, "Missing parts pricing")
    for fields in rows.values():
        require(
            isinstance(fields, dict)
            and set(fields) == {"part_cost", "labor_hours"}
            and all(type(v) in (int, float) and 0 <= v < float("inf") for v in fields.values()),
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
        args = ["docker", "buildx", "build", "--platform", "linux/" + arch, "--target", target]
        if implementation == "python":
            args.extend(["--file", "applications/python/Dockerfile"])
        if name == "Portal" and implementation == "python":
            args.extend(["--build-arg", "AGENT_EXTRA="])
        yield args + ["--provenance=false", "--load", "-t", image, "."]


def stack_inputs(
    run, revision, foundation, runtime, subnets, endpoints=None, *, evidence_key_arn=""
):
    """Bind verified stack outputs. Reuse both endpoint values for the callback update."""
    require(re.fullmatch("[0-9a-f]{16}", run), "Expected a run ID")
    require(re.fullmatch("[0-9a-f]{40}", revision), "Expected a full commit SHA")
    require(len(subnets) == 2 and len(set(subnets)) == 2, "Need two distinct subnets")
    urls = origins(endpoints) if endpoints is not None else {}
    encryption = {}
    if evidence_key_arn:
        require(
            re.fullmatch(
                r"arn:aws:kms:us-east-2:[0-9]{12}:key/(?:[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}|mrk-[a-f0-9]{32})",
                evidence_key_arn,
            ),
            "Expected an existing Ohio KMS key ARN",
        )
        encryption["EvidenceKeyArn"] = evidence_key_arn
    base = {"RunId": run, **encryption}
    for role, url in urls.items():
        base[role.title() + "Origin"] = url
    shared = {
        **encryption,
        "RunId": run,
        "Revision": revision,
        "TableName": foundation["TableName"],
        "BucketName": foundation["BucketName"],
    }
    yield "application", "application", base
    yield "runtime", "runtime", {**shared, "SecretArn": foundation["SecretArn"]}
    for role in PORTALS:
        yield (
            role,
            "portal",
            {
                **shared,
                "Portal": role,
                "Origin": urls.get(role, BOOTSTRAP),
                "ClientId": foundation[role.title() + "ClientId"],
                "PoolId": foundation["PoolId"],
                "Domain": foundation["Domain"],
                "ClusterArn": foundation["ClusterArn"],
                "InfrastructureArn": foundation["InfrastructureArn"],
                "SubnetA": subnets[0],
                "SubnetB": subnets[1],
                # The template omits this permission and environment entry for the adjuster.
                "RuntimeArn": runtime["RuntimeArn"],
            },
        )


def preview(template, implementation="python"):
    """Resolve the output names symbolically without looking up account details."""
    import yaml

    docs = {}
    for kind in ("application", "runtime", "portal"):
        body = template(kind)
        docs[kind] = yaml.load(body, Loader=yaml.BaseLoader)
        print(kind, "rendered bytes", len(body.encode()))

    def outputs(kind):
        return {key: f"<{key}>" for key in docs[kind]["Outputs"]}

    foundation = outputs("application")
    revision = "0" * 40
    print("Pricing:", len(pricing()["parts_pricing"]), "parts")
    print("Implementation:", implementation)
    if implementation == "java":
        print("Java 21, Maven offline verification, Mistral Medium for text and vision.")
        print("Approved Git snapshot → applications/java/Dockerfile")
    for command in image_builds(foundation, revision, implementation):
        print("Image preview:", command[4], command[6])
    for endpoints in (None, {role: role + ".ecs.us-east-2.on.aws" for role in PORTALS}):
        for name, kind, params in stack_inputs(
            "0" * 16, revision, foundation, outputs("runtime"), ("A", "B"), endpoints
        ):
            spec = docs[kind]["Parameters"]
            required = {k for k, v in spec.items() if "Default" not in v}
            require(required <= params.keys() <= spec.keys(), "Stack parameter mismatch")
            if endpoints is None:
                print(f"Plan claims-demo-{name}-<run>:", len(docs[kind]["Resources"]), "resources")
    print("Bind both verified HTTPS origins before enabling sign-in.")
    print("Preview only. No live deployment in this preview.")
