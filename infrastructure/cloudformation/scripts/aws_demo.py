"""Offline plans, live rehearsals and the separately approved four-hour cleanup controls."""

import argparse
import base64
import gzip
import hashlib
import io
import json
import secrets
import sys
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import _paths  # noqa: F401
from application import preview
from application_cleanup import TEMPLATES, application_snapshot
from cleanup import (
    destroy,
    discard_review,
    fail,
    finish_executor,
    remaining,
    stable,
    verify_destroyed,
    verify_executor,
)
from inventory import (
    AWS,
    CHANGE,
    CONTROL,
    REGION,
    check_stack,
    checkpoint,
    control_arns,
    members,
    names,
    now,
    operator,
    present,
    recover,
    require,
    rows,
    snapshot,
    stack,
    stack_name,
    tagged,
    tags,
    write_local,
)
from preflight import budget, check

SCRIPTS = Path(__file__).resolve().parent
REHEARSAL_MINUTES = 30
DEMO_MINUTES = 4 * 60
REVIEW_MARGIN = timedelta(minutes=5)


def deadline(*, demo):
    minutes = DEMO_MINUTES if demo else REHEARSAL_MINUTES
    return now().replace(microsecond=0) + timedelta(minutes=minutes)


def package(*, demo=False):
    # Explicit allowlist only. Never zip the workspace, .env or local inventory.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as bundle:
        files = [SCRIPTS / "cleanup.py", _paths.COMMON / "inventory.py"]
        if demo:
            files.append(SCRIPTS / "application_cleanup.py")
            files.extend(SCRIPTS.parent / "templates" / (name + ".yaml") for name in TEMPLATES)
        for path in files:
            content = path.read_bytes()
            if demo and path.suffix == ".py":
                # Stay inside CodeBuild's inline buildspec size limit. Preserve line
                # numbers and check that removing comment-only lines changes no code.
                import ast

                compact = b"\n".join(
                    b"" if line.lstrip().startswith(b"#") else line
                    for line in content.split(b"\n")
                )
                require(ast.dump(ast.parse(compact)) == ast.dump(ast.parse(content)), "Bundle changed")
                content = compact
            bundle.writestr(
                zipfile.ZipInfo(path.name),
                content,
                zipfile.ZIP_STORED if demo else zipfile.ZIP_DEFLATED,
            )
    # Compress the demo as one stream so repeated template text shares a dictionary.
    raw = gzip.compress(buf.getvalue(), mtime=0) if demo else buf.getvalue()
    return base64.b64encode(raw).decode("ascii")


def buildspec(*, demo=False):
    unpack = " | gzip -dc" if demo else ""
    return {
        "version": "0.2",
        "phases": {
            "install": {"runtime-versions": {"python": "3.12"}},
            "build": {
                "commands": [
                    "printf %s " + package(demo=demo) + " | base64 -d" + unpack + " > runner.zip",
                    "python3 -m zipfile -e runner.zip .",
                    "python3 cleanup.py",
                ]
            },
        },
    }


def template(kind, *, demo=False, langfuse=False):
    body = (SCRIPTS.parent / "templates" / (kind + ".yaml")).read_text()
    if kind == "cleanup":
        spec = buildspec(demo=demo)
        require(len(json.dumps(spec).encode()) <= 25600, "CodeBuild buildspec exceeds 25600 bytes")
        if demo:
            grants = (SCRIPTS.parent / "templates/application-cleanup.inc").read_text()
            if langfuse:
                grants = grants.replace("# LANGFUSE_CLEANUP",
                    "- !Sub 'arn:aws:secretsmanager:${AWS::Region}:${AWS::AccountId}:secret:claims-demo/${RunId}/langfuse-??????'")
            for marker, value in {
                "  # APPLICATION_CLEANUP_GRANTS": grants.rstrip(),
                "  # APPLICATION_CLEANUP_MODE": "  ApplicationCleanup: {Type: String, AllowedValues: ['enabled']}",
            }.items():
                require(body.count(marker) == 1, "Missing demo cleanup marker")
                body = body.replace(marker, value)
            body += "\nOutputs:\n  ApplicationCleanupMode: {Value: !Ref ApplicationCleanup}\n"
        require(body.count("'RENDER_REQUIRED'") == 1, "Expected cleanup source marker")
        body = body.replace("'RENDER_REQUIRED'", json.dumps(json.dumps(spec)))
    require(len(body.encode()) <= 51200, "CloudFormation inline template too large")
    return body


