"""Offline contract tests. Block both network access and SDK credential discovery."""

import base64
import io
import json
import socket
import sys
import zipfile
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import aws_demo as deploy  # noqa: E402
import cleanup  # noqa: E402
import inventory as inv  # noqa: E402
import preflight  # noqa: E402

sys.path.pop(0)

ACCOUNT = "0" * 12  # Synthetic account for the in-memory AWS tests.
RUN = "0123456789abcdef"
REGION = "us-east-2"
TARGETS = inv.names(ACCOUNT, RUN)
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
    """In-memory model of two stacks. Reject any deletion outside their exact IDs."""

    account = ACCOUNT
    identity = {"Arn": f"arn:aws:sts::{ACCOUNT}:assumed-role/MockRole/Session"}

    def __init__(self):
        from botocore.session import Session

        self.session = Mock()
        self.session.get_credentials.return_value._expiry_time = inv.now() + timedelta(hours=6)
        self.final = None
        self.services = {}
        signer = Session().create_client(
            "cloudformation",
            region_name=REGION,
            aws_access_key_id="offline",
            aws_secret_access_key="offline",
            aws_session_token="offline",
        )
        self("cloudformation").generate_presigned_url.side_effect = signer.generate_presigned_url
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
        self("dynamodb").get_item.side_effect = lambda **kw: {
            "Item": self.final if kw["Key"]["RunId"]["S"].startswith("final-") else self.item
        }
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
        if "Request" in kw["Item"]:
            assert self.final is None
            self.final = kw["Item"]
            return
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
        kind = "cleanup" if name == inv.CONTROL else "workload"
        return {
            "StackId": stack_id(name),
            "ExecutionStatus": "AVAILABLE",
            "Tags": self.changes[name]["Tags"],
            "ChangeSetId": name,
            "Changes": [
                {"ResourceChange": {"Action": "Add", "LogicalResourceId": k}} for k in TARGETS[kind]
            ],
        }

    def execute(self, ChangeSetName, StackName):
        name = ChangeSetName
        assert StackName == stack_id(name)
        self.calls.append("execute " + name)
        kw = self.changes[name]
        s = self.stacks[name]
        s.update(StackStatus="CREATE_COMPLETE", Tags=kw["Tags"], Parameters=kw["Parameters"])
        n = TARGETS["cleanup" if name == inv.CONTROL else "workload"]
        self.resources[StackName] = [
            {"LogicalResourceId": k, "PhysicalResourceId": v, "ResourceStatus": "CREATE_COMPLETE"}
            for k, v in n.items()
        ]
        if name == WORK:
            self("s3").get_bucket_tagging.return_value = {"TagSet": list(s["Tags"])}
            self("ecr").list_tags_for_resource.return_value = {"tags": list(s["Tags"])}
        else:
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

    def delete(self, StackName):
        assert StackName in (stack_id(inv.CONTROL), stack_id(WORK))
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

    def dispatch(request):
        assert request.method == "GET"
        assert request.url == aws.final["Request"]["S"]
        aws.delete(stack_id(inv.CONTROL))
        return Mock(status_code=200)

    transport = Mock()
    transport.return_value.send.side_effect = dispatch
    monkeypatch.setattr(cleanup, "URLLib3Session", transport)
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
    assert list(cloud.changes) == [inv.CONTROL]
    assert list(cloud.stacks) == [inv.CONTROL]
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
    assert list(cloud.changes) == [inv.CONTROL]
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
    assert not cloud.stacks and not inv.STATE.exists()
    assert cloud.snapshot() == BASE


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
    assert not cloud.stacks


def test_manual_cycle_and_repeat(cloud):
    start(cloud)
    assert cloud.calls == [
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
    assert cloud.calls[-2:] == ["delete " + WORK, "delete " + inv.CONTROL]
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
    assert not cloud.stacks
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
            assert z.read(path) == (ROOT / "scripts" / path).read_bytes()
    for kind in TARGETS:
        body = deploy.template(kind)
        assert all(x in body for x in TARGETS[kind])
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
    cloud.resources.clear()
    cloud.resources[stack_id(inv.CONTROL)] = [
        {
            "LogicalResourceId": "Inventory",
            "PhysicalResourceId": TARGETS["cleanup"]["Inventory"],
            "ResourceStatus": "CREATE_COMPLETE",
        }
    ]
    monkeypatch.setattr(cleanup, "now", lambda: inv.now() + timedelta(minutes=31))
    cleanup.destroy(cloud, RUN, stack_id(inv.CONTROL))
    assert not cloud.stacks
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
    assert cloud.calls[-2:] == ["delete " + WORK, "delete " + inv.CONTROL]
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


def test_expiring_credentials_prevent_creation(cloud):
    cloud.session.get_credentials.return_value._expiry_time = inv.now() + timedelta(minutes=39)
    with pytest.raises(inv.Blocked, match="coverage"):
        start(cloud)
    assert not cloud.changes


def test_final_authorization_is_separate_and_scoped(cloud, monkeypatch):
    start(cloud)
    url = cloud.final["Request"]["S"]
    assert url not in str(cloud.item) and url not in str(inv.local(cloud, RUN))
    assert url not in str(cloud.changes)
    monkeypatch.setattr(cleanup, "now", lambda: inv.now() + timedelta(minutes=31))
    cleanup.destroy(cloud, RUN, stack_id(inv.CONTROL))
    cloud("cloudformation").delete_stack.assert_called_once_with(StackName=stack_id(WORK))
    cleanup.URLLib3Session.return_value.send.assert_called_once()
    assert not cloud.stacks


@pytest.mark.parametrize("bad", ["host", "action", "scope", "missing", "expired"])
def test_invalid_final_authorization_blocked(cloud, monkeypatch, bad):
    start(cloud)
    from urllib.parse import quote

    item = cloud.final["Request"]
    if bad == "missing":
        cloud.final = None
    elif bad == "expired":
        monkeypatch.setattr(cleanup, "now", lambda: inv.now() + timedelta(minutes=46))
    else:
        before, after = {
            "host": ("amazonaws.com", "example.invalid"),
            "action": ("DeleteStack", "DescribeStacks"),
            "scope": (quote(stack_id(inv.CONTROL), safe=""), "other"),
        }[bad]
        assert before in item["S"]
        item["S"] = item["S"].replace(before, after)
    with pytest.raises(inv.Blocked, match="authorization"):
        cleanup.submit_final_delete(cloud, inv.local(cloud, RUN))
    cleanup.URLLib3Session.return_value.send.assert_not_called()
    cleanup.destroy(cloud, RUN)
    assert not cloud.stacks
