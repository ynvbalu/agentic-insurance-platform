"""Run-scoped application teardown shared by the laptop and the demo build."""

import re
import time
from pathlib import Path

from botocore.exceptions import ClientError
from inventory import (
    REGION,
    Blocked,
    check_stack,
    checkpoint,
    names,
    require,
    rows,
    snapshot,
    stack,
    stack_name,
    tagmap,
)

ORDER = ("customer", "adjuster", "runtime", "application")
PORTALS = ORDER[:2]
TEMPLATES = ("application", "runtime", "portal")


def application_snapshot(aws, core):
    """Extra inventory, separate from the rehearsal snapshot. Store identifiers only."""
    result = {}

    def collect(key, service, operation, field, attr=None, **kwargs):
        items = rows(aws(service), operation, field, **kwargs)
        result[key] = sorted(x[attr] if attr else x for x in items)

    # ACM otherwise defaults to a subset of certificate algorithms.
    collect(
        "certificates",
        "acm",
        "list_certificates",
        "CertificateSummaryList",
        "CertificateArn",
        Includes={
            "keyTypes": [
                "RSA_1024",
                "RSA_2048",
                "RSA_3072",
                "RSA_4096",
                "EC_prime256v1",
                "EC_secp384r1",
                "EC_secp521r1",
            ]
        },
    )
    collect("cluster", "ecs", "list_clusters", "clusterArns")
    for op, field in (("list_services", "serviceArns"), ("list_tasks", "taskArns")):
        result[field] = sorted(
            arn
            for cluster in result["cluster"]
            for arn in rows(aws("ecs"), op, field, cluster=cluster)
        )
    for state in ("ACTIVE", "INACTIVE", "DELETE_IN_PROGRESS"):
        collect(state, "ecs", "list_task_definitions", "taskDefinitionArns", status=state)
    collect("pool", "cognito-idp", "list_user_pools", "UserPools", "Id", MaxResults=60)
    collect(
        "secret", "secretsmanager", "list_secrets", "SecretList", "ARN", IncludePlannedDeletion=True
    )
    collect(
        "runtime",
        "bedrock-agentcore-control",
        "list_agent_runtimes",
        "agentRuntimes",
        "agentRuntimeArn",
    )
    collect(
        "identity",
        "bedrock-agentcore-control",
        "list_workload_identities",
        "workloadIdentities",
        "workloadIdentityArn",
    )
    collect("all-logs", "logs", "describe_log_groups", "logGroups", "logGroupName")
    collect("alarms", "cloudwatch", "describe_alarms", "MetricAlarms", "AlarmArn")
    collect(
        "scaling",
        "application-autoscaling",
        "describe_scalable_targets",
        "ScalableTargets",
        "ScalableTargetARN",
        ServiceNamespace="ecs",
    )
    collect(
        "policies",
        "application-autoscaling",
        "describe_scaling_policies",
        "ScalingPolicies",
        "PolicyARN",
        ServiceNamespace="ecs",
    )
    result["rules"] = sorted(
        rule["RuleArn"]
        for listener in core["listener"]
        for rule in rows(aws("elbv2"), "describe_rules", "Rules", ListenerArn=listener)
    )
    return result


def baseline(aws):
    """Capture both halves before arming a future full demo."""
    core = snapshot(aws)
    return {"baseline": core, "application_baseline": application_snapshot(aws, core)}


# These account-wide roles belong to AWS services and can outlive the demo.
# Never grant deletion rights or infer ownership from a name prefix.
IDENTITY_ROLE = "AWSServiceRoleForBedrockAgentCoreRuntimeIdentity"
LINKED_SERVICES = {
    IDENTITY_ROLE: "runtime-identity.bedrock-agentcore.amazonaws.com",
    "AWSServiceRoleForECS": "ecs.amazonaws.com",
    "AWSServiceRoleForElasticLoadBalancing": "elasticloadbalancing.amazonaws.com",
    "AWSServiceRoleForApplicationAutoScaling_ECSService": "ecs.application-autoscaling.amazonaws.com",
}


