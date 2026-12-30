"""Two Terraform roots. Live execution requires a reviewed adapter.

The caller supplies application operations (images, credentials and probes).
Terraform alone manages infrastructure. A failed run stays recoverable.
"""

import fcntl
import json
import os
import re
import subprocess
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROLES = {"customer", "adjuster"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def private_json(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as f:
        json.dump(value, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


@contextmanager
def checkpoint(directory, run_id, account, revision, now, implementation):
    """Exclusive local operator. S3 locking is separate and shared with the worker."""
    require(re.fullmatch("[a-f0-9]{16}", run_id), "Bad run identifier")
    require(re.fullmatch("[a-f0-9]{40}", revision), "Bad revision")
    require(re.fullmatch("[0-9]{12}", account), "Bad account")
    require(implementation in ("python", "java"), "Unknown implementation")
    path = directory / run_id
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(
        not path.is_symlink() and not path.stat().st_mode & 0o077, "Unsafe directory"
    )
    with os.fdopen(
        os.open(path / "lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+"
    ) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        record = path / "checkpoint.json"
        identity = {
            "run_id": run_id,
            "account": account,
            "revision": revision,
            "region": "us-east-2",
            "implementation": implementation,
            "infra": "terraform",
        }
        require(not record.is_symlink(), "Linked checkpoint")
        if record.exists():
            require(
                record.is_file() and not record.stat().st_mode & 0o077,
                "Unsafe checkpoint",
            )
            state = json.loads(record.read_text())
            require(
                all(state.get(k) == v for k, v in identity.items()),
                "Run identity mismatch",
            )
        else:
            require(set(path.iterdir()) == {path / "lock"}, "Missing checkpoint")
            state = dict(
                identity,
                started_at=now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                phase="new",
            )
            private_json(record, state)
        yield path, state


def deadline(state):
    return datetime.strptime(state["started_at"], "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc
    ) + timedelta(hours=4)


def origins(ingress):
    require(set(ingress) == ROLES, "Expected both portal outputs")
    urls = {}
    for role, paths in ingress.items():
        (path,) = paths
        host = path["endpoint"].removeprefix("https://").removesuffix("/")
        require(
            re.fullmatch("[a-z0-9-]+[.]ecs[.]us-east-2[.]on[.]aws", host),
            "Invalid portal endpoint",
        )
        urls[role] = "https://" + host
    require(len(set(urls.values())) == 2, "Shared portal endpoint")
    return urls


def backend(state, outputs):
    config = outputs["workload_backend"]
    account, run = state["account"], state["run_id"]
    require(
        config
        == {
            "region": "us-east-2",
            "bucket": f"claims-tf-{account}-{run}",
            "key": f"runs/{run}/workload.tfstate",
            "allowed_account_ids": [account],
            "encrypt": True,
            "use_lockfile": True,
            "kms_key_id": state["state_key_arn"],
        },
        "Unsafe backend",
    )
    require(
        datetime.fromisoformat(outputs["deadline"].replace("Z", "+00:00"))
        == deadline(state),
        "Deadline changed",
    )
    return {"terraform": {"backend": {"s3": config}}}


class Terraform:
    """Per-run private copies. Never initialize the tracked tree with real state."""

    def __init__(self, folder):
        self.credentials = None
        self.work = folder / "workload"
        self.control = self.work / "control"
        for root in (self.work, self.control):
            root.mkdir(mode=0o700, exist_ok=True)
            require(
                not root.is_symlink() and not root.stat().st_mode & 0o077,
                "Unsafe Terraform root",
            )
        for relative in (
            "versions.tf",
            "foundation.tf",
            "variables.tf",
            "services.tf",
            "iam.tf",
            ".terraform.lock.hcl",
            "control/main.tf",
            "control/security.tf",
            "control/roles.tf",
            "control/timer.tf",
            "control/destroy.sh",
            "control/versions.tf",
            "control/.terraform.lock.hcl",
        ):
            src = ROOT / relative if relative.startswith("control/") else ROOT / "workload" / relative
            dst = self.work / relative
            require(not dst.is_symlink(), "Linked Terraform source")
            if dst.exists():
                require(
                    dst.read_bytes() == src.read_bytes(), "Different Terraform revision"
                )
            else:
                dst.write_bytes(src.read_bytes())

    def command(self, root, *args):
        require(root in (self.work, self.control), "Unknown Terraform directory")
        require(callable(self.credentials), "Live authorization required")
        session = self.credentials()
        require(
            set(session)
            == {"AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"}
            and all(isinstance(v, str) and v for v in session.values()),
            "Temporary session required",
        )
        # Refresh on every command. Never accept a profile, credentials file,
        # inherited provider endpoint or extra Terraform arguments.
        env = {k: os.environ[k] for k in ("PATH", "TMPDIR") if k in os.environ}
        env.update(session)
        env.update(
            HOME=str(self.work.parent),
            AWS_REGION="us-east-2",
            AWS_DEFAULT_REGION="us-east-2",
            AWS_SHARED_CREDENTIALS_FILE=os.devnull,
            AWS_CONFIG_FILE=os.devnull,
            TF_INPUT="0",
            CHECKPOINT_DISABLE="1",
            TF_IN_AUTOMATION="1",
            AWS_EC2_METADATA_DISABLED="true",
        )
        return subprocess.run(
            ["terraform", *args],
            cwd=root,
            env=env,
            check=True,
            capture_output=True,
        ).stdout

    def review_plan(self, root, plan):
        # Overridden by the authorized operator. A plain Terraform instance
        # cannot apply anything, even with a temporary session attached.
        raise ValueError("Live plan review required")

    def apply(self, root, values, guard):
        private_json(root / "run.auto.tfvars.json", values)
        guard()
        self.command(root, "init", "-lockfile=readonly")
        self.command(root, "plan", "-lock-timeout=60s", "-out=stage.tfplan")
        plan = json.loads(self.command(root, "show", "-json", "stage.tfplan"))
        require(
            not any(
                "delete" in c["change"]["actions"]
                for c in plan.get("resource_changes", [])
            ),
            "Deployment would delete resources",
        )
        self.review_plan(root, plan)
        guard()
        self.command(root, "apply", "-lock-timeout=60s", "stage.tfplan")
        return {
            k: v["value"]
            for k, v in json.loads(self.command(root, "output", "-json")).items()
        }


def deploy(folder, state, ops, clock, tf):
    """One-way transitions only. Recovery after partial failure is teardown."""
    require(state["phase"] == "new", "Existing run requires recovery")
    require(
        state.get("infra") == "terraform"
        and state.get("implementation") in ("python", "java"),
        "Invalid Terraform selection",
    )
    options = ops.preflight(state)
    require(
        options["credits_ok"]
        and options["baseline_ok"]
        and options["quotas_ok"]
        and options["permissions_ok"]
        and options["clean_revision"],
        "Preflight failed",
    )
    fixed = {k: state[k] for k in ("run_id", "revision", "implementation")}
    fixed["langfuse_enabled"] = state.get("langfuse_enabled", False)

    def mark(phase):
        state["phase"] = phase
        private_json(folder / "checkpoint.json", state)

    def time_guard():
        require(
            clock() + timedelta(minutes=15) < deadline(state),
            "Insufficient time remaining",
        )

    def guard():
        time_guard()
        require(ops.timer_verified(state, deadline(state)), "Cleanup timer unavailable")

    mark("arming")
    controls = tf.apply(
        tf.control,
        dict(fixed, started_at=state["started_at"], expected_account=state["account"]),
        time_guard,
    )
    security = controls["demo_security"]
    expected = f"claims-audit-{state['account']}-{state['run_id']}"
    require(security["audit_bucket"] == expected, "Wrong audit destination")
    keys = [security[k] for k in ("state_key_arn", "workload_key_arn")]
    require(
        len(set(keys)) == 2
        and all(
            re.fullmatch(
                f"arn:aws:kms:us-east-2:{state['account']}:key/"
                + r"[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}",
                k,
            )
            for k in keys
        ),
        "Unexpected KMS outputs",
    )
    state.update(state_key_arn=keys[0], workload_key_arn=keys[1], audit_bucket=expected)
    mark("armed")
    private_json(tf.work / "backend.tf.json", backend(state, controls))
    guard()
    args = dict(
        fixed,
        disposable=True,
        audit_bucket=state["audit_bucket"],
        evidence_key_arn=state["workload_key_arn"],
        expected_account=state["account"],
        pricing=options["pricing"],
    )
    try:
        for stage in ("foundation", "runtime", "portals", "login"):
            guard()
            mark(stage)
            output = tf.apply(tf.work, dict(args, stage=stage), guard)
            # Keep only non-secret identifiers needed to recover the next step.
            for key in (
                "pool_id",
                "login_domain",
                "client_ids",
                "cluster_arn",
                "runtime_id",
                "service_arns",
                "ingress",
            ):
                if output.get(key):
                    state[key] = output[key]
            mark(stage)
            guard()
            if stage == "foundation":
                digests = ops.publish_and_provision_credentials(output, guard)
                guard()
                require(
                    set(digests) == {"runtime", "portal"}
                    and len(set(digests.values())) == 2
                    and all(
                        re.fullmatch("sha256:[a-f0-9]{64}", d) for d in digests.values()
                    ),
                    "Invalid image pair",
                )
                state["image_digests"] = digests
                mark(stage)
                args["images"] = dict(
                    digests,
                    revision=state["revision"],
                    implementation=state["implementation"],
                )
            elif stage == "runtime":
                ops.verify_runtime(output["runtime_id"])
                args["subnets"] = options["subnets"]
            elif stage == "portals":
                args["origins"] = origins(output["ingress"])
                state["origins"] = args["origins"]
                mark(stage)
            else:
                require(
                    origins(output["ingress"]) == args["origins"],
                    "Portal origin changed",
                )
                ops.verify_login(args["origins"], output)
        guard()
        mark("ready")
    except BaseException:
        state["failed_stage"] = state["phase"]
        mark("cleanup-required")
        ops.request_cleanup_once(state)
        raise


def retire(folder, state, ops, tf):
    """Retire recovery controls only after the workload and its state are empty."""
    phase = state["phase"]
    verify_only = phase in {"pending-keys", "retired"}
    require(
        state.get("infra") == "terraform"
        and state.get("region") == "us-east-2"
        and state.get("implementation") in ("java", "python")
        and folder.name == state["run_id"]
        and (verify_only or phase in {"ready", "cleanup-required", "retiring"}),
        "Unverified run",
    )
    record = folder / "checkpoint.json"
    if not verify_only and phase != "retiring":
        require(ops.worker_finished(state), "Worker running or unsuccessful")
        require(
            ops.inventory_matches(state, final=False), "Unexpected resources remain"
        )
        require(
            not tf.command(tf.work, "state", "list").strip(), "Workload state not empty"
        )
        # Disarm the schedule and stop logging before draining versions. Keep
        # the worker, the backend and the two keys until the handoff is safe.
        tf.command(
            tf.control,
            "destroy",
            "-target=aws_scheduler_schedule.expiry",
            "-target=aws_s3_bucket_logging.state",
            "-auto-approve",
            "-lock-timeout=60s",
        )
        require(ops.worker_finished(state), "Scheduled cleanup in progress")
        state["phase"] = "retiring"
        private_json(record, state)
    if not verify_only and not state.get("versions_drained"):
        # A partial version delete is safe to repeat even if the latest state
        # object is gone. Never reinitialize the remote backend at this stage.
        require(ops.worker_finished(state), "Worker active during retirement")
        ops.drain_state_versions(state)
        state["versions_drained"] = True
        private_json(record, state)
    for _ in range(1 if verify_only else 2):
        if not verify_only:
            tf.command(tf.control, "destroy", "-auto-approve", "-lock-timeout=60s")
        require(
            not tf.command(tf.control, "state", "list").strip(),
            "Controls still present",
        )
        state["key_status"] = ops.key_status(state)
        matches = ops.inventory_matches(state, final=True)
        private_json(record, state)
        require(matches, "Final inventory mismatch")
    statuses = state["key_status"]
    require(
        set(statuses) == {"state", "workload"}
        and set(statuses.values()) <= {"Deleted", "PendingDeletion"},
        "Unverified keys",
    )
    state["phase"] = (
        "pending-keys" if "PendingDeletion" in statuses.values() else "retired"
    )
    private_json(record, state)
