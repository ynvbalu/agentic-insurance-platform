"""Local lifecycle tests use isolated state and no external services."""

import importlib.util
import shutil
import sqlite3
from pathlib import Path
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def demo(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("local_demo", ROOT / "scripts/local_demo.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "APP", tmp_path)
    monkeypatch.setattr(module, "STATE", tmp_path / "state")
    module.STATE.mkdir()
    for name in ("CLAIMS_ENV_FILE", "CLAIMS_DATA_DIR", "MISTRAL_API_KEY", "MISTRAL_MODEL"):
        monkeypatch.delenv(name, raising=False)
    shutil.copy(ROOT / ".env.example", tmp_path)
    monkeypatch.setattr(module.httpx, "get", Mock(side_effect=AssertionError("Unexpected network")))
    return module


def test_model_mismatch_stops_before_network(demo, monkeypatch):
    monkeypatch.setenv("MISTRAL_API_KEY", "private-marker")
    monkeypatch.setenv("MISTRAL_MODEL", "different")
    with pytest.raises(demo.DemoError, match="MISTRAL_MODEL must be"):
        demo.setup()


def test_private_setup_and_repeat(demo, monkeypatch, capsys):
    env = demo.APP / ".env"
    with pytest.raises(demo.DemoError, match="privately"):
        demo.setup()
    assert env.read_bytes() == (ROOT / ".env.example").read_bytes()
    env.write_text("MISTRAL_API_KEY=private-marker\nAGENT_BACKEND=vertex\nCLAIMS_STORE=firestore\n")
    monkeypatch.setenv("CLAIMS_AWS_TABLE", "ignored")
    monkeypatch.setenv("AWS_EXECUTION_ENV", "AWS_ECS")
    monkeypatch.setenv("CLAIMS_EVIDENCE_BUCKET", "ignored")
    original = env.read_bytes()
    response = Mock(status_code=200)
    response.json.return_value = {"data": [{"id": "model", "aliases": ["mistral-medium-3-5"]}]}
    get = Mock(return_value=response)
    monkeypatch.setattr(demo.httpx, "get", get)
    demo.setup()
    assert get.call_args.args == ("https://api.mistral.ai/v1/models",)
    assert get.call_args.kwargs["follow_redirects"] is False
    assert demo.settings()["AGENT_BACKEND"] == "local"
    data = demo.APP / ".local/data"
    db = data / "claims.sqlite3"
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] > 0
    assert len(list((data / "photos").rglob("*.webp"))) == 3
    saved = db.read_bytes()
    monkeypatch.setattr(demo.subprocess, "run", Mock(side_effect=AssertionError("Reseed")))
    demo.setup()
    assert env.read_bytes() == original and db.read_bytes() == saved
    assert "private-marker" not in capsys.readouterr().out


@pytest.mark.parametrize("status", [401, 429, 503, 200])
def test_model_check_failure_never_seeds(demo, monkeypatch, status):
    monkeypatch.setenv("MISTRAL_API_KEY", "private-marker")
    response = Mock(status_code=status)
    response.json.return_value = {"data": []}
    monkeypatch.setattr(demo.httpx, "get", Mock(return_value=response))
    with pytest.raises(demo.DemoError) as exc:
        demo.setup()
    assert "private-marker" not in str(exc.value)
    assert not (demo.APP / ".local/data").exists()


def test_managed_status_and_stop(demo, monkeypatch):
    monkeypatch.setattr(demo, "healthy", lambda name: True)
    assert not demo.status()
    with (demo.STATE / "customer.lock").open("a") as lock:
        demo.fcntl.flock(lock, demo.fcntl.LOCK_EX)
        assert demo.running("customer")
        assert not demo.status()
    (demo.STATE / "customer.run").touch()
    demo.stop(demo.PORTALS)
    demo.stop(demo.PORTALS)
    assert not (demo.STATE / "customer.run").exists()
    assert not demo.status()
