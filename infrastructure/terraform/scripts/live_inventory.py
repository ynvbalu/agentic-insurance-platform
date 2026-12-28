"""Compare direct AWS service inventories. Terraform state is never deletion proof."""

from operations import REGION
from pipeline import require


def snapshot(aws):
    import inventory

    core = inventory.snapshot(aws)
    applications = inventory.application_snapshot(aws, core)
    keys = inventory.rows(aws("kms"), "list_keys", "Keys")
    return {**core, **applications, "kms": sorted(k["KeyArn"] for k in keys)}


def domain_absent(aws, run):
    domain = aws("cognito-idp").describe_user_pool_domain(Domain="claims-demo-" + run)
    return not domain.get("DomainDescription", {}).get("UserPoolId")


def controls(state):
    account, run = state["account"], state["run_id"]
    name = "claims-tf-" + run
    return {
        "s3": {f"claims-tf-{account}-{run}", f"claims-audit-{account}-{run}"},
        "build": {name},
        "schedule": {name},
        "all-logs": {f"/claims-tf/{run}/cleanup"},
        "role": {name + "-worker", name + "-timer"},
    }


def baseline_ready(state, before):
    # No overlapping deployments. A residual object from an earlier attempt
    # cannot become the basis for authorizing its later removal.
    run = state["run_id"]
    require(
        not any(run in value for items in before.values() for value in items),
        "Run identifier already present in account inventory",
    )
    for key in ("cluster", "build", "schedule", "ecr", "table", "s3"):
        require(
            not any(
                value.startswith(("claims-demo-", "claims-tf-", "claims-audit-"))
                for value in before[key]
            ),
            "Finish the previous demo first",
        )


def verified_linked_roles(aws, state, added):
    """Report verified AWS-managed roles separately. Never delete them."""
    from inventory import LINKED_SERVICES

    retained = []
    for name in sorted(added.intersection(LINKED_SERVICES)):
        if name == "AWSServiceRoleForECS":
            reached = state.get("foundation_started")
        elif name == "AWSServiceRoleForBedrockAgentCoreRuntimeIdentity":
            reached = state.get("runtime_started")
        else:
            reached = state.get("portals_started")
        if not reached:
            continue
        role = aws("iam").get_role(RoleName=name)["Role"]
        service = LINKED_SERVICES[name]
        path = "/aws-service-role/" + service + "/"
        rules = role.get("AssumeRolePolicyDocument", {}).get("Statement", [])
        if isinstance(rules, dict):
            rules = [rules]
        if (
            role["Arn"] == f"arn:aws:iam::{aws.account}:role{path}{name}"
            and role["Path"] == path
            and len(rules) == 1
            and rules[0].get("Effect") == "Allow"
            and rules[0].get("Action") in ("sts:AssumeRole", ["sts:AssumeRole"])
            and not {"NotPrincipal", "NotAction"}.intersection(rules[0])
            and rules[0].get("Principal")
            in ({"Service": service}, {"Service": [service]})
        ):
            retained.append(name)
    return retained


def differences(state, current, *, final, linked):
    before = state["baseline"]
    require(before.keys() == current.keys(), "Incomplete inventory comparison")
    allowed = {} if final else controls(state)
    allowed.setdefault("role", set()).update(linked)
    allowed["kms"] = set()
    for role in ("state", "workload"):
        arn = state.get(role + "_key_arn")
        if not arn:
            continue
        require(
            arn.startswith(f"arn:aws:kms:{REGION}:{state['account']}:key/")
            and arn not in before["kms"],
            "Key outside run",
        )
        if not final or state["key_status"][role] == "PendingDeletion":
            allowed["kms"].add(arn)
    # Preserve missing baseline entries too. An unrelated change cannot be
    # silently accepted, nor can it authorize deleting anything.
    return sorted(
        k
        for k, original in before.items()
        if (
            set(original) - set(current[k])
            or set(current[k]) - set(original) - allowed.get(k, set())
        )
    )


def matches(aws, state, *, final, current=None):
    require(
        aws.account == state["account"] and state["region"] == REGION, "Target changed"
    )
    if current is None:
        current = snapshot(aws)
    linked = verified_linked_roles(
        aws, state, set(current["role"]) - set(state["baseline"]["role"])
    )
    state["retained_service_linked_roles"] = linked
    # DynamoDB can provision its own managed key on first use even when
    # the table uses our customer key. Keep the original baseline intact.
    retained = []
    if state.get("foundation_started"):
        added = set(current["kms"]) - set(state["baseline"]["kms"])
        for arn in added - {state.get("state_key_arn"), state.get("workload_key_arn")}:
            if not arn.startswith(f"arn:aws:kms:{REGION}:{aws.account}:key/"):
                continue
            kms = aws("kms")
            info = kms.describe_key(KeyId=arn)["KeyMetadata"]
            if info["Arn"] != arn or info["KeyManager"] != "AWS":
                continue
            aliases = kms.list_aliases(KeyId=arn)["Aliases"]
            if any(
                a["AliasName"] == "alias/aws/dynamodb"
                and a.get("TargetKeyId") == info["KeyId"]
                for a in aliases
            ):
                retained.append(arn)
    state["retained_aws_managed_keys"] = sorted(retained)
    checked = dict(current, kms=sorted(set(current["kms"]) - set(retained)))
    pending = differences(state, checked, final=final, linked=linked)
    if not domain_absent(aws, state["run_id"]):
        pending.append("login-domain")
    state["pending_categories"] = pending
    return not pending
