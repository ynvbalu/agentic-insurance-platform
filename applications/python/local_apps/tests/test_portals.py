import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from adjuster_portal.app import app as adjuster_app
from claims_core import claims, decisions, policies
from claims_core.evidence import load_photo
from client_portal import runner_service
from client_portal.app import app as client_app
from fastapi.testclient import TestClient

PHOTO = (
    Path(__file__).resolve().parents[4] / "shared/data/sample-photos/CLM-93776584/0.webp"
).read_bytes()


def pending_claim(store, claim_id="CLM-1"):
    store.collection("escalations").document(claim_id).set(
        {
            "claim_id": claim_id,
            "status": "pending_review",
            "policy_number": "POL-1",
            "policy": {"policyholder_name": "Alex", "coverage": {"limits": 5000}},
            "priority_result": {"priority": "medium"},
            "recommendation": {"recommended_action": "approve"},
            "queued_at": "2026-09-01T00:00:00+00:00",
        }
    )


def test_adjuster_queue_decision_and_history(local_store):
    pending_claim(local_store)
    client = TestClient(adjuster_app)
    assert client.get("/").status_code == 200
    assert (
        client.get("/api/queue", params={"q": "Alex", "priority": "medium"}).json()[0]["claim_id"]
        == "CLM-1"
    )
    assert client.get("/api/queue", params={"priority": "high"}).json() == []
    assert (
        client.post(
            "/api/claims/CLM-1/decision", json={"action": "approve", "amount": 6000}
        ).status_code
        == 400
    )
    assert local_store.collection("claims_log").list_all() == {}

    response = client.post(
        "/api/claims/CLM-1/decision", json={"action": "deny", "reason": "Excluded use"}
    )
    assert response.status_code == 200
    assert response.json()["override_reason"] == "Excluded use"
    assert client.get("/api/queue").json() == []
    assert client.get("/api/claims/CLM-1").json()["is_resolved"] is True
    assert len(client.get("/api/history", params={"override_only": True}).json()) == 1
    assert client.post("/api/claims/CLM-1/decision", json={"action": "deny"}).status_code == 409
    assert client.get("/api/claims/missing").status_code == 404
    assert response.headers["cache-control"] == "no-store"


def test_two_adjusters_cannot_resolve_the_same_claim(local_store):
    pending_claim(local_store)

    def decide(action):
        try:
            return decisions.submit_decision("CLM-1", action, 1000, "Reviewed")
        except decisions.ClaimAlreadyResolved:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(decide, ["approve", "deny"]))
    assert sum(outcome is not None for outcome in outcomes) == 1
    winner = next(outcome for outcome in outcomes if outcome is not None)
    assert local_store.collection("claims_log").document("CLM-1").get().to_dict() == winner
    claim = local_store.collection("escalations").document("CLM-1").get().to_dict()
    assert claim["resolved_at"] == winner["logged_at"]


@pytest.fixture
def policy_input():
    return dict(
        policyholder_name="  Alex  ",
        vin="test-vin",
        listed_drivers=[" Alex "],
        collision=True,
        comprehensive=True,
        deductible=500,
        limits=10000,
        effective_date="2026-01-01",
        expiration_date="2027-01-01",
        exclusions=["racing"],
    )


def test_policy_create_and_duplicate_protection(local_store, policy_input, monkeypatch):
    fixed_id = type("FixedID", (), {"hex": "abcdef01"})()
    monkeypatch.setattr(policies.uuid, "uuid4", lambda: fixed_id)
    client = TestClient(adjuster_app)
    response = client.post("/api/policies", json=policy_input)
    assert response.status_code == 200
    created = response.json()
    assert created["policyholder_name"] == "Alex"
    assert created["vin"] == "TEST-VIN"
    assert client.post("/api/policies", json=policy_input).status_code == 409
    assert client.get("/api/policies").json() == [created]


@pytest.mark.parametrize(
    "changes",
    [
        {"limits": float("inf")},
        {"deductible": float("nan")},
        {"effective_date": "not-a-date"},
        {"expiration_date": "2025-01-01"},
        {"exclusions": ["unknown"]},
    ],
)
def test_invalid_policy_never_writes(local_store, policy_input, changes):
    with pytest.raises(policies.PolicyValidationError):
        policies.create_policy(**(policy_input | changes))
    assert local_store.collection("policies").list_all() == {}