def shared_roles(aws, data, added):
    """Classify only new roles for services reached by this run, using fresh IAM metadata."""
    candidates = added.intersection(LINKED_SERVICES)
    if not candidates or data.get("mode") != "demo":
        return []

    def tracked(kind):
        prefix = (
            f"arn:aws:cloudformation:{REGION}:{aws.account}:stack/{stack_name(kind, data['run'])}/"
        )
        return data.get(kind, "").startswith(prefix)

    if not tracked("application"):
        return []
    if not tracked("runtime"):
        candidates.discard(IDENTITY_ROLE)
    if not any(tracked(kind) for kind in PORTALS):
        candidates.intersection_update({"AWSServiceRoleForECS", IDENTITY_ROLE})
    if not candidates:
        return []

    verified = []
    for role in rows(aws("iam"), "list_roles", "Roles", PathPrefix="/aws-service-role/"):
        name = role["RoleName"]
        if name not in candidates:
            continue
        service = LINKED_SERVICES[name]
        path = f"/aws-service-role/{service}/"
        if (
            role.get("Path") != path
            or role.get("Arn") != f"arn:aws:iam::{aws.account}:role{path}{name}"
        ):
            continue
        policy = role.get("AssumeRolePolicyDocument") or {}
        statements = policy.get("Statement", []) if isinstance(policy, dict) else []
        if isinstance(statements, dict):
            statements = [statements]
        if not isinstance(statements, list) or len(statements) != 1:
            continue
        rule = statements[0]
        if (
            isinstance(rule, dict)
            and rule.get("Effect") == "Allow"
            and rule.get("Action") in ("sts:AssumeRole", ["sts:AssumeRole"])
            and rule.get("Principal") in ({"Service": service}, {"Service": [service]})
            and not {"NotPrincipal", "NotAction"}.intersection(rule)
        ):
            verified.append(name)
    return sorted(verified)


def deleted_portal(aws, data, role, item):
    # A failed create can roll back before any stack outputs are recorded.
    recorded = data["application_resources"].get(role)
    if recorded is None:
        return False
    if recorded.get("Service") or recorded.get("ServiceArn"):
        return item in (recorded.get("Service"), recorded.get("ServiceArn"))
    sid = data.get(role, "")
    name = stack_name(role, data["run"])
    if not sid.startswith(f"arn:aws:cloudformation:{REGION}:{aws.account}:stack/{name}/"):
        return False
    return any(
        e.get("StackId") == sid
        and e.get("LogicalResourceId") == "Service"
        and e.get("ResourceType") == "AWS::ECS::ExpressGatewayService"
        and e.get("ResourceStatus") == "DELETE_COMPLETE"
        and e.get("PhysicalResourceId") == item
        for e in rows(aws("cloudformation"), "describe_stack_events", "StackEvents", StackName=sid)
    )


