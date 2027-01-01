"""Logs, traces and metrics for an OpenTelemetry Collector (SPEC §2).

Off unless ``OTEL_EXPORTER_OTLP_ENDPOINT`` is set; the SDK reads that and the other standard
``OTEL_*`` variables. The spans below cost next to nothing while it is off.
"""

import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import FastAPI
from opentelemetry import metrics, trace
from opentelemetry.trace import Span, SpanKind, Status, StatusCode
from sqlalchemy import Engine, event

tracer = trace.get_tracer("alexandria")

# Only the API: page loads, the bundle and the health check say nothing new.
_EXCLUDED = r"^https?://[^/]+/(?!api/),/api/v1/health$"


def start(app: FastAPI) -> None:
    """Log to stderr, and with a Collector send everything there. Call it once per process."""
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    handlers[0].setFormatter(logging.Formatter("%(levelname)s: %(name)s: %(message)s"))
    if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        handlers.append(_connect(app))
        # Errors that no route caught. Its access log stays out: every request has a trace.
        logging.getLogger("uvicorn").addHandler(handlers[1])
    for handler in handlers:
        logging.getLogger().addHandler(handler)
    for name in ("alexandria", "app"):
        logging.getLogger(name).setLevel(logging.INFO)


def _connect(app: FastAPI) -> logging.Handler:
    # Imported here, so that nothing of it loads while telemetry is off.
    from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
    from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.instrumentation.logging.handler import LoggingHandler
    from opentelemetry.sdk.logs import LoggerProvider
    from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    # The current names of the HTTP attributes, not those from before 2024.
    os.environ.setdefault("OTEL_SEMCONV_STABILITY_OPT_IN", "http")
    os.environ.setdefault("OTEL_SERVICE_NAME", "alexandria")
    resource = Resource.create()
    traces = TracerProvider(resource=resource)
    traces.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(traces)
    metrics.set_meter_provider(
        MeterProvider(
            resource=resource,
            metric_readers=[PeriodicExportingMetricReader(OTLPMetricExporter())],
        )
    )
    logs = LoggerProvider(resource=resource)
    logs.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter()))

    FastAPIInstrumentor.instrument_app(
        app, excluded_urls=_EXCLUDED, exclude_spans=["receive", "send"]
    )
    HTTPXClientInstrumentor().instrument()
    _trace_queries(app.state.db.engine)
    return LoggingHandler(logger_provider=logs)


def _trace_queries(engine: Engine) -> None:
    """Each query of a request is a step of its trace, without the values.

    Not those of jobs: a conversion asks every half second whether it was cancelled.
    """

    @event.listens_for(engine, "before_cursor_execute")
    def before(
        _conn: Any, _cursor: Any, statement: str, _params: Any, context: Any, _many: bool
    ) -> None:
        current = trace.get_current_span()
        if getattr(current, "kind", None) is not SpanKind.SERVER:
            return
        context._span = tracer.start_span(
            " ".join(statement.split(None, 1)[:1]).upper() or "query",
            kind=SpanKind.CLIENT,
            attributes={"db.system.name": "sqlite", "db.query.text": statement[:2000]},
        )

    @event.listens_for(engine, "after_cursor_execute")
    def after(
        _conn: Any, _cursor: Any, _statement: str, _params: Any, context: Any, _many: bool
    ) -> None:
        if span := getattr(context, "_span", None):
            span.end()

    @event.listens_for(engine, "handle_error")
    def failed(error: Any) -> None:
        if span := getattr(error.execution_context, "_span", None):
            span.set_status(Status(StatusCode.ERROR, type(error.original_exception).__name__))
            span.end()


@contextmanager
def job(job_type: str, job_id: int) -> Iterator[Span]:
    """One trace per background job."""
    with tracer.start_as_current_span(f"job {job_type}", attributes={"job.id": job_id}) as span:
        yield span


def job_failed(span: Span, error: str) -> None:
    span.set_status(Status(StatusCode.ERROR, error[:300]))
