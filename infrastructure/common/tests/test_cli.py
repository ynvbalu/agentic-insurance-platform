"""Synthetic routing tests. A preview cannot invoke a live operation."""

import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cli  # noqa: E402


@pytest.mark.parametrize("engine", cli.ENGINES)
@pytest.mark.parametrize("language", cli.LANGUAGES)
@pytest.mark.parametrize("action", cli.NEW)
def test_preview(monkeypatch, engine, language, action):
    call = Mock(return_value=0)
    monkeypatch.setattr(cli, "cloudformation", call)
    assert cli.main([action, "--infra", engine, "--implementation", language]) == 0
    if engine == "cloudformation":
        call.assert_called_once_with("plan", ["--implementation", language])
    else:
        call.assert_not_called()


@pytest.mark.parametrize(
    "args",
    [
        ["deploy"],
        ["plan", "--approve-live"],
        ["destroy", "--run-id", "bad", "--approve"],
        [
            "deploy",
            "--infra",
            "terraform",
            "--implementation",
            "java",
            "--implementation",
            "python",
        ],
        [
            "deploy",
            "--implementation",
            "java",
            "--infra",
            "terraform",
            "--approve-live",
            "--dry-run",
        ],
    ],
)
def test_reject_ambiguous(args):
    with pytest.raises(SystemExit):
        cli.parse(args)


def test_block_mismatch(monkeypatch):
    monkeypatch.setattr(
        cli,
        "resolve",
        lambda _: dict(infra="terraform", implementation="java", account="0" * 12),
    )
    with pytest.raises(ValueError):
        cli.main(
            [
                "destroy",
                "--run-id",
                "a" * 16,
                "--infra",
                "cloudformation",
                "--approve-live",
            ]
        )
