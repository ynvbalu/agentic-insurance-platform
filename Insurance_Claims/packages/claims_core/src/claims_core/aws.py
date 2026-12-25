"""Shared settings for the single-region AWS demo. No SDK calls at import time."""

import os
import re


def required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"{name} is required for the AWS demo")
    return value


def aws_mode() -> bool:
    return (
        os.getenv("CLAIMS_STORE", "").lower() == "dynamodb"
        or os.getenv("AGENT_BACKEND", "").strip().lower() == "agentcore"
        or bool(os.getenv("CLAIMS_AWS_TABLE") or os.getenv("AGENTCORE_RUNTIME_ARN"))
        or os.getenv("AWS_EXECUTION_ENV", "").startswith("AWS_ECS")
        or os.getenv("CLAIMS_AWS_IMAGE") == "1"
    )


def region() -> str:
    if required("AWS_REGION") != "us-east-2":
        raise RuntimeError("AWS_REGION must be us-east-2")
    return "us-east-2"


def validate_storage() -> None:
    region()
    if required("CLAIMS_STORE").lower() != "dynamodb":
        raise RuntimeError("The AWS demo requires CLAIMS_STORE=dynamodb")
    required("CLAIMS_AWS_TABLE")
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", required("CLAIMS_EVIDENCE_BUCKET")):
        raise RuntimeError("Invalid CLAIMS_EVIDENCE_BUCKET")


def validate_application() -> None:
    validate_storage()
    if required("AGENT_BACKEND").lower() != "agentcore":
        raise RuntimeError("The AWS demo requires AGENT_BACKEND=agentcore")


def client(service: str, **kwargs):
    import boto3

    return boto3.client(service, region_name=region(), **kwargs)
