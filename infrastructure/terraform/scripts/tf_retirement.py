"""Operator recovery for an interrupted or completed Terraform demo."""

import json
import time

import live_inventory
import managed
import pipeline
from live import LiveOperations, ReviewedTerraform, status
from operations import REGION
from pipeline import private_json, require

FINISHED = {"pending-keys", "retired"}


def control_resources(tf, state):
    """Local control state is mandatory once an apply attempt has started."""
    path = tf.control / "terraform.tfstate"
    require(
        path.is_file() and not path.is_symlink(), "Restore the private bootstrap state"
    )
    body = json.loads(path.read_bytes())
    require(body["version"] == 4 and body["lineage"], "Invalid bootstrap state")
    require(
        state.setdefault("control_lineage", body["lineage"]) == body["lineage"],
        "Wrong bootstrap state",
    )
    expected = live_inventory.controls(state)
    active = set()
    for resource in body["resources"]:
        if resource["mode"] == "data":
            continue
        for item in resource["instances"]:
            values = item["attributes"]
            kind = resource["type"]
            active.add(kind)
            if kind == "terraform_data":
                identity = values.get("input")
                if isinstance(identity, dict):
                    identity = identity["value"]
                require(
                    resource["name"] == "identity"
                    and identity
                    == [
                        state[k]
                        for k in ("run_id", "revision", "started_at", "implementation")
                    ],
                    "Wrong control identity",
                )
            elif kind == "aws_kms_key":
                role = item["index_key"]
                arn = values["arn"]
                require(
                    role in {"state", "workload"}
                    and values["description"] == f"claims-tf-{state['run_id']} {role}"
                    and arn.startswith(f"arn:aws:kms:{REGION}:{state['account']}:key/")
                    and arn not in state["baseline"]["kms"]
                    and state.setdefault(role + "_key_arn", arn) == arn,
                    "Wrong control key",
                )
            elif kind.startswith("aws_s3_bucket"):
                require(values["bucket"] in expected["s3"], "Wrong control bucket")
            elif kind == "aws_iam_role_policy":
                require(values["role"] in expected["role"], "Wrong policy owner")
            else:
                category = {
                    "aws_iam_role": "role",
                    "aws_scheduler_schedule": "schedule",
                    "aws_codebuild_project": "build",
                    "aws_cloudwatch_log_group": "all-logs",
                }.get(kind)
                require(
                    category and values["name"] in expected[category],
                    "Unknown control resource",
                )
    return active


def wait_worker(ops, state, *, timeout=5500):
    job = ops.request_cleanup_once(state)
    client = ops.aws("codebuild")
    end = time.monotonic() + timeout
    while True:
        (build,) = client.batch_get_builds(ids=[job])["builds"]
        require(
            build["id"] == job
            and build["projectName"] == "claims-tf-" + state["run_id"],
            "Worker mismatch",
        )
        if build["buildStatus"] == "SUCCEEDED":
            return
        require(
            build["buildStatus"] == "IN_PROGRESS" and time.monotonic() < end,
            "Worker incomplete. Keep the private state and retry cleanup",
        )
        time.sleep(15)


def partial_keys(aws, state):
    result = {}
    for role in ("state", "workload"):
        if role + "_key_arn" not in state:
            continue
        arn = state[role + "_key_arn"]
        kms = aws("kms")
        try:
            metadata = kms.describe_key(KeyId=arn)["KeyMetadata"]
        except kms.exceptions.NotFoundException:
            result[role] = "Deleted"
        else:
            require(
                metadata["Arn"] == arn and metadata["KeyState"] == "PendingDeletion",
                "Deletion not confirmed",
            )
            result[role] = "PendingDeletion"
    return result


def verify(aws, state):
    state["key_status"] = partial_keys(aws, state)
    require(
        live_inventory.matches(aws, state, final=True), "Baseline comparison incomplete"
    )
    state["phase"] = (
        "pending-keys"
        if "PendingDeletion" in state["key_status"].values()
        else "retired"
    )


def bootstrap_recovery(aws, folder, state, tf, active):
    """Recover an interrupted initial apply before any workload could be created."""
    require(not state.get("foundation_started"), "Expected a workload worker")
    state["bootstrap_only"] = True
    private_json(folder / "checkpoint.json", state)
    if "aws_codebuild_project" in active:
        client = aws("codebuild")
        jobs = client.list_builds_for_project(
            projectName="claims-tf-" + state["run_id"], sortOrder="DESCENDING"
        )["ids"]
        if jobs:
            (build,) = client.batch_get_builds(ids=jobs[:1])["builds"]
            require(
                build["buildStatus"] != "IN_PROGRESS", "Cleanup worker still running"
            )
    require(
        live_inventory.matches(aws, state, final=False), "Unexpected workload inventory"
    )
    for _ in range(2):
        tf.command(tf.control, "destroy", "-auto-approve", "-lock-timeout=60s")
        require(
            not tf.command(tf.control, "state", "list").strip(),
            "Bootstrap resources remain",
        )
        verify(aws, state)
    private_json(folder / "checkpoint.json", state)


def recover(action, folder, state, aws):
    require(
        state["infra"] == "terraform"
        and state["region"] == REGION
        and aws.account == state["account"]
        and state["baseline"],
        "Missing or inconsistent inventory",
    )
    if action == "verify-cleanup" or state["phase"] in FINISHED:
        require(state["phase"] in FINISHED, "Finish operator cleanup first")
        verify(aws, state)
        private_json(folder / "checkpoint.json", state)
        return status(state)
    require(action == "destroy" and state["phase"] != "new", "Unapproved teardown")
    if not state.get("arming_started"):
        require(
            state["phase"] == "arming" and not state.get("foundation_started"),
            "Missing arming record",
        )
        verify(aws, state)
        private_json(folder / "checkpoint.json", state)
        return status(state)
    tf = ReviewedTerraform(folder, state, aws)
    values = json.loads((tf.control / "run.auto.tfvars.json").read_text())
    require(
        all(
            values[k] == state[k]
            for k in ("run_id", "started_at", "revision", "implementation")
        )
        and values.get("langfuse_enabled", False)
        is state.get("langfuse_enabled", False)
        and values["expected_account"] == state["account"],
        "Wrong control root",
    )
    active = control_resources(tf, state)
    private_json(folder / "checkpoint.json", state)
    if not state.get("foundation_started"):
        bootstrap_recovery(aws, folder, state, tf, active)
        return status(state)
    ops = LiveOperations(
        aws,
        None,
        None,
        None,
        None,
        lambda record, final: managed.settle(aws, record, tf, final=final),
    )
    ops.run = state["run_id"]
    if state["phase"] != "retiring":
        require("aws_codebuild_project" in active, "Restore worker before recovery")
        config = json.loads((tf.work / "backend.tf.json").read_text())
        checked = pipeline.backend(
            state,
            {
                "workload_backend": config["terraform"]["backend"]["s3"],
                "deadline": pipeline.deadline(state).isoformat(),
            },
        )
        require(config == checked, "Unexpected backend configuration")
        state["phase"] = "cleanup-required"
        private_json(folder / "checkpoint.json", state)
        wait_worker(ops, state)
    try:
        pipeline.retire(folder, state, ops, tf)
    finally:
        private_json(folder / "checkpoint.json", state)
    return status(state)
