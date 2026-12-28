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


@pytest.mark.parametrize("action", cli.EXISTING)
@pytest.mark.parametrize("infra", cli.ENGINES)
def test_existing_record_route(monkeypatch, action, infra, tmp_path):
    account, run = "0" * 12, "a" * 16
    record = dict(
        account=account,
        run_id=run,
        infra=infra,
        implementation="java",
        directory=tmp_path / run,
        revision="f" * 40,
    )
    monkeypatch.setattr(cli, "resolve", lambda _: record)
    cloud = Mock(return_value=0)
    terraform = Mock()
    terraform.run.return_value = {"phase": "retired"}
    monkeypatch.setattr(cli, "cloudformation", cloud)
    monkeypatch.setitem(sys.modules, "live", terraform)
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    if infra == "cloudformation":
        record["directory"] = tmp_path / "applications/python/.local/aws-runs"
    args = [action, "--run-id", run, "--account", account]
    assert cli.main(args) == 0
    cloud.assert_not_called()
    terraform.run.assert_not_called()
    assert cli.main([*args, "--approve-live"]) == 0
    assert cloud.called == (infra == "cloudformation")
    assert terraform.run.called == (infra == "terraform")


def test_missing_live_account(monkeypatch):
    monkeypatch.delenv("ACCOUNT", raising=False)
    with pytest.raises(ValueError):
        cli.main(
            [
                "deploy",
                "--infra",
                "terraform",
                "--implementation",
                "python",
                "--approve-live",
            ]
        )
