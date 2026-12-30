"""Operator-approved Terraform adapter. Importing this module never starts a session."""

import getpass
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

import live_inventory
import pipeline
from operations import REGION, Operations
from pipeline import deadline, private_json, require

REPO = Path(__file__).resolve().parents[3]
RUNS = REPO / ".local/terraform-runs"
# Service mutations beyond the common non-stack permissions, including
# state encryption, ECR publication and cleanup of disposable versions.
EXTRA = {
    "kms": "CreateKey GetKeyPolicy DescribeKey ListKeys ListResourceTags TagResource PutKeyPolicy EnableKeyRotation GetKeyRotationStatus ScheduleKeyDeletion CreateGrant DescribeCustomKeyStores ListGrants RevokeGrant GenerateDataKey Decrypt Encrypt",
    "s3": "GetObject ListBucket GetBucketLocation PutBucketPolicy DeleteBucketPolicy PutBucketLogging GetBucketLogging GetBucketPolicy GetBucketVersioning GetBucketPublicAccessBlock GetBucketOwnershipControls GetEncryptionConfiguration",
    "cognito-idp": "AdminCreateUser AdminGetUser AdminListGroupsForUser AdminSetUserPassword AdminAddUserToGroup CreateGroup GetGroup DeleteGroup UpdateUserPoolClient DescribeUserPoolClient DescribeUserPoolDomain AdminRemoveUserFromGroup AdminDeleteUser",
    "ecr": "GetAuthorizationToken InitiateLayerUpload UploadLayerPart CompleteLayerUpload BatchCheckLayerAvailability DescribeImageScanFindings",
    "bedrock-agentcore": "ListAgentRuntimes ListWorkloadIdentities",
    "codebuild": "ListBuildsForProject BatchGetBuilds",
    "ecs": "UpdateExpressGatewayService DescribeExpressGatewayService TagResource UntagResource",
    "elasticloadbalancing": "AddTags",
    "ec2": "CreateTags",
    "dynamodb": "DescribeTable DeleteItem UpdateContinuousBackups",
    "secretsmanager": "PutSecretValue DescribeSecret",
}


def utcnow():
    return datetime.now(UTC)


def credentials(aws):
    # Resolve again for each command. The CLI profile can rotate its short
    # session while the operator builds images or reviews the next plan.
    creds = aws.session.get_credentials().get_frozen_credentials()
    secret = creds.secret_key
    require(
        creds.access_key and creds.secret_key and creds.token,
        "Temporary session expired",
    )
    return {
        "AWS_ACCESS_KEY_ID": creds.access_key,
        "AWS_SECRET_ACCESS_KEY": secret,
        "AWS_SESSION_TOKEN": creds.token,
    }


def confirm(phrase):
    require(
        sys.stdin.isatty() and input(f"Type {phrase} to continue: ") == phrase,
        "Operator approval required",
    )


def secrets(app, users, implementation):
    from dotenv import dotenv_values

    env = dotenv_values(app / ".env", interpolate=False)
    key = (os.getenv("MISTRAL_API_KEY") or env.get("MISTRAL_API_KEY") or "").strip()
    model = (
        os.getenv("MISTRAL_MODEL") or env.get("MISTRAL_MODEL") or "mistral-small-latest"
    )
    require(
        key
        and (
            model == "mistral-small-latest"
            or (implementation == "java" and model == "mistral-medium-latest")
        ),
        "Check model configuration",
    )
    passwords = {
        k: getpass.getpass(f"Private demo password for {user}: ")
        for k, user in users.items()
    }
    require(
        len(set(passwords.values())) == 2
        and all(
            12 <= len(p) <= 256
            and not re.search(r"\s", p)
            and all(
                re.search(pattern, p)
                for pattern in ("[a-z]", "[A-Z]", "[0-9]", r"[^\w\s]")
            )
            for p in passwords.values()
        ),
        "Choose distinct, mixed-case passwords with numbers and symbols",
    )
    return key, passwords


