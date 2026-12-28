"""Run isolated HTTP regressions with scripted Java models and synthetic evidence."""

import json
import os
import socket
import sqlite3
import struct
import subprocess
import uuid
import zlib
from contextlib import ExitStack, closing
from pathlib import Path

import httpx

if not __debug__:
    raise SystemExit("Enable assertions for regression tests")
os.chdir(Path(__file__).resolve().parents[1])
os.umask(0o077)
run = "browser-" + uuid.uuid4().hex[:6]
f = Path(".local") / run
f.mkdir(mode=0o700, parents=True)
os.environ["CLAIMS_TEST_RUN"] = run
out = f / "negative.json"
print(run)


def launch(action):
    subprocess.run(["./demo-java", action], check=True)


def client(port):
    base = f"http://127.0.0.1:{port}"
    return httpx.Client(
        base_url=base, headers={"Origin": base}, trust_env=False, timeout=20
    )


# Reserve distinct loopback ports together, then release them for the launcher.
with ExitStack() as stack:
    sockets = [stack.enter_context(socket.socket()) for _ in range(3)]
    for listener in sockets:
        listener.bind(("127.0.0.1", 0))
    runtime, adjuster, customer = [s.getsockname()[1] for s in sockets]
os.environ["CLAIMS_TEST_PORTS"] = f"{runtime},{adjuster},{customer}"
a, c, other = client(adjuster), client(customer), client(customer)
photos = [
    p.read_bytes()
    for p in sorted(
        Path("../../shared/data/sample-photos/CLM-93776584").glob("*.webp")
    )
][:3]
policy = {
    "policyholder_name": "Test Driver",
    "vin": "DEMO-1",
    "listed_drivers": ["Test Driver"],
    "collision": True,
    "comprehensive": True,
    "deductible": 500,
    "limits": 5000,
    "effective_date": "2026-01-01",
    "expiration_date": "2026-12-31",
    "exclusions": [],
}


def docs(k):
    with closing(
        sqlite3.connect(
            (f / "claims-java.sqlite3").resolve().as_uri() + "?mode=ro", uri=True
        )
    ) as db:
        return [
            json.loads(x[0])
            for x in db.execute(
                "select document from documents where collection=?", (k,)
            )
        ]


def state():
    """Policy, file, turn, review and decision counts in this test directory only."""
    return [
        len(docs("policies")),
        sum(p.is_file() for p in (f / "photos").rglob("*")),
        sum(len(s["events"]) for s in docs("java_sessions")),
        len(docs("escalations")),
        len(docs("claims_log")),
    ]


def logs():
    ev = []
    for p in f.glob("*.log"):
        for line in p.read_text().splitlines():
            if not line.startswith("{"):
                continue
            d = json.loads(line)
            if d.get("logger_name") != "claims.workflow":
                continue
            assert not any(
                value in line
                for value in [
                    "Test Driver",
                    "DEMO-1",
                    "POL-",
                    "CLM-",
                    "Invalid input test",
                    "Junction",
                    "sample.webp",
                ]
            )
            ev.append(
                dict(
                    service=p.stem,
                    **{
                        k: d[k]
                        for k in (
                            "@timestamp",
                            "turn_id",
                            "stage",
                            "result",
                            "reason_code",
                            "http_status",
                            "duration_ms",
                        )
                        if k in d
                    },
                )
            )
    return sorted(ev, key=lambda row: row["@timestamp"])


def session():
    r = c.post("/api/session", json={})
    r.raise_for_status()
    return "/api/session/" + r.json()["session_id"]


def msg(text="", images=(), key=None):
    return c.post(
        path + "/message",
        headers={"Idempotency-Key": key or str(uuid.uuid4())},
        data={"text": text},
        files=[("images", ("sample.webp", b, "image/webp")) for b in images],
    )


cases = []


def check(label, call, status, reason=None, expect=None):
    before = state()
    n = len(logs())
    r = call()
    after = state()
    ev = logs()[n:]
    for e in ev:
        uuid.UUID(e["turn_id"])
    delta = [y - x for x, y in zip(before, after)]
    codes = {e["reason_code"] for e in ev if "reason_code" in e}
    expected = {reason} if reason else set()
    ok = (
        r.status_code == status
        and delta == (expect or [0] * 5)
        and codes == expected
        and all(e.get("http_status") == status for e in ev if "reason_code" in e)
    )
    cases.append(
        {
            "label": label,
            "status": r.status_code,
            "expected": status,
            "expected_reason": reason,
            "ok": ok,
            "delta": delta,
            "events": ev,
        }
    )
    out.write_text(json.dumps(cases, indent=2))
    print(label, r.status_code, sorted(codes), "PASS" if ok else "FAIL", flush=True)
    assert ok, label
    if reason in ("CLAIM_DETAILS_REQUIRED", "POLICY_DETAILS_REQUIRED"):
        assert not r.json().get("outcome") and not any(
            e["stage"].startswith("assessment.") for e in ev
        )
    if status == 413:
        assert r.json()["detail"] == "Photo exceeds the 10 MB limit"
        assert not any(e["service"] == "runtime" for e in ev)
    return r


def create(**changes):
    return a.post("/api/policies", json={**policy, **changes})


def image(size):
    # Use a real PNG with a variable-length text chunk to hit the exact byte boundary.
    def chunk(t, b):
        return struct.pack(">I", len(b)) + t + b + struct.pack(">I", zlib.crc32(t + b))

    start = bytes.fromhex("89504e470d0a1a0a") + chunk(
        b"IHDR", struct.pack(">IIBBBBB", 2048, 1700, 8, 2, 0, 0, 0)
    )
    end = chunk(
        b"IDAT", zlib.compress((bytes([0]) + bytes([100, 150, 200]) * 2048) * 1700, 0)
    ) + chunk(b"IEND", b"")
    result = (
        start
        + chunk(
            b"tEXt", b"Info" + bytes([0]) + b"a" * (size - len(start) - len(end) - 17)
        )
        + end
    )
    assert len(result) == size
    return result


