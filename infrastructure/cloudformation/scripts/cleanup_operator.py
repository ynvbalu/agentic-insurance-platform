"""Operator-only recovery. Never shipped to the scheduled cleanup build."""

import argparse
import sys
from collections import Counter
from pathlib import Path

import _paths  # noqa: F401
import application_cleanup
import aws_demo
import cleanup
import inventory as inv
import yaml
from botocore.exceptions import BotoCoreError, ClientError
from inventory import require

ACTIONS = ("destroy", "resume-cleanup", "cleanup-status", "verify-cleanup")
EXPIRED = {"ExpiredToken", "ExpiredTokenException", "RequestExpired", "InvalidClientTokenId"}


def expected_role(aws, run):
    template = Path(__file__).resolve().parents[1] / "templates" / "executor.yaml"
    body = template.read_text()
    for key, value in {
        "AWS::Partition": "aws",
        "AWS::AccountId": aws.account,
        "AWS::Region": inv.REGION,
        "RunId": run,
    }.items():
        body = body.replace("${" + key + "}", value)
    return yaml.load(body, Loader=yaml.BaseLoader)["Resources"]["ExecutionRole"]["Properties"]


def recover_executor(aws, data, state):
    """Called only after finish_executor verified baseline and absence of consumers."""
    run = data["run"]
    sid = data["executor"]
    inv.check_stack(aws, state, run, "executor", sid)
    require(
        state["StackStatus"] == "DELETE_FAILED"
        and data.get("executor_role_id")
        and inv.tagmap(state["Tags"])["ExpiresAt"] == data["expires"] + "Z"
        and not state.get("RoleARN"),
        "Unexpected failed executor",
    )
    actual = inv.members(aws, state, "executor", run)
    expected = expected_role(aws, run)
    name = expected["RoleName"]
    policy = expected["Policies"][0]
    iam = aws("iam")

    def exists():
        try:
            role = iam.get_role(RoleName=name)["Role"]
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "NoSuchEntity":
                return False
            raise
        require(
            role["Arn"] == inv.executor_arn(aws, run)
            and role["RoleId"] == data["executor_role_id"]
            and role.get("AssumeRolePolicyDocument") == expected["AssumeRolePolicyDocument"]
            and not role.get("PermissionsBoundary")
            and actual == {"ExecutionRole": name},
            "Executor identity or trust changed",
        )
        return True

    if exists():
        for method, key in (
            ("list_attached_role_policies", "AttachedPolicies"),
            ("list_instance_profiles_for_role", "InstanceProfiles"),
            ("list_role_policies", "PolicyNames"),
        ):
            result = getattr(iam, method)(RoleName=name)
            require(
                not result.get("IsTruncated")
                and (
                    not result[key]
                    or key == "PolicyNames"
                    and result[key] == [policy["PolicyName"]]
                ),
                "Unexpected executor dependency",
            )
        if result["PolicyNames"]:
            args = dict(RoleName=name, PolicyName=policy["PolicyName"])
            require(
                iam.get_role_policy(**args)["PolicyDocument"] == policy["PolicyDocument"]
                and exists(),
                "Executor policy changed",
            )
            iam.delete_role_policy(**args)
        if exists():
            iam.delete_role(RoleName=name)
    require(not exists(), "IAM deletion pending")
    current = inv.stack(aws, sid)
    if not current:
        return
    inv.check_stack(aws, current, run, "executor", sid)
    require(
        current["StackStatus"] == "DELETE_FAILED"
        and inv.members(aws, current, "executor", run) == actual,
        "Executor stack changed",
    )
    aws("cloudformation").delete_stack(
        StackName=sid, **({"RetainResources": ["ExecutionRole"]} if actual else {})
    )
    require(not cleanup.stable(aws, sid) and not exists(), "Executor recovery incomplete")


