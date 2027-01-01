"""What ends up in a trace (app/core/telemetry.py)."""

from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from app.core import telemetry
from app.services.job_base import JobContext, JobError
from app.services.jobs import enqueue
from app.services.worker import Worker


class _Failing:
    def on_enqueue(self, *_args: object) -> None: ...

    def run(self, ctx: JobContext) -> None:
        ctx.check()
        raise JobError("no such book")

    def finalize(self, *_args: object) -> None: ...


def test_requests_with_their_queries_and_jobs(
    app: FastAPI, client: TestClient, worker: Worker
) -> None:
    spans = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(spans))
    trace.set_tracer_provider(provider)
    FastAPIInstrumentor.instrument_app(
        app, excluded_urls=telemetry._EXCLUDED, exclude_spans=["receive", "send"]
    )
    telemetry._trace_queries(app.state.db.engine)
    try:
        app.middleware_stack = None  # built already, without the instrumentation
        client.get("/api/v1/health")
        client.get("/")
        assert spans.get_finished_spans() == ()

        client.get("/api/v1/libraries")
        *queries, request = spans.get_finished_spans()
        assert request.name == "GET /api/v1/libraries"
        assert queries
        for q in queries:
            assert q.name == "SELECT"
            assert q.parent is not None and q.parent.span_id == request.context.span_id

        spans.clear()
        worker.register("failing", _Failing())
        with app.state.db.sessionmaker() as s:
            enqueue(s, worker, "failing")
            s.commit()
        worker.drain()
        # One step, without the queries that ask whether it was cancelled.
        (job,) = spans.get_finished_spans()
        assert job.name == "job failing"
        assert job.status.status_code is StatusCode.ERROR
        assert job.status.description == "no such book"
    finally:
        FastAPIInstrumentor.uninstrument_app(app)
