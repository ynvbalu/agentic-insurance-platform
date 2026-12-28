"""Step 6.7. Independent reads only. No deployment or cleanup entry points."""

import argparse
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

import httpx
import inventory as inv
import preflight
from botocore.exceptions import BotoCoreError, ClientError
from dotenv import dotenv_values
from inventory import Blocked, require

APP = Path(__file__).resolve().parents[2] / "applications/python"
STORE = APP / ".local" / "aws-preflight"
HOURS = 4
MINIMUM = 2


def estimate():
    # Ohio planning rates from the Step 5.4 worksheet. Two half-vCPU, 2 GiB tasks,
    # one ALB at one LCU, four public IPs, light AgentCore and cleanup usage.
    return HOURS * (0.04048 + 4 * 0.004445 + 0.0225 + 0.008 + 4 * 0.005) + 0.0488 + 0.050 + 0.095


def docker():
    result = subprocess.run(
        ["docker", "buildx", "inspect"], capture_output=True, text=True, timeout=25, check=True
    )
    for node in re.split(r"(?m)^Name:\s+", result.stdout):
        if re.search(r"(?m)^Status:\s+running\s*$", node):
            platforms = set(re.findall(r"linux/[a-z0-9]+", node))
            if {"linux/amd64", "linux/arm64"} <= platforms:
                return
    raise Blocked("Start a Buildx node supporting linux/amd64 and linux/arm64")


def mistral(tpm, rps, implementation="python"):
    env = dotenv_values(APP / ".env", interpolate=False)
    key = os.getenv("MISTRAL_API_KEY") or env.get("MISTRAL_API_KEY")
    model = os.getenv("MISTRAL_MODEL") or env.get("MISTRAL_MODEL") or "mistral-small-latest"
    require(key and key.strip(), "Set MISTRAL_API_KEY privately in applications/python/.env")
    response = httpx.get(
        "https://api.mistral.ai/v1/models",
        headers={"Authorization": "Bearer " + key.strip()},
        timeout=15,
        follow_redirects=False,
    )
    require(
        response.status_code == 200,
        f"Check Mistral key and model access (HTTP {response.status_code})",
    )
    models = response.json()["data"]
    require(isinstance(models, list), "Invalid Mistral catalog")
    found = next((item for item in models if item["id"] == model), None)
    chat_ready = found and all(
        found["capabilities"].get(k) is True
        for k in ("completion_chat", "function_calling", "vision")
    )
    if implementation == "java":
        require(model in ("mistral-small-latest","mistral-medium-latest"), "Runtime model mismatch")
        vision = next((item for item in models if item["id"] == "mistral-medium-latest"), None)
        if vision and all(
            vision["capabilities"].get(k) is True
            for k in ("completion_chat", "function_calling", "vision")
        ):
            print("Mistral Medium vision, chat and tools available for Java.")
        else:
            print("WARNING Mistral Medium capabilities unavailable. Defer live claims testing.")
    if chat_ready:
        context = found["max_context_length"]
        require(isinstance(context, int) and context > 0, "Confirm Mistral model context limit")
        print(f"Mistral chat, tools, vision advertised. Context {context:,} tokens.")
    elif implementation == "java":
        print("WARNING Mistral Small capabilities unavailable. Java AgentCore uses Medium.")
    else:
        raise Blocked("Select an available Mistral chat model with tools and vision")
    if not (tpm and tpm > 0 and rps and math.isfinite(rps) and rps > 0):
        print(
            "WARNING Mistral rate limits unverified. Requests may be throttled. "
            "Optionally supply current Studio limits with --mistral-tpm and --mistral-rps."
        )
        return
    print(
        f"Operator-confirmed limits {tpm:,} TPM and {rps:g} RPS. Check available balance separately."
    )


def protect(model, **kwargs):
    require(
        model.name.startswith(("Get", "List", "Describe", "SimulatePrincipalPolicy")),
        "Non-read operation refused",
    )


def save(aws, baseline):
    principal = inv.operator(aws)
    identity = dict(account=aws.account, region=inv.REGION, operator=principal)
    payload = {**identity, **baseline}
    STORE.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(
        not STORE.is_symlink() and STORE.stat().st_mode & 0o077 == 0,
        "Restrict the private preflight directory to its owner",
    )
    path = STORE / (hashlib.sha256(aws.account.encode()).hexdigest() + ".json")
    with tempfile.NamedTemporaryFile(mode="w", dir=STORE) as handle:
        json.dump({**payload, "captured": inv.now().isoformat()}, handle)
        handle.flush()
        os.fsync(handle.fileno())
        try:
            os.link(handle.name, path)
        except FileExistsError:
            require(
                not path.is_symlink() and path.stat().st_mode & 0o077 == 0,
                "Unsafe preflight inventory permissions",
            )
            saved = json.loads(path.read_text())
            require(
                all(saved.get(k) == v for k, v in payload.items()),
                "Identity or inventory changed. Review the original private baseline before continuing",
            )
            print("Original private baseline matched and preserved.")
        else:
            print("Saved original inventory privately in .local/aws-preflight/.")


