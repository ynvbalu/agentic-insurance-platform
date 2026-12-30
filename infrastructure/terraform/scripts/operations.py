"""Application actions between Terraform applies. Clients are supplied by the operator."""

import hashlib
import json
import re
from pathlib import Path

from pipeline import require

ROOT = Path(__file__).resolve().parents[3]
REGION = "us-east-2"


class Operations:
    def __init__(
        self,
        aws,
        services,
        review,
        model_key,
        passwords,
        inventory_matches,
        *,
        tracing=None,
    ):
        self.tracing = tracing
        self.inventory_matches = inventory_matches
        self.aws = aws
        self.services = services
        self.review = review
        self.model_key = model_key
        self.passwords = passwords

    def preflight(self, state):
        require(
            self.aws.account == state["account"] and state["region"] == REGION,
            "Target mismatch",
        )
        require(
            self.model_key
            and set(self.passwords) == {"customer", "adjuster"}
            and all(self.passwords.values())
            and len(set(self.passwords.values())) == 2,
            "Missing private credentials",
        )
        self.run = state["run_id"]
        self.revision = state["revision"]
        self.implementation = state["implementation"]
        require(self.implementation in ("python", "java"), "Unknown implementation")
        require(
            state.get("langfuse_enabled", False) is (self.tracing is not None)
            and (self.tracing is None or self.implementation == "java"),
            "Tracing selection mismatch",
        )
        result = self.review(state)
        require(
            len(set(result["subnets"])) == 2 and len(result["subnets"]) == 2,
            "Invalid subnets",
        )
        result["pricing"] = json.loads(
            (ROOT / "shared/data/seed/parts_pricing.json").read_text()
        )
        require(result["pricing"], "Empty pricing")
        return result

    def timer_verified(self, state, expires):
        name = "claims-tf-" + state["run_id"]
        record = self.aws("scheduler").get_schedule(Name=name)
        target = record["Target"]
        return (
            state["account"] == self.aws.account
            and record["State"] == "ENABLED"
            and record["ScheduleExpression"]
            == expires.strftime("at(%Y-%m-%dT%H:%M:%S)")
            and record["ScheduleExpressionTimezone"] == "UTC"
            and record["FlexibleTimeWindow"]["Mode"] == "OFF"
            and target["Arn"] == "arn:aws:scheduler:::aws-sdk:codebuild:startBuild"
            and target["RoleArn"]
            == f"arn:aws:iam::{self.aws.account}:role/{name}-timer"
            and json.loads(target["Input"]) == {"ProjectName": name}
        )

    def publish_and_provision_credentials(self, output, guard):
        secret = output["model_secret"]
        require(
            re.fullmatch(
                f"arn:aws:secretsmanager:{REGION}:{self.aws.account}:secret:claims-demo/{self.run}/mistral-[a-zA-Z0-9]{{6}}",
                secret,
            ),
            "Unexpected secret",
        )
        self.foundation = {
            "PoolId": output["pool_id"],
            "Domain": output["login_domain"],
            "ClusterArn": output["cluster_arn"],
            **{
                role.title() + "ClientId": client
                for role, client in output["client_ids"].items()
            },
            **{
                role.title() + "Repository": url
                for role, url in output["repositories"].items()
            },
        }
        guard()
        self.aws("secretsmanager").put_secret_value(
            SecretId=secret, SecretString=self.model_key
        )
        if self.tracing is not None:
            import aws_tracing

            aws_tracing.provision(
                self.aws, self.run, output["langfuse_secret"], self.tracing, guard
            )
        guard()
        self.services.cognito(self.aws, self.foundation, self.passwords)
        guard()
        images = self.services.build(
            self.foundation, self.revision, guard, implementation=self.implementation
        )
        scanned = self.services.publish(
            self.aws, images, self.run, self.revision, guard
        )
        expected = {
            f"claims-demo-{self.run}-{role}": role for role in ("runtime", "portal")
        }
        require(scanned.keys() == expected.keys(), "Wrong image repositories")
        return {role: scanned[name] for name, role in expected.items()}

    def verify_runtime(self, identifier):
        require(
            re.fullmatch(f"claims_{self.run}-[a-zA-Z0-9]+", identifier),
            "Unexpected runtime",
        )
        result = self.aws("bedrock-agentcore-control").get_agent_runtime(
            agentRuntimeId=identifier
        )
        require(result["status"] == "READY", "Runtime not ready")
        group = f"/aws/bedrock-agentcore/runtimes/{identifier}-DEFAULT"
        self.aws("logs").put_retention_policy(logGroupName=group, retentionInDays=1)

    def verify_login(self, urls, output):
        services = {k: {"ServiceArn": v} for k, v in output["service_arns"].items()}
        self.services.health(self.aws, self.foundation, urls, services)

    def request_cleanup_once(self, state):
        name = "claims-tf-" + state["run_id"]
        require(
            state["account"] == self.aws.account and self.run == state["run_id"],
            "Wrong cleanup target",
        )
        client = self.aws("codebuild")
        latest = client.list_builds_for_project(
            projectName=name, sortOrder="DESCENDING"
        )["ids"]
        if latest:
            (last,) = client.batch_get_builds(ids=latest[:1])["builds"]
            require(
                last["id"] == latest[0] and last["projectName"] == name, "Wrong worker"
            )
            if last["buildStatus"] in ("IN_PROGRESS", "SUCCEEDED"):
                return last["id"]
            require(
                last["buildStatus"] in ("FAILED", "FAULT", "STOPPED", "TIMED_OUT"),
                "Unknown worker state",
            )
        # Concurrent retries of the same failure share one token. A later failed
        # job must not reuse an earlier success or failure during the token TTL.
        previous = latest[0] if latest else "first"
        token = hashlib.sha256(f"{name}/{previous}".encode()).hexdigest()
        return client.start_build(projectName=name, idempotencyToken=token)["build"][
            "id"
        ]

    def worker_finished(self, state):
        require(state["account"] == self.aws.account, "Wrong operator")
        job = "claims-tf-" + state["run_id"]
        client = self.aws("codebuild")
        latest = client.list_builds_for_project(
            projectName=job, sortOrder="DESCENDING"
        )["ids"]
        if not latest:
            return False
        (build,) = client.batch_get_builds(ids=latest[:1])["builds"]
        return (
            build["id"] == latest[0]
            and build["projectName"] == job
            and build["buildStatus"] == "SUCCEEDED"
        )

    def drain_state_versions(self, state):
        """Validate every entry before deleting any version in either bucket."""
        require(state["account"] == self.aws.account, "Wrong operator")
        run = state["run_id"]
        require(re.fullmatch("[a-f0-9]{16}", run), "Bad run")
        audit = f"claims-audit-{self.aws.account}-{run}"
        require(state["audit_bucket"] == audit, "Wrong audit bucket")
        s3 = self.aws("s3")
        key = f"runs/{run}/workload.tfstate"
        prefixes = (f"claims/{run}/state/", f"claims/{run}/evidence/")
        pending = []
        for bucket in (f"claims-tf-{self.aws.account}-{run}", audit):
            target = {"Bucket": bucket, "ExpectedBucketOwner": self.aws.account}
            objects = []
            for page in s3.get_paginator("list_object_versions").paginate(**target):
                for entry in page.get("Versions", []) + page.get("DeleteMarkers", []):
                    name = entry["Key"]
                    if bucket == audit:
                        require(name.startswith(prefixes), "Unexpected audit object")
                    else:
                        require(
                            name in (key, key + ".tflock"), "Unexpected recovery object"
                        )
                        require(
                            not (
                                name.endswith(".tflock")
                                and entry["IsLatest"]
                                and "Size" in entry
                            ),
                            "Active state lock",
                        )
                    objects.append({"Key": name, "VersionId": entry["VersionId"]})
            pending.append((target, objects))
        for target, objects in pending:
            for i in range(0, len(objects), 1000):
                result = s3.delete_objects(
                    **target, Delete={"Objects": objects[i : i + 1000]}
                )
                require(not result.get("Errors"), "Version deletion failed")

    def key_status(self, state):
        """Only missing keys or confirmed pending deletion satisfy teardown."""
        require(self.aws.account == state["account"], "Wrong operator")
        kms = self.aws("kms")
        result = {}
        for role in ("state", "workload"):
            arn = state[role + "_key_arn"]
            require(
                arn.startswith(f"arn:aws:kms:{REGION}:{self.aws.account}:key/"),
                "Unexpected key owner",
            )
            try:
                metadata = kms.describe_key(KeyId=arn)["KeyMetadata"]
            except kms.exceptions.NotFoundException:
                result[role] = "Deleted"
            else:
                require(
                    metadata["Arn"] == arn
                    and metadata["KeyState"] == "PendingDeletion",
                    "KMS key deletion not confirmed",
                )
                result[role] = "PendingDeletion"
        return result
