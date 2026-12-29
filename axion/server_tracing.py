"""Opt-in OTLP export and trace correlation for the local simulation API."""

import logging
from threading import Thread
from urllib.parse import urlsplit

from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import get_current_span


def create_tracer_provider(version: str, endpoint: str | None) -> TracerProvider:
    if endpoint:
        url = urlsplit(endpoint)
        if (
            url.scheme not in ("http", "https") or not url.hostname or not url.path
            or url.username is not None or url.password is not None or url.query or url.fragment
        ):
            raise ValueError("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT must be an HTTP(S) URL without credentials")
    provider = TracerProvider(
        resource=Resource({"service.name": "axion", "service.version": version}),
        shutdown_on_exit=False,
    )
    if endpoint:
        provider.add_span_processor(BatchSpanProcessor(
            OTLPSpanExporter(endpoint=endpoint, timeout=2),
            max_queue_size=128, max_export_batch_size=64, schedule_delay_millis=1000,
        ))
    return provider


def shutdown_traces(provider: TracerProvider) -> bool:
    worker = Thread(target=provider.shutdown, name="axion-trace-shutdown", daemon=True)
    worker.start()
    worker.join(3)
    return not worker.is_alive()


class TraceLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        active = get_current_span().get_span_context()
        if active.is_valid:
            record.traceId = format(active.trace_id, "032x")
            record.spanId = format(active.span_id, "016x")
        return True
