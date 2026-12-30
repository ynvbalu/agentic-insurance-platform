"""Ownership and regional inventory for one disposable claims demo."""

import json
import os
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

REGION = "us-east-2"
CONTROL = "claims-demo-cleanup"
CHANGE = "claims-reviewed-create"
PROJECT = "agentic-insurance-platform"
# The scheduled package can be extracted into a shallow CodeBuild working directory.
STATE = (Path(__file__).resolve().parent / "../../applications/python/.local/aws-runs").resolve()


class Blocked(RuntimeError):
    """A check failed or ownership is uncertain. Never assume that an API error means empty."""


def require(ok, message):
    if not ok:
        raise Blocked(message)


def now():
    return datetime.now(UTC)


class AWS:
    def __init__(self, account):
        require(re.fullmatch(r"[0-9]{12}", account), "Expected a 12-digit AWS account")
        for key in ("AWS_REGION", "AWS_DEFAULT_REGION"):
            require(os.getenv(key, REGION) == REGION, "Only us-east-2 is permitted")
        self.session = boto3.Session(region_name=REGION)
        self.clients = {}
        creds = self.session.get_credentials()
        require(
            creds and creds.get_frozen_credentials().token,
            "Temporary credentials required",
        )
        self.identity = self("sts").get_caller_identity()
        require(self.identity["Account"] == account, "AWS account mismatch")
        self.account = account

    def __call__(self, service):
        if service not in self.clients:
            self.clients[service] = self.session.client(
                service,
                region_name="us-east-1" if service == "freetier" else REGION,
                config=Config(
                    retries={"mode": "standard", "total_max_attempts": 4},
                    connect_timeout=5,
                    read_timeout=20,
                    ignore_configured_endpoint_urls=True,
                ),
            )
        return self.clients[service]


def pages(client, method, **kwargs):
    yield from client.get_paginator(method).paginate(**kwargs)


def rows(client, method, field, **kwargs):
    return [row for page in pages(client, method, **kwargs) for row in page.get(field, [])]


def stack(aws, name):
    try:
        s = aws("cloudformation").describe_stacks(StackName=name)["Stacks"][0]
    except ClientError as exc:
        err = exc.response["Error"]
        if err["Code"] == "ValidationError" and "does not exist" in err["Message"]:
            return None
        raise
    return None if s["StackStatus"] == "DELETE_COMPLETE" else s


def tagmap(tags):
    return {v["Key"]: v["Value"] for v in tags}


def names(account, run):
    require(re.fullmatch("[a-f0-9]{16}", run), "Invalid run ID")
    p = f"claims-demo-{run}"
    return {
        "executor": {"ExecutionRole": f"{p}-executor"},
        "cleanup": {
            "Inventory": f"{p}-inventory",
            "CleanupBuild": f"{p}-cleanup",
            "CleanupLog": f"/claims-demo/{run}/cleanup",
            "CleanupRole": f"{p}-cleanup",
            "TimerRole": f"{p}-timer",
            "Expiry": f"{p}-expiry",
        },
        "workload": {
            "Evidence": f"claims-demo-{account}-{run}-evidence",
            "Images": f"{p}-images",
            "Records": f"{p}-records",
            "DemoLog": f"/claims-demo/{run}/workload",
        },
    }


def stack_name(kind, run):
    return CONTROL if kind == "cleanup" else f"claims-demo-{kind}-{run}"


def tags(run, expiry, kind=None):
    return {
        "Project": PROJECT,
        "Environment": "demo",
        "ManagedBy": "CloudFormation",
        "RunId": run,
        "AutoDestroy": "false" if kind == "executor" else "true",
        "ExpiresAt": expiry + "Z",
    }


def stack_expiry(s):
    return next(x["ParameterValue"] for x in s["Parameters"] if x["ParameterKey"] == "ExpiresAt")


def check_stack(aws, s, run, kind, expected_id=None):
    name = stack_name(kind, run)
    prefix = f"arn:aws:cloudformation:{REGION}:{aws.account}:stack/{name}/"
    require(
        s["StackId"].startswith(prefix) and s["StackName"] == name,
        "Wrong stack identity",
    )
    require(not expected_id or expected_id == s["StackId"], "Stack was replaced")
    t = tagmap(s.get("Tags", []))
    require(
        t.get("ExpiresAt", "").endswith("Z")
        and tags(run, t["ExpiresAt"][:-1], kind).items() <= t.items(),
        "Stack ownership mismatch",
    )
    if kind == "cleanup":
        require(t["ExpiresAt"] == stack_expiry(s) + "Z", "Expiry tag mismatch")