def stale_tags(aws, data, active):
    """Recheck only exact recorded IDs after the foundation has disappeared."""
    items = data.get("application_resources", {}).get("application", {})
    run = data["run"]
    sid = data.get("application", "")
    prefix = (
        f"arn:aws:cloudformation:{REGION}:{aws.account}:stack/{stack_name('application', run)}/"
    )
    if data.get("mode") != "demo" or not items or not sid.startswith(prefix) or stack(aws, sid):
        return set()
    stale = set()
    pool = items.get("Pool")
    pool_arn = f"arn:aws:cognito-idp:{REGION}:{aws.account}:userpool/{pool}"
    if pool and pool_arn in active and pool not in data["application_baseline"]["pool"]:
        try:
            aws("cognito-idp").describe_user_pool(UserPoolId=pool)
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ResourceNotFoundException":
                raise
            stale.add(pool_arn)
    name = f"claims-demo-{run}"
    arn = f"arn:aws:ecs:{REGION}:{aws.account}:cluster/{name}"
    if (
        items.get("Cluster") in (name, arn)
        and arn in active
        and arn not in data["application_baseline"]["cluster"]
    ):
        result = aws("ecs").describe_clusters(clusters=[arn])
        clusters, failures = result["clusters"], result.get("failures", [])
        counts = (
            "runningTasksCount",
            "pendingTasksCount",
            "activeServicesCount",
            "registeredContainerInstancesCount",
        )
        if len(clusters) == 1 and not failures:
            c = clusters[0]
            if (
                c.get("clusterArn") == arn
                and c.get("status") == "INACTIVE"
                and all(c.get(k) == 0 for k in counts)
            ):
                stale.add(arn)
        elif not clusters and len(failures) == 1:
            if failures[0].get("arn") == arn and failures[0].get("reason") == "MISSING":
                stale.add(arn)
    for item in active:
        rule = f"arn:aws:ec2:{REGION}:{aws.account}:security-group-rule/"
        if item.startswith(rule) and re.fullmatch("sgr-[a-f0-9]+", item[len(rule) :]):
            try:
                aws("ec2").describe_security_group_rules(SecurityGroupRuleIds=[item[len(rule) :]])
            except ClientError as exc:
                if exc.response["Error"]["Code"] != "InvalidSecurityGroupRuleId.NotFound":
                    raise
                stale.add(item)
            continue
        if (
            items.get("Cluster") not in (name, arn)
            or arn in data["application_baseline"]["cluster"]
        ):
            continue
        base = f"arn:aws:ecs:{REGION}:{aws.account}:"
        if any(
            item == base + f"service/{name}/{name}-{k}" and deleted_portal(aws, data, k, item)
            for k in PORTALS
        ):
            kind = "services"
        elif re.fullmatch(base + f"task/{name}/[0-9a-f]{{32}}", item):
            kind = "tasks"
        else:
            continue
        if item in data["application_baseline"][kind[:-1] + "Arns"]:
            continue
        try:
            reply = getattr(aws("ecs"), "describe_" + kind)(cluster=arn, **{kind: [item]})
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ClusterNotFoundException" and (
                arn in stale or (arn not in active and arn in stale_tags(aws, data, {arn}))
            ):
                stale.add(item)
                continue
            raise
        found, errors = reply[kind], reply.get("failures", [])
        if (
            not found
            and len(errors) == 1
            and errors[0].get("arn") == item
            and errors[0].get("reason") == "MISSING"
        ):
            stale.add(item)
        if len(found) != 1 or errors:
            continue
        obj = found[0]
        if obj.get("clusterArn") != arn or obj.get(kind[:-1] + "Arn") != item:
            continue
        if kind == "tasks" and obj.get("lastStatus") == obj.get("desiredStatus") == "STOPPED":
            stale.add(item)
        if (
            kind == "services"
            and obj.get("status") == "INACTIVE"
            and all(obj.get(k) == 0 for k in ("runningCount", "pendingCount", "desiredCount"))
        ):
            stale.add(item)
    return stale


