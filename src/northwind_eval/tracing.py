"""OpenTelemetry + Arize Phoenix tracing setup, OpenInference span helpers, and local JSONL mirror."""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

try:
    from phoenix.otel import register as phoenix_register
except Exception:  # pragma: no cover - fallback when phoenix.otel unavailable
    phoenix_register = None

try:
    from openinference.instrumentation import suppress_tracing as _oi_suppress_tracing
except Exception:  # pragma: no cover
    _oi_suppress_tracing = None

from northwind_eval.config import AppSettings

_TRACER_PROVIDER = None
_TRACER = None
_REGISTERED_PROJECT: str | None = None


def init_tracing(project_name: str | None = None, *, endpoint: str | None = None):
    """Register OpenTelemetry tracer exporting OTLP spans to local Arize Phoenix."""
    global _TRACER_PROVIDER, _TRACER, _REGISTERED_PROJECT
    settings = AppSettings()
    proj = project_name or settings.phoenix_project_name
    base_url = (endpoint or settings.phoenix_endpoint).rstrip("/")
    otlp_endpoint = f"{base_url}/v1/traces"

    if _TRACER is not None and _REGISTERED_PROJECT == proj:
        return _TRACER

    if phoenix_register is not None:
        try:
            _TRACER_PROVIDER = phoenix_register(
                project_name=proj,
                auto_instrument=False,
                endpoint=otlp_endpoint,
                set_global_tracer_provider=True,
            )
            _TRACER = _TRACER_PROVIDER.get_tracer("northwind-agent-eval")
            _REGISTERED_PROJECT = proj
            return _TRACER
        except Exception as exc:
            print(f"[WARN] Phoenix OTel registration failed ({type(exc).__name__}: {exc}); using local OTel tracer.")

    _TRACER = trace.get_tracer("northwind-agent-eval")
    _REGISTERED_PROJECT = proj
    return _TRACER


def get_tracer():
    return _TRACER or init_tracing()


def force_flush(timeout_ms: int = 5000) -> None:
    if _TRACER_PROVIDER is not None and hasattr(_TRACER_PROVIDER, "force_flush"):
        try:
            _TRACER_PROVIDER.force_flush(timeout_millis=timeout_ms)
        except Exception:
            pass


@contextmanager
def suppress_judge_tracing() -> Iterator[None]:
    """Suppress agent tracing around LLM judge evaluations."""
    if _oi_suppress_tracing is not None:
        with _oi_suppress_tracing():
            yield
    else:
        yield


def format_span_id(span_ctx) -> str:
    return f"{span_ctx.span_id:016x}" if span_ctx and span_ctx.span_id else ""


def format_trace_id(span_ctx) -> str:
    return f"{span_ctx.trace_id:032x}" if span_ctx and span_ctx.trace_id else ""


def set_openinference_span_attrs(
    span,
    *,
    span_kind: str,
    input_value: Any = None,
    output_value: Any = None,
    metadata: dict[str, Any] | None = None,
    tool_name: str | None = None,
    tool_args: dict[str, Any] | None = None,
    model_name: str | None = None,
    usage: dict[str, int] | None = None,
) -> None:
    """Attach standard OpenInference attributes so Phoenix renders CHAIN / LLM / TOOL icons & tabs."""
    span.set_attribute("openinference.span.kind", span_kind)
    if input_value is not None:
        span.set_attribute(
            "input.value",
            input_value if isinstance(input_value, str) else json.dumps(input_value, ensure_ascii=False),
        )
        span.set_attribute("input.mime_type", "text/plain" if isinstance(input_value, str) else "application/json")
    if output_value is not None:
        span.set_attribute(
            "output.value",
            output_value if isinstance(output_value, str) else json.dumps(output_value, ensure_ascii=False),
        )
        span.set_attribute("output.mime_type", "text/plain" if isinstance(output_value, str) else "application/json")
    if metadata:
        span.set_attribute("metadata", json.dumps(metadata, ensure_ascii=False))
    if tool_name:
        span.set_attribute("tool.name", tool_name)
    if tool_args is not None:
        span.set_attribute("tool.parameters", json.dumps(tool_args, ensure_ascii=False))
    if model_name:
        span.set_attribute("llm.model_name", model_name)
    if usage:
        span.set_attribute("llm.token_count.prompt", int(usage.get("prompt_tokens", 0)))
        span.set_attribute("llm.token_count.completion", int(usage.get("candidates_tokens", 0)))
        span.set_attribute("llm.token_count.total", int(usage.get("total_tokens", 0)))


def mark_span_error(span, error: Exception | str) -> None:
    span.set_status(Status(StatusCode.ERROR, str(error)))


def append_local_trace_record(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        **record,
    }
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(payload, ensure_ascii=False) + "\n")
