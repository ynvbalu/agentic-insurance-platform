"""Step 6.8 deployment from an approved revision. Plan is always offline."""

import argparse
import getpass
import os
import re
import shutil
import sys
from datetime import datetime
from time import monotonic, sleep

import _paths  # noqa: F401
import account_check
import application
import application_cleanup
import aws_demo
import aws_tracing
import cleanup
import demo_services as services
import inventory as inv
import preflight
import yaml
from dotenv import dotenv_values
from inventory import Blocked, require


def plan(implementation="python", *, langfuse=False):
    require(not langfuse or implementation == "java", "Tracing requires Java")
    aws_demo.main("deploy", ["--demo"], implementation=implementation, langfuse=langfuse)
    print(
        f"Ohio light demo estimate ${account_check.estimate():.2f}–$1.00. $2 minimum credits. No billing guarantee."
    )
    print(
        f"7 controls and {28 if langfuse else 27} application resources plus service-managed resources."
    )
    if langfuse:
        print(
            "Java Langfuse enabled. One disposable secret, scoped reads by both tasks and runtime."
        )
        print(
            "Outbound HTTPS. Verify project allowance and extra secret costs. Worker deletes without reading values."
        )
        print(
            "Requires an existing Ohio customer-managed KMS key. The demo leaves that key intact."
        )
    print(
        "Preflight and inventory → executor and four-hour timer → foundation and private Mistral secret → synthetic policy and pricing"
    )
    print(
        "Build and scan both images → ECR → AgentCore two-turn photo probe → both ECS portals → Cognito groups and callbacks → protected URLs"
    )
    print("Live use sends synthetic data to Mistral. Separate limits and charges may apply.")
    print(
        "Failure triggers teardown. Verify scheduled cleanup and remove the independent executor separately."
    )


def guard(aws, data):
    expires = datetime.fromisoformat(data["expires"] + "+00:00")
    require(inv.now() + aws_demo.REVIEW_MARGIN < expires, "Insufficient cleanup time")
    preflight.budget(aws, expires, minimum=account_check.MINIMUM)
    control = inv.stack(aws, inv.CONTROL)
    require(control and control["StackStatus"] == "CREATE_COMPLETE", "Missing cleanup controls")
    inv.check_stack(aws, control, data["run"], "cleanup", data["cleanup"])
    aws_demo.timer(aws, data)
    cleanup.verify_executor(aws, data)
    require(inv.now() + aws_demo.REVIEW_MARGIN < expires, "Timer margin reached")


def validate_changes(kind, body, changes, update, *, langfuse=False):
    resources = yaml.load(body, Loader=yaml.BaseLoader)["Resources"]
    expected = set(resources)
    if kind == "application" and not langfuse:
        expected.discard("Langfuse")
    if update:
        expected = (
            {"Service"} if kind in application.PORTALS else {"CustomerClient", "AdjusterClient"}
        )
    require(
        len(changes) == len(expected) and {c["LogicalResourceId"] for c in changes} == expected,
        "Unexpected change set resources",
    )
    for change in changes:
        key = change["LogicalResourceId"]
        require(
            change["ResourceType"] == resources[key]["Type"]
            and change["Action"] == ("Modify" if update else "Add")
            and (not update or change.get("Replacement") == "False"),
            "Unsafe stack change",
        )
        print(change["Action"], key, change["ResourceType"])