def differences(aws, data, core, *, final, keep_executor):
    """A changed network or new untagged resource is evidence, never deletion authority."""
    run = data["run"]
    new = {**core, **application_snapshot(aws, core)}
    before = {**data["baseline"], **data["application_baseline"]}
    require(before.keys() == new.keys(), "Incomplete application baseline")
    exceptions = {key: set() for key in new}
    if not final:
        control = names(aws.account, run)["cleanup"]
        exceptions["role"].update([control["CleanupRole"], control["TimerRole"]])
        exceptions["table"].add(control["Inventory"])
        exceptions["logs"].add(control["CleanupLog"])
        exceptions["all-logs"].add(control["CleanupLog"])
        exceptions["schedule"].add(control["Expiry"])
        exceptions["build"].add(control["CleanupBuild"])
    if not final or keep_executor:
        exceptions["role"].update(names(aws.account, run)["executor"].values())
    # Revalidate on every pass. A previous checkpoint never authorizes an exception.
    shared = shared_roles(aws, data, set(new["role"]) - set(before["role"]))
    data["retained_service_linked_roles"] = shared
    exceptions["role"].update(shared)
    pending = []
    for key, values in new.items():
        added = set(values) - set(before[key])
        added -= exceptions[key]
        pending.extend(f"{key}: {item}" for item in sorted(added))
        pending.extend(f"Missing {key}: {item}" for item in sorted(set(before[key]) - set(values)))
    for kind in ORDER:
        current = stack(aws, stack_name(kind, run))
        if current:
            pending.append(current["StackId"])
        elif data.get(kind) and stack(aws, data[kind]):
            pending.append(data[kind])
    domain = aws("cognito-idp").describe_user_pool_domain(Domain=f"claims-demo-{run}")
    if domain.get("DomainDescription", {}).get("UserPoolId"):
        pending.append(f"Cognito domain claims-demo-{run}")
    return pending


def template_source(kind):
    folder = Path(__file__).resolve().parent
    name = ("portal" if kind in PORTALS else kind) + ".yaml"
    # The CodeBuild package contains the same three reviewed templates beside this module.
    packaged = folder / name
    return (packaged if packaged.exists() else folder.parent / "infrastructure" / name).read_text()


def inspect_stack(aws, data, kind, state):
    run = data["run"]
    check_stack(aws, state, run, kind, data.get(kind))
    params = {p["ParameterKey"]: p["ParameterValue"] for p in state["Parameters"]}
    require(
        params["RunId"] == run
        and tagmap(state["Tags"])["ExpiresAt"] == data["expires"] + "Z"
        and (kind not in PORTALS or params.get("Portal") == kind)
        and not state.get("RoleARN"),
        f"Unexpected application stack settings: {kind}",
    )
    sid = state["StackId"]
    cf = aws("cloudformation")
    original = cf.get_template(StackName=sid, TemplateStage="Original")["TemplateBody"]
    require(original.strip() == template_source(kind).strip(), f"Unreviewed template: {kind}")
    actual = {
        item["LogicalResourceId"]: item["PhysicalResourceId"]
        for item in rows(cf, "list_stack_resources", "StackResourceSummaries", StackName=sid)
        if item.get("PhysicalResourceId") and item["ResourceStatus"] != "DELETE_COMPLETE"
    }
    # Refuse a stack that imported any pre-existing physical resource.
    protected = set().union(*data["baseline"].values(), *data["application_baseline"].values())
    for physical in actual.values():
        require(physical not in protected, f"Baseline resource in {kind}: {physical}")
    recorded = data.setdefault("application_resources", {}).setdefault(kind, {})
    for logical, physical in actual.items():
        require(recorded.get(logical, physical) == physical, f"Replaced resource: {kind}/{logical}")
        recorded[logical] = physical
    data[kind] = sid
    if kind == "runtime":
        rid = recorded.get("Runtime")
        if not rid and state["StackStatus"] == "ROLLBACK_COMPLETE":
            # A rolled-back resource can survive only in stack event history.
            ids = {
                e["PhysicalResourceId"]
                for e in rows(cf, "describe_stack_events", "StackEvents", StackName=sid)
                if e["LogicalResourceId"] == "Runtime"
                and e.get("PhysicalResourceId")
                and e["ResourceType"] == "AWS::BedrockAgentCore::Runtime"
            }
            require(len(ids) <= 1, "Ambiguous runtime history")
            if ids:
                rid = recorded["Runtime"] = ids.pop()
        if rid:
            data.setdefault("runtime_start_ms", int(state["CreationTime"].timestamp() * 1000))
            if state["StackStatus"] == "CREATE_COMPLETE" and data.get("state") != "destroying":
                configure_runtime_logs(aws, data)
    if kind == "application":
        expected = names(aws.account, run)["workload"]
        before = data["baseline"]
        for logical, value, key in (
            ("Evidence", expected["Evidence"], "s3"),
            ("Records", expected["Records"], "table"),
            ("PortalImages", f"claims-demo-{run}-portal", "ecr"),
            ("RuntimeImages", f"claims-demo-{run}-runtime", "ecr"),
        ):
            require(
                value not in before[key] and actual.get(logical, value) == value,
                f"Unsafe {logical}",
            )
        require(actual.get("Pool") not in data["application_baseline"]["pool"], "Pre-existing pool")
        require(
            actual.get("Mistral") not in data["application_baseline"]["secret"],
            "Pre-existing secret",
        )
    if kind in PORTALS:
        if params.get("Revision"):
            data.setdefault("portal_revisions", {})[kind] = params["Revision"]
        managed = data.setdefault("express", {}).setdefault(kind, {})
        for output in state.get("Outputs", []):
            key = output["OutputKey"]
            if key == "ServiceArn":
                recorded["ServiceArn"] = output["OutputValue"]
            if key.startswith("Managed"):
                managed[key] = sorted(
                    set(managed.get(key, [])) | set(output["OutputValue"].split(","))
                )
    return actual


