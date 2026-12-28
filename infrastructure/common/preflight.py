"""Read-only checks for the claims rehearsal in the signed-in project."""

import re
from datetime import timedelta

from inventory import CONTROL, REGION, now, require, rows, stack

ACTIONS = {
    "iam": "CreateRole DeleteRole GetRole GetRolePolicy ListRolePolicies ListAttachedRolePolicies ListInstanceProfilesForRole PassRole PutRolePolicy DeleteRolePolicy AttachRolePolicy DetachRolePolicy TagRole CreateServiceLinkedRole",
    "cloudformation": "CreateChangeSet DescribeChangeSet ExecuteChangeSet DeleteChangeSet CreateStack DeleteStack DescribeStacks DescribeStackEvents ListStackResources",
    "ecs": "CreateCluster DescribeClusters DeleteCluster CreateService DeleteService AssociateGatewayWithCluster CreateExpressGatewayService DeleteExpressGatewayService RegisterTaskDefinition DeregisterTaskDefinition DeleteTaskDefinitions DescribeTaskDefinition DescribeTasks DescribeServices ListTaskDefinitions",
    "ec2": "DescribeSecurityGroupRules CreateSecurityGroup DeleteSecurityGroup AuthorizeSecurityGroupIngress RevokeSecurityGroupIngress",
    "elasticloadbalancing": "CreateLoadBalancer DeleteLoadBalancer CreateTargetGroup DeleteTargetGroup CreateListener DeleteListener CreateRule DeleteRule",
    "acm": "RequestCertificate DeleteCertificate",
    "bedrock-agentcore": "CreateAgentRuntime GetAgentRuntime DeleteAgentRuntime InvokeAgentRuntime",
    "ecr": "CreateRepository DeleteRepository PutImage BatchDeleteImage ListTagsForResource ListImages TagResource",
    "s3": "CreateBucket DeleteBucket PutObject DeleteObject DeleteObjectVersion ListBucketVersions ListBucketMultipartUploads AbortMultipartUpload PutBucketTagging GetBucketTagging PutBucketVersioning PutBucketPublicAccessBlock PutBucketOwnershipControls PutEncryptionConfiguration",
    "dynamodb": "CreateTable DeleteTable GetItem PutItem UpdateItem TagResource",
    "logs": "CreateLogGroup DescribeLogGroups ListTagsForResource DeleteLogGroup TagResource PutRetentionPolicy",
    "scheduler": "CreateSchedule GetSchedule DeleteSchedule",
    "codebuild": "CreateProject DeleteProject StartBuild StopBuild BatchGetProjects",
    "cognito-idp": "CreateUserPool DescribeUserPool DeleteUserPool CreateUserPoolClient DeleteUserPoolClient CreateUserPoolDomain DeleteUserPoolDomain",
    "secretsmanager": "CreateSecret DeleteSecret",
    "tag": "GetResources",
}


def budget(aws, expires, *, minimum=1):
    plan = aws("freetier").get_account_plan_state()
    require(plan["accountId"] == aws.account, "Free Plan account mismatch")
    require(
        (plan["accountPlanType"], plan["accountPlanStatus"]) == ("FREE", "ACTIVE"),
        "Active Free Plan required",
    )
    credits = plan["accountPlanRemainingCredits"]
    require(
        credits["unit"] == "USD" and float(credits["amount"]) >= minimum,
        "Insufficient AWS credit headroom",
    )
    require(
        plan["accountPlanExpirationDate"] > expires + timedelta(hours=1),
        "Free Plan expires before the cleanup window ends",
    )
    return credits["amount"], plan["accountPlanExpirationDate"]


def public_subnets(aws):
    ec2 = aws("ec2")
    filters = [{"Name": "is-default", "Values": ["true"]}]
    vpcs = rows(ec2, "describe_vpcs", "Vpcs", Filters=filters)
    require(len(vpcs) == 1, "Expected one existing default VPC")
    vid = vpcs[0]["VpcId"]
    require(
        ec2.describe_vpc_attribute(VpcId=vid, Attribute="enableDnsSupport")["EnableDnsSupport"][
            "Value"
        ],
        "VPC DNS is disabled",
    )
    filters = [{"Name": "vpc-id", "Values": [vid]}]
    gateways = {
        g["InternetGatewayId"]
        for g in rows(
            ec2,
            "describe_internet_gateways",
            "InternetGateways",
            Filters=[{"Name": "attachment.vpc-id", "Values": [vid]}],
        )
    }
    routes = rows(ec2, "describe_route_tables", "RouteTables", Filters=filters)
    subnets = rows(ec2, "describe_subnets", "Subnets", Filters=filters)
    zones = {}
    for subnet in subnets:
        if (
            subnet["State"] != "available"
            or subnet["AvailableIpAddressCount"] < 8
            or int(subnet["CidrBlock"].split("/")[1]) > 27
        ):
            continue
        tables = [
            rt
            for rt in routes
            if any(a.get("SubnetId") == subnet["SubnetId"] for a in rt["Associations"])
        ] or [rt for rt in routes if any(a.get("Main") for a in rt["Associations"])]
        if any(
            route.get("State") == "active"
            and route.get("GatewayId") in gateways
            and route.get("DestinationCidrBlock") == "0.0.0.0/0"
            for rt in tables
            for route in rt["Routes"]
        ):
            zones.setdefault(subnet["AvailabilityZone"], subnet["SubnetId"])
    require(len(zones) >= 2, "Two suitable public subnets in distinct zones required")
    return [zones[z] for z in sorted(zones)]