def stack(aws, data, kind, params, *, update=False):
    guard(aws, data)
    run = data["run"]
    name = inv.stack_name(kind, run)
    cf = aws("cloudformation")
    current = inv.stack(aws, name)
    if update:
        require(
            current
            and current["StackId"] == data[kind]
            and current["StackStatus"] == "CREATE_COMPLETE",
            "Stack changed before binding",
        )
        application_cleanup.inspect_stack(aws, data, kind, current)
    else:
        require(not current and kind not in data, "Existing application stack")
    body = application_cleanup.template_source(kind)
    response = cf.create_change_set(
        StackName=data[kind] if update else name,
        ChangeSetName="claims-bind-origin" if update else inv.CHANGE,
        ChangeSetType="UPDATE" if update else "CREATE",
        **({} if update else {"OnStackFailure": "ROLLBACK"}),
        TemplateBody=body,
        Capabilities=["CAPABILITY_NAMED_IAM"],
        Parameters=[dict(ParameterKey=k, ParameterValue=v) for k, v in params.items()],
        Tags=[dict(Key=k, Value=v) for k, v in inv.tags(run, data["expires"], kind).items()],
    )
    sid, change = response["StackId"], response["Id"]
    require(
        sid.startswith(f"arn:aws:cloudformation:{inv.REGION}:{aws.account}:stack/{name}/")
        and data.get(kind, sid) == sid,
        "Unexpected stack ID",
    )
    data[kind] = sid
    data[kind + "_change"] = change
    inv.checkpoint(aws, data)
    cf.get_waiter("change_set_create_complete").wait(
        ChangeSetName=change, WaiterConfig={"Delay": 3, "MaxAttempts": 60}
    )
    review = cf.describe_change_set(ChangeSetName=change)
    require(
        review["StackId"] == sid
        and review["ChangeSetId"] == change
        and review["ExecutionStatus"] == "AVAILABLE"
        and not review.get("NextToken"),
        "Incomplete application change set",
    )
    validate_changes(
        kind,
        body,
        [c["ResourceChange"] for c in review["Changes"]],
        update,
        langfuse=data.get("langfuse", False),
    )
    aws_demo.confirm("execute " + name)
    guard(aws, data)
    cf.execute_change_set(ChangeSetName=change)
    expected = "UPDATE_COMPLETE" if update else "CREATE_COMPLETE"
    deadline = monotonic() + 1800
    while True:
        state = inv.stack(aws, sid)
        require(state and monotonic() < deadline, "Application stack timed out")
        if state["StackStatus"] == expected and state.get("ChangeSetId", change) == change:
            break
        require(
            state["StackStatus"]
            in {
                "REVIEW_IN_PROGRESS",
                "CREATE_IN_PROGRESS",
                "UPDATE_IN_PROGRESS",
                "UPDATE_COMPLETE_CLEANUP_IN_PROGRESS",
            }
            or (update and state["StackStatus"] == "CREATE_COMPLETE"),
            "Stack creation or update failed",
        )
        sleep(10)
        guard(aws, data)
    application_cleanup.inspect_stack(aws, data, kind, state)
    actual = {p["ParameterKey"]: p["ParameterValue"] for p in state["Parameters"]}
    require(params.items() <= actual.items(), "Deployed parameters changed")
    inv.checkpoint(aws, data)
    return {p["OutputKey"]: p["OutputValue"] for p in state["Outputs"]}


def tracing_key(aws):
    key = os.environ.get("CLAIMS_LANGFUSE_KMS_KEY_ID", "")
    require(
        re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}|mrk-[0-9a-f]{32}", key),
        "Set CLAIMS_LANGFUSE_KMS_KEY_ID to an existing Ohio customer-managed key ID",
    )
    meta = aws("kms").describe_key(KeyId=key)["KeyMetadata"]
    require(
        meta.get("Arn") == f"arn:aws:kms:{inv.REGION}:{aws.account}:key/{key}"
        and meta.get("KeyManager") == "CUSTOMER"
        and meta.get("KeyState") == "Enabled"
        and meta.get("KeySpec") == "SYMMETRIC_DEFAULT"
        and meta.get("KeyUsage") == "ENCRYPT_DECRYPT",
        "Invalid tracing key",
    )
    return key


def deploy_application(aws, data, key, passwords, *, tracing=None, tracing_key_id=None):
    run, revision = data["run"], data["commit"]
    implementation = data.get("implementation", "python")

    enabled = data.get("langfuse", False)
    require(
        enabled == (tracing is not None) == bool(tracing_key_id)
        and (not enabled or implementation == "java"),
        "Tracing selection mismatch",
    )

    def protect():
        guard(aws, data)

    def stage(label):
        protect()
        data["stage"] = label
        inv.checkpoint(aws, data)
        print("Starting", label, flush=True)

    stage("foundation")
    subnets = preflight.public_subnets(aws)[:2]
    parameters = {"RunId": run}
    if enabled:
        parameters["TracingKeyId"] = tracing_key_id
    foundation = stack(aws, data, "application", parameters)
    stage("secret")
    require(
        re.fullmatch(
            f"arn:aws:secretsmanager:{inv.REGION}:{aws.account}:secret:claims-demo/{run}/mistral-[A-Za-z0-9]{{6}}",
            foundation["SecretArn"],
        ),
        "Secret destination mismatch",
    )
    aws("secretsmanager").put_secret_value(SecretId=foundation["SecretArn"], SecretString=key)
    if enabled:
        aws_tracing.provision(aws, run, foundation["LangfuseArn"], tracing, protect)
    stage("seed")
    data["demo_policy"] = services.seed(aws, foundation, implementation)
    stage("build")
    images = services.build(foundation, revision, protect, implementation)
    stage("publish")
    data["digests"] = services.publish(aws, images, run, revision, protect)
    stage("runtime")

    def inputs(runtime, urls=None):
        return {
            kind: params
            for kind, _, params in application.stack_inputs(
                run, revision, foundation, runtime, subnets, urls, tracing_key_id=tracing_key_id
            )
        }

    runtime = stack(aws, data, "runtime", inputs({"RuntimeArn": ""})["runtime"])
    stage("runtime-probe")
    services.probe(aws, foundation, runtime)
    stage("portals")
    portals = {role: stack(aws, data, role, inputs(runtime)[role]) for role in application.PORTALS}
    urls = application.origins({k: v["Endpoint"] for k, v in portals.items()})
    stage("authentication")
    services.cognito(aws, foundation, passwords)
    stage("callbacks")
    bound = inputs(runtime, urls)
    for role in application.PORTALS:
        portals[role] = stack(aws, data, role, bound[role], update=True)
    require(
        urls == application.origins({k: v["Endpoint"] for k, v in portals.items()}),
        "Endpoint changed during binding",
    )
    require(
        stack(aws, data, "application", bound["application"], update=True) == foundation,
        "Foundation outputs changed",
    )
    stage("health")
    services.health(aws, foundation, urls, portals)
    protect()
    data.update(stage="ready", state="ready", origins=urls)
    inv.checkpoint(aws, data)
    for role, url in urls.items():
        print(role, services.USERS[role], url)
    print("Synthetic policy", data["demo_policy"], "Cleanup at", data["expires"] + "Z")


