"""Boundary checks that never import a working AWS client or use a CLI profile."""

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import live
import live_inventory
from pipeline import private_json


def sample():
    return {
        "run_id": "a" * 16,
        "account": "0" * 12,
        "implementation": "python",
        "revision": "b" * 40,
    }


def state():
    return dict(
        live.identity(**sample()), started_at="2025-01-01T01:02:03Z", phase="arming"
    )


def baseline():
    return {
        k: []
        for k in (
            "kms",
            "role",
            "s3",
            "cluster",
            "table",
            "build",
            "schedule",
            "all-logs",
            "ecr",
            "identity",
            "ACTIVE",
        )
    }


class LiveAdapter(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.root = Path(home.name).resolve()
        self.state = state()
        self.folder = self.root / self.state["run_id"]
        self.folder.mkdir(mode=0o700)
        self.checkpoint = self.folder / "checkpoint.json"
        private_json(self.checkpoint, self.state)

    def test_denies_unapproved_calls_and_unsafe_targets(self):
        inv = Mock()
        with patch.dict(sys.modules, {"inventory": inv}):
            for action in (
                "deploy",
                "preflight",
                "destroy",
                "verify-cleanup",
                "unknown",
            ):
                with self.assertRaises(ValueError):
                    live.run(action, **sample(), directory=self.root)
            for key, value in (
                ("implementation", "java"),
                ("region", "wrong"),
                ("infra", "cloudformation"),
                ("account", "1" * 12),
                ("revision", "d" * 40),
                ("run_id", "wrong"),
            ):
                private_json(self.checkpoint, dict(self.state, **{key: value}))
                with self.assertRaises(ValueError):
                    live.run("destroy", **sample(), approved=True, directory=self.root)
            inv.AWS.assert_not_called()

    def test_status_is_offline_and_sanitized(self):
        result = live.run("status", **sample(), directory=self.root)
        self.assertEqual(result["deadline"], "2025-01-01T05:02:03+00:00")
        self.assertFalse(
            {"account", "operator", "revision", "baseline"}.intersection(result)
        )
        self.checkpoint.chmod(0o644)
        with self.assertRaises(ValueError):
            live.run("status", **sample(), directory=self.root)

    def test_refreshable_credentials_only(self):
        aws = Mock()
        token = (
            aws.session.get_credentials.return_value.get_frozen_credentials.return_value
        )
        token.token = None
        with self.assertRaises(ValueError):
            live.credentials(aws)
        token.token = "temporary"
        self.assertEqual(live.credentials(aws)["AWS_SESSION_TOKEN"], "temporary")
        self.assertEqual(
            aws.session.get_credentials.return_value.get_frozen_credentials.call_count,
            2,
        )

    def test_no_real_reads_in_preflight_test(self):
        checks, inv, services = Mock(), Mock(), Mock()
        aws = inv.AWS.return_value
        aws.account = self.state["account"]
        services.budget.return_value = ("3", live.utcnow())
        services.public_subnets.return_value = ["a", "b", "c"]
        modules = {"inventory": inv, "account_check": checks, "preflight": services}
        with (
            patch.dict(sys.modules, modules),
            patch.object(live, "check_revision"),
            patch.object(live_inventory, "snapshot", return_value=baseline()),
            patch.object(live_inventory, "domain_absent", return_value=True),
            patch.object(live.shutil, "which", return_value=True),
            patch.object(
                live.subprocess,
                "check_output",
                return_value=b'{"terraform_version":"1.17.3"}',
            ),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            for impl in ("python", "java"):
                args = dict(sample(), implementation=impl)
                self.assertEqual(
                    live.run("preflight", **args, approved=True)["phase"], "preflight"
                )
                checks.mistral.assert_called_with(None, None, impl)
            self.assertTrue(services.permissions.call_args.kwargs["terraform"])
            aws.session.events.register.assert_called_with(
                "before-call.*.*", checks.protect
            )
            services.budget.side_effect = ValueError("expired")
            with self.assertRaises(ValueError):
                live.run("preflight", **args, approved=True)
            self.assertEqual(services.capacity.call_count, 2)

    def test_review_before_apply(self):
        tf = object.__new__(live.ReviewedTerraform)
        tf.work = self.root / "workload"
        tf.folder, tf.state, tf.control = self.folder, self.state, self.root
        variables = {name: {"value": value} for name, value in sample().items()}
        variables["expected_account"] = variables.pop("account")
        variables["langfuse_enabled"] = {"value": False}
        change = {"address": "aws_kms_key.demo", "change": {"actions": ["create"]}}
        plan = {"variables": variables, "resource_changes": [change]}
        with (
            patch.object(live, "confirm") as prompt,
            patch.object(live, "check_revision"),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            variables["implementation"]["value"] = "java"
            with self.assertRaises(ValueError):
                tf.review_plan(self.root, plan)
            prompt.assert_not_called()
            variables["implementation"]["value"] = "python"
            variables["langfuse_enabled"]["value"] = True
            with self.assertRaisesRegex(ValueError, "tracing"):
                tf.review_plan(self.root, plan)
            prompt.assert_not_called()
            variables["langfuse_enabled"]["value"] = False
            tf.review_plan(self.root, plan)
            self.assertTrue(self.state["arming_started"])
            change["change"]["actions"] = ["delete"]
            with self.assertRaises(ValueError):
                tf.review_plan(self.root, plan)
            prompt.assert_called_once()

    def test_verifier_requires_exact_baseline(self):
        before = baseline()
        before["table"] = ["keep"]
        self.state.update(baseline=before, key_status={"state": "PendingDeletion"})
        key = "arn:aws:kms:us-east-2:" + self.state["account"] + ":key/example"
        self.state["state_key_arn"] = key
        current = dict(before, kms=[key], **live_inventory.controls(self.state))
        self.assertFalse(
            live_inventory.differences(self.state, current, final=False, linked=[])
        )
        current = dict(
            before, kms=[key], identity=["other"], table=[], role=["unknown"]
        )
        self.assertEqual(
            live_inventory.differences(self.state, current, final=True, linked=[]),
            ["identity", "role", "table"],
        )
        current = dict(before, kms=[key])
        self.assertFalse(
            live_inventory.differences(self.state, current, final=True, linked=[])
        )
        self.state["key_status"]["state"] = "Deleted"
        self.assertEqual(
            live_inventory.differences(self.state, current, final=True, linked=[]),
            ["kms"],
        )

    def test_only_verified_dynamodb_service_key_is_retained(self):
        aws = Mock(account=sample()["account"])
        arn = f"arn:aws:kms:us-east-2:{aws.account}:key/managed"
        original = baseline()
        self.state.update(foundation_started=True, baseline=original)
        current = dict(original, kms=[arn])
        info = {"Arn": arn, "KeyManager": "AWS", "KeyId": "managed"}
        alias = {"AliasName": "alias/aws/dynamodb", "TargetKeyId": "managed"}
        aws.return_value.describe_key.return_value = {"KeyMetadata": info}
        aws.return_value.list_aliases.return_value = {"Aliases": [alias]}
        with (
            patch.object(live_inventory, "verified_linked_roles", return_value=[]),
            patch.object(live_inventory, "domain_absent", return_value=True),
        ):

            def verify():
                return live_inventory.matches(
                    aws, self.state, final=True, current=current
                )

            self.assertTrue(verify())
            self.assertEqual(self.state["retained_aws_managed_keys"], [arn])
            self.assertEqual(original, baseline())
            self.assertEqual(current["kms"], [arn])
            info["KeyManager"] = "CUSTOMER"
            self.assertFalse(verify())
            info["KeyManager"] = "AWS"
            alias["AliasName"] = "alias/aws/other"
            self.assertFalse(verify())

    def test_preexisting_run_blocks_creation(self):
        before = baseline()
        live_inventory.baseline_ready(self.state, before)
        before["build"].append("claims-tf-older")
        with self.assertRaises(ValueError):
            live_inventory.baseline_ready(self.state, before)