def members(aws, s, kind, run):
    """Never empty resources merely because their names look familiar."""
    expected = names(aws.account, run)[kind]
    actual = {}
    for r in rows(
        aws("cloudformation"),
        "list_stack_resources",
        "StackResourceSummaries",
        StackName=s["StackId"],
    ):
        logical, rid = r["LogicalResourceId"], r.get("PhysicalResourceId")
        require(logical in expected, f"Unrecognized stack resource {logical}")
        if not rid or r["ResourceStatus"] == "DELETE_COMPLETE":
            continue
        # Some handlers return an ARN, others a physical name.
        if logical == "CleanupBuild":
            rid = rid.removeprefix(f"arn:aws:codebuild:{REGION}:{aws.account}:project/")
        elif logical == "Expiry":
            rid = rid.removeprefix(f"arn:aws:scheduler:{REGION}:{aws.account}:schedule/default/")
        require(rid == expected[logical], f"Unexpected physical ID for {logical}: {rid}")
        actual[logical] = rid
    return actual


def executor_arn(aws, run):
    role = names(aws.account, run)["executor"]["ExecutionRole"]
    return f"arn:aws:iam::{aws.account}:role/{role}"


def executor_arns(aws, data):
    if not data.get("executor"):
        return set()
    run = data["run"]
    prefix = f"arn:aws:cloudformation:{REGION}:{aws.account}:stack/{stack_name('executor', run)}/"
    require(data["executor"].startswith(prefix), "Wrong executor stack ARN")
    return {data["executor"], executor_arn(aws, run)}


def control_arns(aws, data):
    # Do not trust a saved list of exceptions to the orphan check. Reconstruct exact IDs.
    n = names(aws.account, data["run"])["cleanup"]
    base = f"{REGION}:{aws.account}"
    return {
        *executor_arns(aws, data),
        data["cleanup"],
        f"arn:aws:iam::{aws.account}:role/{n['CleanupRole']}",
        f"arn:aws:iam::{aws.account}:role/{n['TimerRole']}",
        f"arn:aws:dynamodb:{base}:table/{n['Inventory']}",
        f"arn:aws:codebuild:{base}:project/{n['CleanupBuild']}",
        f"arn:aws:scheduler:{base}:schedule/default/{n['Expiry']}",
        f"arn:aws:logs:{base}:log-group:{n['CleanupLog']}",
        f"arn:aws:logs:{base}:log-group:{n['CleanupLog']}:*",
    }


def snapshot(aws):
    """Use direct service APIs even when tags have not propagated or have been removed."""
    result = {}

    def add(key, service, op, collection, field=None, **kw):
        data = rows(aws(service), op, collection, **kw)
        result[key] = sorted(d[field] if field else d for d in data)

    add(
        "s3",
        "s3",
        "list_buckets",
        "Buckets",
        "Name",
        BucketRegion=REGION,
        MaxBuckets=1000,
    )
    add("ecr", "ecr", "describe_repositories", "repositories", "repositoryName")
    add("table", "dynamodb", "list_tables", "TableNames")
    add(
        "logs",
        "logs",
        "describe_log_groups",
        "logGroups",
        "logGroupName",
        logGroupNamePrefix="/claims-demo/",
    )
    add("role", "iam", "list_roles", "Roles", "RoleName")
    add("build", "codebuild", "list_projects", "projects")
    add(
        "schedule",
        "scheduler",
        "list_schedules",
        "Schedules",
        "Name",
        GroupName="default",
    )
    add("alb", "elbv2", "describe_load_balancers", "LoadBalancers", "LoadBalancerArn")
    add("target", "elbv2", "describe_target_groups", "TargetGroups", "TargetGroupArn")
    result["listener"] = sorted(
        listener["ListenerArn"]
        for lb in result["alb"]
        for listener in rows(aws("elbv2"), "describe_listeners", "Listeners", LoadBalancerArn=lb)
    )
    add("cert", "acm", "list_certificates", "CertificateSummaryList", "CertificateArn")
    add("sg", "ec2", "describe_security_groups", "SecurityGroups", "GroupId")
    interfaces = rows(aws("ec2"), "describe_network_interfaces", "NetworkInterfaces")
    result["eni"] = sorted(i["NetworkInterfaceId"] for i in interfaces)
    result["public-ip"] = sorted(
        i["Association"]["PublicIp"] for i in interfaces if i.get("Association", {}).get("PublicIp")
    )
    result["eip"] = sorted(i["AllocationId"] for i in aws("ec2").describe_addresses()["Addresses"])
    return result


def tagged(aws, run):
    return {
        r["ResourceARN"]
        for r in rows(
            aws("resourcegroupstaggingapi"),
            "get_resources",
            "ResourceTagMappingList",
            TagFilters=[{"Key": "RunId", "Values": [run]}],
        )
    }


KINDS = {
    "ExecutionRole": "role",
    "Evidence": "s3",
    "Images": "ecr",
    "Records": "table",
    "DemoLog": "logs",
    "Inventory": "table",
    "CleanupLog": "logs",
    "CleanupRole": "role",
    "TimerRole": "role",
    "CleanupBuild": "build",
    "Expiry": "schedule",
}
NETWORK = {"sg", "eni", "eip", "public-ip", "alb", "target", "listener", "cert"}


