"""Run the root prerequisite check against isolated, offline tool stubs."""

import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.fixture
def checkout(tmp_path):
    app = tmp_path / "applications/python"
    app.mkdir(parents=True)
    demo = tmp_path / "demo"
    shutil.copy(Path(__file__).resolve().parents[3] / "demo", demo)
    tools = tmp_path / "bin"
    tools.mkdir()
    for name in ("dirname", "awk"):
        (tools / name).symlink_to(shutil.which(name))
    for name in ("git", "uv", "python3.12"):
        stub(tools / name, "exit 0")

    def run(*args, **env):
        result = subprocess.run(
            ["/bin/bash", str(demo), *args],
            cwd=app,
            env={"PATH": str(tools), "HOME": str(tmp_path), **env},
            check=False,
            capture_output=True,
            text=True,
        )
        output = result.stdout + result.stderr
        assert "private-marker" not in output
        return result.returncode, output

    return app, tools, run


def stub(path, body):
    path.write_text("#!/bin/sh\n" + body + "\n")
    path.chmod(0o755)


def test_local_without_cloud_or_key(checkout):
    app, _, run = checkout
    code, out = run("doctor")
    assert code == 0 and "Local setup tools ready" in out
    assert "[Needed for live inference]" in out
    assert "[Missing or unusable] Docker CLI" in out
    assert "[Missing or unusable] AWS CLI" in out
    assert "[Unverified] Temporary AWS" in out
    assert not list(app.iterdir())


def test_missing_local_tools(checkout):
    _, tools, run = checkout
    for name in ("git", "uv", "python3.12"):
        (tools / name).unlink()
    code, out = run("doctor")
    assert code == 1 and "approval" in out
    for name in ("Git", "uv", "Python 3.12"):
        assert f"[Missing or unusable] {name}" in out


def test_wrong_python_and_offline_uv_lookup(checkout):
    _, tools, run = checkout
    stub(tools / "python3.12", "exit 1")
    stub(tools / "uv", '[ "$*" = "--version" ]')
    assert run("doctor")[0] == 1
    stub(
        tools / "uv",
        '[ "$*" = "--version" ] || [ "$*" = "--offline --no-cache python find --no-python-downloads 3.12" ]',
    )
    assert run("doctor")[0] == 0


def test_key_is_never_evaluated_or_printed(checkout):
    app, _, run = checkout
    (app / ".env").write_text('export MISTRAL_API_KEY="private-marker"\nBAD=$(echo bad > ran)')
    assert "[Present] Mistral" in run("doctor")[1]
    assert not (app / "ran").exists()
    assert "[Needed for live inference]" in run("doctor", MISTRAL_API_KEY="")[1]
    (app / "alternate").write_text("MISTRAL_API_KEY='' # private-marker")
    assert "[Needed for live inference]" in run("doctor", CLAIMS_ENV_FILE="alternate")[1]


def test_only_local_version_commands(checkout):
    app, tools, run = checkout
    for tool, allowed in (("aws", "--version"), ("docker", "--version|buildx version")):
        cases = "|".join(f'"{arg}"' for arg in allowed.split("|"))
        stub(
            tools / tool,
            f'echo private-marker >&2\ncase "$*" in {cases}) exit 0;; *) echo bad > unexpected; exit 1;; esac',
        )
    code, out = run(
        "doctor",
        AWS_ACCESS_KEY_ID="private-marker",
        AWS_SECRET_ACCESS_KEY="private-marker",
        AWS_SESSION_TOKEN="private-marker",
        MISTRAL_API_KEY="private-marker",
    )
    assert code == 0 and "[Present] Temporary AWS" in out
    assert "[OK] Docker Buildx" in out and "[OK] AWS CLI" in out
    assert not (app / "unexpected").exists()


def test_rejects_other_commands(checkout):
    _, _, run = checkout
    assert run()[0] == run("local", "unknown")[0] == run("doctor", "--install")[0] == 2
