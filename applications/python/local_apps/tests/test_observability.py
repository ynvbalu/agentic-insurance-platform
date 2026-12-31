"""No live credentials or external collectors. Exercise both portals and decode OTLP bytes."""

import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread
from time import time_ns

import httpx
import pytest
from adjuster_portal.app import app as adjuster
from claims_observability import PortalTracing, settings
from claims_observability.exporter import PortalExporter
from client_portal import runner_service
from client_portal.app import app as customer
from fastapi.testclient import TestClient
from google.adk.models.llm_response import LlmResponse
from google.genai import types
from insurance_claim_agent.model import ClaimsMistral
from opentelemetry import trace
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import Event as SpanEvent
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SpanExportResult
from opentelemetry.sdk.util.instrumentation import InstrumentationScope

MARKER = "private-marker"
REGION = "https://us.cloud.langfuse.com"


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("LANGFUSE_ENABLED", "true")
    monkeypatch.delenv("CLAIMS_TRACE_LOOPBACK_PORT", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_ARN", raising=False)
    monkeypatch.setattr("portal_auth.workspace_root", lambda: tmp_path)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "https://invalid.example")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "leak=" + MARKER)
    monkeypatch.setenv("OTEL_RESOURCE_ATTRIBUTES", "private=" + MARKER)


@pytest.fixture
def config(tmp_path):
    file = tmp_path / "langfuse.env"
    file.write_text(
        f"LANGFUSE_BASE_URL={REGION}\nLANGFUSE_PROJECT_ID={MARKER}\n"
        f"LANGFUSE_SECRET_KEY=sk-lf-{MARKER}\nLANGFUSE_TRACING_ENVIRONMENT=local\n"
    )
    file.chmod(0o600)
    return file


@pytest.mark.parametrize("value", [None, "false", "TRUE", "1"])
def test_requires_opt_in_before_reading_file(value, config, monkeypatch):
    if value is None:
        monkeypatch.delenv("LANGFUSE_ENABLED")
    else:
        monkeypatch.setenv("LANGFUSE_ENABLED", value)
    monkeypatch.setattr(settings, "_private_file", lambda _: pytest.fail("read credentials"))
    assert settings.destination(config) is None


@pytest.mark.parametrize(
    "bad",
    [
        "http://us.cloud.langfuse.com",
        REGION + "/extra",
        REGION + ".example.org",
        REGION + "@example.org",
        REGION + ":443",
        "http://127.0.0.1:9999",
    ],
)
def test_rejects_untrusted_hosts(config, bad):
    config.write_text(config.read_text().replace(REGION, bad))
    assert PortalTracing.configured("customer", config) is None


def test_local_settings_are_private_and_fail_closed(config, monkeypatch, caplog):
    link = config.with_suffix(".link")
    link.symlink_to(config)
    assert PortalTracing.configured("customer", link) is None
    config.chmod(0o644)
    assert PortalTracing.configured("customer", config) is None
    config.chmod(0o600)
    content = config.read_text()
    for invalid in [content.replace("local", "aws"), content.replace("sk-lf-", ""), content * 2]:
        config.write_text(invalid)
        assert PortalTracing.configured("customer", config) is None
    config.write_text(content)
    monkeypatch.setenv("LANGFUSE_SECRET_ARN", "unused")
    assert settings.destination(config) is None
    monkeypatch.delenv("LANGFUSE_SECRET_ARN")
    for port in ("443", "65536", "8888/redirect", "invalid"):
        monkeypatch.setenv("CLAIMS_TRACE_LOOPBACK_PORT", port)
        assert PortalTracing.configured("customer", config) is None
    assert MARKER not in caplog.text


def test_wire_projection_drops_private_data_and_rejects_redirects(config, monkeypatch):
    requests = []

    def intercept(self, request):
        requests.append(request)
        return httpx.Response(307, headers={"Location": "https://invalid.example"})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", intercept)
    target = settings.destination(config)
    assert MARKER not in repr(target)
    exporter = PortalExporter("customer", target)
    context = trace.SpanContext(
        1, 2, False, trace.TraceFlags(1), trace.TraceState([("key", MARKER)])
    )
    base = dict(
        name="customer.start",
        context=context,
        start_time=1,
        end_time=2,
        attributes={"claims.http": 200, "langfuse.observation.input": MARKER},
        resource=Resource({"service.name": MARKER}),
        instrumentation_scope=InstrumentationScope(MARKER),
        events=[SpanEvent(MARKER)],
        links=[trace.Link(context, {"key": MARKER})],
        status=trace.Status(trace.StatusCode.ERROR, MARKER),
    )
    try:
        spans = [
            ReadableSpan(**(base | change))
            for change in (
                {},
                {"name": MARKER},
                {"parent": context},
                {"name": "adjuster.queue"},
                {"attributes": {"claims.http": 600}},
                {"attributes": {"claims.http": MARKER}},
            )
        ]
        assert exporter.export(spans) == SpanExportResult.FAILURE
    finally:
        exporter.shutdown()
    assert len(requests) == 1
    req = requests[0]
    assert req.method == "POST" and str(req.url) == REGION + "/api/public/otel/v1/traces"
    assert req.headers["authorization"] == "Bearer sk-lf-" + MARKER
    assert req.headers["langfuse-project-id"] == MARKER
    assert req.headers["x-langfuse-ingestion-version"] == "4"
    assert "leak" not in req.headers and MARKER.encode() not in req.content
    (resource,) = ExportTraceServiceRequest.FromString(req.content).resource_spans
    (scope,) = resource.scope_spans
    (span,) = scope.spans
    assert not (span.events or span.links or span.trace_state or span.status.message)
    assert span.name == "customer.start" and scope.scope.name == "claims"


