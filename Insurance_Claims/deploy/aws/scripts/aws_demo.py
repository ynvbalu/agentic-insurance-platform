"""CLI for offline planning and a separately approved, disposable Step 4 rehearsal."""

import argparse
import base64
import hashlib
import io
import json
import secrets
import sys
import zipfile
from datetime import timedelta
from pathlib import Path

from cleanup import destroy, discard_review, fail, stable, verify_destroyed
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
    present,
    recover,
    require,
    snapshot,
    stack,
    stack_name,
    tagged,
    tags,
    write_local,
)
from preflight import budget, check

SCRIPTS = Path(__file__).resolve().parent


def package():
    # Only these two source files. Never zip the workspace, .env or local inventory.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as bundle:
        for file in ("cleanup.py", "inventory.py"):
            bundle.writestr(
                zipfile.ZipInfo(file),
                (SCRIPTS / file).read_bytes(),
                zipfile.ZIP_DEFLATED,
            )
    return base64.b64encode(buf.getvalue()).decode("ascii")


def buildspec():
    return {
        "version": "0.2",
        "phases": {
            "install": {"runtime-versions": {"python": "3.12"}},
            "build": {
                "commands": [
                    "printf %s " + package() + " | base64 -d > runner.zip",
                    "python3 -m zipfile -e runner.zip .",
                    "python3 cleanup.py",
                ]
            },
        },
    }


def template(kind):
    body = (SCRIPTS.parent / "infrastructure" / (kind + ".yaml")).read_text()
    if kind == "cleanup":
        spec = buildspec()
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
        and json.loads(target["Input"]) == {"projectName": n["CleanupBuild"]}
        and target["RoleArn"] == f"arn:aws:iam::{aws.account}:role/{n['TimerRole']}",
        "Cleanup schedule disabled, missing or misdirected",
    )
    projects = aws("codebuild").batch_get_projects(names=[n["CleanupBuild"]])["projects"]
    require(len(projects) == 1, "Missing cleanup build")
    p = projects[0]
    require(
        p["source"]["type"] == "NO_SOURCE"
        and json.loads(p["source"]["buildspec"]) == buildspec()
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
    body = template(kind)
    params = {"RunId": run}
    if kind == "cleanup":
        params["ExpiresAt"] = data["expires"]
    require(not stack(aws, n), f"Existing stack: {n}")
    response = cf.create_change_set(
        StackName=n,
        ChangeSetName=CHANGE,
        ChangeSetType="CREATE",
        OnStackFailure="ROLLBACK",
        TemplateBody=body,
        Capabilities=["CAPABILITY_NAMED_IAM"],
        Parameters=[{"ParameterKey": k, "ParameterValue": v} for k, v in params.items()],
        Tags=[{"Key": k, "Value": v} for k, v in tags(run, data["expires"]).items()],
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
        print(
            "Review",
            change,
            "template SHA256",
            hashlib.sha256(body.encode()).hexdigest(),
        )
        print(json.dumps(plan["Changes"], indent=2, default=str))
        confirm("execute " + n)
        budget(aws, expires)
        require(now() + timedelta(minutes=5) < expires, "Insufficient time before cleanup")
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
    data.setdefault("resources", {}).update(ids)
    if kind == "cleanup":
        timer(aws, data)
        require(tagged(aws, run) <= control_arns(aws, data), "Unexpected tagged resources")
        data["state"] = "armed"
    else:
        data["generated"] = sorted(tagged(aws, run) - control_arns(aws, data))
        data["state"] = "ready"
    checkpoint(aws, data)


def verify(aws, run):
    control = stack(aws, CONTROL)
    require(
        control and control["StackStatus"] == "CREATE_COMPLETE",
        "No active cleanup stack",
    )
    data = recover(aws, run, control, False)
    require(data.get("state") == "ready" and data.get("workload"), "Incomplete inventory")
    work = stack(aws, data["workload"])
    require(work and work["StackStatus"] == "CREATE_COMPLETE", "Missing workload")
    check_stack(aws, work, run, "workload", data["workload"])
    for kind, s in (("cleanup", control), ("workload", work)):
        expected = names(aws.account, run)[kind]
        require(
            members(aws, s, kind, run) == expected
            and expected.items() <= data["resources"].items(),
            f"Inventory mismatch: {kind}",
        )
    timer(aws, data)
    require(data["expires"] > now().strftime("%Y-%m-%dT%H:%M:%S"), "Run has expired")
    write_local(data)
    print(f"Rehearsal stacks and timer verified. Expires {data['expires']}Z.")


def deploy(aws, expires, baseline, run):
    data = {
        "account": aws.account,
        "region": REGION,
        "run": run,
        "baseline": baseline,
        "expires": expires.strftime("%Y-%m-%dT%H:%M:%S"),
        "state": "starting",
    }
    require(
        not any(present(aws, run, baseline, k) for k in ("cleanup", "workload"))
        and not tagged(aws, run),
        "Run ID already in use",
    )
    print(f"Run {run}. Expiry {data['expires']}Z. Manual recovery command:", flush=True)
    print(f"./deploy/aws/destroy.sh --account {aws.account} --run-id {run}", flush=True)
    write_local(data)
    try:
        review(aws, data, "cleanup", expires)
        review(aws, data, "workload", expires)
        verify(aws, run)
    except (Exception, KeyboardInterrupt):
        if data.get("cleanup"):
            print("Deployment interrupted. Cleaning up this run.", file=sys.stderr)
            destroy(aws, run)
        raise


def main(command, args):
    parser = argparse.ArgumentParser(prog=f"{command}.sh", description=__doc__, allow_abbrev=False)
    parser.add_argument("--account", help="Explicit expected AWS account for live checks")
    if command in ("destroy", "verify"):
        parser.add_argument("--run-id", required=True)
    if command == "deploy":
        parser.add_argument("--apply-rehearsal", action="store_true", help="Live Step 4 only")
        parser.add_argument(
            "--minutes", type=int, default=180, choices=range(15, 181), metavar="15-180"
        )
    if command == "verify":
        parser.add_argument("--destroyed", action="store_true")
    options = parser.parse_args(args)
    if command in ("deploy", "preflight"):
        for kind in ("cleanup", "workload"):
            print(kind, "rendered bytes", len(template(kind).encode()))
        if not options.account:
            require(not getattr(options, "apply_rehearsal", False), "Expected --account")
            print("Offline only. No AWS calls. No changes.")
            return
        expires = now() + timedelta(minutes=getattr(options, "minutes", 180))
        aws = AWS(options.account)
        baseline = snapshot(aws)
        check(aws, baseline, expires)
        print("Read-only AWS preflight passed. Recheck Mistral separately before model use.")
        if getattr(options, "apply_rehearsal", False):
            confirm("rehearse " + aws.account)
            deploy(aws, expires, baseline, secrets.token_hex(8))
        return
    require(options.account, "Specify --account and --run-id")
    aws = AWS(options.account)
    names(aws.account, options.run_id)
    if command == "destroy":
        confirm("destroy " + options.run_id)
        destroy(aws, options.run_id)
    elif options.destroyed:
        verify_destroyed(aws, options.run_id)
    else:
        verify(aws, options.run_id)


if __name__ == "__main__":
    try:
        main(sys.argv[1], sys.argv[2:])
    except (Exception, KeyboardInterrupt) as exc:  # noqa: BLE001 - redact SDK details at CLI boundary
        fail(exc)
        sys.exit(1)
