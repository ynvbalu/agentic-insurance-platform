"""CloudFormation parameter mapping and offline previews."""
import re

import _paths  # noqa: F401
from image_inputs import BOOTSTRAP, PORTALS, image_builds, pricing
from image_inputs import ROOT as ROOT
from image_inputs import origins as origins
from inventory import require


def stack_inputs(
    run, revision, foundation, runtime, subnets, endpoints=None, *, evidence_key_arn="", tracing_key_id=None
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
    if tracing_key_id:
        base["TracingKeyId"] = tracing_key_id
        shared["TracingKeyId"] = tracing_key_id
        shared["LangfuseArn"] = foundation["LangfuseArn"]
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


def preview(template, implementation="python", *, langfuse=False):
    """Resolve the output names symbolically without looking up account details."""
    import yaml

    require(not langfuse or implementation == "java", "Tracing requires Java")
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
    runtime = docs["runtime"]["Resources"]["Runtime"]["Properties"]
    print("Text, tools and vision:", runtime["EnvironmentVariables"]["MISTRAL_MODEL"])
    if implementation == "java":
        print("Java 21, Maven offline verification.")
        print("Approved Git snapshot → applications/java/Dockerfile")
    for command in image_builds(foundation, revision, implementation):
        print("Image preview:", command[4], command[6])
    for endpoints in (None, {role: role + ".ecs.us-east-2.on.aws" for role in PORTALS}):
        for name, kind, params in stack_inputs(
            "0" * 16, revision, foundation, outputs("runtime"), ("A", "B"), endpoints,
            tracing_key_id="mrk-" + "0" * 32 if langfuse else None
        ):
            spec = docs[kind]["Parameters"]
            required = {k for k, v in spec.items() if "Default" not in v}
            require(required <= params.keys() <= spec.keys(), "Stack parameter mismatch")
            if endpoints is None:
                count = sum(
                    resource.get("Condition") != "Trace" or langfuse
                    for resource in docs[kind]["Resources"].values()
                )
                print(f"Plan claims-demo-{name}-<run>:", count, "resources")
    print("Bind both verified HTTPS origins before enabling sign-in.")
    print("Preview only. No live deployment in this preview.")
