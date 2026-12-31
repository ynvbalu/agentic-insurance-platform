"""Build new OTLP spans from fixed portal labels. Never serialize the original spans."""

import logging
from collections.abc import Sequence
from time import sleep

import httpx
from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.sdk.util.instrumentation import InstrumentationScope
from opentelemetry.trace import SpanContext, Status, StatusCode

from .settings import Destination

_LOG = logging.getLogger(__name__)

# FastAPI's registered route templates, never URLs or values supplied by a caller.
ROUTES = {
    "customer": {
        "/api/session": ("customer.start", "new_session"),
        "/api/session/{session_id}/message": ("customer.message", "customer_turn"),
        "/api/session/{session_id}/history": ("customer.history", "session_lookup"),
    },
    "adjuster": {
        "/api/policies": ("adjuster.policy", "policy_request"),
        "/api/queue": ("adjuster.queue", "review_queue"),
        "/api/claims/{claim_id}": ("adjuster.review", "review_request"),
        "/api/claims/{claim_id}/decision": ("adjuster.decision", "decision_request"),
        "/api/claims/{claim_id}/photos/{index}": ("adjuster.photo", "evidence_request"),
        "/api/history": ("adjuster.history", "history_request"),
    },
}


class PortalExporter(SpanExporter):
    def __init__(self, role: str, target: Destination):
        self._operations = dict(ROUTES[role].values())
        self._resource = Resource({"service.name": "claims-" + role})
        self._endpoint = target.endpoint
        self._client = httpx.Client(
            headers={"Content-Type": "application/x-protobuf", **target.headers},
            follow_redirects=False,
            trust_env=False,
            timeout=httpx.Timeout(2.0, connect=0.5),
        )

    def _project(self, span: ReadableSpan) -> ReadableSpan | None:
        label = self._operations.get(span.name)
        ctx = span.context
        if label is None or not ctx or not ctx.is_valid or span.parent is not None:
            return None
        code = (span.attributes or {}).get("claims.http")
        if type(code) is not int or not 100 <= code <= 599:
            return None
        failed = code >= 400
        attrs = {
            "langfuse.environment": "local",
            "langfuse.trace.name": span.name
            if span.name.startswith("adjuster.")
            else "insurance-claim",
            "langfuse.trace.metadata.implementation": "python",
            "langfuse.observation.type": "span",
            "langfuse.observation.input": label,
            "langfuse.observation.output": "failed" if failed else "ok",
            "langfuse.observation.metadata.http": str(code),
        }
        if failed:
            attrs["langfuse.observation.level"] = "ERROR"
        # No user attributes, trace state, events, links, baggage or error descriptions.
        return ReadableSpan(
            name=span.name,
            context=SpanContext(ctx.trace_id, ctx.span_id, False, ctx.trace_flags),
            resource=self._resource,
            attributes=attrs,
            status=Status(StatusCode.ERROR if failed else StatusCode.OK),
            start_time=span.start_time,
            end_time=span.end_time,
            instrumentation_scope=InstrumentationScope("claims"),
        )

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        try:
            safe = [item for span in spans if (item := self._project(span)) is not None]
            if not safe:
                return SpanExportResult.SUCCESS
            payload = encode_spans(safe).SerializeToString()
            for attempt in range(2):
                try:
                    with self._client.stream("POST", self._endpoint, content=payload) as response:
                        if response.is_success:
                            return SpanExportResult.SUCCESS
                        if response.status_code not in {429, 502, 503, 504}:
                            break
                except httpx.TransportError:
                    pass
                if attempt == 0:
                    sleep(0.1)
        except Exception:
            # Never pass an exception (which could contain headers) to the SDK logger.
            pass
        _LOG.warning("Local trace batch delivery failed.")
        return SpanExportResult.FAILURE

    def shutdown(self) -> None:
        self._client.close()
