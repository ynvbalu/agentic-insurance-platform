"""Synthetic routing tests. A preview cannot invoke a live operation."""

import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import aws_tracing  # noqa: E402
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


@pytest.mark.parametrize("engine", cli.ENGINES)
def test_langfuse_preview_never_needs_secrets_or_live_access(
    monkeypatch, engine, capsys
):
    args = ["--infra", engine, "--langfuse", "--implementation"]
    with pytest.raises(SystemExit):
        cli.parse(["plan", *args, "python"])
    with pytest.raises(SystemExit):
        cli.parse(["destroy", "--run-id", "0" * 16, "--langfuse"])
    monkeypatch.setattr(aws_tracing, "settings", Mock(side_effect=AssertionError))
    live = Mock()
    monkeypatch.setitem(sys.modules, "live", live)
    cf = Mock(return_value=0)
    monkeypatch.setattr(cli, "cloudformation", cf)
    assert cli.main(["deploy", *args, "java"]) == 0
    if engine == "cloudformation":
        cf.assert_called_once_with("plan", ["--implementation", "java", "--langfuse"])
    else:
        assert "Java Langfuse enabled" in capsys.readouterr().out
    live.run.assert_not_called()


def test_aws_tracing_private_file_and_destination(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(aws_tracing, "PRIVATE", tmp_path)
    config = (
        "LANGFUSE_TRACING_ENVIRONMENT=aws\n"
        "LANGFUSE_BASE_URL=https://us.cloud.langfuse.com\n"
        "LANGFUSE_PROJECT_ID=test\nLANGFUSE_SECRET_KEY=" + "sk-" + "lf-example\n"
    )
    local = tmp_path / "langfuse.env"
    local.write_text(config)
    local.chmod(0o600)
    path = tmp_path / "langfuse-aws.env"
    path.symlink_to(local)
    with pytest.raises(ValueError):
        aws_tracing.settings("java")
    path.unlink()
    path.write_text(config)
    path.chmod(0o644)
    with pytest.raises(ValueError):
        aws_tracing.settings("java")
    path.chmod(0o600)
    with pytest.raises(ValueError):
        aws_tracing.settings("python")
    for bad in [
        config.replace("=aws", "=local"),
        config.replace(".com", ".com.invalid"),
        config.replace("https:", "http:"),
        config + "EXTRA=1\n",
    ]:
        path.write_text(bad)
        with pytest.raises(ValueError):
            aws_tracing.settings("java")
    path.write_text(config)
    value = aws_tracing.settings("java")
    assert value == config
    aws, guard = Mock(), Mock()
    aws.account, run = "0" * 12, "a" * 16
    arn = f"arn:aws:secretsmanager:us-east-2:{aws.account}:secret:claims-demo/{run}/langfuse-Ab1234"
    for wrong in [
        arn.replace("langfuse", "mistral"),
        arn.replace(run, "b" * 16),
        arn.replace("east-2", "west-2"),
        arn.replace(aws.account, "1" * 12),
    ]:
        with pytest.raises(ValueError):
            aws_tracing.provision(aws, run, wrong, value, guard)
    guard.assert_not_called()
    with pytest.raises(TimeoutError):
        aws_tracing.provision(aws, run, arn, value, Mock(side_effect=TimeoutError))
    aws.assert_not_called()
    aws_tracing.provision(aws, run, arn, value, guard)
    guard.assert_called_once()
    aws.return_value.put_secret_value.assert_called_once_with(
        SecretId=arn, SecretString=value
    )
    assert "lf-example" not in str(capsys.readouterr())
