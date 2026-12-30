"""Offline contract tests. Block both network access and SDK credential discovery."""

import base64
import gzip
import io
import json
import socket
import sys
import tarfile
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import _paths  # noqa: E402, F401
import account_check  # noqa: E402
import application  # noqa: E402
import application_cleanup as app_cleanup  # noqa: E402
import aws_demo as deploy  # noqa: E402
import cleanup  # noqa: E402
import cleanup_operator as operator_cli  # noqa: E402
import demo_services as services  # noqa: E402
import deployment as full_demo  # noqa: E402
import inventory as inv  # noqa: E402
import preflight  # noqa: E402

sys.path.pop(0)

ACCOUNT = "0" * 12  # Synthetic account for the in-memory AWS tests.
RUN = "0123456789abcdef"
REGION = "us-east-2"
TARGETS = inv.names(ACCOUNT, RUN)
EXEC = inv.stack_name("executor", RUN)
WORK = inv.stack_name("workload", RUN)
BASE = {k: [] for k in inv.NETWORK | set(inv.KINDS.values())}
BASE["sg"] = ["sg-existing"]
BASE["s3"] = ["pre-existing"]
BASE["role"] = ["shared"]


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    def denied(*args, **kwargs):
        raise AssertionError("Unexpected network or credential lookup")

    monkeypatch.setattr(socket.socket, "connect", denied)
    monkeypatch.setattr(inv.boto3, "Session", denied)
    monkeypatch.setattr(inv, "STATE", tmp_path)
    monkeypatch.setattr(cleanup.time, "sleep", lambda _: None)
    for key in ("AWS_REGION", "AWS_DEFAULT_REGION"):
        monkeypatch.delenv(key, raising=False)


def error(code="AccessDenied", msg="denied"):
    return ClientError({"Error": {"Code": code, "Message": msg}}, "Operation")


def stack_id(name):
    return f"arn:aws:cloudformation:{REGION}:{ACCOUNT}:stack/{name}/uuid"


class Cloud:
    """In-memory model of three stacks. Reject any deletion outside their exact IDs."""

    account = ACCOUNT
    identity = {"Arn": f"arn:aws:sts::{ACCOUNT}:assumed-role/MockRole/Session"}

    def __init__(self):
        self.services = {}
        self("iam").get_role.return_value = {
            "Role": {"Arn": inv.executor_arn(self, RUN), "RoleId": "mock-role"}
        }
        self.stacks = {}
        self.resources = {}
        self.calls = []
        self.changes = {}
        self.item = None
        self.fail_delete = 0
        self.extra = []
        self.owned = set()
        self("cloudformation").describe_stacks.side_effect = self.describe
        self("cloudformation").create_change_set.side_effect = self.create
        self("cloudformation").describe_change_set.side_effect = self.plan
        self("cloudformation").execute_change_set.side_effect = self.execute
        self("cloudformation").delete_stack.side_effect = self.delete
        self("dynamodb").put_item.side_effect = self.put
        self("dynamodb").get_item.side_effect = lambda **kw: {"Item": self.item}
        self("s3").list_multipart_uploads.return_value = {}
        self("s3").list_object_versions.return_value = {}
        self("s3").list_objects_v2.return_value = {}
        self("s3").delete_objects.return_value = {}
        self("ecr").list_images.return_value = {}
        self("ecr").batch_delete_image.return_value = {}
        self("freetier").get_account_plan_state.return_value = {
            "accountId": ACCOUNT,
            "accountPlanType": "FREE",
            "accountPlanStatus": "ACTIVE",
            "accountPlanRemainingCredits": {"amount": 100.0, "unit": "USD"},
            "accountPlanExpirationDate": inv.now() + timedelta(days=10),
        }

    def __call__(self, name):
        if name not in self.services:
            self.services[name] = Mock(name=name)
        return self.services[name]

    def put(self, **kw):
        if self.item:
            assert kw["ExpressionAttributeValues"][":previous"] == self.item["Revision"]
        self.item = kw["Item"]

    def describe(self, StackName):
        for name, s in self.stacks.items():
            if StackName in (name, s["StackId"]):
                return {"Stacks": [s]}
        raise error("ValidationError", "Stack does not exist")

    def create(self, **kw):
        assert kw["OnStackFailure"] == "ROLLBACK"
        name = kw["StackName"]
        assert name not in self.stacks
        self.calls.append("review " + name)
        self.changes[name] = kw
        self.stacks[name] = {
            "StackId": stack_id(name),
            "StackName": name,
            "StackStatus": "REVIEW_IN_PROGRESS",
        }
        return {"Id": name, "StackId": stack_id(name)}

    def plan(self, ChangeSetName, **kw):
        name = kw.get("StackName", ChangeSetName)
        if "/" in name:
            name = name.split("/")[-2]
        kind = "executor" if name == EXEC else "cleanup" if name == inv.CONTROL else "workload"
        return {
            "StackId": stack_id(name),
            "ExecutionStatus": "AVAILABLE",
            "Tags": self.changes[name]["Tags"],
            "ChangeSetId": name,
            "Changes": [
                {
                    "ResourceChange": {
                        "Action": "Add",
                        "LogicalResourceId": k,
                        "ResourceType": {
                            "Inventory": "AWS::DynamoDB::Table",
                            "CleanupLog": "AWS::Logs::LogGroup",
                            "CleanupBuild": "AWS::CodeBuild::Project",
                            "Expiry": "AWS::Scheduler::Schedule",
                        }.get(k, "AWS::IAM::Role"),
                    }
                }
                for k in TARGETS[kind]
            ],
        }

    def execute(self, ChangeSetName, StackName):
        name = ChangeSetName
        assert StackName == stack_id(name)
        self.calls.append("execute " + name)
        kw = self.changes[name]
        s = self.stacks[name]
        s.update(StackStatus="CREATE_COMPLETE", Tags=kw["Tags"], Parameters=kw["Parameters"])
        n = TARGETS[
            "executor" if name == EXEC else "cleanup" if name == inv.CONTROL else "workload"
        ]
        self.resources[StackName] = [
            {"LogicalResourceId": k, "PhysicalResourceId": v, "ResourceStatus": "CREATE_COMPLETE"}
            for k, v in n.items()
        ]
        if name == WORK:
            self("s3").get_bucket_tagging.return_value = {"TagSet": list(s["Tags"])}
            self("ecr").list_tags_for_resource.return_value = {"tags": list(s["Tags"])}
        else:
            if name == EXEC:
                return
            # Use the rendered Scheduler input so the mock cannot mask a casing error.
            target_input = kw["TemplateBody"].split("Input: !Sub '", 1)[1].split("'", 1)[0]
            self("scheduler").get_schedule.return_value = {
                "State": "ENABLED",
                "ScheduleExpression": f"at({inv.stack_expiry(s)})",
                "ScheduleExpressionTimezone": "UTC",
                "FlexibleTimeWindow": {"Mode": "OFF"},
                "Target": {
                    "Arn": "arn:aws:scheduler:::aws-sdk:codebuild:startBuild",
                    "Input": target_input.replace("${CleanupBuild}", n["CleanupBuild"]),
                    "RoleArn": f"arn:aws:iam::{ACCOUNT}:role/{n['TimerRole']}",
                },
            }
            spec = kw["TemplateBody"].split("BuildSpec: ")[1].splitlines()[0]
            self("codebuild").batch_get_projects.return_value = {
                "projects": [
                    {
                        "serviceRole": f"arn:aws:iam::{ACCOUNT}:role/{n['CleanupRole']}",
                        "source": {"type": "NO_SOURCE", "buildspec": json.loads(spec)},
                        "environment": {
                            "environmentVariables": [
                                {"name": k, "value": v}
                                for k, v in {
                                    "CLAIMS_ACCOUNT": ACCOUNT,
                                    "RUN_ID": RUN,
                                    "CLEANUP_STACK": StackName,
                                }.items()
                            ]
                        },
                    }
                ]
            }

    def delete(self, StackName, RoleARN=None):
        assert StackName in (stack_id(inv.CONTROL), stack_id(WORK), stack_id(EXEC))
        if RoleARN:
            assert EXEC in self.stacks and RoleARN == inv.executor_arn(self, RUN)
            assert StackName == stack_id(inv.CONTROL)
        name = StackName.split("/")[-2]
        self.calls.append("delete " + name)
        if name == WORK and self.fail_delete:
            self.fail_delete -= 1
            self.stacks[name]["StackStatus"] = "DELETE_FAILED"
            return
        self.stacks.pop(name)
        self.resources.pop(StackName, None)

    def snapshot(self):
        result = {k: list(v) for k, v in BASE.items()}
        for values in self.resources.values():
            for entry in values:
                if entry["LogicalResourceId"] == "Runtime":
                    continue  # Listed separately by AgentCore.
                result[inv.KINDS[entry["LogicalResourceId"]]].append(entry["PhysicalResourceId"])
        for k, value in self.extra:
            result[k].append(value)
        return result

    def rows(self, client, method, field, **kw):
        if method == "list_stack_resources":
            return self.resources.get(kw["StackName"], [])
        raise AssertionError(method)


@pytest.fixture
def cloud(monkeypatch):
    aws = Cloud()

    monkeypatch.setattr(inv, "rows", aws.rows)
    monkeypatch.setattr(deploy, "confirm", lambda p: aws.calls.append(p.split()[0] + " approved"))
    monkeypatch.setattr(cleanup, "snapshot", lambda _: aws.snapshot())
    for module in (deploy, cleanup):
        monkeypatch.setattr(module, "tagged", lambda *_: set(aws.owned))
    return aws


def start(cloud):
    deploy.deploy(cloud, inv.now() + timedelta(minutes=30), BASE, RUN)


@pytest.fixture
def cli(cloud, monkeypatch):
    started = inv.now().replace(microsecond=0)
    monkeypatch.setattr(deploy, "now", lambda: started)
    monkeypatch.setattr(deploy, "AWS", lambda account: cloud)
    monkeypatch.setattr(deploy, "snapshot", lambda aws: aws.snapshot())
    monkeypatch.setattr(deploy.secrets, "token_hex", lambda _: RUN)
    monkeypatch.setattr(preflight, "rows", lambda *a, **kw: [])
    for check in ("network", "capacity", "permissions"):
        monkeypatch.setattr(preflight, check, Mock())
    return started


APPLY = ["--account", ACCOUNT, "--apply-rehearsal"]
VERIFY = ["--account", ACCOUNT, "--run-id", RUN]


def test_scheduler_requires_pascal_case_project_name(cloud, cli):
    # EventBridge Scheduler validates the universal target before invoking CodeBuild.
    deploy.main("deploy", [*APPLY, "--cleanup-only"])
    target = cloud("scheduler").get_schedule.return_value["Target"]
    assert json.loads(target["Input"]) == {"ProjectName": TARGETS["cleanup"]["CleanupBuild"]}
    target["Input"] = json.dumps({"projectName": TARGETS["cleanup"]["CleanupBuild"]})
    with pytest.raises(inv.Blocked, match="schedule"):
        deploy.main("verify", [*VERIFY, "--cleanup-only"])


