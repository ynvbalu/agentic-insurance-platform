"""Validate the container configuration before loading the ADK workflow."""

import re

from claims_core import aws


def validate_runtime() -> None:
    aws.validate_application()
    if not re.fullmatch(
        r"arn:aws:secretsmanager:us-east-2:\d{12}:secret:[\w/+=.@-]+",
        aws.required("MISTRAL_SECRET_ARN"),
    ):
        raise RuntimeError("Invalid MISTRAL_SECRET_ARN")


def create_app():
    # Uvicorn calls this factory before opening a socket. Keep the heavy imports below the check.
    validate_runtime()
    from .agentcore_runtime import app

    return app