def confirm(phrase):
    require(sys.stdin.isatty(), "Use an interactive terminal for change review")
    require(input(f"Type {phrase} to continue: ") == phrase, "Cancelled")


def timer(aws, data):
    n = names(aws.account, data["run"])["cleanup"]
    t = aws("scheduler").get_schedule(Name=n["Expiry"])
    target = t["Target"]
    require(
        t["State"] == "ENABLED"
        and t["ScheduleExpression"] == f"at({data['expires']})"
        and t["ScheduleExpressionTimezone"] == "UTC"
        and t["FlexibleTimeWindow"]["Mode"] == "OFF"
        and target["Arn"] == "arn:aws:scheduler:::aws-sdk:codebuild:startBuild"
        and json.loads(target["Input"]) == {"ProjectName": n["CleanupBuild"]}
        and target["RoleArn"] == f"arn:aws:iam::{aws.account}:role/{n['TimerRole']}",
        "Cleanup schedule disabled, missing or misdirected",
    )
    projects = aws("codebuild").batch_get_projects(names=[n["CleanupBuild"]])["projects"]
    require(len(projects) == 1, "Missing cleanup build")
    p = projects[0]
    require(
        p["source"]["type"] == "NO_SOURCE"
        and json.loads(p["source"]["buildspec"]) == buildspec(demo="application_baseline" in data)
        and p["serviceRole"] == f"arn:aws:iam::{aws.account}:role/{n['CleanupRole']}",
        "Unexpected cleanup project or runner",
    )
    values = {x["name"]: x["value"] for x in p["environment"]["environmentVariables"]}
    require(
        values
        == {
            "CLAIMS_ACCOUNT": aws.account,
            "RUN_ID": data["run"],
            "CLEANUP_STACK": data["cleanup"],
        },
        "Wrong build target",
    )