def delta(baseline, current):
    return {
        key: sorted(set(current[key]) - set(baseline[key]))
        for key in NETWORK
        if set(current[key]) - set(baseline[key])
    }


def present(aws, run, current, kind):
    return [
        value
        for key, value in names(aws.account, run)[kind].items()
        if value in current[KINDS[key]]
    ]


def write_local(data):
    """Private, atomic checkpoint. A closed laptop is never required for timed teardown."""
    require(data.setdefault("infra", "cloudformation") == "cloudformation", "Wrong engine")
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = STATE / (data["run"] + ".json")
    with tempfile.NamedTemporaryFile("w", dir=STATE, delete=False) as f:
        json.dump(data, f, indent=2, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def operator(aws):
    arn = aws.identity["Arn"]
    principal = arn.rsplit("/", 1)[0] if ":assumed-role/" in arn else arn
    return principal + "#" + aws.identity.get("UserId", "").split(":")[0]


def local(aws, run):
    names(aws.account, run)
    path = STATE / (run + ".json")
    if not path.exists():
        return None
    require(not path.is_symlink(), "Unsafe run file")
    data = json.loads(path.read_text())
    require(data.get("infra", "cloudformation") == "cloudformation", "Wrong engine")
    require(
        data["account"] == aws.account and data["run"] == run and data["region"] == REGION,
        "Local inventory mismatch",
    )
    return data


def checkpoint(aws, data):
    if not data.get("scheduled"):
        write_local(data)
    # Use a conditional write to reject stale clients, including a racing cleanup job.
    revision = data.get("revision", 0)
    record = {**data, "revision": revision + 1}
    record.pop("scheduled", None)
    payload = json.dumps(record, separators=(",", ":"))
    require(len(payload.encode()) < 380000, "Inventory exceeds safe storage limit")
    aws("dynamodb").put_item(
        TableName=names(aws.account, data["run"])["cleanup"]["Inventory"],
        Item={
            "RunId": {"S": data["run"]},
            "Snapshot": {"S": payload},
            "Revision": {"N": str(revision + 1)},
        },
        ConditionExpression="attribute_not_exists(RunId) OR #v = :previous",
        ExpressionAttributeNames={"#v": "Revision"},
        ExpressionAttributeValues={":previous": {"N": str(revision)}},
    )
    data["revision"] = revision + 1
    if not data.get("scheduled"):
        write_local(data)


def recover(aws, run, control, scheduled, *, require_checkpoint=False):
    cache = None if scheduled else local(aws, run)
    check_stack(aws, control, run, "cleanup", (cache or {}).get("cleanup"))
    inventory = names(aws.account, run)["cleanup"]["Inventory"]
    source = None
    if "Inventory" in members(aws, control, "cleanup", run):
        try:
            item = (
                aws("dynamodb")
                .get_item(TableName=inventory, Key={"RunId": {"S": run}}, ConsistentRead=True)
                .get("Item")
            )
            if item:
                source = json.loads(item["Snapshot"]["S"])
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ResourceNotFoundException":
                raise
    if require_checkpoint:
        require(source, "Missing DynamoDB checkpoint")
    if source and cache:
        for key in (
            "baseline",
            "application_baseline",
            "commit",
            "implementation",
            "langfuse",
            "executor",
            "executor_role_id",
            "expires",
            "operator",
        ):
            require(source.get(key) == cache.get(key), "Changed pre-existing inventory or identity")
    data = source or cache
    if not data:
        # An interruption before the first checkpoint cannot own any workload.
        require(
            not stack(aws, stack_name("workload", run)),
            "Untracked workload, inspect manually",
        )
        data = {
            "run": run,
            "account": aws.account,
            "region": REGION,
            "cleanup": control["StackId"],
            "expires": stack_expiry(control),
        }
    require(
        data["run"] == run
        and data["account"] == aws.account
        and data["region"] == REGION
        and data["cleanup"] == control["StackId"]
        and data["expires"] == stack_expiry(control),
        "Recovery inventory mismatch",
    )
    data["scheduled"] = scheduled
    return data


def application_snapshot(aws, core, rows=rows):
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


# These account-wide roles belong to AWS services and can outlive the demo.
# Never grant deletion rights or infer ownership from a name prefix.
IDENTITY_ROLE = "AWSServiceRoleForBedrockAgentCoreRuntimeIdentity"
LINKED_SERVICES = {
    IDENTITY_ROLE: "runtime-identity.bedrock-agentcore.amazonaws.com",
    "AWSServiceRoleForECS": "ecs.amazonaws.com",
    "AWSServiceRoleForElasticLoadBalancing": "elasticloadbalancing.amazonaws.com",
    "AWSServiceRoleForApplicationAutoScaling_ECSService": "ecs.application-autoscaling.amazonaws.com",
}
