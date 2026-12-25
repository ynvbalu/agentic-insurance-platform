"""Verify the offline report boundary using synthetic data and real ADK event types."""

import json
import sqlite3
from contextlib import closing
from io import BytesIO
from pathlib import Path

import pytest
from claims_core.storage import LocalStore
from google.adk.events import Event
from google.genai import types
from pypdf import PdfReader

CID = "CLM-ABCD1234"
SECRET = "<script>private-marker</script>"


@pytest.fixture
def report(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import report

    monkeypatch.setenv("CLAIMS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(report, "APP", tmp_path)
    monkeypatch.setattr("sys.argv", ["report"])
    store = LocalStore(tmp_path)
    store.collection("client_sessions").document("private-marker").set(
        {"backend": "local", "claim_id": CID, "transcript": [SECRET]}
    )
    store.collection("escalations").document(CID).set(
        {
            "claim_id": CID,
            "policy_number": "POL-private-marker",
            "policy": {"vin": SECRET, "coverage": {"limits": 5000, "deductible": 500}},
            "incident": {"driver_name": SECRET},
            "status": "resolved",
            "cost_estimate": {"estimated_cost_low": 4770, "estimated_cost_high": 6625},
            "evidence": {"photo_refs": [SECRET] * 3},
            "priority_result": {"priority": SECRET},
            "coverage_result": {"status": "covered", "reason": SECRET},
            "queued_at": "2026-01-01T00:02:00+00:00",
        }
    )
    store.collection("claims_log").document(CID).set(
        {
            "claim_id": CID,
            "policy_number": "POL-private-marker",
            "final_decision": "approved:4859.0",
            "logged_at": "2026-01-01T00:03:00+00:00",
            "adjuster_notes": SECRET,
        }
    )
    return report, store


def test_event_capture_and_both_renderers(report, tmp_path):
    module, _ = report
    import demo_evidence as ev

    events = []
    facts = {"incident": SECRET}
    for agent, tool in zip(
        ev.AGENTS,
        ["start_claim_intake", "verify_coverage", "classify_claim_priority", None],
        strict=True,
    ):
        if tool:
            events.extend(
                [
                    Event(
                        author=agent,
                        content=types.Content(
                            parts=[
                                types.Part.from_function_call(name=tool, args={"secret": SECRET})
                            ]
                        ),
                    ),
                    Event(
                        author="user",
                        content=types.Content(
                            parts=[
                                types.Part.from_function_response(
                                    name=tool, response={"data": SECRET}
                                )
                            ]
                        ),
                    ),
                ]
            )
            if agent == "assessment_agent":
                facts["cost_estimate"] = {}
            if agent == "escalation_agent":
                facts["priority_result"] = {}
            events.append(Event(author="workflow", output={"claim_context": dict(facts)}))
        else:
            events.append(
                Event(author=agent, content=types.Content(parts=[types.Part(text=SECRET)]))
            )
    rows = ev.capture(events)
    assert "private-marker" not in json.dumps(rows)
    assert ev.complete_trace(rows)
    assert not ev.complete_trace(rows[:-1])
    ev.save(CID, rows, True)
    module.main()
    base = tmp_path / ".local/reports/claim-1234"
    for suffix in (".html", ".pdf"):
        assert base.with_suffix(suffix).stat().st_mode & 0o077 == 0
    html = base.with_suffix(".html").read_text()
    reader = PdfReader(BytesIO(base.with_suffix(".pdf").read_bytes()))
    assert len(reader.pages) == 2 and not reader.attachments
    text = " ".join(page.extract_text() for page in reader.pages)
    for view in [html, text]:
        assert "private-marker" not in view and CID not in view and "<script" not in view
        assert "$4,859.00" in view and "Approval confirmed on screen" in view
        assert (
            view.index("start_claim_intake")
            < view.index("To assessment")
            < view.index("verify_coverage")
        )
        assert (
            view.index("To escalation") < view.index("To reply") < view.rindex("Adjuster approved")
        )
        assert "4 agents / 3 handoffs verified" in view
    assert "https://" not in html and "http://" not in html


def test_legacy_claim_no_fabricated_trace(report, tmp_path):
    module, _ = report
    module.main()
    html = (tmp_path / ".local/reports/claim-1234.html").read_text()
    assert "No saved ADK trace" in html and "Approval confirmed" not in html
    assert "start_claim_intake" not in html


def test_reject_mismatched_or_unsafe_events(report, tmp_path):
    module, store = report
    for key, rows in [(CID, [["01:00:00", "intake_agent", "call", SECRET]]), ("CLM-BAD", [])]:
        store.collection("demo_evidence").document(CID).set({"claim_id": key, "events": rows})
        with pytest.raises(SystemExit):
            module.main()
    assert not (tmp_path / ".local/reports").exists()


def test_latest_claim_never_reuses_earlier_decision(report, tmp_path):
    module, store = report
    store.collection("client_sessions").document("later").set(
        {"backend": "local", "claim_id": "CLM-AAAA0001"}
    )
    with closing(sqlite3.connect(tmp_path / "claims.sqlite3")) as db:
        with pytest.raises(SystemExit, match="incomplete"):
            module.read_run(db, None)
        db.rollback()
        assert module.read_run(db, CID)["suffix"] == "1234"