def check_revision(revision):
    def git(*args):
        return subprocess.check_output(
            ["git", *args], cwd=REPO, stderr=subprocess.PIPE
        ).strip()

    require(
        git("rev-parse", "HEAD").decode() == revision
        and not git("status", "--porcelain"),
        "Use the reviewed revision and a clean checkout",
    )


def review(aws, state):
    import account_check
    import inventory
    import preflight

    check_revision(state["revision"])
    require(
        aws.account == state["account"] and state["region"] == REGION,
        "Wrong AWS target",
    )
    amount, expiry = preflight.budget(aws, deadline(state), minimum=2)
    print(
        f"Active Free Plan. Credits USD {amount}, expires {expiry.isoformat()}. "
        "Four hours including provisioning. Charges and Mistral usage are possible."
    )
    before = live_inventory.snapshot(aws)
    live_inventory.baseline_ready(state, before)
    require(live_inventory.domain_absent(aws, state["run_id"]), "Login domain in use")
    preflight.capacity(aws, before)
    subnets = preflight.public_subnets(aws)[:2]
    require(len(set(subnets)) == 2, "Missing public subnets")
    preflight.permissions(
        aws,
        terraform=True,
        extra=tuple(
            f"{service}:{action}"
            for service, actions in EXTRA.items()
            for action in actions.split()
        ),
    )
    account_check.docker()
    for tool in ["trivy", "terraform"] + (
        ["mvn"] if state["implementation"] == "java" else []
    ):
        require(shutil.which(tool), f"Missing {tool}")
    result = subprocess.check_output(
        ["terraform", "version", "-json"],
        cwd=REPO,
        env={"CHECKPOINT_DISABLE": "1", "PATH": os.environ["PATH"]},
    )
    require(json.loads(result)["terraform_version"] == "1.17.3", "Use Terraform 1.17.3")
    account_check.mistral(None, None, state["implementation"])
    state.update(baseline=before, operator=inventory.operator(aws))
    return {
        "credits_ok": True,
        "baseline_ok": True,
        "quotas_ok": True,
        "permissions_ok": True,
        "clean_revision": True,
        "subnets": subnets,
    }


class ReviewedTerraform(pipeline.Terraform):
    def __init__(self, folder, state, aws):
        super().__init__(folder)
        self.folder, self.state = folder, state
        self.aws = aws
        self.credentials = lambda: credentials(aws)

    def command(self, root, *args):
        if root == self.work and args[0] == "init":
            # Terraform's S3 backend has no expected_bucket_owner argument.
            # Bind the exact backend and verify ownership before accessing state.
            state = self.state
            config = json.loads((root / "backend.tf.json").read_text())
            checked = pipeline.backend(
                state,
                {
                    "workload_backend": config["terraform"]["backend"]["s3"],
                    "deadline": pipeline.deadline(state).isoformat(),
                },
            )
            require(
                config == checked and self.aws.account == state["account"],
                "Wrong state target",
            )
            self.aws("s3").head_bucket(
                Bucket=checked["terraform"]["backend"]["s3"]["bucket"],
                ExpectedBucketOwner=state["account"],
            )
        return super().command(root, *args)

    def apply(self, root, values, guard):
        result = super().apply(root, values, guard)
        if root == self.control:
            snapshot = json.loads((root / "terraform.tfstate").read_text())
            (spec,) = [
                item["attributes"]["source"][0]["buildspec"]
                for resource in snapshot["resources"]
                if resource["type"] == "aws_codebuild_project"
                for item in resource["instances"]
            ]
            self.state.update(
                control_lineage=snapshot["lineage"],
                worker_hash=sha256(spec.encode()).hexdigest(),
            )
            private_json(self.folder / "checkpoint.json", self.state)
        return result

    def review_plan(self, root, plan):
        state = self.state
        stage = state["phase"]
        require(
            root == (self.control if stage == "arming" else self.work), "Wrong root"
        )
        variables = plan["variables"]
        for name in ("run_id", "revision", "implementation"):
            require(variables[name]["value"] == state[name], "Plan identity mismatch")
        require(
            variables["expected_account"]["value"] == state["account"],
            "Unexpected account",
        )
        require(
            variables["langfuse_enabled"]["value"]
            is state.get("langfuse_enabled", False),
            "Unreviewed tracing selection",
        )
        if root == self.work:
            require(variables["stage"]["value"] == stage, "Wrong workload stage")
        if stage in ("runtime", "portals", "login"):
            expected_images = {
                **state["image_digests"],
                "revision": state["revision"],
                "implementation": state["implementation"],
            }
            require(
                variables["images"]["value"] == expected_images,
                "Unreviewed image digests",
            )
        changes = [
            c for c in plan["resource_changes"] if c["change"]["actions"] != ["no-op"]
        ]
        require(changes, "No proposed changes")
        print(
            f"Review {stage} for {state['implementation']} in {REGION}. "
            "Inspect stage.tfplan in the private run directory before approval."
        )
        for change in changes:
            actions = change["change"]["actions"]
            require(
                actions in (["create"], ["read"], ["update"]), "Unexpected plan action"
            )
            print(change["address"], actions[0])
        confirm(f"apply {stage} {state['run_id']}")
        check_revision(state["revision"])
        state[stage + "_started"] = True
        private_json(self.folder / "checkpoint.json", state)


