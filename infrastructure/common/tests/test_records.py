import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from run_records import resolve  # noqa: E402

RUN = "a" * 16


def save(path, **fields):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(account="0" * 12, region="us-east-2", **fields)))
    path.chmod(0o600)


@pytest.mark.parametrize("base", ["applications/python", "Insurance_Claims"])
def test_legacy_and_conflicting(tmp_path, base):
    cf = tmp_path / base / ".local/aws-runs" / (RUN + ".json")
    tf = tmp_path / ".local/terraform-runs" / RUN / "checkpoint.json"
    with pytest.raises(ValueError):
        resolve(RUN, tmp_path)
    save(cf, run=RUN, commit="b" * 40)
    assert resolve(RUN, tmp_path)["implementation"] == "python"
    save(tf, run_id=RUN, revision="b" * 40, implementation="java", infra="terraform")
    with pytest.raises(ValueError):
        resolve(RUN, tmp_path)
    cf.unlink()
    assert resolve(RUN, tmp_path)["infra"] == "terraform"
    save(tf, run_id=RUN, revision="b" * 40, infra="cloudformation")
    with pytest.raises(ValueError):
        resolve(RUN, tmp_path)


def test_public_summary_allowlist():
    from reporting import summary

    assert summary("terraform", "python", "preview") == {
        "infra": "terraform",
        "implementation": "python",
        "status": "preview",
        "pending_keys": 0,
    }
    with pytest.raises(ValueError):
        summary("terraform", "java", "unreviewed raw output")