def review(aws, data, kind, expires):
    run = data["run"]
    n = stack_name(kind, run)
    cf = aws("cloudformation")
    demo = "application_baseline" in data
    require(
        not demo or (data.get("mode") == "demo" and kind != "workload"), "Mixed deployment modes"
    )
    body = template(kind, demo=demo, langfuse=data.get("langfuse", False))
    params = {"RunId": run}
    if kind == "cleanup":
        params["ExpiresAt"] = data["expires"]
        if demo:
            params["ApplicationCleanup"] = "enabled"
    require(not stack(aws, n), f"Existing stack: {n}")
    require(now() + REVIEW_MARGIN < expires, "Insufficient time before cleanup")
    response = cf.create_change_set(
        StackName=n,
        ChangeSetName=CHANGE,
        ChangeSetType="CREATE",
        OnStackFailure="ROLLBACK",
        TemplateBody=body,
        Capabilities=["CAPABILITY_NAMED_IAM"],
        Parameters=[{"ParameterKey": k, "ParameterValue": v} for k, v in params.items()],
        Tags=[{"Key": k, "Value": v} for k, v in tags(run, data["expires"], kind).items()],
    )
    change = response["Id"]
    sid = response["StackId"]
    data[kind] = sid
    data[kind + "_change"] = change
    executed = False
    try:
        write_local(data)
        cf.get_waiter("change_set_create_complete").wait(
            ChangeSetName=change, WaiterConfig={"Delay": 3, "MaxAttempts": 60}
        )
        plan = cf.describe_change_set(ChangeSetName=change)
        require(
            plan["ChangeSetId"] == change
            and plan["StackId"] == sid
            and plan["ExecutionStatus"] == "AVAILABLE"
            and not plan.get("NextToken"),
            "Incomplete change set",
        )
        proposed = {
            c["ResourceChange"]["LogicalResourceId"]: c["ResourceChange"]["Action"]
            for c in plan["Changes"]
        }
        require(
            proposed == dict.fromkeys(names(aws.account, run)[kind], "Add"),
            "Unexpected change set. Refusing execution.",
        )
        if demo:
            expected_types = {
                "ExecutionRole": "AWS::IAM::Role",
                "Inventory": "AWS::DynamoDB::Table",
                "CleanupLog": "AWS::Logs::LogGroup",
                "CleanupBuild": "AWS::CodeBuild::Project",
                "CleanupRole": "AWS::IAM::Role",
                "TimerRole": "AWS::IAM::Role",
                "Expiry": "AWS::Scheduler::Schedule",
            }
            require(
                len(plan["Changes"]) == len(proposed)
                and all(
                    c["ResourceChange"]["ResourceType"]
                    == expected_types[c["ResourceChange"]["LogicalResourceId"]]
                    for c in plan["Changes"]
                ),
                "Unexpected cleanup resource types",
            )
        print(
            "Review",
            n,
            "template SHA256",
            hashlib.sha256(body.encode()).hexdigest(),
        )
        if demo:
            for logical in proposed:
                print("Add", logical, expected_types[logical])
        else:
            print(json.dumps(plan["Changes"], indent=2, default=str))
        confirm("execute " + n)
        budget(aws, expires, minimum=2 if demo else 1)
        require(now() + REVIEW_MARGIN < expires, "Insufficient time before cleanup")
        if kind != "executor":
            verify_executor(aws, data)
        if kind == "workload":
            timer(aws, data)
            require(
                stack(aws, data["cleanup"])["StackStatus"] == "CREATE_COMPLETE",
                "Control stack unavailable",
            )
            checkpoint(aws, data)
        cf.execute_change_set(ChangeSetName=change, StackName=sid)
        executed = True
    finally:
        if not executed:
            # Discard only the exact unexecuted change set created by this command.
            pending = stack(aws, sid)
            if pending and pending["StackStatus"] == "REVIEW_IN_PROGRESS":
                discard_review(aws, run, pending, data, kind)
    status = stable(aws, sid)
    require(status and status["StackStatus"] == "CREATE_COMPLETE", f"Creation failed: {sid}")
    check_stack(aws, status, run, kind, sid)
    ids = members(aws, status, kind, run)
    require(ids == names(aws.account, run)[kind], f"Incomplete {kind} resources")
    if kind == "executor":
        data["executor_role_id"] = verify_executor(aws, data)
        write_local(data)
        return
    data.setdefault("resources", {}).update(ids)
    if kind == "cleanup":
        timer(aws, data)
        require(tagged(aws, run) <= control_arns(aws, data), "Unexpected tagged resources")
        data["state"] = "armed"
    else:
        data["generated"] = sorted(tagged(aws, run) - control_arns(aws, data))
        data["state"] = "ready"
    checkpoint(aws, data)


def verify(aws, run, *, cleanup_only=False):
    control = stack(aws, CONTROL)
    require(
        control and control["StackStatus"] == "CREATE_COMPLETE",
        "No active cleanup stack",
    )
    data = recover(aws, run, control, False, require_checkpoint=True)
    stacks = {"cleanup": control}
    if cleanup_only:
        require(
            data.get("state") == "armed"
            and "baseline" in data
            and not data.get("workload")
            and not data.get("workload_change")
            and data.get("resources") == names(aws.account, run)["cleanup"],
            "Expected cleanup-only inventory",
        )
        require(
            not stack(aws, stack_name("workload", run)) and not remaining(aws, data, final=False),
            "Unexpected workload or changes to baseline",
        )
    else:
        require(data.get("state") == "ready" and data.get("workload"), "Incomplete inventory")
        work = stack(aws, data["workload"])
        require(work and work["StackStatus"] == "CREATE_COMPLETE", "Missing workload")
        check_stack(aws, work, run, "workload", data["workload"])
        stacks["workload"] = work
    for kind, s in stacks.items():
        expected = names(aws.account, run)[kind]
        require(
            members(aws, s, kind, run) == expected
            and expected.items() <= data["resources"].items(),
            f"Inventory mismatch: {kind}",
        )
    timer(aws, data)
    verify_executor(aws, data)
    require(data["expires"] > now().strftime("%Y-%m-%dT%H:%M:%S"), "Run has expired")
    write_local(data)
    scope = "cleanup stack" if cleanup_only else "both rehearsal stacks"
    print(f"Verified {scope} and timer. Expires {data['expires']}Z.")
    return data