class LiveOperations(Operations):
    """Validate both the target and the worker's pinned inputs before use."""

    def verify_worker(self, state):
        run, account = state["run_id"], self.aws.account
        name = "claims-tf-" + run
        (project,) = self.aws("codebuild").batch_get_projects(names=[name])["projects"]
        env = project["environment"]
        values = {v["name"]: v["value"] for v in env["environmentVariables"]}
        require(
            project["arn"] == f"arn:aws:codebuild:{REGION}:{account}:project/{name}"
            and project["serviceRole"] == f"arn:aws:iam::{account}:role/{name}-worker"
            and project["source"]["type"] == "NO_SOURCE"
            and sha256(project["source"]["buildspec"].encode()).hexdigest()
            == state["worker_hash"]
            and not env["privilegedMode"]
            and project["concurrentBuildLimit"] == 1
            and len(values) == len(env["environmentVariables"])
            and values
            == {
                **(
                    {"TF_VAR_langfuse_enabled": "true"}
                    if state.get("langfuse_enabled")
                    else {}
                ),
                "TF_VAR_run_id": run,
                "TF_VAR_implementation": state["implementation"],
                "TF_VAR_revision": state["revision"],
                "TF_VAR_expected_account": account,
                "TF_VAR_evidence_key_arn": state["workload_key_arn"],
                "TF_VAR_audit_bucket": state["audit_bucket"],
                "TF_VAR_disposable": "true",
                "EXPECTED_ACCOUNT": account,
                "STATE_BUCKET": f"claims-tf-{account}-{run}",
                "STATE_KEY": f"runs/{run}/workload.tfstate",
            },
            "Cleanup worker does not match this run",
        )

    def timer_verified(self, state, expires):
        self.verify_worker(state)
        return super().timer_verified(state, expires)

    def request_cleanup_once(self, state):
        self.verify_worker(state)
        return super().request_cleanup_once(state)


def status(state):
    return {
        "infra": "terraform",
        "run_id": state["run_id"],
        "implementation": state["implementation"],
        "phase": state["phase"],
        "started_at": state["started_at"],
        "deadline": deadline(state).isoformat(),
        "pending_keys": sum(
            v == "PendingDeletion" for v in state.get("key_status", {}).values()
        ),
        "pending_categories": state.get("pending_categories", []),
        "retained_service_linked_roles": state.get("retained_service_linked_roles", []),
    }