def test_customer_chat_upload_and_local_session_expiry(local_store, monkeypatch):
    shared = Path(__file__).resolve().parents[4] / "shared"
    example = json.loads((shared / "contracts/portal-v1.json").read_text())["session"]
    start = AsyncMock(return_value=example["response"]["session_id"])
    turn = AsyncMock(
        side_effect=[
            runner_service._empty_result() | {"reply_text": "How can I help?"},
            runner_service._empty_result() | {"reply_text": "Received.", "claim_id": "CLM-1"},
        ]
    )
    monkeypatch.setattr(runner_service, "start_session", start)
    monkeypatch.setattr(runner_service, "send_turn", turn)
    client = TestClient(client_app)
    assert client.get("/").status_code == 200
    response = client.post(example["path"], json=example["request"])
    assert response.json() == example["response"]
    response = client.post(
        "/api/session/session-1/message",
        data={"text": "Damage"},
        files={"images": ("damage.webp", PHOTO, "image/webp")},
    )
    assert response.status_code == 200
    assert response.json()["claim_id"] == "CLM-1"
    photo_ref = turn.await_args.args[3][0][0]
    assert load_photo(photo_ref) == PHOTO
    history = client.get("/api/session/session-1/history").json()
    assert [entry["role"] for entry in history["transcript"]] == [
        "assistant",
        "customer",
        "assistant",
    ]
    assert "user_id" not in history and "local_instance" not in history
    monkeypatch.setattr(runner_service, "LOCAL_SESSION_INSTANCE", "restarted")
    assert client.get("/api/session/session-1/history").status_code == 404


def test_vertex_history_survives_local_restart(local_store, monkeypatch):
    monkeypatch.setenv("AGENT_BACKEND", "vertex")
    local_store.collection("client_sessions").document("session-1").set(
        {
            "backend": "vertex",
            "user_id": "u",
            "local_instance": "previous-process",
            "transcript": [],
        }
    )
    assert TestClient(client_app).get("/api/session/session-1/history").status_code == 200
    monkeypatch.setenv("AGENT_BACKEND", "local")
    assert TestClient(client_app).get("/api/session/session-1/history").status_code == 404


def test_missing_or_invalid_historical_photos_return_404(local_store, tmp_path):
    pending_claim(local_store)
    local_store.collection("escalations").document("CLM-1").set(
        {
            "evidence": {
                "photo_refs": [str(tmp_path / "photos/missing.jpg"), "/outside/data/photo.jpg"]
            }
        },
        merge=True,
    )
    client = TestClient(adjuster_app)
    assert client.get("/api/claims/CLM-1/photos/0").status_code == 404
    assert client.get("/api/claims/CLM-1/photos/1").status_code == 404
    assert client.get("/api/claims/CLM-1/photos/2").status_code == 404


def test_local_policy_requires_independent_input(local_store):
    local_store.collection("policies").document("POL-A").set({"vin": "CAR123", "coverage": {}})
    state = {}

    def lookup(number, text):
        return claims.identify_policy(number, state, subject="", messages=[text])

    assert lookup("POL-A", "POL-A") == lookup("POL-X", "CAR123") == lookup("POL-A", "CAR1234")
    assert state == {}
    result = lookup("POL-A", "My VIN is car123.")
    assert result["status"] == "found"
    assert "CAR123" not in str((result, state))


@pytest.mark.parametrize("app", [client_app, adjuster_app])
def test_local_access_only(app):
    assert TestClient(app, base_url="http://public.invalid").get("/").status_code == 403
    assert (
        TestClient(app, base_url="http://localhost", client=("192.0.2.5", 1234))
        .get("/")
        .status_code
        == 403
    )
    browser = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234))
    assert browser.get("/").status_code == 200
    assert (
        browser.post("/api/session", headers={"Origin": "https://elsewhere.invalid"}).status_code
        == 403
    )


