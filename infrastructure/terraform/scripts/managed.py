"""Reconcile exact service-created artifacts after an empty workload destroy."""

import re
import time

from operations import REGION
from pipeline import require

REVISION_STATES = ("ACTIVE", "INACTIVE", "DELETE_IN_PROGRESS")


def _portal_digest(state, arn):
    """Bind a pre-rollout revision to its recorded image, never a list of allowed images."""
    current = state["image_digests"]["portal"]
    rollout = state.get("portal_hotfix")
    if not rollout or rollout.get("stage") != "deployed":
        return current
    prior = rollout.get("original_tasks")
    require(
        isinstance(prior, dict)
        and rollout.get("prior_revision") == state["revision"]
        and rollout.get("digest") == current
        and re.fullmatch("sha256:[0-9a-f]{64}", current),
        "Inconsistent portal rollout",
    )
    return rollout["previous_digest"] if arn in prior else current


def residual_tasks(aws, state, current):
    """Only a task matching the registered image digest, both roles and family is owned."""
    before = state["baseline"]
    existing = set().union(*(before[k] for k in REVISION_STATES))
    account, run = state["account"], state["run_id"]
    prefix = f"claims-demo-{run}-"
    family = f"arn:aws:ecs:{REGION}:{account}:task-definition/{prefix}"
    principal = f"arn:aws:iam::{account}:role/{prefix}"
    tasks = {}
    for category in REVISION_STATES:
        for arn in set(current[category]) - existing:
            if not arn.startswith(family) or category == "DELETE_IN_PROGRESS":
                continue
            task = aws("ecs").describe_task_definition(taskDefinition=arn)[
                "taskDefinition"
            ]
            digest = _portal_digest(state, arn)
            image = f"{account}.dkr.ecr.{REGION}.amazonaws.com/{prefix}portal@{digest}"
            containers = task["containerDefinitions"]
            require(
                state.get("portals_started")
                and task["taskDefinitionArn"] == arn
                and task["status"] == category
                and arn not in tasks
                and len(containers) == 1
                and containers[0]["image"] == image
                and re.fullmatch("sha256:[0-9a-f]{64}", digest)
                and any(
                    arn.rsplit(":", 1)[0] in (family + role, family + prefix + role)
                    and re.fullmatch("[1-9][0-9]*", arn.rsplit(":", 1)[1])
                    and task["executionRoleArn"] == principal + role + "-execution"
                    and task["taskRoleArn"] == principal + role + "-task"
                    for role in ("customer", "adjuster")
                ),
                "Unverified service revision",
            )
            tasks[arn] = category
    return tasks


def reconcile(aws, state, current):
    """Validate a complete batch before removing service-created resources."""
    run = state["run_id"]
    cluster = f"claims-demo-{run}"
    arn = f"arn:aws:ecs:{REGION}:{aws.account}:cluster/{cluster}"
    require(
        aws.account == state["account"]
        and state["region"] == REGION
        and state.get("infra") == "terraform"
        and state["phase"] == "cleanup-required"
        and state.get("cluster_arn", arn) == arn
        and arn not in state["baseline"]["cluster"],
        "Wrong cleanup owner",
    )
    # No writes while another controller is still tearing down the workload.
    if arn in current["cluster"] or any(
        name.split("/")[-1].startswith("claims_" + run + "-")
        for name in current["runtime"]
    ):
        return False
    tasks = residual_tasks(aws, state, current)
    groups = set()
    if state.get("foundation_started"):
        groups.add("/aws/ecs/containerinsights/" + cluster + "/performance")
    if state.get("runtime_id"):
        identifier = state["runtime_id"]
        require(
            state.get("runtime_started")
            and re.fullmatch("claims_" + run + "-[a-zA-Z0-9]+", identifier),
            "Invalid runtime reference",
        )
        groups.add("/aws/bedrock-agentcore/runtimes/" + identifier + "-DEFAULT")
    groups.intersection_update(current["all-logs"])
    groups.difference_update(state["baseline"]["all-logs"])
    for task, category in tasks.items():
        ecs = aws("ecs")
        if category == "ACTIVE":
            row = ecs.deregister_task_definition(taskDefinition=task)["taskDefinition"]
            require(
                row["taskDefinitionArn"] == task and row["status"] == "INACTIVE",
                "Task still active",
            )
        result = ecs.delete_task_definitions(taskDefinitions=[task])
        require(
            not result.get("failures")
            and [i["taskDefinitionArn"] for i in result["taskDefinitions"]] == [task],
            "Task revision removal incomplete",
        )
    for group in sorted(groups):
        aws("logs").delete_log_group(logGroupName=group)


def settle(aws, state, tf, *, final, timeout=600):
    """Bound eventual consistency waits. Call only after a successful worker."""
    import live_inventory

    if not final:
        require(not tf.command(tf.work, "state", "list").strip(), "Workload remains")
    until = time.monotonic() + timeout
    adjusted = False
    while True:
        current = live_inventory.snapshot(aws)
        if live_inventory.matches(aws, state, final=final, current=current):
            return True
        if not final and not adjusted:
            adjusted = reconcile(aws, state, current) is not False
        if time.monotonic() >= until:
            return False
        time.sleep(15)