def identity(account, implementation, revision, run_id):
    require(
        implementation in ("python", "java")
        and re.fullmatch("[0-9]{12}", account)
        and re.fullmatch("[0-9a-f]{40}", revision)
        and re.fullmatch("[0-9a-f]{16}", run_id),
        "Invalid Terraform run identity",
    )
    return {
        "account": account,
        "implementation": implementation,
        "revision": revision,
        "run_id": run_id,
        "region": REGION,
        "infra": "terraform",
    }


def read_checkpoint(folder, expected):
    path = folder / "checkpoint.json"
    for item in (folder, path):
        require(
            item.exists()
            and not item.is_symlink()
            and item.stat().st_uid == os.getuid()
            and not item.stat().st_mode & 0o077,
            "Missing or unsafe checkpoint",
        )
    state = json.loads(path.read_text())
    require(
        all(state.get(k) == v for k, v in expected.items()), "Run identity mismatch"
    )
    return state


def run(
    action,
    *,
    account,
    implementation,
    run_id,
    revision,
    approved=False,
    directory=RUNS,
    langfuse=False,
):
    """Only the explicit live route can reach an SDK client or Terraform."""
    require(
        not langfuse or (action == "deploy" and implementation == "java"),
        "Invalid tracing selection",
    )
    expected = identity(account, implementation, revision, run_id)
    directory = Path(directory)
    require(
        not directory.is_symlink() and not directory.parent.is_symlink(),
        "Unsafe run root",
    )
    folder = directory / run_id
    if action == "status":
        return status(read_checkpoint(folder, expected))
    require(
        action in ("preflight", "deploy", "destroy", "verify-cleanup")
        and approved is True,
        "Explicit live approval required",
    )
    if action != "preflight":
        if action == "deploy":
            require(not folder.exists(), "Do not reuse a Terraform run")
        else:
            read_checkpoint(folder, expected)
    import account_check
    import inventory

    aws = inventory.AWS(account)
    if action in ("preflight", "verify-cleanup"):
        aws.session.events.register("before-call.*.*", account_check.protect)
    if action == "preflight":
        state = dict(
            expected,
            started_at=utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            phase="preflight",
        )
        review(aws, state)
        return status(state)
    if action == "deploy":
        import demo_services

        print(
            f"Terraform {implementation}, {REGION}, run {run_id}. "
            "Approves automatic workload cleanup and failure recovery."
        )
        tracing = None
        if langfuse:
            import aws_tracing

            print(
                "Enable Java trace exports over HTTPS. Check Langfuse allowance and extra secret costs."
            )
            tracing = aws_tracing.settings(implementation)
        confirm(f"deploy {revision}")
        key, passwords = secrets(account_check.APP, demo_services.USERS, implementation)
    elif action == "destroy":
        confirm(f"destroy terraform {run_id}")

    with pipeline.checkpoint(
        directory, run_id, account, revision, utcnow(), implementation
    ) as (folder, state):
        require(all(state.get(k) == v for k, v in expected.items()), "Wrong deployment")
        if action != "deploy":
            require(state["operator"] == inventory.operator(aws), "Different operator")
            from tf_retirement import recover

            return recover(action, folder, state, aws)
        state["langfuse_enabled"] = langfuse
        ops = LiveOperations(
            aws,
            demo_services,
            lambda record: review(aws, record),
            key,
            passwords,
            lambda record, final: live_inventory.matches(aws, record, final=final),
            tracing=tracing,
        )
        tf = ReviewedTerraform(folder, state, aws)
        try:
            pipeline.deploy(folder, state, ops, utcnow, tf)
        except BaseException:
            if state["phase"] != "new":
                from tf_retirement import recover

                recover("destroy", folder, state, aws)
            raise
        print("Open these private origins only for the current demo.")
        for role, url in state["origins"].items():
            print(role, url)
        return status(state)
