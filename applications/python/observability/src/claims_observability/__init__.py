"""Private local tracing for the Python claims portals."""

import logging
from pathlib import Path
from threading import Thread

from opentelemetry.context import Context
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import ALWAYS_ON

from .exporter import ROUTES, PortalExporter
from .settings import destination

_LOG = logging.getLogger(__name__)


class PortalTracing:
    """One private SDK per FastAPI lifespan. Never install a global tracer or ADK hooks."""

    @classmethod
    def configured(cls, role: str, path: Path) -> "PortalTracing | None":
        try:
            target = destination(path)
            if target is not None:
                return cls(role, PortalExporter(role, target))
        except Exception:
            _LOG.warning("Local tracing disabled. Check private Langfuse settings.")
        return None

    def __init__(self, role: str, exporter: PortalExporter):
        self._routes = ROUTES[role]
        self._provider = TracerProvider(
            resource=Resource({"service.name": "claims-" + role}),
            sampler=ALWAYS_ON,
            shutdown_on_exit=False,
        )
        self._provider.add_span_processor(
            BatchSpanProcessor(
                exporter, max_queue_size=256, max_export_batch_size=32, schedule_delay_millis=500
            )
        )
        self._tracer = self._provider.get_tracer("claims")

    def record(self, template: str, status: int, start: int) -> None:
        try:
            operation = self._routes.get(template)
            if operation:
                # A fresh root ignores ambient baggage, incoming trace IDs and parent spans.
                self._tracer.start_span(
                    operation[0],
                    context=Context(),
                    start_time=start,
                    attributes={"claims.http": status},
                ).end()
        except Exception:
            _LOG.warning("Local trace skipped.")

    def close(self) -> None:
        # The SDK drains queued batches at shutdown. Bound the portal's wait during outages.
        worker = Thread(target=self._provider.shutdown, daemon=True)
        worker.start()
        worker.join(timeout=5)