def iam(aws):
    preflight.permissions(
        aws,
        extra=(
            "bedrock-agentcore:ListAgentRuntimes",
            "bedrock-agentcore:ListWorkloadIdentities",
            "cognito-idp:AdminListGroupsForUser",
            "cognito-idp:DescribeUserPoolClient",
            "cognito-idp:AdminGetUser",
            "cognito-idp:AdminCreateUser",
            "cognito-idp:AdminSetUserPassword",
            "cognito-idp:AdminAddUserToGroup",
            "cognito-idp:CreateGroup",
            "cognito-idp:DeleteGroup",
            "cognito-idp:UpdateUserPoolClient",
            "ecr:GetAuthorizationToken",
            "ecr:InitiateLayerUpload",
            "ecr:UploadLayerPart",
            "ecr:CompleteLayerUpload",
            "ecr:BatchCheckLayerAvailability",
            "ecr:DescribeImageScanFindings",
            "secretsmanager:PutSecretValue",
            "cloudformation:GetTemplate",
            "cloudformation:ListStacks",
            "ecs:TagResource",
            "ecs:UntagResource",
            "elasticloadbalancing:AddTags",
            "ec2:CreateTags",
            "dynamodb:DescribeTable",
        ),
    )
    arn = (
        "arn:aws:iam::aws:policy/service-role/AmazonECSInfrastructureRoleforExpressGatewayServices"
    )
    policy = aws("iam").get_policy(PolicyArn=arn)["Policy"]
    require(
        policy["Arn"] == arn and policy["IsAttachable"],
        "ECS Express infrastructure policy unavailable",
    )


def validate(args):
    import application_cleanup

    failures = []

    def check(name, fn):
        try:
            value = fn()
        except Blocked as error:
            reason = str(error)
        except ClientError as error:
            reason = f"{error.operation_name} {error.response['Error']['Code']}. Check temporary login, region and permissions."
        except (
            BotoCoreError,
            OSError,
            ValueError,
            KeyError,
            TypeError,
            subprocess.SubprocessError,
            httpx.HTTPError,
        ) as error:
            reason = f"{type(error).__name__}. Check {name} access and configuration."
        else:
            print("PASS", name)
            return value
        print("BLOCKED", name, reason)
        failures.append(name)
        return None

    print(
        f"Ohio {inv.REGION}, four hours. Light demo estimate ${estimate():.2f}–$1.00, ${MINIMUM} credit guard. No billing guarantee. Mistral separate."
    )
    aws = check("temporary AWS identity", lambda: inv.AWS(args.account))
    if aws:
        aws.session.events.register("before-call.*.*", protect)
        budget = check(
            "active Free Plan",
            lambda: preflight.budget(aws, inv.now() + timedelta(hours=HOURS), minimum=MINIMUM),
        )
        if budget:
            print(f"Credits ${budget[0]} USD. Plan expires {budget[1].isoformat()}.")

        def stacks():
            listed = inv.rows(aws("cloudformation"), "list_stacks", "StackSummaries")
            require(
                not any(
                    s["StackName"].startswith("claims-demo-")
                    and s["StackStatus"] != "DELETE_COMPLETE"
                    for s in listed
                ),
                "Existing demo stack. Check cleanup-status before starting another run",
            )
            return True

        clear = check("existing demo stacks", stacks)
        zones = check("public subnet routing and DNS", lambda: preflight.network(aws))
        if zones:
            print(f"Suitable public subnets in {zones} distinct zones.")
        check("IAM simulation", lambda: iam(aws))
        core = check("regional inventory", lambda: inv.snapshot(aws))
        if core is not None:
            capacity = check(
                "Fargate, load balancer and CodeBuild quotas", lambda: preflight.capacity(aws, core)
            )
            if capacity:
                print(
                    f"Fargate {capacity[0]:g} vCPU quota, {capacity[1]:g} recent peak, 2 required with replacements."
                )
            app = check(
                "AgentCore runtimes, identities and application inventory",
                lambda: application_cleanup.application_snapshot(aws, core),
            )
            if app is not None:
                print(
                    f"Inventory covers {len(core) + len(app)} categories, including {len(app['runtime'])} AgentCore runtimes and {len(app['cluster'])} ECS clusters."
                )
                if clear:
                    check(
                        "original private baseline",
                        lambda: save(aws, dict(baseline=core, application_baseline=app)),
                    )
    check("Docker Buildx linux/amd64 and linux/arm64", docker)
    check(
        "Mistral authentication and catalog read",
        lambda: mistral(args.mistral_tpm, args.mistral_rps, args.implementation),
    )
    if failures:
        print("Preflight incomplete. Stop before provisioning.")
        return 1
    print("Read-only preflight passed. No deployment authorized.")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="./demo aws preflight", allow_abbrev=False)
    parser.add_argument(
        "--account", default=os.getenv("ACCOUNT"), help="Expected AWS account, defaults to ACCOUNT"
    )
    parser.add_argument("--implementation", choices=("python", "java"), default="python")
    parser.add_argument("--mistral-tpm", type=int, help="Verified Studio tokens per minute")
    parser.add_argument("--mistral-rps", type=float, help="Verified Studio requests per second")
    args = parser.parse_args(argv)
    if not args.account or not re.fullmatch("[0-9]{12}", args.account):
        parser.error(
            "Set ACCOUNT privately or supply --account with the expected AWS account number"
        )
    return validate(args)


if __name__ == "__main__":
    sys.exit(main())