def deploy(args):
    require(sys.stdin.isatty(), "Live deployment requires an interactive terminal")
    if args.implementation == "java":
        require(shutil.which("mvn"), "Install Maven and cache the Java dependencies first")
    tracing = (
        aws_tracing.settings(args.implementation) if getattr(args, "langfuse", False) else None
    )
    require(account_check.validate(args) == 0, "Failed preflight")
    aws = inv.AWS(args.account)
    tracing_key_id = tracing_key(aws) if tracing is not None else None
    require(shutil.which("trivy"), "Install Trivy before deploying")
    require(
        not services.command(["git", "status", "--porcelain", "--untracked-files=normal"]),
        "Deploy only a clean, reviewed checkout",
    )
    revision = services.command(["git", "rev-parse", "HEAD"]).decode().strip()
    require(re.fullmatch("[a-f0-9]{40}", revision), "Invalid Git revision")
    env = dotenv_values(application.ROOT / ".env", interpolate=False)
    require(
        (os.getenv("MISTRAL_MODEL") or env.get("MISTRAL_MODEL") or "mistral-small-latest")
        == "mistral-small-latest",
        "Runtime model mismatch",
    )
    key = (os.getenv("MISTRAL_API_KEY") or env.get("MISTRAL_API_KEY") or "").strip()
    require(key, "Missing Mistral key")
    passwords = {
        role: getpass.getpass(f"Choose a unique demo password for {username}: ")
        for role, username in services.USERS.items()
    }
    require(
        len(set(passwords.values())) == 2
        and all(
            len(p) >= 12
            and len(p) <= 256
            and all(re.search(r, p) for r in ("[a-z]", "[A-Z]", "[0-9]", r"[^\w\s]"))
            and not re.search(r"\s", p)
            for p in passwords.values()
        ),
        "Use distinct passwords with 12–256 characters, mixed case, number, symbol and no spaces",
    )
    print(
        "Approve this revision, private Mistral configuration, image publication, synthetic probe and automatic teardown on failure."
    )
    print("Implementation:", args.implementation)
    aws_demo.confirm("deploy " + revision)
    data = {
        "commit": revision,
        "implementation": args.implementation,
        "langfuse": tracing is not None,
    }
    try:
        aws_demo.arm_demo_cleanup(aws, aws_demo.deadline(demo=True), deployment=data)
        print(
            "Run",
            data["run"],
            'Manual cleanup: ./demo aws destroy --account "$ACCOUNT" --run-id',
            data["run"],
        )
        deploy_application(
            aws, data, key, passwords, tracing=tracing, tracing_key_id=tracing_key_id
        )
    except (Exception, KeyboardInterrupt):
        if data.get("executor"):
            print(
                "Deployment interrupted at",
                data.get("stage", "controls"),
                "for run",
                data["run"],
                file=sys.stderr,
            )
            try:
                for _ in range(2):
                    if inv.stack(aws, inv.CONTROL):
                        cleanup.destroy(aws, data["run"])
                    cleanup.finish_executor(aws, data["run"])
            except (Exception, KeyboardInterrupt):
                print(
                    "Cleanup unverified. Use ./demo aws cleanup-status then resume-cleanup for the same run.",
                    file=sys.stderr,
                )
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(prog="./demo aws", allow_abbrev=False)
    commands = parser.add_subparsers(dest="action", required=True)
    preview = commands.add_parser("plan", allow_abbrev=False)
    live = commands.add_parser("deploy", allow_abbrev=False)
    for command in (preview, live):
        command.add_argument("--langfuse", action="store_true")
        command.add_argument("--implementation", choices=("python", "java"), default="python")
    live.add_argument("--account", required=True)
    live.add_argument("--mistral-tpm", type=int)
    live.add_argument("--mistral-rps", type=float)
    args = parser.parse_args(argv)
    plan(args.implementation, langfuse=args.langfuse)
    if args.action == "deploy":
        deploy(args)


if __name__ == "__main__":
    try:
        main()
    except (Exception, KeyboardInterrupt) as exc:
        print(
            "Deployment stopped.",
            str(exc) if isinstance(exc, Blocked) and "arn:" not in str(exc) else type(exc).__name__,
            file=sys.stderr,
        )
        sys.exit(1)
