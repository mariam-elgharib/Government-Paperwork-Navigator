"""OpenTelemetry tracing (Tempo), Prometheus metrics, cost tracking, and Loki structured logging."""

from __future__ import annotations

import json
import os
import queue
import threading
import time
from contextlib import contextmanager
from typing import Any, Iterator

import httpx
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Span, Status, StatusCode
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

from egypt_navigator.observability.pii import redact_pii_text, redact_pii_value, sanitize_span_attributes

# ---------------------------------------------------------------------------
# Pricing table (USD per 1M tokens) for measurable cost-per-task telemetry
# ---------------------------------------------------------------------------
MODEL_COST_PER_1M_TOKENS: dict[str, tuple[float, float]] = {
    # (input_usd_per_1m, output_usd_per_1m)
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.0-flash": (0.10, 0.40),
    "gemini-2.5-pro": (1.25, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "rule-engine-v1": (0.0, 0.0),
}


def estimate_llm_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    in_rate, out_rate = MODEL_COST_PER_1M_TOKENS.get(model, (0.15, 0.60))
    cost = (max(0, input_tokens) * in_rate + max(0, output_tokens) * out_rate) / 1_000_000.0
    return round(cost, 8)


# ---------------------------------------------------------------------------
# Prometheus Metrics Registry
# ---------------------------------------------------------------------------
HTTP_REQUESTS_TOTAL = Counter(
    "navigator_http_requests_total",
    "Total HTTP requests handled by FastAPI",
    ["method", "path", "status_code"],
)
HTTP_REQUEST_DURATION = Histogram(
    "navigator_http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["method", "path"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
)

AGENT_EXECUTIONS_TOTAL = Counter(
    "navigator_agent_executions_total",
    "Total agent stage executions",
    ["agent", "status", "prompt_version"],
)
AGENT_DURATION = Histogram(
    "navigator_agent_duration_seconds",
    "Agent execution latency in seconds",
    ["agent"],
    buckets=(0.005, 0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
)

TOOL_CALLS_TOTAL = Counter(
    "navigator_tool_calls_total",
    "Total typed tool invocations",
    ["tool", "status", "error_code"],
)
TOOL_DURATION = Histogram(
    "navigator_tool_duration_seconds",
    "Tool execution latency in seconds",
    ["tool"],
    buckets=(0.002, 0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0),
)

LLM_CALLS_TOTAL = Counter(
    "navigator_llm_calls_total",
    "Total LLM invocations",
    ["provider", "model", "status"],
)
LLM_TOKENS_TOTAL = Counter(
    "navigator_llm_tokens_total",
    "Total LLM input/output tokens",
    ["provider", "model", "direction"],
)
LLM_COST_USD_TOTAL = Counter(
    "navigator_llm_cost_usd_total",
    "Cumulative estimated LLM cost in USD",
    ["provider", "model"],
)
LLM_DURATION = Histogram(
    "navigator_llm_duration_seconds",
    "LLM call latency in seconds",
    ["provider", "model"],
    buckets=(0.005, 0.02, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0),
)

SECURITY_EVENTS_TOTAL = Counter(
    "navigator_security_events_total",
    "Security & compliance events (prompt injections, quarantined docs)",
    ["event_type", "severity"],
)
PORTAL_SUBMISSIONS_TOTAL = Counter(
    "navigator_portal_submissions_total",
    "Simulated government portal submissions by authority and status",
    ["authority", "status"],
)
APPROVALS_TOTAL = Counter(
    "navigator_approvals_total",
    "Human-in-the-loop approval requests and decisions",
    ["action_type", "status"],
)
RETRIEVAL_SCORE_GAUGE = Gauge(
    "navigator_retrieval_last_top_score",
    "Most recent top hybrid retrieval score from official KB search",
)

DRIFT_PSI_GAUGE = Gauge(
    "navigator_drift_psi_score",
    "Population Stability Index (PSI) drift score per monitored feature",
    ["feature"],
)
DRIFT_KS_STAT_GAUGE = Gauge(
    "navigator_drift_ks_statistic",
    "Kolmogorov-Smirnov two-sample statistic per monitored feature",
    ["feature"],
)
DRIFT_KS_PVALUE_GAUGE = Gauge(
    "navigator_drift_ks_pvalue",
    "Kolmogorov-Smirnov two-sample p-value per monitored feature",
    ["feature"],
)
DRIFT_DETECTED_GAUGE = Gauge(
    "navigator_drift_detected",
    "Binary indicator (1=drift detected, 0=stable) per monitored feature",
    ["feature"],
)


# ---------------------------------------------------------------------------
# Loki Asynchronous Non-Blocking Structured Log Shipper (PII-Redacted)
# ---------------------------------------------------------------------------
class LokiLogShipper:
    """Ships PII-redacted structured logs with trace_id correlation to Grafana Loki."""

    def __init__(self, service_name: str = "egypt-paperwork-navigator") -> None:
        self.service_name = service_name
        self._queue: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=2000)
        self._started = False
        self._lock = threading.Lock()
        self.recent_logs: list[dict[str, Any]] = []

    def _ensure_worker(self) -> None:
        if self._started:
            return
        with self._lock:
            if self._started:
                return
            t = threading.Thread(target=self._worker_loop, name="loki-shipper", daemon=True)
            t.start()
            self._started = True

    def _worker_loop(self) -> None:
        client = httpx.Client(timeout=2.0)
        while True:
            item = self._queue.get()
            loki_url = os.getenv("LOKI_URL", "").strip()
            if not loki_url:
                continue
            try:
                ts_ns = str(item["ts_ns"])
                payload = {
                    "streams": [
                        {
                            "stream": {
                                "service": self.service_name,
                                "component": item["component"],
                                "level": item["level"],
                                "event": item["event"],
                            },
                            "values": [[ts_ns, item["line"]]],
                        }
                    ]
                }
                client.post(loki_url, json=payload)
            except Exception:
                # Never crash application logic if Loki is offline (e.g., local unit tests)
                pass

    def emit(
        self,
        component: str,
        event: str,
        level: str = "INFO",
        fields: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        span = trace.get_current_span()
        ctx = span.get_span_context() if span else None
        trace_id = f"{ctx.trace_id:032x}" if (ctx and ctx.trace_id) else "0" * 32
        span_id = f"{ctx.span_id:016x}" if (ctx and ctx.span_id) else "0" * 16

        clean_fields = redact_pii_value(fields or {})
        record = {
            "service": self.service_name,
            "component": component,
            "event": event,
            "level": level.upper(),
            "trace_id": trace_id,
            "span_id": span_id,
            "fields": clean_fields,
        }
        line = f"trace_id={trace_id} span_id={span_id} " + redact_pii_text(
            json.dumps(record, ensure_ascii=False, default=str)
        )
        entry = {
            "ts_ns": time.time_ns(),
            "component": component,
            "level": level.upper(),
            "event": event,
            "trace_id": trace_id,
            "line": line,
        }

        # Keep bounded in-memory ring buffer for deterministic unit-test inspection
        self.recent_logs.append(entry)
        if len(self.recent_logs) > 200:
            self.recent_logs = self.recent_logs[-200:]

        if os.getenv("LOKI_URL", "").strip():
            self._ensure_worker()
            try:
                self._queue.put_nowait(entry)
            except queue.Full:
                pass
        return entry


# ---------------------------------------------------------------------------
# OpenTelemetry Initialization (Tempo OTLP HTTP)
# ---------------------------------------------------------------------------
_otel_initialized = False
_otel_lock = threading.Lock()
_loki_shipper = LokiLogShipper()


def init_telemetry(service_name: str = "egypt-paperwork-navigator") -> trace.Tracer:
    """Configure OpenTelemetry TracerProvider exporting OTLP/HTTP spans to Tempo."""
    global _otel_initialized
    if not _otel_initialized:
        with _otel_lock:
            if not _otel_initialized:
                resource = Resource.create(
                    {
                        "service.name": service_name,
                        "service.version": "1.0.0",
                        "deployment.environment": os.getenv("DEPLOY_ENV", "local"),
                    }
                )
                provider = TracerProvider(resource=resource)
                otlp_disabled = os.getenv("OTEL_SDK_DISABLED", "").strip().lower() in (
                    "1",
                    "true",
                    "yes",
                )
                otlp_endpoint = "" if otlp_disabled else os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
                if otlp_endpoint:
                    traces_url = (
                        otlp_endpoint
                        if otlp_endpoint.endswith("/v1/traces")
                        else f"{otlp_endpoint.rstrip('/')}/v1/traces"
                    )
                    exporter = OTLPSpanExporter(endpoint=traces_url, timeout=3.0)
                    provider.add_span_processor(
                        BatchSpanProcessor(
                            exporter,
                            schedule_delay_millis=1000,
                            max_export_batch_size=64,
                        )
                    )
                trace.set_tracer_provider(provider)
                _otel_initialized = True
    return trace.get_tracer(service_name)


def get_tracer() -> trace.Tracer:
    return init_telemetry()


def get_loki_shipper() -> LokiLogShipper:
    return _loki_shipper


def log_structured(
    component: str,
    event: str,
    level: str = "INFO",
    **fields: Any,
) -> dict[str, Any]:
    return _loki_shipper.emit(component=component, event=event, level=level, fields=fields)


@contextmanager
def traced_span(
    name: str,
    attributes: dict[str, Any] | None = None,
) -> Iterator[Span]:
    """Context manager creating a PII-redacted OpenTelemetry span."""
    tracer = get_tracer()
    with tracer.start_as_current_span(name) as span:
        if attributes:
            for k, v in sanitize_span_attributes(attributes).items():
                span.set_attribute(k, v)
        try:
            yield span
        except Exception as exc:
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, redact_pii_text(str(exc))[:200]))
            raise


def render_prometheus_metrics() -> tuple[bytes, str]:
    return generate_latest(), CONTENT_TYPE_LATEST
