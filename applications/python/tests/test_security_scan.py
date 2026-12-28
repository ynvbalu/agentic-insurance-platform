"""Use constructed samples only. No scanner needs a live credential."""

import pytest

from scripts.security_scan import risk


@pytest.mark.parametrize(
    "name",
    [
        ".env",
        "folder/.aws/config",
        "project/.local/report.html",
        "server.pem",
        "deploy/aws/demo.yaml",
        "deploy/aws/start.sh",
        "aws-inventory.json",
        "user.log",
    ],
)
def test_private_paths(name):
    assert risk(name, b"") == "private file"


def test_sensitive_data():
    assert (
        risk("readme.md", b"arn:aws:iam::" + b"7" * 12 + b":role/example") == "account identifier"
    )
    assert risk("readme.md", b"MISTRAL_API_KEY=" + b"x" * 32) == "credential"
    assert risk("config", b"AKIA" + b"A" * 16) == "credential"
    assert risk(".env.example", b"MISTRAL_API_KEY=\nMISTRAL_MODEL=example") is None


def test_unknown_pdf_needs_review():
    assert risk("evidence.pdf", b"unreviewed") == "unreviewed PDF"