def deploy(aws, expires, baseline, run, *, cleanup_only=False):
    data = {
        "account": aws.account,
        "operator": operator(aws),
        "region": REGION,
        "run": run,
        "baseline": baseline,
        "expires": expires.strftime("%Y-%m-%dT%H:%M:%S"),
        "state": "starting",
        "mode": "rehearsal",
    }
    require(
        not any(present(aws, run, baseline, k) for k in ("executor", "cleanup", "workload"))
        and not tagged(aws, run),
        "Run ID already in use",
    )
    print(f"Run {run}. Expiry {data['expires']}Z. Manual recovery command:", flush=True)
    print(f"./deploy/aws/destroy.sh --account {aws.account} --run-id {run}", flush=True)
    write_local(data)
    apply_stacks(aws, data, expires, cleanup_only=cleanup_only)


def arm_demo_cleanup(aws, expires, *, deployment=None):
    """Step 5.5 stops after the two control stacks and their durable checkpoint."""
    budget(aws, expires, minimum=2)
    core = snapshot(aws)
    check(aws, core, expires)
    require(
        not any(
            s["StackName"].startswith("claims-demo-") and s["StackStatus"] != "DELETE_COMPLETE"
            for s in rows(aws("cloudformation"), "list_stacks", "StackSummaries")
        ),
        "Existing demo stack",
    )
    run = secrets.token_hex(8)
    require(
        not tagged(aws, run)
        and not any(present(aws, run, core, kind) for kind in ("executor", "cleanup", "workload")),
        "Run ID already in use",
    )
    data = {
        "account": aws.account,
        "operator": operator(aws),
        "region": REGION,
        "run": run,
        "mode": "demo",
        "state": "starting",
        "baseline": core,
        "application_baseline": application_snapshot(aws, core),
        "expires": expires.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    if deployment is not None:
        from account_check import save

        save(aws, {k: data[k] for k in ("baseline", "application_baseline")})
        deployment.update(data)
        data = deployment
    print(f"Seven controls in {REGION}. Run {run}. Cleanup at {expires.isoformat()}.")
    confirm("arm cleanup " + run)
    write_local(data)
    apply_stacks(aws, data, expires, cleanup_only=True)
    return data


def resume(aws, run):
    data = verify(aws, run, cleanup_only=True)
    require(data.get("mode") == "rehearsal", "Expected a Step 4 rehearsal")
    expires = datetime.fromisoformat(data["expires"] + "+00:00")
    require(now() + REVIEW_MARGIN < expires, "Insufficient time before cleanup")
    check(aws, snapshot(aws), expires, armed_stack_id=data["cleanup"], executor_id=data["executor"])
    confirm("continue " + run)
    # Recheck after the prompt, before even creating a workload review placeholder.
    timer(aws, data)
    apply_stacks(aws, data, expires, cleanup_only=False)


def apply_stacks(aws, data, expires, *, cleanup_only):
    run = data["run"]
    starting = data["state"] == "starting"
    try:
        if starting:
            review(aws, data, "executor", expires)
            review(aws, data, "cleanup", expires)
        if not cleanup_only:
            review(aws, data, "workload", expires)
        verify(aws, run, cleanup_only=cleanup_only)
    except (Exception, KeyboardInterrupt):
        # A competing resume may have won the CREATE race. Until this command
        # owns a change set, leave the other operator's run and timer intact.
        if (starting and data.get("executor")) or data.get("workload_change"):
            print("Deployment interrupted. Cleaning up this run.", file=sys.stderr)
            destroy(aws, run)
        raise


def main(command, args, *, implementation="python", langfuse=False):
    parser = argparse.ArgumentParser(prog=f"{command}.sh", description=__doc__, allow_abbrev=False)
    parser.add_argument("--account", help="Explicit expected AWS account for live checks")
    if command in ("destroy", "verify"):
        parser.add_argument("--run-id", required=True)
    if command in ("deploy", "preflight"):
        parser.add_argument("--demo", action="store_true", help="Step 5 four-hour preview only")
    if command == "deploy":
        parser.add_argument(
            "--arm-demo-cleanup",
            action="store_true",
            help="Step 5.5 only, seven controls for four hours",
        )
        parser.add_argument("--apply-rehearsal", action="store_true", help="Live Step 4 only")
        parser.add_argument(
            "--minutes", type=int, choices=[REHEARSAL_MINUTES], help="Step 4 is fixed at 30 minutes"
        )
        scope = parser.add_mutually_exclusive_group()
        scope.add_argument(
            "--cleanup-only",
            action="store_true",
            help="Create the separate execution role and six cleanup resources only",
        )
        scope.add_argument(
            "--resume-run", metavar="RUN", help="Continue Step 4.4 with the original timer"
        )
    if command == "destroy":
        parser.add_argument(
            "--executor-only",
            action="store_true",
            help="Remove only the separate role after verification",
        )
    if command == "verify":
        scope = parser.add_mutually_exclusive_group()
        scope.add_argument(
            "--rehearsal-removed",
            "--workload-removed",
            action="store_true",
            help="Verify workload and controls are gone except the independent executor",
        )
        scope.add_argument("--destroyed", action="store_true")
        scope.add_argument(
            "--cleanup-only", action="store_true", help="Check the control stacks only"
        )
    options = parser.parse_args(args)
    if command in ("deploy", "preflight"):
        apply = command == "deploy" and options.apply_rehearsal
        cleanup_only = command == "deploy" and options.cleanup_only
        if command == "deploy" and options.arm_demo_cleanup:
            require(
                options.account
                and not (
                    apply
                    or options.demo
                    or cleanup_only
                    or options.resume_run is not None
                    or options.minutes is not None
                ),
                "Use --arm-demo-cleanup only with --account",
            )
            expires = deadline(demo=True)
            arm_demo_cleanup(AWS(options.account), expires)
            return
        if command == "deploy" and options.demo:
            require(
                not (apply or cleanup_only or options.resume_run or options.minutes is not None),
                "Demo preview cannot be combined with rehearsal options",
            )
        if command == "deploy" and options.resume_run is not None:
            require(apply and options.account, "Resume requires --apply-rehearsal and --account")
            names(options.account, options.resume_run)
            resume(AWS(options.account), options.resume_run)
            return
        expires = deadline(demo=options.demo)
        label = "Step 5 demo preview" if options.demo else "Step 4 rehearsal"
        minutes = DEMO_MINUTES if options.demo else REHEARSAL_MINUTES
        print(f"{label}. Cleanup after {minutes} minutes at {expires.isoformat()}.")
        kinds = (
            ("executor", "cleanup")
            if cleanup_only or options.demo
            else ("executor", "cleanup", "workload")
        )
        print("The execution role stays until separately removed after cleanup verification.")
        for kind in kinds:
            print(kind, "rendered bytes", len(template(kind, demo=options.demo, langfuse=langfuse).encode()))
        if options.demo:
            preview(template, implementation, langfuse=langfuse)
        if not options.account:
            require(not apply, "Expected --account")
            print("Offline only. No AWS calls. No changes.")
            return
        aws = AWS(options.account)
        baseline = snapshot(aws)
        check(aws, baseline, expires)
        print("Read-only AWS preflight passed. Recheck Mistral separately before model use.")
        if apply:
            target = "executor and cleanup" if cleanup_only else "all three stacks"
            confirm(f"rehearse {target} {aws.account}")
            deploy(aws, expires, baseline, secrets.token_hex(8), cleanup_only=cleanup_only)
        return
    require(options.account, "Specify --account and --run-id")
    aws = AWS(options.account)
    names(aws.account, options.run_id)
    if command == "destroy":
        if options.executor_only:
            confirm("remove executor " + options.run_id)
            finish_executor(aws, options.run_id)
        else:
            confirm("destroy " + options.run_id)
            destroy(aws, options.run_id)
    elif options.rehearsal_removed:
        verify_destroyed(aws, options.run_id, keep_executor=True)
    elif options.destroyed:
        verify_destroyed(aws, options.run_id)
    else:
        verify(aws, options.run_id, cleanup_only=options.cleanup_only)


if __name__ == "__main__":
    try:
        main(sys.argv[1], sys.argv[2:])
    except (Exception, KeyboardInterrupt) as exc:  # noqa: BLE001 - redact SDK details at CLI boundary
        fail(exc)
        sys.exit(1)