def upload(size):
    return c.post(
        path + "/message", files={"images": ("sample.png", image(size), "image/png")}
    )


try:
    launch("start")
    check(
        "Missing policy fields",
        lambda: a.post("/api/policies", json={}),
        422,
        "INVALID_POLICY",
    )
    check(
        "Reversed coverage dates",
        lambda: create(expiration_date="2025-01-01"),
        400,
        "INVALID_POLICY_DATES",
    )
    check("Negative policy limit", lambda: create(limits=-1), 400, "INVALID_COVERAGE")
    pol = create().json()["policy_number"]
    path = session()
    other.post("/api/session", json={}).raise_for_status()
    check(
        "Different customer session",
        lambda: other.get(path + "/history"),
        404,
        "SESSION_NOT_FOUND",
    )
    check(
        "Invalid request ID",
        lambda: msg("test", key="invalid"),
        400,
        "INVALID_REQUEST_ID",
    )
    check(
        "Message over 8,000 characters",
        lambda: msg("x" * 8001),
        422,
        "MESSAGE_TOO_LONG",
    )
    check(
        "Corrupt photo in a batch",
        lambda: msg("images", [photos[0], b"not a photo"]),
        400,
        "INVALID_PHOTO",
    )
    check(
        "Seven photos", lambda: msg("images", [photos[0]] * 7), 400, "TOO_MANY_PHOTOS"
    )
    check(
        "Foreign origin",
        lambda: c.post(
            path + "/message",
            headers={"Origin": "https://example.invalid"},
            data={"text": "test"},
        ),
        403,
        "ORIGIN_REJECTED",
    )
    check(
        "PNG exactly 10 MiB",
        lambda: upload(10485760),
        200,
        "CLAIM_DETAILS_REQUIRED",
        [0, 1, 1, 0, 0],
    )
    check("PNG one byte over", lambda: upload(10485761), 413, "PHOTO_TOO_LARGE")
    path = session()
    check(
        "Photo larger than 10 MB",
        lambda: msg("image", [photos[0] + bytes(10 * 1024 * 1024)]),
        413,
        "PHOTO_TOO_LARGE",
    )
    first = f"My policy is {pol}. I had a collision."
    text = "VIN DEMO-1. Test Driver at Junction on 2026-09-03. Front impact with suspension noise. Not drivable, no injuries, no other party, no police report."
    check(
        "One photo only",
        lambda: msg(first + " " + text, photos[:1]),
        200,
        "CLAIM_DETAILS_REQUIRED",
        [0, 1, 1, 0, 0],
    )
    for title, body, stage in [
        (
            "Unknown policy",
            first.replace(pol, "POL-UNKNOWN") + " " + text,
            "policy_details_required",
        ),
        (
            "Wrong VIN",
            first + " " + text.replace("DEMO-1", "DEMO-9"),
            "policy_details_required",
        ),
        ("Missing incident details", first + " VIN DEMO-1.", "claim_details_required"),
    ]:
        path = session()
        check(
            title,
            lambda body=body: msg(body, photos),
            200,
            stage.upper(),
            [0, 3, 1, 0, 0],
        )
    path = session()
    key = str(uuid.uuid4())
    check(
        "Missing photos",
        lambda: msg(first, key=key),
        200,
        "CLAIM_DETAILS_REQUIRED",
        [0, 0, 1, 0, 0],
    )
    check(
        "Changed retry payload",
        lambda: msg(first + " New text.", key=key),
        409,
        "REQUEST_CONFLICT",
    )
    launch("restart-runtime")
    key = str(uuid.uuid4())
    result = check(
        "Resume after restart",
        lambda: msg(text, photos, key),
        200,
        None,
        [0, 3, 1, 1, 0],
    )
    assert result.json()["outcome"]["status"] == "pending_review"
    claim = result.json()["claim_id"]
    replay = check("Identical retry", lambda: msg(text, photos, key), 200, None)
    assert replay.json() == result.json()
    assert {e["turn_id"] for case in cases[-2:] for e in case["events"]} == {key}
    assert sum(e["stage"] == "escalation.persist" for e in cases[-2]["events"]) == 1
    assert not any(e["stage"].endswith(".model") for e in cases[-1]["events"])
    check("Second submission", lambda: msg(text), 409, "CLAIM_ALREADY_SUBMITTED")
    check(
        "Missing photo index",
        lambda: a.get("/api/claims/" + claim + "/photos/9"),
        404,
        "PHOTO_NOT_FOUND",
    )
    for title, amount, reason in [
        ("Above the $5,000 limit", 5001, "APPROVAL_EXCEEDS_POLICY_LIMIT"),
        ("Negative approval amount", -1, "NEGATIVE_APPROVAL_AMOUNT"),
        ("Missing approval amount", None, "APPROVAL_AMOUNT_REQUIRED"),
    ]:
        payload = {"action": "approve", "reason": "Invalid input test"}
        if amount is not None:
            payload["amount"] = amount
        check(
            title,
            lambda payload=payload: a.post(
                "/api/claims/" + claim + "/decision", json=payload
            ),
            400,
            reason,
        )
    assert len(docs("escalations")) == 1
    assert (
        len(a.get("/api/queue").json()) == 1
        and not docs("claims_log")
        and docs("escalations")[0]["status"] == "pending_review"
    )
    print(f"{len(cases)} checks passed. Private evidence: {out}")
finally:
    for connection in (a, c, other):
        connection.close()
    launch("stop")
