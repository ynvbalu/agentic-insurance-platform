"""Offline operator recovery cases. No external services or real AWS identities."""

import json
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock, patch

import live
import live_inventory
import managed
import tf_retirement as retire
from test_live import baseline, state


class Retirement(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.state = state()
        self.before = baseline()
        self.before.update({k: [] for k in (*managed.REVISION_STATES, "runtime")})
        self.state.update(baseline=self.before, arming_started=True)
        self.run_id = self.state["run_id"]
        self.folder = Path(root.name) / self.run_id
        self.folder.mkdir(mode=0o700)
        self.aws = Mock(account=self.state["account"])
        self.tf = Mock(control=self.folder)
        self.worker = "claims-tf-" + self.run_id

    def test_wrong_owner_or_missing_state_blocks_destroy(self):
        self.aws.account = "wrong"
        with self.assertRaises(ValueError):
            retire.recover("destroy", self.folder, self.state, self.aws)
        self.aws.assert_not_called()
        with self.assertRaises(ValueError):
            retire.control_resources(self.tf, self.state)

    def test_bootstrap_recovery_can_finish_without_workload(self):
        self.tf.command.return_value = b""
        with patch.object(live_inventory, "matches", return_value=True):
            retire.bootstrap_recovery(self.aws, self.folder, self.state, self.tf, set())
        self.assertEqual(self.state["phase"], "retired")
        self.assertEqual(
            [args.args[1] for args in self.tf.command.call_args_list],
            ["destroy", "state", "destroy", "state"],
        )

    def test_control_inventory_checks_lineage_and_exact_owner(self):
        path = self.folder / "terraform.tfstate"
        role = {
            "mode": "managed",
            "type": "aws_iam_role",
            "instances": [{"attributes": {"name": self.worker + "-timer"}}],
        }
        data = {"version": 4, "lineage": "one", "resources": [role]}
        path.write_text(json.dumps(data))
        self.assertEqual(
            retire.control_resources(self.tf, self.state), {"aws_iam_role"}
        )
        path.write_text(json.dumps(dict(data, lineage="other")))
        with self.assertRaises(ValueError):
            retire.control_resources(self.tf, self.state)
        role["instances"][0]["attributes"]["name"] = "unrelated"
        path.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            retire.control_resources(self.tf, self.state)

    def test_wait_requires_exact_build_owner_and_success(self):
        ops = Mock(aws=self.aws)
        ops.request_cleanup_once.return_value = "job"
        result = {"id": "job", "projectName": self.worker, "buildStatus": "IN_PROGRESS"}
        self.aws.return_value.batch_get_builds.return_value = {"builds": [result]}
        with self.assertRaises(ValueError):
            retire.wait_worker(ops, self.state, timeout=0)
        result["buildStatus"] = "FAILED"
        with self.assertRaises(ValueError):
            retire.wait_worker(ops, self.state)
        result["buildStatus"] = "SUCCEEDED"
        retire.wait_worker(ops, self.state)
        result["projectName"] = "other"
        with self.assertRaises(ValueError):
            retire.wait_worker(ops, self.state)

    def test_pending_keys_remain_pending_until_verified(self):
        class Missing(Exception):
            pass

        key = "synthetic"
        self.state.update(phase="pending-keys", state_key_arn=key)
        kms = self.aws.return_value
        kms.exceptions.NotFoundException = Missing
        meta = {"Arn": key, "KeyState": "PendingDeletion"}
        kms.describe_key.return_value = {"KeyMetadata": meta}
        with patch.object(live_inventory, "matches", return_value=True):

            def check():
                return retire.recover(
                    "verify-cleanup", self.folder, self.state, self.aws
                )

            self.assertEqual(check()["pending_keys"], 1)
            meta["KeyState"] = "Enabled"
            with self.assertRaises(ValueError):
                check()
            kms.describe_key.side_effect = Missing()
            self.assertEqual(check()["phase"], "retired")
        kms.schedule_key_deletion.assert_not_called()

    def test_only_owned_immutable_task_revisions_and_logs_are_removed(self):
        name = "claims-demo-" + self.run_id
        account = self.aws.account
        arn = f"arn:aws:ecs:us-east-2:{account}:task-definition/{name}-customer:2"
        role = f"arn:aws:iam::{account}:role/{name}-customer"
        self.state.update(
            phase="cleanup-required",
            portals_started=True,
            foundation_started=True,
            image_digests={"portal": "sha256:" + "c" * 64},
        )
        digest = self.state["image_digests"]["portal"]
        uri = f"{account}.dkr.ecr.us-east-2.amazonaws.com/{name}-portal@{digest}"
        group = "/aws/ecs/containerinsights/" + name + "/performance"
        current = dict(self.before, ACTIVE=[arn], **{"all-logs": [group, "other"]})
        ecs = self.aws.return_value
        task = {
            "taskDefinitionArn": arn,
            "containerDefinitions": [{"image": uri}],
            "executionRoleArn": role + "-execution",
            "taskRoleArn": "wrong",
            "status": "ACTIVE",
        }
        ecs.describe_task_definition.return_value = {"taskDefinition": task}
        with self.assertRaises(ValueError):
            managed.reconcile(self.aws, self.state, current)
        ecs.delete_log_group.assert_not_called()
        ecs.deregister_task_definition.assert_not_called()
        task["taskRoleArn"] = role + "-task"
        ecs.deregister_task_definition.return_value = {
            "taskDefinition": dict(task, status="INACTIVE")
        }
        ecs.delete_task_definitions.return_value = {"taskDefinitions": [task]}
        managed.reconcile(self.aws, self.state, current)
        ecs.delete_task_definitions.assert_called_once_with(taskDefinitions=[arn])
        ecs.delete_log_group.assert_called_once_with(logGroupName=group)
        self.before["INACTIVE"] = [arn]
        self.before["all-logs"] = [group]
        managed.reconcile(self.aws, self.state, current)
        ecs.delete_task_definitions.assert_called_once()
        ecs.delete_log_group.assert_called_once()

    def test_portal_redeployment_matches_each_revision_to_its_own_image(self):
        name = "claims-demo-" + self.run_id
        account = self.aws.account
        family = f"arn:aws:ecs:us-east-2:{account}:task-definition/{name}-adjuster"
        role = f"arn:aws:iam::{account}:role/{name}-adjuster"
        repo = f"{account}.dkr.ecr.us-east-2.amazonaws.com/{name}-portal@"
        old, new = family + ":1", family + ":2"
        first, second = ("sha256:" + c * 64 for c in "cd")
        self.state.update(
            portals_started=True,
            image_digests={"portal": second},
            portal_hotfix={
                "stage": "deployed",
                "prior_revision": self.state["revision"],
                "original_tasks": {old: "ACTIVE"},
                "previous_digest": first,
                "digest": second,
            },
        )
        current = dict(self.before, INACTIVE=[old], ACTIVE=[new])
        images = {old: first, new: second}

        def describe(taskDefinition):
            return {
                "taskDefinition": {
                    "taskDefinitionArn": taskDefinition,
                    "status": "INACTIVE" if taskDefinition == old else "ACTIVE",
                    "containerDefinitions": [{"image": repo + images[taskDefinition]}],
                    "executionRoleArn": role + "-execution",
                    "taskRoleArn": role + "-task",
                }
            }

        self.aws.return_value.describe_task_definition.side_effect = describe
        self.assertEqual(
            managed.residual_tasks(self.aws, self.state, current),
            {old: "INACTIVE", new: "ACTIVE"},
        )
        for mismatched in (first, second):
            images[old] = images[new] = mismatched
            with self.assertRaises(ValueError):
                managed.residual_tasks(self.aws, self.state, current)
        images[old], images[new] = first, second
        self.state["portal_hotfix"]["prior_revision"] = "f" * 40
        with self.assertRaises(ValueError):
            managed.residual_tasks(self.aws, self.state, current)

    def test_changed_worker_cannot_be_started(self):
        account, name = self.aws.account, self.worker
        self.state.update(
            worker_hash=sha256(b"reviewed").hexdigest(),
            workload_key_arn="key",
            audit_bucket="audit",
        )
        values = {
            "TF_VAR_run_id": self.run_id,
            "TF_VAR_implementation": self.state["implementation"],
            "TF_VAR_revision": self.state["revision"],
            "TF_VAR_expected_account": account,
            "TF_VAR_evidence_key_arn": "key",
            "TF_VAR_audit_bucket": "audit",
            "TF_VAR_disposable": "true",
            "EXPECTED_ACCOUNT": account,
            "STATE_BUCKET": f"claims-tf-{account}-{self.run_id}",
            "STATE_KEY": f"runs/{self.run_id}/workload.tfstate",
        }
        project = {
            "arn": f"arn:aws:codebuild:us-east-2:{account}:project/{name}",
            "source": {"type": "NO_SOURCE", "buildspec": "reviewed"},
            "serviceRole": f"arn:aws:iam::{account}:role/{name}-worker",
            "environment": {
                "privilegedMode": False,
                "environmentVariables": [
                    {"name": k, "value": v} for k, v in values.items()
                ],
            },
            "concurrentBuildLimit": 1,
        }
        client = self.aws.return_value
        client.batch_get_projects.return_value = {"projects": [project]}
        ops = live.LiveOperations(self.aws, None, None, None, None, None)
        ops.verify_worker(self.state)
        project["source"]["buildspec"] = "changed"
        with self.assertRaises(ValueError):
            ops.request_cleanup_once(self.state)
        client.start_build.assert_not_called()