@pytest.fixture
def receiver(monkeypatch):
    batches = []

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            batches.append((self.path, self.headers, body))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Receiver) as server:
        monkeypatch.setenv("CLAIMS_TRACE_LOOPBACK_PORT", str(server.server_port))
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield batches
        finally:
            server.shutdown()
            thread.join()


def claim_turns(client, monkeypatch):
    """Use real ADK and SQLite. Only the model responses are scripted."""
    turns = 0

    async def scripted(self, llm_request, stream=False):
        nonlocal turns
        turns += 1
        part = types.Part(text=MARKER + " response")
        if turns == 2:
            # Resume the existing workflow after the initial intake question.
            part = types.Part(
                function_call=types.FunctionCall(name="finish_task", args={"result": "Complete"})
            )
        yield LlmResponse(content=types.Content(role="model", parts=[part]))

    monkeypatch.setattr(ClaimsMistral, "generate_content_async", scripted)
    monkeypatch.setattr(runner_service, "_local_runner", None)
    response = client.post("/api/session", json={"policy_number": MARKER})
    assert response.status_code == 200
    sid = response.json()["session_id"]
    result = client.post(f"/api/session/{sid}/message", data={"text": MARKER})
    assert result.status_code == 200 and MARKER in result.json()["reply_text"]
    assert turns == 5
    history = client.get(f"/api/session/{sid}/history").json()
    assert [row["role"] for row in history["transcript"]] == ["assistant", "customer", "assistant"]
    return sid


def test_both_portals_export_only_fixed_labels_on_loopback(local_store, receiver, monkeypatch):
    original = trace.get_tracer_provider()
    monkeypatch.setattr(settings, "_private_file", lambda _: pytest.fail("read credentials"))
    with TestClient(customer) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/api/identity").status_code == 200
        sid = claim_turns(client, monkeypatch)
    with TestClient(adjuster) as reviewer:
        assert reviewer.get("/api/queue", params={"q": MARKER}).status_code == 200
        assert reviewer.get("/api/claims/" + MARKER).status_code == 404
    assert trace.get_tracer_provider() is original
    exported = []
    for path, headers, data in receiver:
        assert path == "/v1/traces" and headers["Content-Type"] == "application/x-protobuf"
        assert "Authorization" not in headers and "langfuse-project-id" not in headers
        assert MARKER.encode() not in data and sid.encode() not in data
        for group in ExportTraceServiceRequest.FromString(data).resource_spans:
            (service,) = group.resource.attributes
            for scope in group.scope_spans:
                for span in scope.spans:
                    attrs = {a.key: a.value.string_value for a in span.attributes}
                    assert service.value.string_value == "claims-" + span.name.split(".")[0]
                    assert attrs["langfuse.environment"] == "local"
                    assert attrs["langfuse.trace.metadata.implementation"] == "python"
                    assert (
                        not span.parent_span_id
                        and span.end_time_unix_nano >= span.start_time_unix_nano
                    )
                    exported.append((span.name, attrs["langfuse.observation.metadata.http"]))
    assert exported == [
        ("customer.start", "200"),
        ("customer.message", "200"),
        ("customer.history", "200"),
        ("adjuster.queue", "200"),
        ("adjuster.review", "404"),
    ]


def test_cloud_mode_skips_local_configuration(monkeypatch):
    monkeypatch.setenv("CLAIMS_AWS_IMAGE", "1")
    monkeypatch.setattr(settings, "_private_file", lambda _: pytest.fail("read credentials"))
    with TestClient(customer) as client:
        assert customer.state.tracing is None
        assert client.get("/healthz").status_code == 200


@pytest.mark.parametrize("mode", ["disabled", "unconfigured", "refused"])
def test_claim_turns_survive_unavailable_exporter(mode, local_store, monkeypatch, caplog):
    with socket.socket() as unused:
        # Reserve a local non-listening port so no other process can receive this test.
        unused.bind(("127.0.0.1", 0))
        if mode == "disabled":
            monkeypatch.setenv("LANGFUSE_ENABLED", "false")
        if mode == "refused":
            monkeypatch.setenv("CLAIMS_TRACE_LOOPBACK_PORT", str(unused.getsockname()[1]))
        with TestClient(customer) as client:
            assert bool(customer.state.tracing) is (mode == "refused")
            claim_turns(client, monkeypatch)
        assert ("Local trace batch delivery failed" in caplog.text) is (mode == "refused")


def test_slow_exporter_does_not_block_requests_or_retry_forever(monkeypatch, config):
    entered, release = Event(), Event()
    attempts = []

    def unavailable(self, request):
        attempts.append(
            len(
                ExportTraceServiceRequest.FromString(request.content)
                .resource_spans[0]
                .scope_spans[0]
                .spans
            )
        )
        entered.set()
        release.wait(5)
        return httpx.Response(503)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", unavailable)
    tracing = PortalTracing.configured("customer", config)
    try:
        for _ in range(32):
            tracing.record("/api/session", 200, time_ns())
        assert entered.wait(3)
        for _ in range(500):
            tracing.record("/api/session", 200, time_ns())
        assert len(attempts) == 1
    finally:
        release.set()
        tracing.close()
    # First batch plus at most eight queued batches, with one retry per batch.
    assert 2 <= len(attempts) <= 18
    assert max(attempts) <= 32