def test_cleanup_only_never_reviews_workload(cloud, cli):
    deploy.main("deploy", [*APPLY, "--cleanup-only", "--minutes", "30"])
    assert list(cloud.changes) == [EXEC, inv.CONTROL]
    assert list(cloud.stacks) == [EXEC, inv.CONTROL]
    record = inv.local(cloud, RUN)
    assert record["resources"] == TARGETS["cleanup"]
    assert record["state"] == "armed" and "workload" not in record
    assert record["expires"] == (cli + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%S")
    deploy.main("verify", [*VERIFY, "--cleanup-only"])
    with pytest.raises(inv.Blocked, match="Incomplete inventory"):
        deploy.main("verify", VERIFY)
    cleanup.destroy(cloud, RUN)
    cleanup.destroy(cloud, RUN)
    assert cloud.snapshot() == BASE
    assert cloud.calls.count("delete " + inv.CONTROL) == 1


def test_resume_keeps_original_timer_and_baseline(cloud, cli, monkeypatch):
    deploy.main("deploy", [*APPLY, "--cleanup-only"])
    monkeypatch.setattr(deploy, "now", lambda: cli + timedelta(minutes=12))
    deploy.main("deploy", [*APPLY, "--resume-run", RUN])
    record = inv.local(cloud, RUN)
    assert record["baseline"] == BASE
    assert record["state"] == "ready"
    expiry = (cli + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%S")
    assert record["expires"] == expiry == inv.stack_expiry(cloud.stacks[inv.CONTROL])
    assert inv.tagmap(cloud.stacks[WORK]["Tags"])["ExpiresAt"] == expiry + "Z"
    assert cloud.calls.count("review " + inv.CONTROL) == 1
    assert preflight.permissions.call_count == 2
    with pytest.raises(inv.Blocked, match="cleanup-only"):
        deploy.main("deploy", [*APPLY, "--resume-run", RUN])
    cleanup.destroy(cloud, RUN)
    assert cloud.snapshot() == BASE


@pytest.mark.parametrize(
    "issue", ["late", "disabled", "missing", "wrong-run", "placeholder", "other"]
)
def test_resume_refuses_unsafe_workload(cloud, cli, monkeypatch, issue):
    deploy.main("deploy", [*APPLY, "--cleanup-only"])
    run = RUN
    if issue == "late":
        monkeypatch.setattr(deploy, "now", lambda: cli + timedelta(minutes=25))
    elif issue == "disabled":
        cloud("scheduler").get_schedule.return_value["State"] = "DISABLED"
    elif issue == "missing":
        cloud.item = None  # A laptop copy alone must never authorize the workload.
    elif issue == "wrong-run":
        run = "a" * 16
    elif issue == "placeholder":
        cloud.stacks[WORK] = {"StackId": stack_id(WORK), "StackStatus": "REVIEW_IN_PROGRESS"}
    else:
        monkeypatch.setattr(
            preflight,
            "rows",
            lambda *a, **kw: [
                {"StackName": "claims-demo-workload-other", "StackStatus": "CREATE_COMPLETE"}
            ],
        )
    with pytest.raises(inv.Blocked):
        deploy.main("deploy", [*APPLY, "--resume-run", run])
    assert list(cloud.changes) == [EXEC, inv.CONTROL]
    assert inv.CONTROL in cloud.stacks


def test_competing_resume_cannot_tear_down_another_review(cloud, cli, monkeypatch):
    deploy.main("deploy", [*APPLY, "--cleanup-only"])

    def competing_review(phrase):
        assert phrase == "continue " + RUN
        cloud.create(
            StackName=WORK,
            OnStackFailure="ROLLBACK",
            Tags=cloud.stacks[inv.CONTROL]["Tags"],
        )

    monkeypatch.setattr(deploy, "confirm", competing_review)
    with pytest.raises(inv.Blocked, match="Existing stack"):
        deploy.main("deploy", [*APPLY, "--resume-run", RUN])
    assert cloud.stacks[WORK]["StackStatus"] == "REVIEW_IN_PROGRESS"
    assert cloud.stacks[inv.CONTROL]["StackStatus"] == "CREATE_COMPLETE"
    cloud("cloudformation").delete_stack.assert_not_called()


def test_cancel_own_workload_review_rolls_back_on_resume(cloud, cli, monkeypatch):
    deploy.main("deploy", [*APPLY, "--cleanup-only"])

    def interrupt(phrase):
        if phrase == "execute " + WORK:
            raise KeyboardInterrupt

    monkeypatch.setattr(deploy, "confirm", interrupt)
    with pytest.raises(KeyboardInterrupt):
        deploy.main("deploy", [*APPLY, "--resume-run", RUN])
    assert "execute " + WORK not in cloud.calls
    assert not cloud.stacks and cloud.snapshot() == BASE


def test_cleanup_only_scheduled_without_laptop(cloud, cli, monkeypatch, tmp_path):
    deploy.main("deploy", [*APPLY, "--cleanup-only"])
    monkeypatch.setattr(inv, "STATE", tmp_path / "away")
    monkeypatch.setattr(cleanup, "now", lambda: cli + timedelta(minutes=30))
    cleanup.destroy(cloud, RUN, stack_id(inv.CONTROL))
    assert list(cloud.stacks) == [EXEC] and not inv.STATE.exists()
    assert cloud.snapshot()["role"] == BASE["role"] + [TARGETS["executor"]["ExecutionRole"]]


def test_offline_timer_previews_and_incompatible_flags(capsys):
    deploy.main("deploy", ["--cleanup-only"])
    preview = capsys.readouterr().out
    assert "30 minutes" in preview and "workload" not in preview
    for command in ("deploy", "preflight"):
        deploy.main(command, ["--demo"])
        assert "240 minutes" in capsys.readouterr().out
    with pytest.raises(inv.Blocked):
        deploy.main("deploy", [*APPLY, "--demo"])
    with pytest.raises(inv.Blocked):
        deploy.main("deploy", ["--account", ACCOUNT, "--resume-run", RUN])
    with pytest.raises(SystemExit):
        deploy.main("deploy", [*APPLY, "--cleanup-only", "--resume-run", RUN])
    with pytest.raises(SystemExit):
        deploy.main("deploy", [*APPLY, "--minutes", "240"])


def test_demo_preflight_requires_four_hours_plus_cleanup_margin(cloud, cli):
    plan = cloud("freetier").get_account_plan_state.return_value
    plan["accountPlanExpirationDate"] = cli + timedelta(hours=4, minutes=30)
    deploy.main("preflight", ["--account", ACCOUNT])
    with pytest.raises(inv.Blocked, match="Free Plan expires"):
        deploy.main("preflight", ["--account", ACCOUNT, "--demo"])
    plan["accountPlanExpirationDate"] = cli + timedelta(hours=6)
    deploy.main("deploy", ["--account", ACCOUNT, "--demo"])
    assert not cloud.changes and not cloud.calls


def test_demo_schedule_does_not_fire_during_three_hour_demo(cloud, cli, monkeypatch):
    expires = deploy.deadline(demo=True)
    assert expires == cli + timedelta(hours=4)
    data = {
        "account": ACCOUNT,
        "region": REGION,
        "run": RUN,
        "baseline": BASE,
        "mode": "demo",
        "expires": expires.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    deploy.review(cloud, data, "executor", expires)
    deploy.review(cloud, data, "cleanup", expires)
    assert inv.stack_expiry(cloud.stacks[inv.CONTROL]) == data["expires"]
    with pytest.raises(inv.Blocked, match="rehearsal"):
        deploy.main("deploy", [*APPLY, "--resume-run", RUN])
    for elapsed in (30, 180, 239):
        monkeypatch.setattr(cleanup, "now", lambda m=elapsed: cli + timedelta(minutes=m))
        with pytest.raises(inv.Blocked, match="early"):
            cleanup.destroy(cloud, RUN, stack_id(inv.CONTROL))
    monkeypatch.setattr(cleanup, "now", lambda: expires)
    cleanup.destroy(cloud, RUN, stack_id(inv.CONTROL))
    assert list(cloud.stacks) == [EXEC]


def test_manual_cycle_and_repeat(cloud):
    start(cloud)
    assert cloud.calls == [
        "review " + EXEC,
        "execute approved",
        "execute " + EXEC,
        "review " + inv.CONTROL,
        "execute approved",
        "execute " + inv.CONTROL,
        "review " + WORK,
        "execute approved",
        "execute " + WORK,
    ]
    record = inv.local(cloud, RUN)
    assert record["resources"] == TARGETS["cleanup"] | TARGETS["workload"]
    assert record["workload"] == stack_id(WORK)
    assert record["baseline"] == BASE
    cleanup.destroy(cloud, RUN)
    cleanup.destroy(cloud, RUN)
    assert cloud.snapshot() == BASE
    assert cloud.calls[-3:] == ["delete " + WORK, "delete " + inv.CONTROL, "delete " + EXEC]
    assert inv.local(cloud, RUN)["state"] == "destroyed"


def test_scheduled_recovery_no_laptop(cloud, monkeypatch, tmp_path):
    start(cloud)
    original = inv.now()
    with pytest.raises(inv.Blocked, match="early"):
        cleanup.destroy(cloud, RUN, stack_id(inv.CONTROL))
    with monkeypatch.context() as ctx:
        ctx.setattr(inv, "STATE", tmp_path / "away")
        ctx.setattr(cleanup, "now", lambda: original + timedelta(minutes=31))
        cleanup.destroy(cloud, RUN, stack_id(inv.CONTROL))
        assert not inv.STATE.exists()
    assert list(cloud.stacks) == [EXEC]
    cleanup.verify_destroyed(cloud, RUN, keep_executor=True)
    cleanup.finish_executor(cloud, RUN)
    cleanup.verify_destroyed(cloud, RUN)


def test_empty_known_run_and_unknown_run(cloud):
    with pytest.raises(inv.Blocked, match="inventory"):
        cleanup.destroy(cloud, RUN)
    inv.write_local({"run": RUN, "account": ACCOUNT, "region": REGION, "baseline": BASE})
    cleanup.destroy(cloud, RUN)
    assert not cloud.calls


def test_partial_stack_and_storage_cleanup(cloud):
    start(cloud)
    cloud.resources[stack_id(WORK)] = cloud.resources[stack_id(WORK)][:2]
    cloud.stacks[WORK]["StackStatus"] = "ROLLBACK_FAILED"
    s3 = cloud("s3")
    s3.list_multipart_uploads.side_effect = [
        {"Uploads": [{"Key": "a", "UploadId": "aborted"}]},
        {},
        {},
    ]
    s3.list_object_versions.side_effect = [
        {
            "Versions": [{"Key": "a", "VersionId": "v1"}],
            "DeleteMarkers": [{"Key": "a", "VersionId": "v2"}],
        },
        {},
    ]
    ecr = cloud("ecr")
    ecr.list_images.side_effect = [{"imageIds": [{"imageDigest": "sha256:001"}]}, {}]
    cleanup.destroy(cloud, RUN)
    s3.abort_multipart_upload.assert_called_once()
    kw = s3.delete_objects.call_args.kwargs
    assert kw["ExpectedBucketOwner"] == ACCOUNT
    assert kw["Bucket"] == TARGETS["workload"]["Evidence"]
    assert [x["VersionId"] for x in kw["Delete"]["Objects"]] == ["v1", "v2"]
    assert (
        ecr.batch_delete_image.call_args.kwargs["repositoryName"] == TARGETS["workload"]["Images"]
    )
    assert not cloud.stacks


def test_retry_and_resume(cloud):
    start(cloud)
    cloud.fail_delete = 4
    with pytest.raises(inv.Blocked, match="Delete failed"):
        cleanup.destroy(cloud, RUN)
    assert inv.CONTROL in cloud.stacks
    cleanup.destroy(cloud, RUN)
    assert not cloud.stacks


def test_interrupted_review_rolls_back(cloud, monkeypatch):
    def interrupt(phrase):
        if WORK in phrase:
            raise KeyboardInterrupt

    monkeypatch.setattr(deploy, "confirm", interrupt)
    with pytest.raises(KeyboardInterrupt):
        start(cloud)
    assert "execute " + WORK not in cloud.calls
    assert not cloud.stacks


def test_disabled_timer_blocks_workload(cloud):
    cloud("scheduler").get_schedule.side_effect = lambda **kw: {
        **cloud("scheduler").get_schedule.return_value,
        "State": "DISABLED",
    }
    with pytest.raises(inv.Blocked, match="schedule"):
        start(cloud)
    assert "review " + WORK not in cloud.calls
    assert not cloud.stacks


@pytest.mark.parametrize(
    "what", ["bucket", "images", "role", "stack", "replacement", "different run", "stack ARN"]
)
def test_no_delete_if_ownership_uncertain(cloud, what):
    start(cloud)
    if what == "bucket":
        cloud("s3").get_bucket_tagging.return_value = {"TagSet": []}
    if what == "images":
        cloud("ecr").list_tags_for_resource.return_value = {"tags": []}
    if what == "role":
        cloud.resources[stack_id(inv.CONTROL)][3]["PhysicalResourceId"] = "shared"
    if what == "stack":
        cloud.stacks[WORK]["Tags"] = []
    if what == "replacement":
        cloud.stacks[WORK]["StackId"] += "changed"
    if what == "stack ARN":
        cloud.stacks[inv.CONTROL]["StackId"] += "changed"
    with pytest.raises(inv.Blocked):
        cleanup.destroy(cloud, "f" * 16 if what == "different run" else RUN)
    assert not cloud("cloudformation").delete_stack.called
    assert not cloud("s3").delete_objects.called
    assert not cloud("ecr").batch_delete_image.called


def test_access_denied_is_not_absence(cloud):
    cloud("cloudformation").describe_stacks.side_effect = error()
    with pytest.raises(ClientError):
        cleanup.destroy(cloud, RUN)


def test_partial_s3_batch_not_silently_ignored(cloud):
    start(cloud)
    s3 = cloud("s3")
    s3.list_object_versions.return_value = {"Versions": [{"Key": "hidden", "VersionId": "v1"}]}
    s3.delete_objects.return_value = {"Errors": [{"Code": "AccessDenied"}]}
    with pytest.raises(inv.Blocked, match="Partial"):
        cleanup.destroy(cloud, RUN)
    assert not cloud("cloudformation").delete_stack.called


def test_leftovers_block_success_and_preserve_control(cloud):
    start(cloud)
    cloud.extra = [("target", "unexpected-target")]
    with pytest.raises(inv.Blocked, match="unexpected-target"):
        cleanup.destroy(cloud, RUN)
    assert inv.CONTROL in cloud.stacks
    cloud.extra = []
    cloud.owned.add("unexpected-tagged-resource")
    with pytest.raises(inv.Blocked, match="unexpected-tagged-resource"):
        cleanup.destroy(cloud, RUN)
    cloud.owned.clear()
    cleanup.destroy(cloud, RUN)
    assert not cloud.stacks


@pytest.mark.parametrize(
    "change",
    [
        {"accountPlanType": "PAID"},
        {"accountPlanStatus": "EXPIRED"},
        {"accountPlanRemainingCredits": {"amount": 0.01, "unit": "USD"}},
        {"accountPlanExpirationDate": inv.now() + timedelta(minutes=10)},
        {"accountId": "1" * 12},
    ],
)
def test_plan_gate(cloud, change):
    cloud("freetier").get_account_plan_state.return_value.update(change)
    with pytest.raises(inv.Blocked):
        preflight.budget(cloud, inv.now() + timedelta(minutes=30))
    assert not cloud.calls


def test_overlap(cloud):
    start(cloud)
    with pytest.raises(inv.Blocked, match="already exists"):
        preflight.check(cloud, BASE, inv.now() + timedelta(minutes=30))


def test_identity_and_region(monkeypatch):
    monkeypatch.setenv("AWS_REGION", "us-west-1")
    with pytest.raises(inv.Blocked, match="us-east-2"):
        inv.AWS(ACCOUNT)
    monkeypatch.delenv("AWS_REGION")
    fake = Mock()
    fake.return_value.client.return_value.get_caller_identity.return_value = {"Account": "wrong"}
    monkeypatch.setattr(inv.boto3, "Session", fake)
    with pytest.raises(inv.Blocked, match="account mismatch"):
        inv.AWS(ACCOUNT)


def test_offline_defaults_and_bundle():
    deploy.main("preflight", [])
    deploy.main("deploy", [])
    with pytest.raises(inv.Blocked):
        deploy.main("deploy", ["--apply-rehearsal"])
    with pytest.raises(inv.Blocked):
        deploy.main("destroy", ["--run-id", RUN])
    source = deploy.template("cleanup")
    assert "RENDER_REQUIRED" not in source
    assert "NO_SOURCE" in source
    pkg = deploy.package()
    assert pkg in source
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(pkg))) as z:
        assert set(z.namelist()) == {"inventory.py", "cleanup.py"}
        for path in z.namelist():
            source_dir = ROOT.parent / "common" if path == "inventory.py" else ROOT / "scripts"
            assert z.read(path) == (source_dir / path).read_bytes()
    for kind in TARGETS:
        body = deploy.template(kind)
        assert all(x in body for x in TARGETS[kind])
        if kind != "executor":
            assert "AWS::DynamoDB::Table" in body
        assert "SSESpecification:" not in body and "AWS::KMS::" not in body
        assert "AWS::EC2::Instance" not in body and "MISTRAL_API_KEY" not in body


def test_pending_workload_when_laptop_disconnects(cloud, monkeypatch):
    start(cloud)
    cloud.stacks[WORK] = {
        "StackId": stack_id(WORK),
        "StackName": WORK,
        "StackStatus": "REVIEW_IN_PROGRESS",
    }
    cloud.resources.pop(stack_id(WORK))
    cloud.resources[stack_id(inv.CONTROL)] = [
        {
            "LogicalResourceId": "Inventory",
            "PhysicalResourceId": TARGETS["cleanup"]["Inventory"],
            "ResourceStatus": "CREATE_COMPLETE",
        }
    ]
    monkeypatch.setattr(cleanup, "now", lambda: inv.now() + timedelta(minutes=31))
    cleanup.destroy(cloud, RUN, stack_id(inv.CONTROL))
    assert list(cloud.stacks) == [EXEC]
    assert not cloud("s3").get_bucket_tagging.called


def test_stale_cloud_inventory_or_preexisting_bucket(cloud):
    start(cloud)
    data = json.loads(cloud.item["Snapshot"]["S"])
    data["baseline"]["s3"].append(TARGETS["workload"]["Evidence"])
    cloud.item["Snapshot"]["S"] = json.dumps(data)
    with pytest.raises(inv.Blocked, match="pre-existing"):
        cleanup.destroy(cloud, RUN)
    assert not cloud("cloudformation").delete_stack.called


def test_workload_failed_creation(cloud):
    def failed(**kw):
        cloud.execute(**kw)
        if kw["ChangeSetName"] == WORK:
            cloud.stacks[WORK]["StackStatus"] = "ROLLBACK_COMPLETE"
            cloud.resources[stack_id(WORK)] = []

    cloud("cloudformation").execute_change_set.side_effect = failed
    with pytest.raises(inv.Blocked, match="Creation failed"):
        start(cloud)
    assert cloud.calls[-3:] == ["delete " + WORK, "delete " + inv.CONTROL, "delete " + EXEC]
    assert not cloud.stacks


def test_orphaned_workload_is_never_deleted_by_name_alone(cloud):
    start(cloud)
    cloud.stacks.pop(inv.CONTROL)
    with pytest.raises(inv.Blocked, match="Missing control"):
        cleanup.destroy(cloud, RUN)
    assert not cloud("cloudformation").delete_stack.called


def test_changed_build_commands_block_verification(cloud):
    start(cloud)
    p = cloud("codebuild").batch_get_projects.return_value["projects"][0]
    spec = json.loads(p["source"]["buildspec"])
    spec["phases"]["build"]["commands"].append("echo unexpected")
    p["source"]["buildspec"] = json.dumps(spec)
    with pytest.raises(inv.Blocked, match="runner"):
        deploy.verify(cloud, RUN)


def test_preflight_network_capacity_and_role_simulation(cloud, monkeypatch):
    q = [
        {"QuotaName": "On-Demand vCPU resource count", "Value": 12},
        {"QuotaName": "Concurrently running builds for Linux/Small environment", "Value": 1},
    ]
    subs = [
        {
            "CidrBlock": "192.0.2.0/27",
            "State": "available",
            "AvailabilityZone": z,
            "AvailableIpAddressCount": 12,
            "SubnetId": z,
        }
        for z in ("a", "b")
    ]
    value = {
        "list_stacks": [],
        "describe_vpcs": [{"VpcId": "vpc-test"}],
        "describe_internet_gateways": [{"InternetGatewayId": "igw-test"}],
        "describe_route_tables": [
            {
                "Associations": [{"Main": True}],
                "Routes": [
                    {
                        "GatewayId": "igw-test",
                        "State": "active",
                        "DestinationCidrBlock": "0.0.0.0/0",
                    }
                ],
            }
        ],
        "describe_subnets": subs,
        "list_service_quotas": q,
        "describe_account_limits": [
            {"Name": "application-load-balancers", "Max": "1"},
            {"Name": "target-groups", "Max": "3"},
        ],
    }

    def response(client, method, field, **kwargs):
        if method == "simulate_principal_policy":
            return [{"EvalActionName": a, "EvalDecision": "allowed"} for a in kwargs["ActionNames"]]
        return value[method]

    monkeypatch.setattr(preflight, "rows", response)
    cloud("ec2").describe_vpc_attribute.return_value = {"EnableDnsSupport": {"Value": True}}
    cloud("cloudwatch").get_metric_statistics.return_value = {"Datapoints": [{"Maximum": 0}]}
    cloud("iam").get_role.return_value = {"Role": {"Arn": f"arn:aws:iam::{ACCOUNT}:role/MockRole"}}
    preflight.check(cloud, BASE, inv.now() + timedelta(minutes=30))
    assert not cloud.calls
    q[0]["Value"] = 1
    with pytest.raises(inv.Blocked, match="Fargate"):
        preflight.capacity(cloud, BASE)
    subs[0]["AvailableIpAddressCount"] = 7
    with pytest.raises(inv.Blocked, match="subnets"):
        preflight.network(cloud)
    monkeypatch.setattr(preflight, "rows", lambda *a, **kw: [])
    with pytest.raises(inv.Blocked, match="permissions"):
        preflight.permissions(cloud)


def test_sdk_request_shapes_offline(cloud):
    # Validate recorded requests against Botocore models, without constructing a client.
    from botocore import xform_name
    from botocore.session import Session
    from botocore.validate import validate_parameters

    start(cloud)
    cloud("s3").list_object_versions.side_effect = [
        {"Versions": [{"Key": "test", "VersionId": "v"}]},
        {},
    ]
    cloud("ecr").list_images.side_effect = [{"imageIds": [{"imageDigest": "test"}]}, {}]
    cleanup.destroy(cloud, RUN)
    sdk = Session()
    for service, mock in cloud.services.items():
        model = sdk.get_service_model(service)
        operations = {xform_name(op): model.operation_model(op) for op in model.operation_names}
        for name, _, kwargs in mock.mock_calls:
            if name in operations:
                validate_parameters(kwargs, operations[name].input_shape)


def test_timed_cleanup_and_separate_completion(cloud, cli, monkeypatch, tmp_path):
    deploy.main("deploy", APPLY)
    cf = cloud("cloudformation")
    cf.generate_presigned_url.assert_not_called()
    assert len(cloud.changes) == 3 and sum(map(len, cloud.resources.values())) == 11
    assert inv.tagmap(cloud.stacks[EXEC]["Tags"])["AutoDestroy"] == "false"
    assert "Request" not in cloud.item
    cloud.owned = inv.executor_arns(cloud, inv.local(cloud, RUN))
    with pytest.raises(inv.Blocked, match="still exist"):
        deploy.main("destroy", [*VERIFY, "--executor-only"])
    cf.delete_stack.assert_not_called()
    with monkeypatch.context() as ctx:
        ctx.setattr(inv, "STATE", tmp_path / "away")
        ctx.setattr(cleanup, "now", lambda: cli + timedelta(minutes=29, seconds=59))
        with pytest.raises(inv.Blocked, match="early"):
            cleanup.destroy(cloud, RUN, stack_id(inv.CONTROL))
        cf.delete_stack.assert_not_called()
        ctx.setattr(cleanup, "now", lambda: cli + timedelta(minutes=30))
        cleanup.destroy(cloud, RUN, stack_id(inv.CONTROL))
        assert not inv.STATE.exists()
    assert [c.kwargs for c in cf.delete_stack.call_args_list] == [
        {"StackName": stack_id(WORK)},
        {"StackName": stack_id(inv.CONTROL), "RoleARN": inv.executor_arn(cloud, RUN)},
    ]
    assert list(cloud.stacks) == [EXEC]
    deploy.main("verify", [*VERIFY, "--rehearsal-removed"])
    with pytest.raises(inv.Blocked, match="role stack"):
        deploy.main("verify", [*VERIFY, "--destroyed"])
    cloud.owned.clear()
    deploy.main("destroy", [*VERIFY, "--executor-only"])
    deploy.main("destroy", [*VERIFY, "--executor-only"])
    deploy.main("verify", [*VERIFY, "--destroyed"])
    assert not cloud.stacks and cloud.snapshot() == BASE
    assert cloud.calls.count("delete " + EXEC) == 1


@pytest.mark.parametrize("issue", ["replacement", "new-role", "leftover", "tags", "preexisting"])
def test_keep_executor_on_failed_check(cloud, cli, monkeypatch, issue):
    deploy.main("deploy", APPLY)
    monkeypatch.setattr(cleanup, "now", lambda: cli + timedelta(minutes=30))
    cleanup.destroy(cloud, RUN, stack_id(inv.CONTROL))
    if issue == "replacement":
        cloud.stacks[EXEC]["StackId"] += "other"
    elif issue == "new-role":
        cloud("iam").get_role.return_value["Role"]["RoleId"] = "replaced"
    elif issue == "leftover":
        cloud.extra.append(("table", TARGETS["cleanup"]["Inventory"]))
    elif issue == "tags":
        cloud.stacks[EXEC]["Tags"] = []
    else:
        data = inv.local(cloud, RUN)
        data["baseline"]["role"].append(TARGETS["executor"]["ExecutionRole"])
        inv.write_local(data)
    with pytest.raises(inv.Blocked):
        cleanup.finish_executor(cloud, RUN)
    assert list(cloud.stacks) == [EXEC]


def test_executor_policy_scope():
    import yaml

    executor = yaml.load(deploy.template("executor"), Loader=yaml.BaseLoader)["Resources"]
    assert list(executor) == ["ExecutionRole"]
    props = executor["ExecutionRole"]["Properties"]
    trust = props["AssumeRolePolicyDocument"]["Statement"]
    assert trust == [
        dict(
            Effect="Allow",
            Principal={"Service": "cloudformation.amazonaws.com"},
            Action="sts:AssumeRole",
        )
    ]
    for st in props["Policies"][0]["PolicyDocument"]["Statement"]:
        if st["Action"] == "logs:DescribeLogGroups":
            assert st["Resource"] == "*"
            continue
        resources = st["Resource"]
        for resource in resources if isinstance(resources, list) else [resources]:
            assert "${RunId}" in resource and "-executor" not in resource
            assert "*" not in resource.removesuffix(":*")
        assert all(
            a.split(":")[1].startswith(
                ("List", "Get", "Describe", "Delete", "BatchGet", "TagRole", "UntagRole")
            )
            for a in st["Action"]
        )
    control = yaml.load(deploy.template("cleanup"), Loader=yaml.BaseLoader)["Resources"]
    statements = control["CleanupRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
    grants = [s for s in statements if s["Action"] == "iam:PassRole"]
    assert len(grants) == 1
    grant = grants[0]
    assert grant["Resource"].endswith(":role/claims-demo-${RunId}-executor")
    assert grant["Condition"] == {
        "StringEquals": {"iam:PassedToService": "cloudformation.amazonaws.com"}
    }
    deletion = next(s for s in statements if s["Action"] == "cloudformation:DeleteStack")
    assert deletion["Resource"] == "AWS::StackId"
    assert deletion["Condition"]["ArnEquals"]["cloudformation:RoleArn"] == grant["Resource"]


def test_previous_executor_blocks_fresh_rehearsal(cloud, cli, monkeypatch):
    monkeypatch.setattr(
        preflight,
        "rows",
        lambda *a, **kw: [
            {"StackName": EXEC, "StackStatus": "CREATE_COMPLETE", "StackId": stack_id(EXEC)}
        ],
    )
    with pytest.raises(inv.Blocked, match="previous execution role"):
        deploy.main("deploy", APPLY)
    assert not cloud.changes


def test_executor_review_interruption(cloud, cli, monkeypatch):
    def cancel(phrase):
        if phrase == "execute " + EXEC:
            raise KeyboardInterrupt

    monkeypatch.setattr(deploy, "confirm", cancel)
    with pytest.raises(KeyboardInterrupt):
        deploy.main("deploy", APPLY)
    assert not cloud.stacks and cloud.snapshot() == BASE


def test_final_submission_failure_never_falls_back_to_self_deletion(cloud, cli, monkeypatch):
    deploy.main("deploy", APPLY)

    def reject(**kwargs):
        if kwargs.get("RoleARN"):
            raise error()
        cloud.delete(**kwargs)

    cloud("cloudformation").delete_stack.side_effect = reject
    monkeypatch.setattr(cleanup, "now", lambda: cli + timedelta(minutes=30))
    with pytest.raises(ClientError):
        cleanup.destroy(cloud, RUN, stack_id(inv.CONTROL))
    assert set(cloud.stacks) == {EXEC, inv.CONTROL}
    with pytest.raises(inv.Blocked):
        cleanup.finish_executor(cloud, RUN)
    with pytest.raises(ClientError):
        cleanup.destroy(cloud, RUN)
    cloud("cloudformation").delete_stack.side_effect = cloud.delete
    cleanup.destroy(cloud, RUN)
    assert cloud.snapshot() == BASE


def test_demo_runner_is_separate():
    source = deploy.template("cleanup", demo=True)
    assert "ApplicationCleanupMode" in source and "ecs:DeleteExpressGatewayService" in source
    assert "secretsmanager:GetSecretValue" not in source
    assert "ecs:DeleteExpressGatewayService" not in deploy.template("cleanup")
    spec = deploy.buildspec(demo=True)
    assert len(json.dumps(spec).encode()) <= 25600
    assert "gzip -dc" in spec["phases"]["build"]["commands"][0]
    with zipfile.ZipFile(
        io.BytesIO(gzip.decompress(base64.b64decode(deploy.package(demo=True))))
    ) as bundle:
        assert set(bundle.namelist()) == {
            "inventory.py",
            "cleanup.py",
            "application_cleanup.py",
            "application.yaml",
            "portal.yaml",
            "runtime.yaml",
        }
        for name in app_cleanup.TEMPLATES:
            assert bundle.read(name + ".yaml").decode() == deploy.template(name)


def linked_role(name, service):
    path = f"/aws-service-role/{service}/"
    return {
        "RoleName": name,
        "Path": path,
        "Arn": f"arn:aws:iam::{ACCOUNT}:role{path}{name}",
        "AssumeRolePolicyDocument": {
            "Statement": [
                {
                    "Effect": "Allow",
                    "Action": "sts:AssumeRole",
                    "Principal": {"Service": service},
                }
            ]
        },
    }


LINKED = {
    "AWSServiceRoleForBedrockAgentCoreRuntimeIdentity": "runtime-identity.bedrock-agentcore.amazonaws.com",
    "AWSServiceRoleForECS": "ecs.amazonaws.com",
    "AWSServiceRoleForApplicationAutoScaling_ECSService": "ecs.application-autoscaling.amazonaws.com",
    "AWSServiceRoleForElasticLoadBalancing": "elasticloadbalancing.amazonaws.com",
}


@pytest.mark.parametrize(
    "scenario",
    [
        "manual",
        "scheduled",
        "replaced",
        "residual",
        "partial",
        "interrupted",
        "first_manual",
        "first_scheduled",
        "unexpected",
        "tagged_role",
    ],
)
def test_application_teardown_order(cloud, cli, monkeypatch, tmp_path, scenario):
    scheduled = scenario in ("scheduled", "first_scheduled")
    first_use = scenario.startswith("first_") or scenario in ("unexpected", "tagged_role")
    linked = [linked_role(k, v) for k, v in LINKED.items()] if first_use else []

    rid = "claims_" + RUN + "-Test123456"
    group = f"/aws/bedrock-agentcore/runtimes/{rid}-DEFAULT"
    logs = cloud("logs")
    logs.list_tags_for_resource.return_value = {"tags": {}}
    cloud("bedrock-agentcore-control").get_agent_runtime.side_effect = error(
        "ResourceNotFoundException"
    )

    def records(client, method, field, **kw):
        if method == "list_agent_runtimes":
            return [
                {"agentRuntimeArn": f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:runtime/{rid}"}
                for resources in cloud.resources.values()
                for item in resources
                if item["LogicalResourceId"] == "Runtime"
            ]
        if method == "describe_stack_events":
            return [
                dict(
                    LogicalResourceId="Runtime",
                    ResourceType="AWS::BedrockAgentCore::Runtime",
                    PhysicalResourceId=rid,
                )
            ]
        if method == "describe_log_groups" and kw.get("logGroupNamePrefix") == group:
            return [dict(logGroupName=group, creationTime=int(cli.timestamp() * 1000))]
        if method == "list_roles":
            assert kw == {"PathPrefix": "/aws-service-role/"}
            return linked
        if method == "list_stack_resources":
            return cloud.rows(client, method, field, **kw)
        return []

    monkeypatch.setattr(app_cleanup, "snapshot", lambda aws: aws.snapshot())
    monkeypatch.setattr(app_cleanup, "rows", records)
    cloud("cognito-idp").describe_user_pool_domain.return_value = {}
    expires = cli + timedelta(hours=4)
    data = {
        **app_cleanup.baseline(cloud),
        "account": ACCOUNT,
        "region": REGION,
        "run": RUN,
        "mode": "demo",
        "expires": expires.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    deploy.review(cloud, data, "executor", expires)
    deploy.review(cloud, data, "cleanup", expires)
    cf = cloud("cloudformation")
    templates = {}
    deleted = []
    kinds = ("runtime", "application") if scenario == "partial" else app_cleanup.ORDER
    for kind in kinds:
        name = inv.stack_name(kind, RUN)
        sid = stack_id(name)
        data[kind] = sid
        templates[sid] = app_cleanup.template_source(kind)
        cloud.stacks[name] = {
            "StackId": sid,
            "StackName": name,
            "StackStatus": "CREATE_COMPLETE",
            "Tags": cloud.changes[inv.CONTROL]["Tags"],
            "Parameters": [
                {"ParameterKey": "RunId", "ParameterValue": RUN},
                {"ParameterKey": "Portal", "ParameterValue": kind},
            ],
        }
    runtime = inv.stack_name("runtime", RUN)
    cloud.stacks[runtime]["CreationTime"] = cli
    if scenario != "partial":
        cloud.resources[stack_id(runtime)] = [
            dict(
                LogicalResourceId="Runtime",
                PhysicalResourceId=rid,
                ResourceStatus="CREATE_COMPLETE",
            )
        ]
    if scenario == "partial":
        cloud.stacks[inv.stack_name("runtime", RUN)]["StackStatus"] = "ROLLBACK_COMPLETE"
    inv.checkpoint(cloud, data)
    foundation = stack_id(inv.stack_name("application", RUN))
    inventory = {
        "Evidence": TARGETS["workload"]["Evidence"],
        "PortalImages": f"claims-demo-{RUN}-portal",
        "RuntimeImages": f"claims-demo-{RUN}-runtime",
    }
    for method in (cloud("s3").get_bucket_tagging, cloud("ecr").list_tags_for_resource):
        method.return_value = dict.fromkeys(["TagSet", "tags"], cloud.changes[inv.CONTROL]["Tags"])
    monkeypatch.setattr(inv, "KINDS", {**inv.KINDS, "PortalImages": "ecr", "RuntimeImages": "ecr"})
    cloud.resources[foundation] = [
        {"LogicalResourceId": key, "PhysicalResourceId": value, "ResourceStatus": "CREATE_COMPLETE"}
        for key, value in inventory.items()
    ]
    cf.get_template.side_effect = lambda StackName, **kw: {"TemplateBody": templates[StackName]}

    if scenario == "first_scheduled":
        # The disconnected runner must handle tags remaining after service deletion.
        app_cleanup.inspect_stack(cloud, data, "runtime", cloud.stacks[runtime])
        logs.put_retention_policy.assert_called_once_with(logGroupName=group, retentionInDays=1)
        logs.reset_mock()
        data["application_resources"]["application"] = {
            "Pool": "test",
            "Cluster": f"claims-demo-{RUN}",
        }
        inv.checkpoint(cloud, data)
        cloud("cognito-idp").describe_user_pool.side_effect = error("ResourceNotFoundException")
        cluster = f"arn:aws:ecs:{REGION}:{ACCOUNT}:cluster/claims-demo-{RUN}"
        cloud("ecs").describe_clusters.return_value = {
            "clusters": [],
            "failures": [{"arn": cluster, "reason": "MISSING"}],
        }
        cloud.owned.update({cluster, f"arn:aws:cognito-idp:{REGION}:{ACCOUNT}:userpool/test"})

    def delete(StackName, **kw):
        if StackName not in templates:
            return cloud.delete(StackName, **kw)
        name = StackName.split("/")[-2]
        deleted.append(name)
        cloud.stacks.pop(name)
        cloud.resources.pop(StackName, None)

    cf.delete_stack.side_effect = delete
    cloud.extra.extend(("role", role["RoleName"]) for role in linked)
    if scenario in ("unexpected", "tagged_role"):
        if scenario == "unexpected":
            cloud.extra.append(("role", "AWSServiceRoleForUnrelated"))
        else:
            cloud.owned.add(linked[0]["Arn"])
        with pytest.raises(inv.Blocked, match="AWSServiceRoleFor"):
            cleanup.destroy(cloud, RUN)
        assert inv.CONTROL in cloud.stacks and EXEC in cloud.stacks
        return
    if scenario == "replaced":
        cloud.stacks[inv.stack_name("customer", RUN)]["StackId"] += "-replacement"
        with pytest.raises(inv.Blocked, match="Replacement stack"):
            cleanup.destroy(cloud, RUN)
        cf.delete_stack.assert_not_called()
        return
    if scenario == "residual":
        cloud.extra.append(("sg", "sg-unknown"))
        with pytest.raises(inv.Blocked, match="sg-unknown"):
            cleanup.destroy(cloud, RUN)
        assert inv.CONTROL in cloud.stacks and EXEC in cloud.stacks
        cloud("ec2").delete_security_group.assert_not_called()
        return
    if scheduled:
        with monkeypatch.context() as ctx:
            ctx.setattr(inv, "STATE", tmp_path / "disconnected")
            for elapsed in (timedelta(hours=3), timedelta(hours=4, seconds=-1)):
                ctx.setattr(cleanup, "now", lambda: cli + elapsed)
                with pytest.raises(inv.Blocked, match="early"):
                    cleanup.destroy(cloud, RUN, stack_id(inv.CONTROL))
                cf.delete_stack.assert_not_called()
            ctx.setattr(cleanup, "now", lambda: expires)
            cleanup.destroy(cloud, RUN, stack_id(inv.CONTROL))
            assert not inv.STATE.exists()
    else:
        if scenario == "interrupted":

            def interrupt(StackName, **kw):
                delete(StackName, **kw)
                raise KeyboardInterrupt

            cf.delete_stack.side_effect = interrupt
            with pytest.raises(KeyboardInterrupt):
                cleanup.destroy(cloud, RUN)
            assert inv.CONTROL in cloud.stacks
            cf.delete_stack.side_effect = delete
        cleanup.destroy(cloud, RUN)
        cleanup.destroy(cloud, RUN)
    logs.delete_log_group.assert_called_with(logGroupName=group)
    logs.put_retention_policy.assert_not_called()
    assert deleted == [inv.stack_name(k, RUN) for k in kinds]
    assert {call.kwargs["repositoryName"] for call in cloud("ecr").list_images.call_args_list} == {
        inventory["PortalImages"],
        inventory["RuntimeImages"],
    }
    assert list(cloud.stacks) == [EXEC]
    cleanup.finish_executor(cloud, RUN)
    assert not cloud.stacks

    cleanup.destroy(cloud, RUN)
    cleanup.verify_destroyed(cloud, RUN)
    record = inv.local(cloud, RUN)
    assert record["baseline"] == BASE
    assert record["retained_service_linked_roles"] == (sorted(LINKED) if first_use else [])
    assert cloud.snapshot() == {**BASE, "role": BASE["role"] + (list(LINKED) if first_use else [])}
    cloud("iam").delete_role.assert_not_called()
    cloud("iam").delete_service_linked_role.assert_not_called()
    assert cloud.calls.count("delete " + EXEC) == 1


def test_demo_image_and_callback_inputs():
    import yaml

    def outputs(name):
        spec = yaml.load(deploy.template(name), Loader=yaml.BaseLoader)
        return {key: key for key in spec["Outputs"]}

    clients = yaml.load(deploy.template("application"), Loader=yaml.BaseLoader)["Resources"]
    for role in ("Customer", "Adjuster"):
        props = clients[role + "Client"]["Properties"]
        assert props["LogoutURLs"] == [
            role + "Ready",
            ["${" + role + "Origin}/signed-out"],
            "AWS::NoValue",
        ]
    foundation = outputs("application")
    revision = "a" * 40
    portal, runtime = application.image_builds(foundation, revision)
    assert portal[4:7] == ["linux/amd64", "--target", "aws-portal"]
    assert runtime[4:7] == ["linux/arm64", "--target", "agentcore"]
    for args in (portal, runtime):
        assert "--push" not in args and args[-2].endswith(":" + revision)
    endpoints = {role: role + ".ecs.us-east-2.on.aws" for role in application.PORTALS}
    for urls in (None, endpoints):
        params = {
            name: p
            for name, _, p in application.stack_inputs(
                RUN, revision, foundation, outputs("runtime"), ("A", "B"), urls
            )
        }
        for role in application.PORTALS:
            assert params[role]["ClientId"] == role.title() + "ClientId"
            origin = params[role]["Origin"]
            if urls:
                assert origin == "https://" + urls[role]
                assert params["application"][role.title() + "Origin"] == origin
            else:
                assert origin == application.BOOTSTRAP and params["application"] == {"RunId": RUN}
    for invalid in (
        "http://wrong",
        "other.example.org",
        endpoints["adjuster"],
        "x.ecs.us-west-2.on.aws",
    ):
        with pytest.raises(inv.Blocked):
            application.origins(dict(endpoints, customer=invalid))
    assert set(application.pricing()) == {"parts_pricing"}


def test_image_scanning_and_evidence_key_scope():
    import yaml

    for name in ("workload", "application"):
        doc = yaml.load(deploy.template(name), Loader=yaml.BaseLoader)
        assert doc["Parameters"]["EvidenceKeyArn"]["Default"] == ""
        for item in doc["Resources"].values():
            if item["Type"] == "AWS::ECR::Repository":
                assert item["Properties"]["ImageScanningConfiguration"]["ScanOnPush"] == "true"
            assert item["Type"] != "AWS::KMS::Key"
        bucket = doc["Resources"]["Evidence"]["Properties"]
        rules = bucket["BucketEncryption"]["ServerSideEncryptionConfiguration"]
        assert rules[0]["ServerSideEncryptionByDefault"] == [
            "UseEvidenceKey",
            {"SSEAlgorithm": "aws:kms", "KMSMasterKeyID": "EvidenceKeyArn"},
            {"SSEAlgorithm": "AES256"},
        ]
    key = "arn:aws:kms:us-east-2:" + ACCOUNT + ":key/mrk-" + "a" * 32
    outputs = yaml.load(deploy.template("application"), Loader=yaml.BaseLoader)["Outputs"]
    args = (RUN, "a" * 40, outputs, {"RuntimeArn": "runtime"}, ("A", "B"))
    plans = list(application.stack_inputs(*args, evidence_key_arn=key))
    assert len(plans) == 4 and all(p["EvidenceKeyArn"] == key for _, _, p in plans)
    with pytest.raises(inv.Blocked):
        list(application.stack_inputs(*args, evidence_key_arn=key.replace("east-2", "west-2")))
    for name in ("portal", "runtime"):
        body = deploy.template(name)
        assert "kms:ViaService: s3.us-east-2.amazonaws.com" in body
        assert "kms:EncryptionContext:aws:s3:arn" in body
        assert "kms:ScheduleKeyDeletion" not in body


@pytest.mark.parametrize(
    "issue",
    ["path", "account", "trust", "extra", "missing", "unknown", "untracked", "rehearsal", "denied"],
)
def test_service_linked_roles_require_verified_identity(cloud, monkeypatch, issue):
    name = "AWSServiceRoleForElasticLoadBalancing"
    role = linked_role(name, LINKED[name])
    data = dict(
        run=RUN,
        mode="demo",
        application=stack_id(inv.stack_name("application", RUN)),
        customer=stack_id(inv.stack_name("customer", RUN)),
    )
    listing = Mock(return_value=[role])
    monkeypatch.setattr(app_cleanup, "rows", listing)
    assert app_cleanup.shared_roles(cloud, data, {name}) == [name]
    if issue == "path":
        role["Path"] = "/"
    elif issue == "account":
        role["Arn"] = role["Arn"].replace(ACCOUNT, "1" * 12)
    elif issue == "trust":
        role["AssumeRolePolicyDocument"]["Statement"][0]["Principal"] = {
            "Service": "ecs.amazonaws.com"
        }
    elif issue == "extra":
        role["AssumeRolePolicyDocument"]["Statement"].append({"Effect": "Allow", "Principal": "*"})
    elif issue == "missing":
        listing.return_value = []
    elif issue == "unknown":
        name += "_other"
    elif issue == "untracked":
        del data["customer"]
    elif issue == "rehearsal":
        data["mode"] = "rehearsal"
    elif issue == "denied":
        listing.side_effect = error()
        with pytest.raises(ClientError):
            app_cleanup.shared_roles(cloud, data, {name})
        return
    assert app_cleanup.shared_roles(cloud, data, {name}) == []


def test_missing_baseline_role_and_stale_exceptions_block_cleanup(cloud, monkeypatch):
    monkeypatch.setattr(app_cleanup, "rows", lambda *a, **kw: [])
    cloud("cognito-idp").describe_user_pool_domain.return_value = {}
    name = "AWSServiceRoleForECS"
    data = dict(
        run=RUN,
        mode="demo",
        baseline={**BASE, "role": [name]},
        application_baseline=app_cleanup.application_snapshot(cloud, BASE),
        retained_service_linked_roles=["shared"],
    )
    result = app_cleanup.differences(cloud, data, BASE, final=True, keep_executor=False)
    assert f"Missing role: {name}" in result and "role: shared" in result
    assert data["retained_service_linked_roles"] == []


def test_arm_full_demo_controls_only(cloud, cli, monkeypatch):
    monkeypatch.setattr(app_cleanup, "rows", lambda *a, **kw: [])
    monkeypatch.setattr(deploy, "rows", lambda *a, **kw: [])
    cloud("cognito-idp").describe_user_pool_domain.return_value = {}
    deploy.main("deploy", ["--account", ACCOUNT, "--arm-demo-cleanup"])
    assert list(cloud.changes) == [EXEC, inv.CONTROL]
    assert sum(map(len, cloud.resources.values())) == 7
    data = deploy.verify(cloud, RUN, cleanup_only=True)
    assert data["mode"] == "demo" and data["application_baseline"]
    assert data["expires"] == (cli + timedelta(hours=4)).strftime("%Y-%m-%dT%H:%M:%S")
    assert "ApplicationCleanupMode" in cloud.changes[inv.CONTROL]["TemplateBody"]


def test_arm_demo_guards(cloud, cli):
    for extras in (
        ["--demo"],
        ["--apply-rehearsal"],
        ["--minutes", "30"],
        ["--resume-run", RUN],
        ["--cleanup-only"],
    ):
        with pytest.raises(inv.Blocked):
            deploy.main("deploy", ["--arm-demo-cleanup", "--account", ACCOUNT, *extras])
    with pytest.raises(inv.Blocked):
        deploy.main("deploy", ["--arm-demo-cleanup"])
    cloud("freetier").get_account_plan_state.return_value["accountPlanRemainingCredits"][
        "amount"
    ] = 1.99
    with pytest.raises(inv.Blocked, match="credit"):
        deploy.main("deploy", ["--arm-demo-cleanup", "--account", ACCOUNT])
    assert not cloud.changes


def test_codebuild_size_limit(monkeypatch):
    monkeypatch.setattr(deploy, "package", lambda **kw: "x" * 25600)
    with pytest.raises(inv.Blocked, match="CodeBuild"):
        deploy.template("cleanup", demo=True)


def test_identity_role_requires_runtime(cloud, monkeypatch):
    name = app_cleanup.IDENTITY_ROLE
    role = linked_role(name, LINKED[name])
    monkeypatch.setattr(app_cleanup, "rows", lambda *a, **kw: [role])
    data = dict(run=RUN, mode="demo", application=stack_id(inv.stack_name("application", RUN)))
    assert app_cleanup.shared_roles(cloud, data, {name}) == []
    data["runtime"] = stack_id(inv.stack_name("runtime", RUN))
    assert app_cleanup.shared_roles(cloud, data, {name}) == [name]
    role["Path"] = "/"
    assert app_cleanup.shared_roles(cloud, data, {name}) == []


@pytest.mark.parametrize(
    "case", ["inactive", "missing", "active", "busy", "other", "denied", "live"]
)
def test_deleted_service_tags(cloud, case):
    name = f"claims-demo-{RUN}"
    arn = f"arn:aws:ecs:{REGION}:{ACCOUNT}:cluster/{name}"
    pool = f"arn:aws:cognito-idp:{REGION}:{ACCOUNT}:userpool/test"
    data = dict(
        run=RUN,
        mode="demo",
        application=stack_id(inv.stack_name("application", RUN)),
        application_resources={"application": {"Cluster": name, "Pool": "test"}},
        application_baseline={"pool": [], "cluster": []},
    )
    active = {arn, pool, arn + "-other", pool + "2"}
    cluster = dict(
        clusterArn=arn,
        status="INACTIVE",
        runningTasksCount=0,
        pendingTasksCount=0,
        activeServicesCount=0,
        registeredContainerInstancesCount=0,
    )
    result = {"clusters": [cluster]}
    cloud("ecs").describe_clusters.return_value = result
    describe = cloud("cognito-idp").describe_user_pool
    describe.side_effect = error("ResourceNotFoundException")
    if case == "missing":
        result.update(clusters=[], failures=[dict(arn=arn, reason="MISSING")])
    if case == "active":
        cluster["status"] = "ACTIVE"
    if case == "busy":
        cluster["runningTasksCount"] = 1
    if case == "other":
        cluster["clusterArn"] += "-other"
    if case == "live":
        describe.side_effect = None
    if case == "denied":
        describe.side_effect = error()
        with pytest.raises(ClientError):
            app_cleanup.stale_tags(cloud, data, active)
        return
    expected = set() if case == "live" else {pool}
    if case in ("inactive", "missing", "live"):
        expected.add(arn)
    assert app_cleanup.stale_tags(cloud, data, active) == expected


def test_runtime_log_retention_and_replacement(cloud, monkeypatch):
    assert "AWS::Logs::LogGroup" not in deploy.template("runtime")
    rid = f"claims_{RUN}-Ab12345678"
    name = f"/aws/bedrock-agentcore/runtimes/{rid}-DEFAULT"
    data = dict(
        run=RUN,
        runtime=stack_id(inv.stack_name("runtime", RUN)),
        runtime_start_ms=10,
        application_resources={"runtime": {"Runtime": rid}},
        baseline={"logs": []},
        application_baseline={"all-logs": []},
    )
    group = dict(logGroupName=name, creationTime=11)
    monkeypatch.setattr(app_cleanup, "rows", lambda *a, **kw: [group])
    logs = cloud("logs")
    logs.list_tags_for_resource.return_value = {"tags": {}}
    app_cleanup.configure_runtime_logs(cloud, data)
    logs.put_retention_policy.assert_called_once_with(logGroupName=name, retentionInDays=1)
    logs.create_log_group.assert_not_called()
    with pytest.raises(inv.Blocked, match="still present"):
        app_cleanup.remove_runtime_logs(cloud, data)
    group["creationTime"] = 12
    with pytest.raises(inv.Blocked, match="Replaced"):
        app_cleanup.remove_runtime_logs(cloud, data)
    data["application_baseline"]["all-logs"].append(name)
    with pytest.raises(inv.Blocked, match="Pre-existing"):
        app_cleanup.remove_runtime_logs(cloud, data)
    logs.delete_log_group.assert_not_called()


@pytest.mark.parametrize("action", operator_cli.ACTIONS)
def test_offline_operator(action):
    assert operator_cli.main([action, "--dry-run"]) == 0


def test_resume_after_expired_session(cloud, monkeypatch, capsys):
    start(cloud)
    first = inv.local(cloud, RUN)
    sessions = Mock(return_value=cloud)
    monkeypatch.setattr(inv, "AWS", sessions)

    def interrupt(**kwargs):
        cloud.delete(**kwargs)
        raise error("ExpiredToken")

    cloud("cloudformation").delete_stack.side_effect = interrupt
    assert operator_cli.operate("destroy", ACCOUNT, RUN) == 2
    assert "Sign in again" in capsys.readouterr().err
    assert sessions.call_count == 2
    assert set(cloud.stacks) == {EXEC}
    assert operator_cli.operate("cleanup-status", ACCOUNT, RUN) == 0
    assert "executor pending" in capsys.readouterr().out
    assert operator_cli.operate("verify-cleanup", ACCOUNT, RUN) == 1
    cloud("cloudformation").delete_stack.side_effect = cloud.delete
    for action in ("resume-cleanup", "destroy", "verify-cleanup"):
        assert operator_cli.operate(action, ACCOUNT, RUN) == 0
    last = inv.local(cloud, RUN)
    assert last["state"] == "destroyed"
    for key in ("run", "baseline", "expires", "executor_role_id", "operator"):
        assert first[key] == last[key]


def test_refresh_refuses_other_operator(cloud, monkeypatch):
    start(cloud)
    monkeypatch.setattr(inv, "AWS", lambda _: cloud)
    cloud.identity = {"Arn": f"arn:aws:sts::{ACCOUNT}:assumed-role/Another/Session"}
    with pytest.raises(inv.Blocked, match="Operator changed"):
        operator_cli.operate("resume-cleanup", ACCOUNT, RUN)
    cloud("cloudformation").delete_stack.assert_not_called()


@pytest.mark.parametrize(
    "case", ["clean", "partial", "changed", "dependency", "policy", "lag", "trust", "missing"]
)
def test_recover_failed_executor(cloud, case):
    start(cloud)
    cloud.delete(stack_id(WORK))
    cloud.delete(stack_id(inv.CONTROL))
    cloud.stacks[EXEC]["StackStatus"] = "DELETE_FAILED"
    iam = cloud("iam")
    props = operator_cli.expected_role(cloud, RUN)
    role = iam.get_role.return_value["Role"]
    role["AssumeRolePolicyDocument"] = props["AssumeRolePolicyDocument"]
    policy = props["Policies"][0]
    iam.list_role_policies.return_value = {
        "PolicyNames": [] if case == "partial" else [policy["PolicyName"]]
    }
    iam.list_attached_role_policies.return_value = {
        "AttachedPolicies": ["other"] if case == "dependency" else []
    }
    iam.list_instance_profiles_for_role.return_value = {"InstanceProfiles": []}
    iam.get_role_policy.return_value = {
        "PolicyDocument": {} if case == "policy" else policy["PolicyDocument"]
    }
    if case == "changed":
        role["RoleId"] = "replacement"
    if case == "trust":
        role["AssumeRolePolicyDocument"] = {}

    def removed(**kwargs):
        iam.get_role.side_effect = error("NoSuchEntity")

    if case == "missing":
        removed()
    if case != "lag":
        iam.delete_role.side_effect = removed
    if case in ("changed", "trust", "dependency", "policy", "lag"):
        with pytest.raises(inv.Blocked):
            cleanup.finish_executor(cloud, RUN)
        if case != "lag":
            iam.delete_role_policy.assert_not_called()
            iam.delete_role.assert_not_called()
        cloud("cloudformation").delete_stack.assert_not_called()
        return

    def retained(StackName, RetainResources):
        assert RetainResources == ["ExecutionRole"]
        assert iam.get_role.side_effect
        cloud.delete(StackName)

    cloud("cloudformation").delete_stack.side_effect = retained
    cleanup.finish_executor(cloud, RUN)
    assert cloud.snapshot() == BASE
    assert iam.delete_role_policy.called == (case == "clean")


@pytest.mark.parametrize(
    "case",
    [
        "normal",
        "express",
        "foreign",
        "baseline",
        "image",
        "taskRoleArn",
        "executionRoleArn",
        "pending",
    ],
)
def test_portal_revisions(cloud, monkeypatch, case):
    prefix = f"claims-demo-{RUN}-"
    roles = f"arn:aws:iam::{ACCOUNT}:role/{prefix}"
    rev = "a" * 40
    tasks = {}
    before = {s: [] for s in ("ACTIVE", "INACTIVE", "DELETE_IN_PROGRESS")}
    for portal in app_cleanup.PORTALS:
        for i in range(2):
            family = prefix + portal
            if case == "express":
                family = prefix + family
            elif case == "foreign":
                family += "-other"
            arn = f"arn:aws:ecs:{REGION}:{ACCOUNT}:task-definition/{family}:{i + 1}"
            tasks[arn] = dict(
                taskDefinitionArn=arn,
                status="DELETE_IN_PROGRESS" if case == "pending" else "ACTIVE",
                taskRoleArn=roles + portal + "-task",
                executionRoleArn=roles + portal + "-execution",
                containerDefinitions=[
                    dict(image=f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/{prefix}portal:{rev}")
                ],
            )
    data = dict(
        run=RUN,
        application_resources={p: {} for p in app_cleanup.PORTALS},
        application_baseline=before,
        portal_revisions={p: rev for p in app_cleanup.PORTALS},
    )
    if case == "baseline":
        before["INACTIVE"].append(arn)
    elif case == "image":
        tasks[arn]["containerDefinitions"][0]["image"] += "1"
    elif case.endswith("Arn"):
        tasks[arn][case] += "-foreign"
    monkeypatch.setattr(
        app_cleanup,
        "rows",
        lambda *a, status: [k for k, v in tasks.items() if v["status"] == status],
    )
    monkeypatch.setattr(app_cleanup, "checkpoint", Mock())
    ecs = cloud("ecs")
    ecs.describe_task_definition.side_effect = lambda taskDefinition: dict(
        taskDefinition=tasks[taskDefinition]
    )
    ecs.deregister_task_definition.side_effect = lambda taskDefinition: dict(
        taskDefinition=dict(taskDefinitionArn=taskDefinition, status="INACTIVE")
    )
    ecs.delete_task_definitions.side_effect = lambda taskDefinitions: dict(
        taskDefinitions=[tasks[taskDefinitions[0]]]
    )
    if case not in ("normal", "express", "baseline", "pending"):
        with pytest.raises(inv.Blocked):
            app_cleanup.clean_revisions(cloud, data)
        ecs.deregister_task_definition.assert_not_called()
        return
    app_cleanup.clean_revisions(cloud, data)
    count = {"normal": 4, "express": 4, "baseline": 3, "pending": 0}[case]
    assert (
        ecs.deregister_task_definition.call_count == ecs.delete_task_definitions.call_count == count
    )
    if case == "pending":
        assert len(data["pending_revisions"]) == 4
        monkeypatch.setattr(cleanup, "remaining", lambda *a, **kw: ["DELETE_IN_PROGRESS: " + arn])
        monkeypatch.setattr(cleanup, "checkpoint", Mock())
        with pytest.raises(inv.Blocked, match="pending"):
            cleanup.confirm_absent(cloud, data, final=False)
        tasks.clear()
        app_cleanup.clean_revisions(cloud, data)
        assert not data["pending_revisions"]


@pytest.mark.parametrize("case", ["gone", "live", "wrong", "denied"])
def test_exact_service_task_and_rule(cloud, case):
    name = f"claims-demo-{RUN}"
    base = f"arn:aws:ecs:{REGION}:{ACCOUNT}:"
    cluster = base + "cluster/" + name
    service = base + f"service/{name}/{name}-customer"
    task = base + f"task/{name}/" + "a" * 32
    rule = f"arn:aws:ec2:{REGION}:{ACCOUNT}:security-group-rule/sgr-abc"
    data = dict(
        run=RUN,
        mode="demo",
        application=stack_id(inv.stack_name("application", RUN)),
        application_resources={"application": {"Cluster": name}, "customer": {"Service": service}},
        application_baseline={"cluster": [], "taskArns": [], "serviceArns": []},
    )
    tags = {task, service, rule}
    observed = cluster if case != "wrong" else cluster + "2"
    cloud("ecs").describe_tasks.return_value = dict(
        tasks=[
            dict(
                clusterArn=observed,
                taskArn=task,
                lastStatus="RUNNING" if case == "live" else "STOPPED",
                desiredStatus="STOPPED",
            )
        ]
    )
    cloud("ecs").describe_services.return_value = dict(
        services=[
            dict(
                clusterArn=observed,
                serviceArn=service,
                status="INACTIVE",
                runningCount=int(case == "live"),
                pendingCount=0,
                desiredCount=0,
            )
        ]
    )
    check = cloud("ec2").describe_security_group_rules
    if case == "denied":
        check.side_effect = error()
        with pytest.raises(ClientError):
            app_cleanup.stale_tags(cloud, data, tags)
        return
    if case == "gone":
        check.side_effect = error("InvalidSecurityGroupRuleId.NotFound")
    assert app_cleanup.stale_tags(cloud, data, tags) == (tags if case == "gone" else set())
    check.assert_called_once_with(SecurityGroupRuleIds=["sgr-abc"])


def test_resume_control_without_table(cloud, monkeypatch):
    start(cloud)
    cloud.delete(stack_id(WORK))
    cloud.stacks[inv.CONTROL]["StackStatus"] = "DELETE_FAILED"
    cloud.resources[stack_id(inv.CONTROL)] = [
        r for r in cloud.resources[stack_id(inv.CONTROL)] if r["LogicalResourceId"] == "Expiry"
    ]
    cloud("dynamodb").put_item.reset_mock()
    monkeypatch.setattr(inv, "AWS", lambda _: cloud)
    assert operator_cli.operate("resume-cleanup", ACCOUNT, RUN) == 0
    cloud("dynamodb").put_item.assert_not_called()
    cloud("cloudformation").delete_stack.assert_any_call(
        StackName=stack_id(inv.CONTROL), RoleARN=inv.executor_arn(cloud, RUN)
    )
    assert cloud.snapshot() == BASE


def test_missing_credentials_require_sign_in(monkeypatch, capsys):
    monkeypatch.setattr(inv, "AWS", Mock(side_effect=inv.Blocked("Temporary credentials required")))
    assert operator_cli.operate("destroy", ACCOUNT, RUN) == 2
    assert "Sign in" in capsys.readouterr().err


def test_verify_missing_baseline_is_read_only(cloud, monkeypatch, capsys):
    start(cloud)
    cleanup.destroy(cloud, RUN)
    monkeypatch.setattr(inv, "AWS", lambda _: cloud)
    current = cloud.snapshot()
    current["s3"] = []
    monkeypatch.setattr(cleanup, "snapshot", lambda _: current)
    cloud("cloudformation").delete_stack.reset_mock()
    assert operator_cli.operate("verify-cleanup", ACCOUNT, RUN) == 1
    assert "Missing baseline s3" in capsys.readouterr().out
    cloud("cloudformation").delete_stack.assert_not_called()


@pytest.mark.parametrize(
    "failure",
    [
        "none",
        "identity",
        "credit",
        "stack",
        "agentcore",
        "iam",
        "network",
        "quota",
        "docker",
        "mistral_access",
    ],
)
def test_account_preflight(cloud, monkeypatch, tmp_path, failure, capsys):
    cloud.session = Mock()
    monkeypatch.setattr(account_check, "STORE", tmp_path / "baseline")

    def result(name, value=None):
        def run(*args, **kwargs):
            if name == failure:
                raise inv.Blocked("Review " + name)
            return value

        return run

    monkeypatch.setattr(inv, "AWS", result("identity", cloud))
    monkeypatch.setattr(inv, "snapshot", lambda _: BASE)
    monkeypatch.setattr(
        inv,
        "rows",
        lambda *a, **kw: (
            [{"StackName": "claims-demo-runtime-test", "StackStatus": "DELETE_FAILED"}]
            if failure == "stack"
            else []
        ),
    )
    monkeypatch.setattr(preflight, "network", result("network", 2))
    monkeypatch.setattr(preflight, "capacity", result("quota", (2, 0)))
    monkeypatch.setattr(preflight, "permissions", result("iam"))
    cloud("iam").get_policy.side_effect = lambda PolicyArn: {
        "Policy": {"Arn": PolicyArn, "IsAttachable": True}
    }
    monkeypatch.setattr(
        app_cleanup, "application_snapshot", result("agentcore", {"runtime": [], "cluster": []})
    )
    monkeypatch.setattr(account_check, "docker", result("docker"))
    monkeypatch.setattr(account_check, "mistral", result("mistral_access"))
    if failure == "credit":
        cloud("freetier").get_account_plan_state.return_value["accountPlanRemainingCredits"][
            "amount"
        ] = 1.99
    assert account_check.main(["--account", ACCOUNT]) == int(failure != "none")
    output = capsys.readouterr().out
    assert ACCOUNT not in output
    assert not cloud.calls
    if failure in ("identity", "stack", "agentcore"):
        assert not account_check.STORE.exists()
    if failure == "none":
        (path,) = account_check.STORE.glob("*.json")
        assert path.stat().st_mode & 0o777 == 0o600
        before = path.read_bytes()
        assert account_check.main(["--account", ACCOUNT]) == 0
        monkeypatch.setattr(inv, "snapshot", lambda _: {**BASE, "role": ["changed"]})
        assert account_check.main(["--account", ACCOUNT]) == 1
        assert before == path.read_bytes()


def test_guard_and_buildx(monkeypatch):
    for operation in (
        "DeleteStack",
        "CreateBucket",
        "PutSecretValue",
        "StartBuild",
        "InvokeAgentRuntime",
    ):
        with pytest.raises(inv.Blocked):
            account_check.protect(type("Model", (), {"name": operation}))
    response = Mock(stdout="Name: demo\nStatus: running\nPlatforms: linux/amd64, linux/arm64")
    monkeypatch.setattr(account_check.subprocess, "run", lambda *a, **kw: response)
    account_check.docker()
    response.stdout = "Name: demo\nStatus: running\nPlatforms: linux/amd64"
    with pytest.raises(inv.Blocked):
        account_check.docker()


def test_infrastructure_uses_replay_model(monkeypatch):
    monkeypatch.delenv("MISTRAL_MODEL", raising=False)
    model = account_check.runtime_model({})
    assert f"MISTRAL_MODEL: {model}\n" in (ROOT / "templates/runtime.yaml").read_text()
    assert f'  model = "{model}"\n' in (ROOT.parent / "terraform/workload/services.tf").read_text()
    with pytest.raises(inv.Blocked, match="Runtime model mismatch"):
        account_check.runtime_model({"MISTRAL_MODEL": "other"})


def test_mistral_limits_no_inference(monkeypatch, capsys):
    monkeypatch.setattr(account_check, "dotenv_values", lambda *a, **kw: {})
    monkeypatch.setenv("MISTRAL_API_KEY", "synthetic-test-value")
    monkeypatch.delenv("MISTRAL_MODEL", raising=False)
    item = dict(
        id="mistral-medium-3-5",
        capabilities=dict(completion_chat=True, vision=True, function_calling=True),
        max_context_length=100,
    )
    response = Mock(status_code=200)
    response.json.return_value = {"data": [item]}
    get = Mock(return_value=response)
    monkeypatch.setattr(account_check.httpx, "get", get)
    account_check.mistral(1000, 1)
    assert get.call_args.args == ("https://api.mistral.ai/v1/models",)
    assert not get.call_args.kwargs["follow_redirects"]
    output = capsys.readouterr().out
    assert "Operator-confirmed limits" in output and "WARNING" not in output
    for limits in ((None, None), (1, None), (None, 1), (1, 0), (10, float("nan"))):
        account_check.mistral(*limits)
        output = capsys.readouterr().out
        assert "WARNING Mistral rate limits unverified" in output
        assert "synthetic-test-value" not in output
    for language in ("java", "python"):
        response.json.return_value["data"] = [dict(item, id="dated-version", aliases=[item["id"]])]
        account_check.mistral(1000, 1, language)
        assert item["id"] in capsys.readouterr().out
    response.json.return_value["data"] = [item]
    for status in (401, 403, 502):
        response.status_code = status
        with pytest.raises(inv.Blocked, match=f"HTTP {status}"):
            account_check.mistral(None, None, "java")
    response.status_code = 200
    with monkeypatch.context() as patch:
        patch.setenv("MISTRAL_MODEL", "wrong-model")
        with pytest.raises(inv.Blocked, match="Runtime model mismatch"):
            account_check.mistral(None, None, "java")
    item["capabilities"]["function_calling"] = False
    account_check.mistral(None, None, "java")
    assert "WARNING Mistral Medium" in capsys.readouterr().out
    item["capabilities"]["function_calling"] = True
    response.status_code = 401
    with pytest.raises(inv.Blocked, match="HTTP 401"):
        account_check.mistral(None, None)
    response.status_code = 200
    item["capabilities"]["vision"] = False
    with pytest.raises(inv.Blocked):
        account_check.mistral(1000, 1)
    assert "synthetic-test-value" not in capsys.readouterr().out


def test_demo_plan_offline(monkeypatch, capsys):
    monkeypatch.setattr(services, "command", Mock(side_effect=AssertionError))
    monkeypatch.setattr(full_demo, "deploy", Mock(side_effect=AssertionError))
    full_demo.main(["plan"])
    output = capsys.readouterr().out
    for text in (
        "240 minutes",
        "$0.63",
        "linux/amd64",
        "linux/arm64",
        "AgentCore",
        "Cognito",
        "7 controls",
    ):
        assert text in output
    assert "Implementation: python" in output
    full_demo.main(["plan", "--implementation", "java"])
    java = capsys.readouterr().out
    assert "240 minutes" in java and "Implementation: java" in java
    assert "applications/java/Dockerfile" in java
    assert "27 application resources" in java
    full_demo.main(["plan", "--implementation", "java", "--langfuse"])
    assert "28 application resources" in capsys.readouterr().out
    with pytest.raises(inv.Blocked):
        full_demo.main(["plan", "--implementation", "python", "--langfuse"])
    for args in (
        ["plan", "--account", ACCOUNT],
        ["deploy"],
        ["deploy", "--apply"],
        ["plan", "--implementation", "invalid"],
    ):
        with pytest.raises(SystemExit):
            full_demo.main(args)


def foundation_outputs():
    host = f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com"
    return dict(
        TableName=TARGETS["workload"]["Records"],
        BucketName=TARGETS["workload"]["Evidence"],
        PoolId="pool",
        CustomerClientId="customer",
        AdjusterClientId="adjuster",
        Domain="https://demo.auth.us-east-2.amazoncognito.com",
        ClusterArn="cluster",
        SecretArn=f"arn:aws:secretsmanager:{REGION}:{ACCOUNT}:secret:claims-demo/{RUN}/mistral-Abc123",
        PortalRepository=f"{host}/claims-demo-{RUN}-portal",
        RuntimeRepository=f"{host}/claims-demo-{RUN}-runtime",
        InfrastructureArn="infra",
    )


@pytest.mark.parametrize("stop", ["preflight", "denied", "probe", "interrupt", "timer", "success"])
@pytest.mark.parametrize("implementation", ["python", "java"])
@pytest.mark.parametrize("tracing", [False, True])
def test_demo_command(cloud, cli, monkeypatch, tmp_path, stop, capsys, implementation, tracing):
    if tracing and implementation == "python":
        with pytest.raises(inv.Blocked):
            full_demo.main(["deploy", "--account", ACCOUNT, "--langfuse"])
        assert not cloud.changes
        return
    payload = ("LANGFUSE_TRACING_ENVIRONMENT=aws\n"
               "LANGFUSE_BASE_URL=https://us.cloud.langfuse.com\n"
               "LANGFUSE_PROJECT_ID=private-demo\nLANGFUSE_SECRET_KEY=" + "sk-" + "lf-test-value")
    key_id = "mrk-" + "a" * 32
    monkeypatch.setenv("CLAIMS_LANGFUSE_KMS_KEY_ID", key_id)
    cloud("kms").describe_key.return_value = {"KeyMetadata": {
        "Arn": f"arn:aws:kms:{REGION}:{ACCOUNT}:key/{key_id}",
        "KeyManager": "CUSTOMER", "KeyState": "Enabled", "KeySpec": "SYMMETRIC_DEFAULT",
        "KeyUsage": "ENCRYPT_DECRYPT",
    }}
    arn = foundation_outputs()["SecretArn"].replace("/mistral-", "/langfuse-")
    monkeypatch.setattr(full_demo.aws_tracing, "settings", Mock(return_value=payload))
    monkeypatch.setattr(app_cleanup, "snapshot", lambda aws: aws.snapshot())
    monkeypatch.setattr(app_cleanup, "rows", lambda *a, **kw: [])
    monkeypatch.setattr(deploy, "rows", lambda *a, **kw: [])
    cloud("cognito-idp").describe_user_pool_domain.return_value = {}
    monkeypatch.setattr(account_check, "STORE", tmp_path / "original")
    monkeypatch.setattr(account_check, "validate", lambda _: int(stop == "preflight"))
    monkeypatch.setattr(inv, "AWS", lambda account: cloud)
    monkeypatch.setattr(full_demo.sys, "stdin", Mock(isatty=lambda: True))
    monkeypatch.setattr(full_demo.shutil, "which", lambda _: True)
    monkeypatch.setattr(
        full_demo, "dotenv_values", lambda *a, **kw: {"MISTRAL_API_KEY": "synthetic-only"}
    )
    for var in ("MISTRAL_API_KEY", "MISTRAL_MODEL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(
        full_demo.getpass, "getpass", lambda prompt: prompt.split()[-1] + "A1!example"
    )
    monkeypatch.setattr(services, "command", lambda cmd: b"" if cmd[1] == "status" else b"a" * 40)
    monkeypatch.setattr(preflight, "public_subnets", lambda _: ["sub-a", "sub-b"])
    if stop == "denied":
        monkeypatch.setattr(deploy, "confirm", Mock(side_effect=inv.Blocked("Cancelled")))
    events = []

    def stack(aws, data, kind, params, update=False):
        events.append(("bind " if update else "create ") + kind)
        assert params.get("TracingKeyId") == (key_id if tracing else None)
        if kind == "application":
            if update:
                assert all(
                    params[r.title() + "Origin"].startswith("https://" + r)
                    for r in application.PORTALS
                )
            return dict(foundation_outputs(), **({"LangfuseArn": arn} if tracing else {}))
        assert params.get("LangfuseArn") == (arn if tracing else None)
        if kind == "runtime":
            return {"RuntimeArn": "runtime"}
        assert params["Origin"] == (
            f"https://{kind}.ecs.us-east-2.on.aws" if update else application.BOOTSTRAP
        )
        return {"Endpoint": kind + ".ecs.us-east-2.on.aws"}

    monkeypatch.setattr(full_demo, "stack", stack)

    def event(label, value=None):
        def call(*args):
            events.append(label)
            if label in ("build", "seed"):
                assert args[-1] == implementation
            if label == stop:
                raise inv.Blocked("probe failed")
            if label == "build" and stop == "interrupt":
                raise KeyboardInterrupt()
            if label == "seed" and stop == "timer":
                monkeypatch.setattr(inv, "now", lambda: cli + timedelta(minutes=236))
            return value

        return call

    for label in ("seed", "build", "publish", "probe", "cognito", "health"):
        monkeypatch.setattr(services, label, event(label, "synthetic"))
    cloud("secretsmanager").put_secret_value.side_effect = lambda **kw: events.append("secret")
    args = ["deploy", "--account", ACCOUNT]
    if implementation == "java":
        args.extend(["--implementation", "java"])
    if tracing:
        args.append("--langfuse")
    if stop == "success":
        full_demo.main(args)
        assert events == [
            "create application",
            "secret",
            *(["secret"] if tracing else []),
            "seed",
            "build",
            "publish",
            "create runtime",
            "probe",
            "create customer",
            "create adjuster",
            "cognito",
            "bind customer",
            "bind adjuster",
            "bind application",
            "health",
        ]
        assert inv.local(cloud, RUN)["stage"] == "ready"
        assert inv.local(cloud, RUN)["implementation"] == implementation
        assert json.loads(cloud.item["Snapshot"]["S"])["implementation"] == implementation
        assert "synthetic-only" not in cloud.item["Snapshot"]["S"]
        saved = inv.local(cloud, RUN)
        assert "lf-test-value" not in json.dumps(saved) + cloud.item["Snapshot"]["S"]
        if tracing:
            cloud("secretsmanager").put_secret_value.assert_called_with(SecretId=arn, SecretString=payload)
        else:
            full_demo.aws_tracing.settings.assert_not_called()
        for key in ("commit", "implementation", "langfuse"):
            inv.write_local({**saved, key: "changed"})
            with pytest.raises(inv.Blocked, match="Changed pre-existing inventory"):
                inv.recover(
                    cloud, RUN, inv.stack(cloud, inv.CONTROL), False, require_checkpoint=True
                )
        inv.write_local(saved)
    else:
        with pytest.raises(KeyboardInterrupt if stop == "interrupt" else inv.Blocked):
            full_demo.main(args)
        assert not cloud.stacks
        assert "create customer" not in events
        if stop in ("denied", "preflight"):
            assert not cloud.changes
        else:
            assert inv.local(cloud, RUN)["state"] == "destroyed"
    out = capsys.readouterr().out
    assert "synthetic-only" not in out and "A1!example" not in out and "lf-test-value" not in out
    assert ("https://customer.ecs.us-east-2.on.aws" in out) == (stop == "success")


def test_reviewed_stack_and_callback_guard(cloud, monkeypatch):
    monkeypatch.setattr(full_demo, "guard", Mock())
    monkeypatch.setattr(inv, "checkpoint", Mock())
    data = dict(
        run=RUN,
        expires="2030-01-01T00:00:00",
        baseline=BASE,
        application_baseline={"pool": [], "secret": []},
    )
    cf = cloud("cloudformation")
    name = inv.stack_name("application", RUN)
    body = app_cleanup.template_source("application")
    resources = full_demo.yaml.load(body, Loader=full_demo.yaml.BaseLoader)["Resources"]
    cf.describe_change_set.side_effect = lambda ChangeSetName: dict(
        StackId=stack_id(name),
        ChangeSetId=name,
        ExecutionStatus="AVAILABLE",
        Changes=[
            dict(ResourceChange=dict(LogicalResourceId=k, ResourceType=v["Type"], Action="Add"))
            for k, v in resources.items() if v.get("Condition") != "Trace"
        ],
    )

    def execute(ChangeSetName):
        assert data["application"] == stack_id(name)
        cloud.stacks[name].update(
            StackStatus="CREATE_COMPLETE",
            Tags=cloud.changes[name]["Tags"],
            Parameters=cloud.changes[name]["Parameters"],
            Outputs=[],
        )

    cf.execute_change_set.side_effect = execute
    cf.get_template.return_value = {"TemplateBody": body}
    monkeypatch.setattr(app_cleanup, "rows", cloud.rows)
    full_demo.stack(cloud, data, "application", {"RunId": RUN})
    assert inv.checkpoint.call_count == 2
    changes = [
        dict(
            LogicalResourceId=k,
            ResourceType=resources[k]["Type"],
            Action="Modify",
            Replacement="False",
        )
        for k in ("CustomerClient", "AdjusterClient")
    ]
    full_demo.validate_changes("application", body, changes, True)
    changes[0]["Replacement"] = "True"
    with pytest.raises(inv.Blocked):
        full_demo.validate_changes("application", body, changes, True)


@pytest.mark.parametrize("implementation", ["python", "java"])
def test_synthetic_seed_and_runtime_probe(cloud, implementation):
    foundation = foundation_outputs()
    db = cloud("dynamodb")
    rows = []
    db.put_item.side_effect = lambda **kw: rows.append(kw["Item"])
    cloud("cognito-idp").admin_get_user.return_value = dict(
        Enabled=True, UserAttributes=[dict(Name="sub", Value="synthetic")]
    )
    number = services.seed(cloud, foundation, implementation)
    assert [r["collection"]["S"] for r in rows if "subject" in r["document"]["S"]] == [
        "demo_identity",
        "policy_owners",
    ]
    assert len(rows) == len(application.pricing()["parts_pricing"]) + 3
    assert rows[-1]["id"]["S"] == number
    policy = json.loads(rows[-1]["document"]["S"])
    assert policy["coverage"]["limits"] == 5000
    assert (datetime.fromisoformat(policy["created_at"]).tzinfo is not None) == (
        implementation == "java"
    )
    arn = "runtime"
    cloud("bedrock-agentcore-control").get_agent_runtime.return_value = dict(
        status="READY", agentRuntimeArn=arn
    )
    cloud.session = Mock()
    turns = []

    def invoke(**kw):
        turns.append(json.loads(kw["payload"]))
        return {"response": io.BytesIO(b'{"reply_text":"ready"}')}

    cloud.session.client.return_value.invoke_agent_runtime.side_effect = invoke
    db.get_item.side_effect = lambda **kw: {
        "Item": {"document": {"S": json.dumps(dict(user_id=turns[0]["user_id"], photo_count=1))}}
    }
    services.probe(cloud, foundation, {"RuntimeArn": arn})
    assert len(turns) == 2 and turns[0]["session_id"] == turns[1]["session_id"]
    assert turns[1]["images"][0][0].endswith(cloud("s3").put_object.call_args.kwargs["Key"])


@pytest.mark.parametrize("failure", [None, "link", "maven", "platform", "scan"])
def test_java_images_use_only_approved_sources_and_verified_outputs(monkeypatch, failure):
    revision = "b" * 40
    commands = []
    approved = io.BytesIO()
    with tarfile.open(fileobj=approved, mode="w") as archive:
        for name in ("pom.xml", "Dockerfile", ".dockerignore"):
            member = tarfile.TarInfo("applications/java/" + name)
            if failure == "link" and name == "Dockerfile":
                member.type = tarfile.SYMTYPE
                member.linkname = "pom.xml"
            archive.addfile(member)

    def command(args, **kwargs):
        commands.append(args)
        if args[0] == "git":
            assert args[:6] == ["git", "-C", "../..", "archive", revision, "--"]
            assert all(".env" not in arg and ".local" not in arg for arg in args)
            assert "shared/data/seed/parts_pricing.json" in args
            assert "applications/java" not in args and "applications/python" not in args
            return approved.getvalue()
        if args[0] == "mvn":
            assert args == [
                "mvn",
                "-o",
                "-B",
                "-ntp",
                "-f",
                "applications/java/pom.xml",
                "clean",
                "verify",
            ]
            assert (kwargs["cwd"] / "applications/java/pom.xml").is_file()
            assert "MISTRAL_API_KEY" not in kwargs["env"] and "AWS_PROFILE" not in kwargs["env"]
            assert kwargs["env"]["AWS_EC2_METADATA_DISABLED"] == "true"
            if failure == "maven":
                raise inv.Blocked("verification failed")
        elif args[1:3] == ["buildx", "build"]:
            assert Path(args[-1]).parts[-2:] == ("applications", "java")
            assert "--push" not in args and "--build-arg" not in args
        elif args[1:3] == ["image", "inspect"]:
            if failure == "platform":
                return b"linux/arm64"
            return b"linux/amd64" if "portal" in args[-1] else b"linux/arm64"
        elif args[0] == "trivy":
            if failure == "scan":
                raise inv.Blocked("scan failed")
        else:
            raise AssertionError("unexpected command")

    monkeypatch.setattr(services, "command", command)
    monkeypatch.setenv("MISTRAL_API_KEY", "synthetic-only")
    monkeypatch.setenv("AWS_PROFILE", "synthetic")
    guard = Mock()
    if failure:
        with pytest.raises(inv.Blocked):
            services.build(foundation_outputs(), revision, guard, "java")
        if failure in ("link", "maven"):
            assert not any(c[0] == "docker" for c in commands)
        return
    images = services.build(foundation_outputs(), revision, guard, "java")
    assert guard.call_count == 5
    assert [c[0] for c in commands] == [
        "git",
        "mvn",
        "docker",
        "docker",
        "trivy",
        "docker",
        "docker",
        "trivy",
    ]
    assert [c[4:7] for c in commands if c[1:3] == ["buildx", "build"]] == [
        ["linux/amd64", "--target", "aws-portal"],
        ["linux/arm64", "--target", "agentcore"],
    ]
    assert images == [
        foundation_outputs()[key] + ":" + revision
        for key in ("PortalRepository", "RuntimeRepository")
    ]
    assert not Path(commands[2][-1]).exists()


def test_ecr_and_images(cloud, monkeypatch):
    foundation = foundation_outputs()
    rev = "a" * 40
    commands = []

    def command(args, **kwargs):
        commands.append(args)
        if args[0] == "git":
            assert ".dockerignore" in args and "applications/python" in args
            assert set(services.FRONTEND_INPUTS).issubset(args)
            assert "shared" not in args
        if args[0] == "tar":
            app = Path(args[-1]) / "applications/python"
            app.mkdir(parents=True)
            (app / "Dockerfile").touch()
            (app.parents[1] / ".dockerignore").touch()
        if args[1:3] == ["buildx", "build"]:
            assert args[args.index("--file") + 1] == "applications/python/Dockerfile"
            assert kwargs["cwd"] == Path(args[-1])
        if args[1:3] == ["image", "inspect"]:
            return b"linux/amd64" if "portal" in args[-1] else b"linux/arm64"
        return b"unix:///docker.sock"

    monkeypatch.setattr(services, "command", command)
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    images = services.build(foundation, rev, Mock())
    ecr = cloud("ecr")
    ecr.get_authorization_token.return_value = {
        "authorizationData": [
            dict(proxyEndpoint="https://" + images[0].split("/")[0], authorizationToken="stub-only")
        ]
    }
    ecr.describe_image_scan_findings.return_value = dict(
        imageScanStatus=dict(status="COMPLETE"),
        imageScanFindings=dict(findingSeverityCounts={}),
        imageId=dict(imageDigest="digest"),
    )
    assert len(services.publish(cloud, images, RUN, rev, Mock())) == 2
    assert sum(c[0] == "trivy" for c in commands) == 2
    pushes = [c for c in commands if "push" in c]
    assert len(pushes) == 2 and not Path(pushes[0][2]).exists()
    assert "stub-only" not in str(commands)
    with pytest.raises(inv.Blocked):
        services.publish(cloud, images[::-1], RUN, rev, Mock())
    ecr.describe_image_scan_findings.return_value["imageScanFindings"]["findingSeverityCounts"][
        "HIGH"
    ] = 1
    with pytest.raises(inv.Blocked):
        services.scan(ecr, "demo", rev)


@pytest.mark.parametrize(
    "problem", ["none", "wrong-group", "callback", "logout", "public", "redirect", "draining"]
)
def test_portal_readiness(cloud, monkeypatch, problem):
    foundation = foundation_outputs()
    urls = application.origins(
        {role: f"{role}.ecs.us-east-2.on.aws" for role in application.PORTALS}
    )
    outputs = {role: {"ServiceArn": role} for role in urls}
    cognito = cloud("cognito-idp")

    def groups(Username, **kw):
        role = next(k for k, v in services.USERS.items() if v == Username)
        return {"Groups": [{"GroupName": "other" if problem == "wrong-group" else role}]}

    cognito.admin_list_groups_for_user.side_effect = groups
    if problem == "wrong-group":
        with pytest.raises(inv.Blocked):
            services.cognito(cloud, foundation, {})
        cognito.admin_set_user_password.assert_not_called()
        return
    services.cognito(cloud, foundation, dict.fromkeys(urls, "synthetic"))
    assert cognito.admin_set_user_password.call_count == 2

    def client(ClientId, **kw):
        url = urls[ClientId]
        return {
            "UserPoolClient": dict(
                CallbackURLs=[url + "/auth/callback" if problem != "callback" else ""],
                LogoutURLs=[url + "/signed-out" if problem != "logout" else ""],
                AllowedOAuthFlowsUserPoolClient=True,
                AllowedOAuthFlows=["code"],
            )
        }

    cognito.describe_user_pool_client.side_effect = client
    cloud("ecs").describe_services.side_effect = lambda services, **kw: {
        "services": [
            dict(
                serviceArn=services[0],
                status="ACTIVE",
                runningCount=1,
                desiredCount=1,
                pendingCount=int(problem == "draining"),
            )
        ]
    }
    http = services.httpx
    real = http.Client

    def respond(request):
        if request.url.path == "/healthz":
            return http.Response(200, json={"status": "ok"})
        if request.url.path == "/api/identity":
            return http.Response(200 if problem == "public" else 401)
        role = request.url.host.split(".")[0]
        domain = "https://wrong.invalid" if problem == "redirect" else foundation["Domain"]
        location = (
            domain
            + "/oauth2/authorize?client_id="
            + role
            + "&redirect_uri="
            + urls[role]
            + "/auth/callback&code_challenge_method=S256"
        )
        return http.Response(303, headers={"location": location})

    monkeypatch.setattr(
        http, "Client", lambda **kw: real(transport=http.MockTransport(respond), **kw)
    )
    if problem == "none":
        services.health(cloud, foundation, urls, outputs)
        assert cognito.describe_user_pool_client.call_count == 2
    else:
        with pytest.raises(inv.Blocked):
            services.health(cloud, foundation, urls, outputs)


@pytest.mark.parametrize("name", ["application", "workload", "portal", "cleanup"])
def test_disposable_security_controls(name):
    """Check compensating controls without muting the infrastructure scanner."""
    import yaml

    resources = yaml.load(deploy.template(name), Loader=yaml.BaseLoader)["Resources"]
    if name in ("application", "workload"):
        props = resources["Evidence"]["Properties"]
        assert props["VersioningConfiguration"]["Status"] == "Enabled"
        assert props["OwnershipControls"]["Rules"] == [{"ObjectOwnership": "BucketOwnerEnforced"}]
        assert props["PublicAccessBlockConfiguration"] == {
            "BlockPublicAcls": "true",
            "BlockPublicPolicy": "true",
            "IgnorePublicAcls": "true",
            "RestrictPublicBuckets": "true",
        }
    for item in resources.values():
        if item["Type"] == "AWS::ECR::Repository":
            assert item["Properties"]["ImageTagMutability"] == "IMMUTABLE"
        if item["Type"] == "AWS::Logs::LogGroup":
            assert item["Properties"]["RetentionInDays"] == "1"
        if item["Type"] == "AWS::Cognito::UserPool":
            assert item["Properties"]["AdminCreateUserConfig"]["AllowAdminCreateUserOnly"] == "true"


def test_rolled_back_portal_requires_exact_delete_event(cloud, monkeypatch):
    sid = stack_id(inv.stack_name("customer", RUN))
    service = f"arn:aws:ecs:{REGION}:{ACCOUNT}:service/claims-demo-{RUN}/claims-demo-{RUN}-customer"
    data = dict(run=RUN, customer=sid, application_resources={"customer": {}})
    event = dict(
        StackId=sid,
        LogicalResourceId="Service",
        ResourceType="AWS::ECS::ExpressGatewayService",
        ResourceStatus="DELETE_COMPLETE",
        PhysicalResourceId=service,
    )
    monkeypatch.setattr(app_cleanup, "rows", lambda *a, **kw: [event])
    assert app_cleanup.deleted_portal(cloud, data, "customer", service)
    assert not app_cleanup.deleted_portal(cloud, data, "customer", service + "-other")
    event["ResourceStatus"] = "DELETE_IN_PROGRESS"
    assert not app_cleanup.deleted_portal(cloud, data, "customer", service)


def test_refuse_another_cleanup_worker(monkeypatch):
    data = dict(run=RUN, mode="demo", application_baseline={"tasks":[]}, cleanup_until=101)
    monkeypatch.setattr(app_cleanup, "baseline", lambda _: {"application_baseline":{"tasks":[]}})
    monkeypatch.setattr(app_cleanup.time, "time", lambda: 100)
    with pytest.raises(inv.Blocked, match="already running"):
        app_cleanup.remove(None, data, None, None, None)


def test_langfuse_template_privileges_cleanup_and_conditional_change_set():
    import yaml

    body = deploy.template("application")
    doc = yaml.load(body, Loader=yaml.BaseLoader)
    assert doc["Parameters"]["TracingKeyId"]["Default"] == ""
    assert doc["Resources"]["Langfuse"]["Condition"] == "Trace"
    assert "SecretString" not in body
    changes = [dict(LogicalResourceId=k, ResourceType=v["Type"], Action="Add")
               for k, v in doc["Resources"].items()]
    full_demo.validate_changes("application", body, changes, False, langfuse=True)
    with pytest.raises(inv.Blocked):
        full_demo.validate_changes("application", body, changes, False)
    for name, role in (("portal", "Task"), ("runtime", "RuntimeRole")):
        body = deploy.template(name)
        doc = yaml.load(body, Loader=yaml.BaseLoader)
        assert doc["Parameters"]["LangfuseArn"]["Default"] == ""
        assert "LANGFUSE_SECRET_KEY" not in body and "LANGFUSE_SECRET_ARN" in body
        assert "LangfuseArn" not in str(doc["Resources"].get("Execution"))
        assert "kms:ViaService: secretsmanager.us-east-2.amazonaws.com" in body
        assert "'kms:EncryptionContext:SecretARN': !Ref LangfuseArn" in body
        assert "kms:ScheduleKeyDeletion" not in body
        statements = doc["Resources"][role]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
        assert ["Trace", {"Effect": "Allow", "Action": "secretsmanager:GetSecretValue",
                          "Resource": "LangfuseArn"}, "AWS::NoValue"] in statements
    assert "/langfuse-??????" not in deploy.template("cleanup", demo=True)
    worker = deploy.template("cleanup", demo=True, langfuse=True)
    assert "secretsmanager:GetSecretValue" not in worker
    assert "secretsmanager:DeleteSecret" in worker and "/langfuse-??????" in worker
    assert "LANGFUSE_SECRET_KEY" not in worker


def test_aws_tracing_rejects_missing_or_wrong_key(cloud, monkeypatch):
    monkeypatch.delenv("CLAIMS_LANGFUSE_KMS_KEY_ID", raising=False)
    with pytest.raises(inv.Blocked):
        full_demo.tracing_key(cloud)
    cloud("kms").describe_key.assert_not_called()
    key = "mrk-" + "a" * 32
    monkeypatch.setenv("CLAIMS_LANGFUSE_KMS_KEY_ID", key)
    for field, value in (("KeyManager", "AWS"), ("KeyState", "PendingDeletion"),
                         ("Arn", "foreign"), ("KeyUsage", "SIGN_VERIFY")):
        meta = dict(Arn=f"arn:aws:kms:{REGION}:{ACCOUNT}:key/{key}",
                    KeyManager="CUSTOMER", KeyState="Enabled",
                    KeySpec="SYMMETRIC_DEFAULT", KeyUsage="ENCRYPT_DECRYPT")
        meta[field] = value
        cloud("kms").describe_key.return_value = {"KeyMetadata": meta}
        with pytest.raises(inv.Blocked):
            full_demo.tracing_key(cloud)
