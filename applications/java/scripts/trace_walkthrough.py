"""Verify a real scripted Java claim against OTLP on loopback. Optional one-trace cloud check."""

import argparse
import json
import os
import socket
import sqlite3
import subprocess
import threading
import uuid
from collections import Counter, defaultdict
from contextlib import ExitStack, closing, contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)

ROOT = Path(__file__).resolve().parents[1]
OBS = "langfuse.observation."
META = OBS + "metadata."
POLICY = {
    "policyholder_name": "Test Driver",
    "vin": "DEMO-1",
    "listed_drivers": ["Test Driver"],
    "collision": True,
    "comprehensive": True,
    "deductible": 500,
    "limits": 5000,
    "exclusions": [],
    "effective_date": "2026-01-01",
    "expiration_date": "2026-12-31",
}
DETAILS = (
    "VIN DEMO-1. Test Driver at Junction on 2026-09-03. Front impact with suspension noise. "
    "Not drivable, no injuries, no other party, no police report."
)
AGENTS = ["intake", "assessment", "escalation", "reply"]


# Only the fields expected for these scripted requests are allowed on loopback.
TRACE_FIELDS = {
    "langfuse.environment",
    "langfuse.trace.name",
    "langfuse.trace.metadata.implementation",
    "langfuse.trace.metadata.submission_trace_id",
    OBS + "type",
    OBS + "input",
    OBS + "output",
    OBS + "level",
    OBS + "model.name",
    META + "order",
    META + "attempt",
    META + "retry",
    META + "photos",
    META + "http",
}


def fields(span):
    attrs = {item.key: item.value.string_value for item in span.attributes}
    assert len(attrs) == len(span.attributes) and attrs.keys() <= TRACE_FIELDS, (
        "Unexpected or duplicate trace attribute"
    )
    assert all(attrs.values()), "Missing string value in trace attributes"
    return attrs