def runtime_group(aws, data):
    """Only the service-created DEFAULT group of this exact runtime is eligible."""
    rid = data.get("application_resources", {}).get("runtime", {}).get("Runtime")
    if not rid:
        return None
    run = data["run"]
    require(re.fullmatch(f"claims_{run}-[a-zA-Z0-9]+", rid), "Invalid runtime ID")
    name = f"/aws/bedrock-agentcore/runtimes/{rid}-DEFAULT"
    require(
        name not in data["application_baseline"]["all-logs"]
        and name not in data["baseline"]["logs"],
        "Pre-existing runtime logs",
    )
    logs = aws("logs")
    for group in rows(logs, "describe_log_groups", "logGroups", logGroupNamePrefix=name):
        if group["logGroupName"] != name:
            continue
        created = group["creationTime"]
        require(
            created >= data["runtime_start_ms"]
            and created == data.get("runtime_log_created", created),
            "Replaced runtime logs",
        )
        arn = f"arn:aws:logs:{REGION}:{aws.account}:log-group:{name}"
        tags = logs.list_tags_for_resource(resourceArn=arn)["tags"]
        require(
            tags.get("RunId", run) == run
            and tags.get("aws:cloudformation:stack-id", data["runtime"]) == data["runtime"],
            "Foreign runtime logs",
        )
        data["runtime_log_created"] = created
        return group
    return None


def configure_runtime_logs(aws, data):
    for delay in (0, 2, 4, 8, 16):
        if delay:
            time.sleep(delay)
        group = runtime_group(aws, data)
        if group:
            if group.get("retentionInDays") != 1:
                aws("logs").put_retention_policy(
                    logGroupName=group["logGroupName"], retentionInDays=1
                )
            return
    raise Blocked("AgentCore DEFAULT log group unavailable")


def remove_runtime_logs(aws, data):
    group = runtime_group(aws, data)
    if group:
        require(not stack(aws, data["runtime"]), "Runtime stack still present")
        rid = data["application_resources"]["runtime"]["Runtime"]
        try:
            aws("bedrock-agentcore-control").get_agent_runtime(agentRuntimeId=rid)
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ResourceNotFoundException":
                raise
        else:
            raise Blocked("Runtime still present")
        aws("logs").delete_log_group(logGroupName=group["logGroupName"])