def status(aws, data, verify):
    run = data["run"]
    kinds = (*application_cleanup.ORDER, "workload", "cleanup", "executor")
    live = False
    for kind in kinds:
        state = inv.stack(aws, inv.stack_name(kind, run))
        if not state and data.get(kind):
            state = inv.stack(aws, data[kind])
        if state:
            live = True
            print(kind, "pending", state["StackStatus"])
        elif data.get(kind):
            print(kind, "deleted")
    remaining = cleanup.remaining(aws, data, final=True)
    for key, count in Counter(
        x.split(": ", 1)[0] if ": " in x else "other resources" for x in remaining
    ).items():
        print("pending", key, count)
    print(
        "Retained shared roles:", ", ".join(data.get("retained_service_linked_roles", [])) or "none"
    )
    if live or remaining:
        print("Cleanup pending. Review the inventory before resuming.")
        return int(verify)
    print("Verified cleanup against original inventory.")
    return 0


def operate(action, account, run):
    approved = False
    principal = None
    for attempt in range(2):
        try:
            aws = inv.AWS(account)
            data = inv.local(aws, run)
            require(
                data
                and "baseline" in data
                and (data.get("mode") == "rehearsal" or data.get("application_baseline")),
                "Missing original local inventory",
            )
            require(
                data["baseline"].keys() == inv.NETWORK | set(inv.KINDS.values()),
                "Incomplete original inventory",
            )
            current = inv.operator(aws)
            require(
                current == data.get("operator", current) and principal in (None, current),
                "Operator changed",
            )
            principal = current
            if action in ("cleanup-status", "verify-cleanup"):
                return status(aws, data, action == "verify-cleanup")
            if not approved:
                aws_demo.confirm("destroy " + run)
                approved = True
            for _ in range(2):
                if inv.stack(aws, inv.CONTROL):
                    cleanup.destroy(aws, run)
                cleanup.finish_executor(aws, run)
            return 0
        except inv.Blocked as exc:
            if str(exc) != "Temporary credentials required":
                raise
            print(
                "Sign in with the original temporary AWS profile and repeat this command.",
                file=sys.stderr,
            )
            return 2
        except (ClientError, BotoCoreError) as exc:
            if isinstance(exc, ClientError) and exc.response["Error"]["Code"] not in EXPIRED:
                raise
            if isinstance(exc, BotoCoreError) and type(exc).__name__ not in {
                "CredentialRetrievalError",
                "TokenRetrievalError",
                "NoCredentialsError",
                "UnauthorizedSSOTokenError",
                "LoginRefreshRequired",
                "LoginInvalidCachedTokenError",
                "LoginTokenLoadError",
                "SSOTokenLoadError",
            }:
                raise
            if attempt:
                print(
                    "Sign in again with the original AWS profile. Repeat the read check or use resume-cleanup with the same account and run ID.",
                    file=sys.stderr,
                )
                return 2


def main(argv=None):
    parser = argparse.ArgumentParser(prog="./demo aws", allow_abbrev=False)
    parser.add_argument("action", choices=ACTIONS)
    parser.add_argument("--account")
    parser.add_argument("--run-id")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.dry_run:
        print("Offline plan for", args.action, "in", inv.REGION)
        print("Check identity, original baseline, run and exact resource IDs.")
        if args.action in ("destroy", "resume-cleanup"):
            print(
                "Confirm teardown. Remove consumers before providers, track pending ECS revisions, use executor for controls, verify dependencies before executor recovery."
            )
        print(
            "Compare inventory and report pending resources and retained shared roles. No AWS calls."
        )
        return 0
    if not args.account or not args.run_id:
        parser.error("provide --account and --run-id or use --dry-run")
    inv.names(args.account, args.run_id)
    return operate(args.action, args.account, args.run_id)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (
        inv.Blocked,
        ClientError,
        BotoCoreError,
        KeyError,
        ValueError,
        OSError,
        KeyboardInterrupt,
    ) as error:
        print(
            "Cleanup unverified or interrupted.",
            type(error).__name__,
            "Check cleanup-status before resume-cleanup.",
            file=sys.stderr,
        )
        sys.exit(2)
