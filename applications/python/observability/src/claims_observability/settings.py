"""Local-only Langfuse Cloud settings. No fallback to global OTLP credentials."""

import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path

REGIONS = {
    "https://us.cloud.langfuse.com",
    "https://cloud.langfuse.com",
    "https://jp.cloud.langfuse.com",
}


@dataclass(frozen=True)
class Destination:
    endpoint: str
    headers: dict[str, str] = field(repr=False)


def _private_file(path: Path) -> dict[str, str]:
    # Open first, then check the exact file descriptor that will be read.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) not in (0o400, 0o600)
        ):
            raise ValueError("Expected an owner-only regular file")
        raw = stream.read(8193)
    if len(raw) > 8192:
        raise ValueError("Configuration too large")
    config = {}
    for line in raw.decode("ascii").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        name, sep, value = line.partition("=")
        if not sep or name in config:
            raise ValueError("Malformed configuration")
        config[name] = value
    return config


def destination(path: Path) -> Destination | None:
    if "LANGFUSE_SECRET_ARN" in os.environ or os.getenv("LANGFUSE_ENABLED") == "false":
        return None
    # Explicit local capture uses no credentials, even when configured for cloud export.
    port = os.getenv("CLAIMS_TRACE_LOOPBACK_PORT")
    if port is not None:
        if not re.fullmatch(r"[0-9]{4,5}", port) or not 1024 <= int(port) <= 65535:
            raise ValueError("Invalid capture port")
        return Destination(f"http://127.0.0.1:{int(port)}/v1/traces", {})
    if os.getenv("LANGFUSE_ENABLED") != "true":
        return None
    config = _private_file(path)
    host = config.get("LANGFUSE_BASE_URL")
    project = config.get("LANGFUSE_PROJECT_ID", "")
    secret = config.get("LANGFUSE_SECRET_KEY", "")
    if (
        host not in REGIONS
        or config.get("LANGFUSE_TRACING_ENVIRONMENT") != "local"
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", project)
        or not re.fullmatch(r"sk-lf-[A-Za-z0-9_-]+", secret)
    ):
        raise ValueError("Invalid local Langfuse configuration")
    return Destination(
        host + "/api/public/otel/v1/traces",
        {
            "Authorization": "Bearer " + secret,
            "langfuse-project-id": project,
            "x-langfuse-ingestion-version": "4",
        },
    )