def clean_revisions(aws, data):
    """Validate the entire batch before deregistering any revision."""
    ecs, run = aws("ecs"), data["run"]
    states = ("ACTIVE", "INACTIVE", "DELETE_IN_PROGRESS")
    existing = set().union(*(data["application_baseline"][k] for k in states))
    prefix = f"claims-demo-{run}-"
    base = f"arn:aws:ecs:{REGION}:{aws.account}:task-definition/{prefix}"
    image = f"{aws.account}.dkr.ecr.{REGION}.amazonaws.com/{prefix}portal:"
    roles = f"arn:aws:iam::{aws.account}:role/{prefix}"
    batch = {}
    for status in states:
        for arn in rows(ecs, "list_task_definitions", "taskDefinitionArns", status=status):
            if arn in existing or not arn.startswith(base):
                continue
            if status == "DELETE_IN_PROGRESS":
                batch[arn] = status
                continue
            task = ecs.describe_task_definition(taskDefinition=arn)["taskDefinition"]
            containers = task["containerDefinitions"]
            require(
                task["taskDefinitionArn"] == arn
                and task["status"] == status
                and len(containers) == 1
                and arn not in batch,
                "Unexpected ECS revision state",
            )
            uri = containers[0]["image"]
            tag = uri[len(image) :]
            require(
                uri.startswith(image)
                and re.fullmatch("[a-f0-9]{40}", tag)
                and any(
                    # Express can generate <cluster>-<service> as the task family.
                    arn.rsplit(":", 1)[0] in (base + role, base + prefix + role)
                    and re.fullmatch(r"[1-9][0-9]*", arn.rsplit(":", 1)[1])
                    and role in data.get("application_resources", {})
                    and data.get("portal_revisions", {}).get(role, tag) == tag
                    and task["taskRoleArn"] == roles + role + "-task"
                    and task["executionRoleArn"] == roles + role + "-execution"
                    for role in PORTALS
                ),
                "Unverified task revision",
            )
            batch[arn] = status
    if batch or data.get("pending_revisions"):
        data.update(state="ecs_pending", pending_revisions=sorted(batch))
        checkpoint(aws, data)
    for arn, status in batch.items():
        if status == "DELETE_IN_PROGRESS":
            continue
        if status == "ACTIVE":
            result = ecs.deregister_task_definition(taskDefinition=arn)["taskDefinition"]
            require(
                result["taskDefinitionArn"] == arn and result["status"] == "INACTIVE",
                "Deregistration incomplete",
            )
        result = ecs.delete_task_definitions(taskDefinitions=[arn])
        require(
            not result.get("failures")
            and [t["taskDefinitionArn"] for t in result["taskDefinitions"]] == [arn],
            "Task revision retained",
        )


def remove(aws, data, stable, discard_review, prepare):
    """Delete consumers before providers. Leave the control stack on any uncertainty."""
    run = data["run"]
    require(data["mode"] == "demo" and data.get("application_baseline"), "Missing demo inventory")
    current = baseline(aws)
    require(
        all(data[key].keys() == values.keys() for key, values in current.items()),
        "Incomplete cleanup baseline",
    )
    data["state"] = "destroying"
    checkpoint(aws, data)
    for kind in ORDER:
        name = stack_name(kind, run)
        for attempt in range(3):
            state = stack(aws, name)
            if not state:
                require(not data.get(kind) or not stack(aws, data[kind]), f"Still deleting {name}")
                break
            sid = state["StackId"]
            require(sid == data.get(kind, sid), f"Replacement stack: {name}")
            if state["StackStatus"] == "REVIEW_IN_PROGRESS":
                discard_review(aws, run, state, data, kind)
                break
            require(data.get(kind) == sid, f"Untracked application stack: {name}")
            state = stable(aws, sid, timeout=900)
            if not state:
                break
            actual = inspect_stack(aws, data, kind, state)
            if kind == "runtime":
                runtime_group(aws, data)
            checkpoint(aws, data)
            if kind == "application":
                prepare(aws, data, actual)
            aws("cloudformation").delete_stack(StackName=sid)
            if not stable(aws, sid, timeout=900):
                break
            time.sleep(2**attempt)
        else:
            raise Blocked(f"Deletion incomplete: {name}. Inspect stack events and retry")
        if kind == "runtime":
            remove_runtime_logs(aws, data)
    clean_revisions(aws, data)