def test_invalid_upload_batch_and_private_errors(local_store, monkeypatch):
    from client_portal import routers

    monkeypatch.setattr(runner_service, "start_session", AsyncMock(return_value="sid"))
    turn = AsyncMock(return_value=runner_service._empty_result())
    monkeypatch.setattr(runner_service, "send_turn", turn)
    monkeypatch.setattr(
        routers, "save_customer_photo", lambda *a: pytest.fail("wrote rejected batch")
    )
    client = TestClient(client_app)
    assert client.post("/api/session", json={}).status_code == 200
    url = "/api/session/sid/message"
    good = ("images", ("a.webp", PHOTO, "image/webp"))
    for data, mime in [
        (b"", "image/jpeg"),
        (b"<svg/>", "image/svg+xml"),
        (PHOTO, "image/png"),
        (PHOTO[:-8], "image/webp"),
        (PHOTO + b"extra", "image/webp"),
    ]:
        r = client.post(url, files=[good, ("images", ("private", data, mime))])
        assert r.status_code == 400 and "private" not in r.text
    assert client.post(url, files=[good] * 7).status_code == 400
    monkeypatch.setattr(routers, "MAX_IMAGE_BYTES", 10)
    assert client.post(url, files=[good]).status_code == 413
    turn.side_effect = runner_service.AgentTurnError("private")
    error = client.post(url, data={"text": "hi"})
    assert error.status_code == 502 and "private" not in error.text
    error = client.post("/api/session", json={"policy_number": "private" * 100})
    assert error.status_code == 422 and "private" not in error.text


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
def test_photo_validation_does_not_require_image_math(monkeypatch, fmt):
    """Only decoders are needed. Never evaluate arithmetic on submitted images."""
    import sys
    from io import BytesIO

    from client_portal.routers import validate_photo
    from PIL import Image

    data = BytesIO()
    Image.new("RGB", (8, 8)).save(data, format=fmt)
    for module in ("PIL.ImageMath", "PIL._imagingmath"):
        monkeypatch.setitem(sys.modules, module, None)
    validate_photo(data.getvalue(), "image/" + fmt.lower())


def test_adjuster_only_reads_matching_vin(local_store):
    pending_claim(local_store)
    local_store.collection("escalations").document("CLM-1").set(
        {"policy": {"policyholder_id": "owner"}, "evidence": {"vin": "REPORTED"}}, merge=True
    )
    record = local_store.collection("policies").document("POL-1")
    record.set({"policyholder_id": "other", "vin": "UNRELATED"})
    staff = TestClient(adjuster_app)
    path = "/api/claims/CLM-1"
    assert "UNRELATED" not in staff.get(path).text
    record.set({"policyholder_id": "owner", "vin": "STORED"})
    detail = staff.get(path).json()
    assert detail["policy"]["vin"] == "STORED"
    assert detail["evidence"]["vin"] == "REPORTED"
    assert "STORED" not in staff.get("/api/queue").text
    assert "STORED" not in str(local_store.read("escalations", "CLM-1"))
    assert TestClient(client_app).get(path).status_code == 404


def test_replies_and_saved_history_do_not_repeat_vin(local_store, monkeypatch):
    vin = "5YJSA1E26HF000789"
    monkeypatch.setattr(runner_service, "start_session", AsyncMock(return_value="sid"))
    monkeypatch.setattr(
        runner_service,
        "send_turn",
        AsyncMock(
            return_value=runner_service._empty_result()
            | {"reply_text": f"VIN (**{vin}**) and demo123"}
        ),
    )
    c = TestClient(client_app)
    c.post("/api/session", json={}).raise_for_status()
    text = f"My VIN is {vin}. VIN DEMO123"
    reply = c.post("/api/session/sid/message", data={"text": text}).json()["reply_text"]
    assert vin not in reply and "demo123" not in reply
    transcript = c.get("/api/session/sid/history").json()["transcript"]
    assert all(vin not in row["text"] for row in transcript if row["role"] == "assistant")
    assert any(row["text"] == text for row in transcript if row["role"] == "customer")


def test_relative_time_handles_offsets():
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed to exercise the browser formatter")
    source = (
        Path(__file__).resolve().parents[4] / "shared/frontend/adjuster-portal/js/format.js"
    ).read_text()
    subprocess.run(
        [
            node,
            "-e",
            source
            + """
const assert=require('node:assert/strict');
Date.now=()=>Date.parse('2026-12-01T12:00:00Z');
for (const value of ['2026-12-01T11:45:00.000000+00:00','2026-12-01T11:45:00Z',
                     '2026-12-01T06:45:00-05:00','2026-12-01T11:45:00'])
  assert.equal(relativeTime(value),'15m ago');
for (const invalid of ['',null,'not a date']) assert.equal(relativeTime(invalid),'—');
""",
        ],
        check=True,
    )


@pytest.mark.parametrize(
    "app,folder", [(client_app, "customer-portal"), (adjuster_app, "adjuster-portal")]
)
def test_shared_frontend(app, folder):
    root = Path(__file__).resolve().parents[4] / "shared/frontend" / folder
    client = TestClient(app)
    assert client.get("/").content == (root / "index.html").read_bytes()
    for asset in root.rglob("*"):
        if asset.suffix in {".html", ".css", ".js"}:
            response = client.get("/" + asset.relative_to(root).as_posix())
            assert response.status_code == 200
            assert response.content == asset.read_bytes()
