import json
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import operations
from operations import Operations
from pipeline import ROOT, Terraform, checkpoint, deadline, deploy, origins, retire

NOW = datetime(2026, 12, 31, 22, 30, tzinfo=timezone.utc)
RUN = "abcdef0123456789"
ACCOUNT = "000000000000"
SHA = "a" * 40
KEY = f"arn:aws:kms:us-east-2:{ACCOUNT}:key/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


class Rehearsal(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.ops = Mock()
        self.ops.preflight.return_value = {
            "credits_ok": True,
            "baseline_ok": True,
            "quotas_ok": True,
            "permissions_ok": True,
            "clean_revision": True,
            "subnets": ["subnet-aaaaaaaa", "subnet-bbbbbbbb"],
            "pricing": {"hood": {"part_cost": 600, "labor_hours": 3}},
        }
        self.ops.timer_verified.return_value = True
        self.clock = Mock(return_value=NOW)
        self.ops.key_status.return_value = {
            "state": "PendingDeletion",
            "workload": "PendingDeletion",
        }
        self.outputs = {
            "demo_security": {
                "workload_key_arn": KEY.replace("aaaaaaaa", "bbbbbbbb"),
                "audit_bucket": f"claims-audit-{ACCOUNT}-{RUN}",
                "state_key_arn": KEY,
            },
            "workload_backend": {
                "region": "us-east-2",
                "bucket": f"claims-tf-{ACCOUNT}-{RUN}",
                "key": f"runs/{RUN}/workload.tfstate",
                "allowed_account_ids": [ACCOUNT],
                "encrypt": True,
                "use_lockfile": True,
                "kms_key_id": KEY,
            },
            "deadline": "2027-01-01T02:30:00Z",
        }
        self.ingress = {
            role: [{"endpoint": role + ".ecs.us-east-2.on.aws"}]
            for role in ("customer", "adjuster")
        }
        self.actions = []
        self.ops.publish_and_provision_credentials.return_value = {
            "portal": "sha256:" + "a" * 64,
            "runtime": "sha256:" + "b" * 64,
        }

    def exercise(self, implementation="java", fail_after=None, langfuse=False):
        with checkpoint(self.home, RUN, ACCOUNT, SHA, NOW, implementation) as (
            path,
            state,
        ):
            state["langfuse_enabled"] = langfuse
            tf = Terraform(path)
            tf.review_plan = Mock()

            def command(root, op, *args):
                if op == "show":
                    return json.dumps(
                        {"resource_changes": [{"change": {"actions": ["create"]}}]}
                    )
                if op == "apply":
                    values = json.loads((root / "run.auto.tfvars.json").read_text())
                    self.assertIs(values["langfuse_enabled"], langfuse)
                    self.actions.append(values.get("stage", "arm"))
                    self.assertEqual(values["implementation"], implementation)
                    self.assertEqual(values["expected_account"], ACCOUNT)
                    if self.actions[-1] == fail_after:
                        raise KeyboardInterrupt
                    if values.get("stage") in ("runtime", "portals", "login"):
                        self.assertEqual(
                            values["images"]["implementation"], implementation
                        )
                        self.assertEqual(values["images"]["revision"], SHA)
                    if root == tf.work:
                        self.assertTrue((root / "backend.tf.json").is_file())
                        self.assertTrue(values["disposable"])
                if op == "output":
                    outputs = (
                        self.outputs
                        if root == tf.control
                        else {
                            "runtime_id": "mock",
                            "ingress": self.ingress,
                            "pool_id": "pool",
                            "service_arns": {
                                "customer": "service-a",
                                "adjuster": "service-b",
                            },
                            "secret": "DO_NOT_PERSIST",
                        }
                    )
                    return json.dumps({k: {"value": v} for k, v in outputs.items()})

            tf.command = command
            deploy(path, state, self.ops, self.clock, tf)
            self.assertEqual(tf.review_plan.call_count, 5)
            return state

    def test_java_tracing_persists_only_opt_in(self):
        state = self.exercise(langfuse=True)
        self.assertTrue(state["langfuse_enabled"])
        self.assertNotIn("DO_NOT_PERSIST", json.dumps(state))
        self.assertEqual(
            self.actions, ["arm", "foundation", "runtime", "portals", "login"]
        )

    def test_interrupted_each_stage(self):
        base = self.home
        for stage in ("arm", "foundation", "runtime", "portals", "login"):
            with self.subTest(stage=stage):
                self.home = base / stage
                self.ops.reset_mock()
                with self.assertRaises(KeyboardInterrupt):
                    self.exercise(fail_after=stage)
                state = json.loads((self.home / RUN / "checkpoint.json").read_text())
                self.assertNotIn("DO_NOT_PERSIST", json.dumps(state))
                if stage == "arm":
                    self.assertEqual(state["phase"], "arming")
                    self.ops.request_cleanup_once.assert_not_called()
                else:
                    self.assertEqual(state["phase"], "cleanup-required")
                    self.assertEqual(state["failed_stage"], stage)
                    self.ops.request_cleanup_once.assert_called_once()
                if stage == "login":
                    self.assertEqual(state["origins"], origins(self.ingress))
                    self.assertEqual(state["runtime_id"], "mock")
                    self.assertEqual(state["pool_id"], "pool")
                with self.assertRaisesRegex(ValueError, "requires recovery"):
                    self.exercise()

    def test_explicit_temporary_session_and_plan_review(self):
        tf = Terraform(self.home)
        with patch.object(subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "authorization"):
                tf.command(tf.work, "init")
            tf.credentials = lambda: {"AWS_PROFILE": "unreviewed"}
            with self.assertRaisesRegex(ValueError, "session"):
                tf.command(tf.work, "init")
            run.assert_not_called()
            tf.credentials = Mock(
                return_value={
                    k: "test"
                    for k in (
                        "AWS_ACCESS_KEY_ID",
                        "AWS_SECRET_ACCESS_KEY",
                        "AWS_SESSION_TOKEN",
                    )
                }
            )
            run.return_value.stdout = b'{"resource_changes":[]}'
            with (
                patch.dict(
                    os.environ, {"AWS_PROFILE": "unsafe", "TF_CLI_ARGS": "-unsafe"}
                ),
                self.assertRaisesRegex(ValueError, "plan review"),
            ):
                tf.apply(tf.work, {}, lambda: None)
            self.assertEqual(tf.credentials.call_count, 3)
            for call in run.call_args_list:
                self.assertNotIn("AWS_PROFILE", call.kwargs["env"])
                self.assertNotIn("TF_CLI_ARGS", call.kwargs["env"])
                self.assertNotIn("apply", call.args[0])
                self.assertEqual(call.kwargs["env"]["AWS_SESSION_TOKEN"], "test")

    def test_complete(self):
        self.assertEqual(self.exercise()["phase"], "ready")
        self.assertEqual(
            self.actions, ["arm", "foundation", "runtime", "portals", "login"]
        )
        self.assertEqual(self.ops.verify_login.call_args.args[0], origins(self.ingress))
        self.ops.request_cleanup_once.assert_not_called()
        self.assertEqual(
            (self.home / RUN / "checkpoint.json").stat().st_mode & 0o777, 0o600
        )

    def test_python_and_reject_mixed_revision(self):
        state = self.exercise("python")
        self.assertEqual(state["implementation"], "python")
        with (
            self.assertRaises(ValueError),
            checkpoint(self.home, RUN, ACCOUNT, SHA, NOW, "java"),
        ):
            pass
        with (
            self.assertRaises(ValueError),
            checkpoint(self.home, RUN, ACCOUNT, SHA, NOW, "ruby"),
        ):
            pass

    def test_reject_duplicate_digest(self):
        self.ops.publish_and_provision_credentials.return_value["portal"] = (
            "sha256:" + "b" * 64
        )
        with self.assertRaisesRegex(ValueError, "image pair"):
            self.exercise()
        self.assertEqual(self.actions, ["arm", "foundation"])

    def test_tracing_secret_uses_separate_guarded_write(self):
        aws = Mock(account=ACCOUNT)
        guard, services = Mock(), Mock()
        payload = (
            "LANGFUSE_TRACING_ENVIRONMENT=aws\n"
            "LANGFUSE_BASE_URL=https://us.cloud.langfuse.com\n"
            "LANGFUSE_PROJECT_ID=test\nLANGFUSE_SECRET_KEY=" + "sk-" + "lf-synthetic"
        )
        op = Operations(
            aws,
            services,
            self.ops.preflight,
            "model",
            {"customer": "one", "adjuster": "two"},
            Mock(),
            tracing=payload,
        )
        state = dict(
            account=ACCOUNT,
            region="us-east-2",
            run_id=RUN,
            revision=SHA,
            implementation="java",
            langfuse_enabled=True,
        )
        with self.assertRaisesRegex(ValueError, "Tracing selection"):
            op.preflight(dict(state, implementation="python"))
        with self.assertRaisesRegex(ValueError, "Tracing selection"):
            op.preflight(dict(state, langfuse_enabled=False))
        (self.home / "shared/data/seed").mkdir(parents=True)
        (self.home / "shared/data/seed/parts_pricing.json").write_text('{"hood":1}')
        with patch.object(operations, "ROOT", self.home):
            op.preflight(state)
        prefix = f"arn:aws:secretsmanager:us-east-2:{ACCOUNT}:secret:claims-demo/{RUN}/"
        output = dict(
            model_secret=prefix + "mistral-AbCdEf",
            langfuse_secret=prefix + "langfuse-AbCdEf",
            pool_id="pool",
            login_domain="domain",
            cluster_arn="cluster",
            client_ids={},
            repositories={},
        )
        services.publish.return_value = {
            f"claims-demo-{RUN}-{role}": role for role in ("runtime", "portal")
        }
        op.publish_and_provision_credentials(output, guard)
        self.assertEqual(aws.return_value.put_secret_value.call_count, 2)
        aws.return_value.put_secret_value.assert_called_with(
            SecretId=output["langfuse_secret"], SecretString=payload
        )
        self.assertNotIn("lf-synthetic", json.dumps(state))
        with self.assertRaisesRegex(ValueError, "Unsafe tracing"):
            op.publish_and_provision_credentials(
                dict(output, langfuse_secret=output["model_secret"]), guard
            )
        services.publish.assert_called_once()

    def test_interstage_operations(self):
        aws = Mock(account=ACCOUNT)
        services = Mock()
        key = "fixture-only"
        op = Operations(
            aws,
            services,
            self.ops.preflight,
            key,
            {"customer": "one", "adjuster": "two"},
            Mock(),
        )
        (self.home / "shared/data/seed").mkdir(parents=True)
        (self.home / "shared/data/seed/parts_pricing.json").write_text(
            '{"hood":{"part_cost":600,"labor_hours":3}}'
        )
        with patch.object(operations, "ROOT", self.home):
            config = op.preflight(
                {
                    "account": ACCOUNT,
                    "region": "us-east-2",
                    "run_id": RUN,
                    "revision": SHA,
                    "implementation": "python",
                }
            )
        self.assertIn("hood", config["pricing"])
        secret = f"arn:aws:secretsmanager:us-east-2:{ACCOUNT}:secret:claims-demo/{RUN}/mistral-AbCdEf"
        output = {
            "pool_id": "pool",
            "login_domain": "domain",
            "cluster_arn": "cluster",
            "model_secret": secret,
            "client_ids": {"adjuster": "one", "customer": "two"},
            "repositories": {"portal": "one", "runtime": "two"},
            "service_arns": {"adjuster": "service1", "customer": "service2"},
        }
        services.publish.return_value = {
            f"claims-demo-{RUN}-{role}": digest
            for role, digest in self.ops.publish_and_provision_credentials.return_value.items()
        }
        op.publish_and_provision_credentials(output, Mock())
        self.assertEqual(services.build.call_args.kwargs["implementation"], "python")
        aws.return_value.put_secret_value.assert_called_once_with(
            SecretId=secret, SecretString=key
        )
        services.cognito.assert_called_once()
        services.publish.assert_called_once()
        aws.return_value.get_agent_runtime.return_value = {"status": "READY"}
        op.verify_runtime(f"claims_{RUN}-Demo")
        aws.return_value.put_retention_policy.assert_called_once()
        op.verify_login(origins(self.ingress), output)
        services.health.assert_called_once()
        with self.assertRaises(ValueError):
            op.publish_and_provision_credentials(
                dict(output, model_secret="wrong"), Mock()
            )

    def test_busy_and_wrong_target(self):
        with (
            checkpoint(self.home, RUN, ACCOUNT, SHA, NOW, "java"),
            self.assertRaises(BlockingIOError),
            checkpoint(self.home, RUN, ACCOUNT, SHA, NOW, "java"),
        ):
            pass
        with (
            self.assertRaises(ValueError),
            checkpoint(self.home, RUN, ACCOUNT, "b" * 40, NOW, "java"),
        ):
            pass

    def test_no_extension(self):
        self.exercise()
        with checkpoint(
            self.home, RUN, ACCOUNT, SHA, NOW + timedelta(hours=2), "java"
        ) as (
            _,
            state,
        ):
            self.assertEqual(deadline(state), NOW + timedelta(hours=4))
        with self.assertRaises(ValueError):
            self.exercise()

    def test_credits(self):
        self.ops.preflight.return_value["credits_ok"] = False
        with self.assertRaises(ValueError):
            self.exercise()
        self.assertFalse(self.actions)

    def test_foreign_bucket(self):
        self.outputs["demo_security"]["audit_bucket"] = "unrelated"
        with self.assertRaisesRegex(ValueError, "Wrong audit"):
            self.exercise()
        self.assertEqual(self.actions, ["arm"])

    def test_reused_key(self):
        self.outputs["demo_security"]["workload_key_arn"] = KEY
        with self.assertRaisesRegex(ValueError, "KMS"):
            self.exercise()

    def test_key_status(self):
        aws = Mock(account=ACCOUNT)
        ops = Operations(aws, Mock(), Mock(), None, {}, Mock())
        state = {"account": ACCOUNT, **self.outputs["demo_security"]}
        kms = aws.return_value
        kms.exceptions.NotFoundException = KeyError
        kms.describe_key.side_effect = [
            {"KeyMetadata": {"Arn": KEY, "KeyState": "PendingDeletion"}},
            KeyError(),
        ]
        self.assertEqual(
            ops.key_status(state), {"state": "PendingDeletion", "workload": "Deleted"}
        )
        kms.describe_key.side_effect = [
            {"KeyMetadata": {"Arn": KEY, "KeyState": "Enabled"}}
        ]
        with self.assertRaisesRegex(ValueError, "deletion"):
            ops.key_status(state)
        kms.describe_key.side_effect = PermissionError
        with self.assertRaises(PermissionError):
            ops.key_status(state)

    def test_timer_missing(self):
        self.ops.timer_verified.return_value = False
        with self.assertRaises(ValueError):
            self.exercise()
        self.assertEqual(self.actions, ["arm"])

    def test_owner_check_precedes_backend_init(self):
        import live
        from pipeline import backend, private_json

        state = {
            "account": ACCOUNT,
            "run_id": RUN,
            "started_at": "2026-12-31T22:30:00Z",
            "state_key_arn": KEY,
        }
        aws = Mock(account=ACCOUNT)
        tf = live.ReviewedTerraform(self.home, state, aws)
        cfg = backend(state, self.outputs)
        private_json(tf.work / "backend.tf.json", cfg)
        with patch.object(Terraform, "command") as execute:
            head = aws.return_value.head_bucket
            head.side_effect = PermissionError
            with self.assertRaises(PermissionError):
                tf.command(tf.work, "init")
            head.assert_called_once_with(
                Bucket=f"claims-tf-{ACCOUNT}-{RUN}", ExpectedBucketOwner=ACCOUNT
            )
            execute.assert_not_called()
            head.side_effect = None
            tf.command(tf.work, "init")
            execute.assert_called_once()
            cfg["terraform"]["backend"]["s3"]["expected_bucket_owner"] = ACCOUNT
            private_json(tf.work / "backend.tf.json", cfg)
            with self.assertRaisesRegex(ValueError, "Unsafe backend"):
                tf.command(tf.work, "init")
            execute.assert_called_once()

    def test_lock_disabled(self):
        self.outputs["workload_backend"]["use_lockfile"] = False
        with self.assertRaises(ValueError):
            self.exercise()
        self.assertEqual(self.actions, ["arm"])

    def test_expiry_during_images(self):
        def delayed(*args):
            self.clock.return_value = NOW + timedelta(hours=4)

        self.ops.publish_and_provision_credentials.side_effect = delayed
        with self.assertRaises(ValueError):
            self.exercise()
        self.assertEqual(self.actions, ["arm", "foundation"])
        self.ops.request_cleanup_once.assert_called_once()

    def test_bad_callback(self):
        self.ingress["customer"] = [{"endpoint": "example.invalid"}]
        with self.assertRaises(ValueError):
            self.exercise()
        self.assertNotIn("login", self.actions)
        self.ops.request_cleanup_once.assert_called_once()

    def test_no_replacement(self):
        tf = Terraform(self.home)
        tf.command = Mock(
            side_effect=[
                b"",
                b"",
                b'{"resource_changes":[{"change":{"actions":["delete","create"]}}]}',
            ]
        )
        with self.assertRaises(ValueError):
            tf.apply(tf.control, {}, lambda: None)
        self.assertEqual(tf.command.call_count, 3)

    def test_timer_target_and_duplicate_cleanup(self):
        aws = Mock(account=ACCOUNT)
        op = Operations(aws, Mock(), Mock(), None, {}, Mock())
        op.run = RUN
        state = {"account": ACCOUNT, "run_id": RUN}
        timer = {
            "State": "ENABLED",
            "ScheduleExpression": "at(2027-01-01T02:30:00)",
            "ScheduleExpressionTimezone": "UTC",
            "FlexibleTimeWindow": {"Mode": "OFF"},
            "Target": {
                "Arn": "arn:aws:scheduler:::aws-sdk:codebuild:startBuild",
                "RoleArn": f"arn:aws:iam::{ACCOUNT}:role/claims-tf-{RUN}-timer",
                "Input": json.dumps({"ProjectName": "claims-tf-" + RUN}),
            },
        }
        client = aws.return_value
        client.get_schedule.return_value = timer
        self.assertTrue(op.timer_verified(state, NOW + timedelta(hours=4)))
        timer["Target"]["Input"] = "{}"
        self.assertFalse(op.timer_verified(state, NOW + timedelta(hours=4)))
        client.list_builds_for_project.return_value = {"ids": ["active"]}
        client.batch_get_builds.return_value = {
            "builds": [
                {
                    "id": "active",
                    "projectName": "claims-tf-" + RUN,
                    "buildStatus": "IN_PROGRESS",
                }
            ]
        }
        self.assertEqual(op.request_cleanup_once(state), "active")
        client.start_build.assert_not_called()
        failure = client.batch_get_builds.return_value["builds"][0]
        failure["buildStatus"] = "FAILED"
        client.start_build.return_value = {"build": {"id": "retry"}}
        self.assertEqual(op.request_cleanup_once(state), "retry")
        first_token = client.start_build.call_args.kwargs["idempotencyToken"]
        self.assertEqual(op.request_cleanup_once(state), "retry")
        self.assertEqual(
            client.start_build.call_args.kwargs["idempotencyToken"], first_token
        )
        client.list_builds_for_project.return_value = {"ids": ["retry"]}
        failure["id"] = "retry"
        op.request_cleanup_once(state)
        self.assertNotEqual(
            client.start_build.call_args.kwargs["idempotencyToken"], first_token
        )
        failure["projectName"] = "foreign"
        with self.assertRaisesRegex(ValueError, "Wrong worker"):
            op.request_cleanup_once(state)

    def test_active_lock_or_foreign_key_blocks_retirement(self):
        aws = Mock(account=ACCOUNT)
        op = Operations(aws, Mock(), Mock(), None, {}, Mock())
        s3 = aws.return_value
        for key in ("other", f"runs/{RUN}/workload.tfstate.tflock"):
            s3.get_paginator.return_value.paginate.return_value = [
                {"Versions": [{"Key": key, "Size": 1, "IsLatest": True}]}
            ]
            with self.assertRaises(ValueError):
                op.drain_state_versions(
                    {
                        "account": ACCOUNT,
                        "run_id": RUN,
                        "audit_bucket": f"claims-audit-{ACCOUNT}-{RUN}",
                    }
                )
        s3.delete_objects.assert_not_called()

    def test_audit_and_state_versions(self):
        aws = Mock(account=ACCOUNT)
        op = Operations(aws, Mock(), Mock(), None, {}, Mock())
        s3 = aws.return_value
        state = {
            "account": ACCOUNT,
            "run_id": RUN,
            "audit_bucket": f"claims-audit-{ACCOUNT}-{RUN}",
        }
        recovery = {
            "Versions": [{"Key": f"runs/{RUN}/workload.tfstate", "VersionId": "old"}]
        }
        audit = {
            "DeleteMarkers": [
                {"Key": f"claims/{RUN}/evidence/test", "VersionId": "marker"}
            ]
        }
        s3.get_paginator.return_value.paginate.side_effect = [
            [recovery],
            [recovery],
            [recovery],
            [audit],
        ]
        with self.assertRaisesRegex(ValueError, "Unexpected audit"):
            op.drain_state_versions(state)
        s3.delete_objects.assert_not_called()
        s3.delete_objects.return_value = {}
        op.drain_state_versions(state)
        self.assertEqual(s3.delete_objects.call_count, 2)
        self.assertEqual(
            s3.delete_objects.call_args.kwargs["Bucket"], state["audit_bucket"]
        )
        self.assertEqual(
            s3.delete_objects.call_args.kwargs["Delete"]["Objects"],
            audit["DeleteMarkers"],
        )

    def test_retry_drain_after_interrupt(self):
        state = self.exercise()
        tf = Mock()
        tf.command.return_value = b""
        self.ops.worker_finished.return_value = True
        self.ops.inventory_matches.return_value = True
        self.ops.drain_state_versions.side_effect = [KeyboardInterrupt(), None]
        with self.assertRaises(KeyboardInterrupt):
            retire(self.home / RUN, state, self.ops, tf)
        checkpoint = json.loads((self.home / RUN / "checkpoint.json").read_text())
        self.assertEqual(checkpoint["phase"], "retiring")
        tf.command.reset_mock()
        retire(self.home / RUN, checkpoint, self.ops, tf)
        self.assertTrue(
            all(call.args[0] == tf.control for call in tf.command.call_args_list)
        )
        self.assertEqual(self.ops.drain_state_versions.call_count, 2)

    def test_wrong_engine_cannot_retire(self):
        state = self.exercise()
        tf = Mock()
        with self.assertRaisesRegex(ValueError, "Unverified"):
            retire(self.home / RUN, dict(state, infra="cloudformation"), self.ops, tf)
        tf.command.assert_not_called()

    def test_final_cleanup(self):
        state = self.exercise()
        tf = Mock()
        tf.command.return_value = b""
        self.ops.worker_finished.return_value = False
        with self.assertRaises(ValueError):
            retire(self.home / RUN, state, self.ops, tf)
        tf.command.assert_not_called()
        self.ops.worker_finished.return_value = True
        self.ops.inventory_matches.return_value = True
        for _ in range(2):
            retire(self.home / RUN, state, self.ops, tf)
        self.assertEqual(state["phase"], "pending-keys")
        self.ops.key_status.return_value = {"state": "Deleted", "workload": "Deleted"}
        retire(self.home / RUN, state, self.ops, tf)
        self.assertEqual(state["phase"], "retired")
        self.ops.drain_state_versions.assert_called_once()
        self.assertEqual(
            sum(c.args[1] == "destroy" for c in tf.command.call_args_list), 3
        )

    def test_worker_twice(self):
        # Use the real Terraform binary with built-in terraform_data and local
        # state only. Simulate identity, remote state HEAD and binary delivery.
        (self.home / "main.tf").write_text(
            'resource "terraform_data" "fixture" { input = "synthetic" }'
        )
        env = {
            "PATH": str(self.home) + ":" + os.environ["PATH"],
            "HOME": str(self.home),
            "CHECKPOINT_DISABLE": "1",
            "AWS_REGION": "us-east-2",
            "TF_VAR_run_id": RUN,
            "EXPECTED_ACCOUNT": ACCOUNT,
            "STATE_BUCKET": f"claims-tf-{ACCOUNT}-{RUN}",
            "STATE_KEY": f"runs/{RUN}/workload.tfstate",
        }
        import shutil

        binary = shutil.which("terraform")
        for args in (["init"], ["apply", "-auto-approve"]):
            subprocess.run(
                [binary, *args], cwd=self.home, env=env, check=True, capture_output=True
            )
        (self.home / "terraform").symlink_to(binary)
        for name, script in {
            "aws": 'if [ "$1" = sts ]; then echo 000000000000; else test "$1" = s3api; fi',
            "curl": "exit 0",
            "sha256sum": "cat >/dev/null",
            "unzip": "exit 0",
        }.items():
            path = self.home / name
            path.write_text("#!/bin/sh\n" + script + "\n")
            path.chmod(0o700)

        def worker(e):
            return subprocess.run(
                ["bash", ROOT / "control/destroy.sh"],
                env=e,
                check=False,
                cwd=self.home,
                capture_output=True,
            )

        self.assertNotEqual(worker(dict(env, STATE_KEY="wrong")).returncode, 0)
        self.assertEqual(
            json.loads((self.home / "terraform.tfstate").read_text())["resources"][0][
                "type"
            ],
            "terraform_data",
        )
        for _ in range(2):
            result = worker(env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                json.loads((self.home / "terraform.tfstate").read_text())["resources"],
                [],
            )
