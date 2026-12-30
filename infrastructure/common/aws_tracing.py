"""Java tracing opt-in. Provision the value directly, outside templates and state."""

import os
import re
import stat
from pathlib import Path

PRIVATE = Path(__file__).resolve().parents[2] / "applications/java/.local"
FORMAT = re.compile(
    r"LANGFUSE_TRACING_ENVIRONMENT=aws\n"
    r"LANGFUSE_BASE_URL=https://(?:(?:us|jp)\.)?cloud\.langfuse\.com\n"
    r"LANGFUSE_PROJECT_ID=[A-Za-z0-9_-]{1,128}\n"
    r"LANGFUSE_SECRET_KEY=sk-lf-[A-Za-z0-9_-]{1,1024}\n?"
)


def settings(implementation):
    """Only for an explicitly selected live Java deployment. Never read the local project."""
    if implementation != "java" or PRIVATE.is_symlink():
        raise ValueError("Expected private Java tracing configuration")
    try:
        fd = os.open(
            PRIVATE / "langfuse-aws.env", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        )
        with os.fdopen(fd, "rb") as source:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_mode & 0o077
                or info.st_nlink != 1
            ):
                raise ValueError
            value = source.read(2049).decode("ascii")
            if not FORMAT.fullmatch(value):
                raise ValueError
            return value
    except (ValueError, OSError):
        raise ValueError(
            "Check the separate AWS Langfuse file and its permissions"
        ) from None


def provision(aws, run, arn, value, guard):
    """Refuse the model secret, another run, region or account before any write."""
    if (
        not re.fullmatch(r"[a-f0-9]{16}", run)
        or not re.fullmatch(r"[0-9]{12}", aws.account)
        or not re.fullmatch(
            f"arn:aws:secretsmanager:us-east-2:{aws.account}:secret:claims-demo/{run}/langfuse-[A-Za-z0-9]{{6}}",
            arn or "",
        )
        or not FORMAT.fullmatch(value)
    ):
        raise ValueError("Unsafe tracing secret or destination")
    guard()
    aws("secretsmanager").put_secret_value(SecretId=arn, SecretString=value)