def network(aws):
    return len(public_subnets(aws))


def permissions(aws, *, extra=(), terraform=False):
    match = re.fullmatch(r"arn:aws:sts::[0-9]{12}:assumed-role/([^/]+)/[^/]+", aws.identity["Arn"])
    require(match, "Expected an assumed project role")
    iam = aws("iam")
    role = iam.get_role(RoleName=match[1])["Role"]["Arn"]
    actions = [f"{svc}:{item}" for svc, names in ACTIONS.items() if not (terraform and svc == "cloudformation") for item in names.split()]
    actions.extend(extra)
    for start in range(0, len(actions), 80):
        wanted = actions[start : start + 80]
        decisions = rows(
            iam,
            "simulate_principal_policy",
            "EvaluationResults",
            PolicySourceArn=role,
            ActionNames=wanted,
            ContextEntries=[
                {
                    "ContextKeyName": "aws:RequestedRegion",
                    "ContextKeyValues": [REGION],
                    "ContextKeyType": "string",
                }
            ],
        )
        allowed = {r["EvalActionName"].lower() for r in decisions if r["EvalDecision"] == "allowed"}
        missing = [k for k in wanted if k.lower() not in allowed]
        require(not missing, f"Missing simulated permissions: {missing}")


def capacity(aws, baseline):
    quotas = aws("service-quotas")

    def quota(code, match):
        values = rows(quotas, "list_service_quotas", "Quotas", ServiceCode=code)
        return next((q["Value"] for q in values if match in q["QuotaName"]), 0)

    cpu = quota("fargate", "On-Demand vCPU resource count")
    require(
        quota("codebuild", "Concurrently running builds for Linux/Small") >= 1,
        "No Linux small cleanup build capacity",
    )
    end = now()
    points = aws("cloudwatch").get_metric_statistics(
        Namespace="AWS/Usage",
        MetricName="ResourceCount",
        StartTime=end - timedelta(minutes=15),
        EndTime=end,
        Period=60,
        Statistics=["Maximum"],
        Dimensions=[
            {"Name": k, "Value": v}
            for k, v in {
                "Type": "Resource",
                "Resource": "vCPU",
                "Service": "Fargate",
                "Class": "Standard/OnDemand",
            }.items()
        ],
    )["Datapoints"]
    if not points:
        require(
            not rows(aws("ecs"), "list_clusters", "clusterArns")
            and not rows(aws("eks"), "list_clusters", "clusters"),
            "Missing utilization metrics for existing clusters",
        )
    require(
        cpu - max((p["Maximum"] for p in points), default=0) >= 2,
        "Insufficient Fargate headroom for two tasks and replacements",
    )
    limits = {
        x["Name"]: int(x["Max"])
        for x in rows(aws("elbv2"), "describe_account_limits", "Limits")
        if x["Name"] in {"application-load-balancers", "target-groups"}
    }
    require(
        limits["application-load-balancers"] > len(baseline["alb"])
        and limits["target-groups"] - len(baseline["target"]) >= 2,
        "Insufficient load balancer quota",
    )
    return cpu, max((p["Maximum"] for p in points), default=0)


def check(aws, baseline, expires, *, armed_stack_id=None, executor_id=None):
    control = stack(aws, CONTROL)
    if armed_stack_id is None:
        require(not control, "A cleanup stack already exists. Resume that run first.")
    else:
        require(
            control
            and control["StackId"] == armed_stack_id
            and control["StackStatus"] == "CREATE_COMPLETE",
            "Cleanup stack changed during preflight",
        )
    stacks = rows(aws("cloudformation"), "list_stacks", "StackSummaries")
    require(
        not any(
            s["StackName"].startswith("claims-demo-workload")
            and s["StackStatus"] != "DELETE_COMPLETE"
            for s in stacks
        ),
        "Existing demo workload",
    )
    require(
        not any(
            s["StackName"].startswith("claims-demo-executor-")
            and s["StackStatus"] != "DELETE_COMPLETE"
            and (not executor_id or s.get("StackId") != executor_id)
            for s in stacks
        ),
        "Finish the previous execution role stack before starting a new run",
    )
    budget(aws, expires)
    network(aws)
    capacity(aws, baseline)
    permissions(aws)