@contextmanager
def receiver(batches, outage=False):
    invalid = threading.Event()

    class Receiver(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            if (
                self.path != "/v1/traces"
                or not 0 < length <= 262144
                or self.headers.get_content_type() != "application/x-protobuf"
                or any(
                    name in self.headers
                    for name in (
                        "Authorization",
                        "Cookie",
                        "langfuse-project-id",
                        "baggage",
                    )
                )
                or "canary" in str(self.headers).lower()
            ):
                invalid.set()
                self.send_error(400)
                return
            batches.append(self.rfile.read(length))
            self.send_response(503 if outage else 200)
            self.end_headers()

    with HTTPServer(("127.0.0.1", 0), Receiver) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()
        assert not invalid.is_set(), "Unexpected trace request or private header"


@contextmanager
def services(run, ports, capture=None, cloud=False):
    env = dict(
        os.environ, CLAIMS_TEST_RUN=run, CLAIMS_TEST_PORTS=",".join(map(str, ports))
    )
    env.pop("CLAIMS_TRACE_LOOPBACK_PORT", None)
    env["LANGFUSE_ENABLED"] = "true" if cloud else "false"
    if capture:
        env["CLAIMS_TRACE_LOOPBACK_PORT"] = str(capture)
    subprocess.run(["./demo-java", "start"], env=env, check=True)
    try:
        yield
    finally:
        subprocess.run(["./demo-java", "stop"], env=env, check=True)


def client(port):
    base = f"http://127.0.0.1:{port}"
    return httpx.Client(
        base_url=base, headers={"Origin": base}, trust_env=False, timeout=30
    )


def verify_local(directory, key):
    with closing(
        sqlite3.connect(
            (directory / "claims-java.sqlite3").as_uri() + "?mode=ro", uri=True
        )
    ) as db:

        def records(collection):
            return [
                json.loads(r[0])
                for r in db.execute(
                    "SELECT document FROM documents WHERE collection=?", (collection,)
                )
            ]

        (session,) = records("java_sessions")
        assert [e["state"] for e in session["events"]] == [
            "waiting",
            "waiting",
            "completed",
        ]
        handoffs = session["receipts"][key]["completed"]["handoffs"]
        assert [h["from"] for h in handoffs] == AGENTS[:-1]
        assert [r["status"] for r in records("escalations")] == ["pending_review"]
        assert not records("claims_log")
        (link,) = records("trace_submissions")
    lines = (directory / "runtime.log").read_text().splitlines()
    events = [json.loads(line) for line in lines if line.startswith("{")]
    stages = [
        e["stage"]
        for e in events
        if e.get("turn_id") == key and e["message"] == "claims.step"
    ]
    assert [s.split(".")[0] for s in stages if s.endswith(".model")] == AGENTS
    assert stages.count("escalation.persist") == 1
    print(
        "Local checkpoint: 3 handoffs, 4 model stages, 1 submission, pending review, no decision."
    )
    return link["trace"]


def audited_batches(batches, outage, private_markers=()):
    """Count identical retries only after scanning every transmission, including failures."""
    assert batches, "No local trace export attempts"
    for batch in batches:
        lower = batch.lower()
        assert not any(
            needle.lower() in lower
            for needle in (
                b"DEMO-1",
                b"Test Driver",
                b"Junction",
                b"2026-09-03",
                b"claim_id",
                b"POL-",
                b"CUST-",
                b"CLM-",
                b"evidence://",
                b"local-demo",
                b"sample.webp",
                b"Front impact",
                b"API_KEY",
                b"CANARY",
                b"data:image",
                b"RIFF",
                b"claims_local",
                b"Bearer ",
                b"sk-lf-",
                *private_markers,
            )
        ), "Private marker in trace payload"
    counts = Counter(batches)
    expected = 2 if outage else 1
    assert all(n == expected for n in counts.values()), "Unexpected trace attempt count"
    return counts


def verify_wire(batches, trace, outage, private_markers):
    groups = defaultdict(list)
    counts = audited_batches(batches, outage, private_markers)
    services_seen = set()
    for batch in counts:
        for resource in ExportTraceServiceRequest.FromString(batch).resource_spans:
            (service,) = resource.resource.attributes
            assert service.key == "service.name"
            services_seen.add(service.value.string_value)
            for scope in resource.scope_spans:
                assert scope.scope.name == "claims" and not scope.scope.attributes
                for span in scope.spans:
                    assert (
                        not span.events and not span.links and not span.status.message
                    )
                    assert (
                        not span.trace_state
                        and span.end_time_unix_nano >= span.start_time_unix_nano
                    )
                    attrs = fields(span)
                    assert attrs["langfuse.environment"] == "local"
                    assert attrs["langfuse.trace.metadata.implementation"] == "java"
                    groups[span.trace_id.hex()].append(span)
    assert services_seen == {"claims-customer", "claims-runtime", "claims-adjuster"}
    for spans in groups.values():
        spans.sort(key=lambda s: int(fields(s)[META + "order"]))
        assert [int(fields(s)[META + "order"]) for s in spans] == list(
            range(1, len(spans) + 1)
        )
        assert not spans[0].parent_span_id
    assert trace in groups, "Submission trace missing from loopback"
    spans = groups[trace]
    expected = [
        ("customer.message", None),
        ("runtime.invoke", 0),
        ("intake", 1),
        ("check_photos", 2),
        ("identify_policy", 2),
        ("verify_coverage", 2),
        ("model.text", 2),
        ("collect_incident", 2),
        ("handoff.intake.assessment", 1),
        ("assessment", 1),
        ("model.vision", 9),
        ("assess_damage", 9),
        ("handoff.assessment.escalation", 1),
        ("escalation", 1),
        ("model.text", 13),
        ("submit_claim", 13),
        ("handoff.escalation.reply", 1),
        ("reply", 1),
        ("model.text", 17),
    ]
    assert [s.name for s in spans] == [name for name, _ in expected]
    for span, (_, parent) in zip(spans, expected, strict=True):
        if parent is not None:
            assert span.parent_span_id == spans[parent].span_id
        attrs = fields(span)
        assert attrs[OBS + "input"] and attrs[OBS + "output"]
        assert span.status.code != 2
        if span.name.startswith("model."):
            assert attrs[OBS + "model.name"] == "offline-three-photo-fixture"
            assert (
                OBS + "usage_details" not in attrs and OBS + "cost_details" not in attrs
            )
        if span.name.startswith("handoff."):
            assert attrs[OBS + "output"] == "delivered"
        print(
            attrs[META + "order"], span.name, attrs[OBS + "type"], attrs[OBS + "output"]
        )
    assert fields(spans[10])[META + "photos"] == "3"
    assert fields(spans[15])[OBS + "output"] == "pending_review"
    (review,) = [s for g in groups.values() for s in g if s.name == "adjuster.review"]
    assert review.trace_id.hex() != trace and not review.parent_span_id
    assert fields(review)["langfuse.trace.metadata.submission_trace_id"] == trace
    messages = [g for g in groups.values() if g[0].name == "customer.message"]
    assert any(
        [s.name for s in g] == ["customer.message", "runtime.invoke", "intake"]
        and fields(g[-1])[OBS + "output"] == "waiting_details"
        and g[-1].status.code != 2
        for g in messages
    ), "Incomplete requests must end at intake as waiting_details"
    assert any(
        len(g) == 2 and fields(g[-1]).get(META + "retry") == "receipt_replay"
        for g in messages
    )
    assert any(
        len(g) == 1
        and g[0].status.code == 2
        and fields(g[0]).get(META + "http") == "409"
        for g in messages
    )
    print(
        f"Loopback HTTP {503 if outage else 200}: {len(batches)} transmissions, "
        f"{len(counts)} distinct batches, {len(groups)} traces. No private markers."
    )
    print(
        "Passed: ordered parents, redaction, intake pause, replay, rejection and separate review."
    )


def main():
    if not __debug__:
        raise SystemExit("Enable assertions for trace verification.")
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--collector-outage",
        action="store_true",
        help="Fail every loopback export with HTTP 503 and verify bounded retries",
    )
    mode.add_argument(
        "--langfuse-once",
        action="store_true",
        help="Export only the final scripted turn",
    )
    args = parser.parse_args()
    cloud = args.langfuse_once
    if cloud and os.getenv("LANGFUSE_ENABLED") != "true":
        raise SystemExit(
            "Cloud verification requires explicit LANGFUSE_ENABLED=true and prior approval."
        )
    os.chdir(ROOT)
    os.umask(0o077)
    run = "browser-" + uuid.uuid4().hex[:6]
    directory = ROOT / ".local" / run
    directory.mkdir(mode=0o700, parents=True)
    print("Private run:", run, flush=True)
    batches = []
    with ExitStack() as stack:
        port = (
            None
            if cloud
            else stack.enter_context(receiver(batches, args.collector_outage))
        )
        with ExitStack() as reserved:
            sockets = [reserved.enter_context(socket.socket()) for _ in range(3)]
            for s in sockets:
                s.bind(("127.0.0.1", 0))
            ports = [s.getsockname()[1] for s in sockets]
        adjuster = stack.enter_context(client(ports[1]))
        customer = stack.enter_context(client(ports[2]))
        with services(run, ports, port):
            number = (
                adjuster.post("/api/policies", json=POLICY)
                .raise_for_status()
                .json()["policy_number"]
            )
            session = (
                customer.post("/api/session", json={})
                .raise_for_status()
                .json()["session_id"]
            )
            path = "/api/session/" + session + "/message"
            customer.post(
                path, data={"text": f"My policy is {number}. I had a collision."}
            ).raise_for_status()

        # The setup requests are never sent to Langfuse. Resume the actual saved session.
        key = str(uuid.uuid4())
        photos = sorted(
            Path("../../shared/data/sample-photos/CLM-93776584").glob("*.webp")
        )[:3]
        assert len(photos) == 3
        filename = "sample.webp" if cloud else "CANARY-sample.webp"
        params = {
            "headers": {"Idempotency-Key": key},
            "data": {"text": DETAILS},
            "files": [
                ("images", (filename, p.read_bytes(), "image/webp")) for p in photos
            ],
        }
        if not cloud:
            # Fake private markers on the successful path as well as the rejected turn.
            params["headers"]["baggage"] = "customer=CANARY-owner"
        with services(run, ports, port, cloud):
            result = customer.post(path, **params).raise_for_status().json()
            assert result["outcome"] == {"status": "pending_review"}
            if not cloud:
                assert customer.post(path, **params).raise_for_status().json() == result
                assert customer.post(path, data={"text": "CANARY"}).status_code == 409
                adjuster.get("/api/claims/" + result["claim_id"]).raise_for_status()
    trace = verify_local(directory, key)
    if cloud:
        print(
            "Check Langfuse for insurance-claim. Private trace ID saved in the local trace_submissions row."
        )
    else:
        markers = (number, session, key, result["claim_id"])
        verify_wire(
            batches, trace, args.collector_outage, tuple(s.encode() for s in markers)
        )


if __name__ == "__main__":
    main()
