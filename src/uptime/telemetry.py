"""OpenTelemetry setup: traces, metrics and logs, all sent over OTLP to a collector.

Off unless OTEL_EXPORTER_OTLP_ENDPOINT is set, so tests and docker compose stay quiet.
The SDK reads the standard OTEL_* variables itself (endpoint, service name, resource attributes).
"""

import logging
import os

from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.http.log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.instrumentation.logging.handler import LoggingHandler
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from opentelemetry.logs import set_logger_provider
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from uptime.db import engine

# Kubernetes hits these every few seconds; tracing and logging them drowns out real traffic.
PROBE_PATHS = ("/healthz", "/readyz")


def is_probe(scope) -> bool:
    """Used by FastAPI's built-in tracing and metrics to skip probe requests."""
    return scope.get("path") in PROBE_PATHS


def _not_a_probe(record: logging.LogRecord) -> bool:
    return not any(path in record.getMessage() for path in PROBE_PATHS)


def setup_telemetry() -> None:
    if not os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
        return

    tracer_provider = TracerProvider()
    tracer_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(tracer_provider)

    reader = PeriodicExportingMetricReader(OTLPMetricExporter())
    metrics.set_meter_provider(MeterProvider(metric_readers=[reader]))

    logger_provider = LoggerProvider()
    logger_provider.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter()))
    set_logger_provider(logger_provider)

    # Ship Python logs too. Records emitted inside a span carry its trace_id.
    handler = LoggingHandler(level=logging.INFO, logger_provider=logger_provider)
    logging.getLogger().addHandler(handler)

    # Auto-instrumentation: spans for every SQL query and every outgoing HTTP check.
    SQLAlchemyInstrumentor().instrument(engine=engine)
    HTTPXClientInstrumentor().instrument()

    # uvicorn's loggers don't propagate to the root logger, so attach to them directly.
    for name in ("uvicorn", "uvicorn.access"):
        logging.getLogger(name).addHandler(handler)
    logging.getLogger("uvicorn.access").addFilter(_not_a_probe)

    # FastAPI needs no instrumentor: it emits request spans and metrics to these providers itself.
