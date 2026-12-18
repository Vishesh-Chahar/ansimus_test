"""Performance instrumentation: per-stage timing, row-count tracelogs, and
Prometheus metrics used across the pipeline and the API layer.
"""
from __future__ import annotations

import functools
import time
import tracemalloc
from typing import Any, Callable, TypeVar

from prometheus_client import Counter, Histogram

from app.logging_config import get_logger, log_debug, log_error, log_info, stage_var

logger = get_logger("pipeline.perf")

F = TypeVar("F", bound=Callable[..., Any])

# --------------------------------------------------------------------------
# Prometheus metrics (scraped at GET /metrics)
# --------------------------------------------------------------------------
PIPELINE_RUNS_TOTAL = Counter(
    "pipeline_runs_total", "Total number of pipeline runs started", ["status"]
)
PIPELINE_STAGE_DURATION = Histogram(
    "pipeline_stage_duration_seconds", "Duration of each pipeline stage", ["stage"]
)
PIPELINE_STAGE_ROWS = Histogram(
    "pipeline_stage_output_rows", "Row count of each stage's primary output", ["stage"]
)
LLM_CALLS_TOTAL = Counter(
    "llm_calls_total", "Total LLM calls attempted", ["task", "outcome"]
)
LLM_CALL_DURATION = Histogram(
    "llm_call_duration_seconds", "Duration of LLM calls", ["task"]
)
HTTP_REQUESTS_TOTAL = Counter(
    "http_requests_total", "Total HTTP requests", ["method", "path", "status_code"]
)
HTTP_REQUEST_DURATION = Histogram(
    "http_request_duration_seconds", "HTTP request duration", ["method", "path"]
)


def _row_count(value: Any) -> int | None:
    """Best-effort row count extraction from a stage's return value, for
    throughput tracelogs. Returns None if the shape isn't recognized."""
    try:
        if hasattr(value, "height"):  # polars.DataFrame
            return int(value.height)
        if hasattr(value, "shape"):  # pandas.DataFrame
            return int(value.shape[0])
        if isinstance(value, (list, dict)):
            return len(value)
    except Exception:
        return None
    return None


def timed_stage(name: str, perf_key: str = "_perf") -> Callable[[F], F]:
    """Decorator for pipeline node functions of the shape `fn(state: dict) -> dict`.

    Records wall-clock duration, peak memory delta, and an approximate output
    row count into `state[perf_key][name]`, emits a structured debug tracelog
    on entry/exit, and pushes the same duration into Prometheus. Exceptions are
    logged with full context (stage name, elapsed time so far) before being
    re-raised so the caller (pipeline runner) can mark the run failed.
    """

    def decorator(fn: F) -> F:
        @functools.wraps(fn)
        def wrapper(state: dict, *args: Any, **kwargs: Any) -> dict:
            token = stage_var.set(name)
            perf = state.setdefault(perf_key, {})
            log_debug(logger, "stage started", stage=name)
            tracemalloc.start()
            t0 = time.perf_counter()
            try:
                result_state = fn(state, *args, **kwargs)
                elapsed = time.perf_counter() - t0
                current, peak = tracemalloc.get_traced_memory()
                rows = None
                # Heuristic: look for a newly-populated key matching common output names.
                for candidate_key in (name, "final_table", "base_table"):
                    if candidate_key in result_state:
                        rows = _row_count(result_state[candidate_key])
                        if rows is not None:
                            break
                perf[name] = {
                    "duration_seconds": round(elapsed, 6),
                    "peak_memory_kb": round(peak / 1024, 2),
                    "output_rows": rows,
                }
                PIPELINE_STAGE_DURATION.labels(stage=name).observe(elapsed)
                if rows is not None:
                    PIPELINE_STAGE_ROWS.labels(stage=name).observe(rows)
                log_info(
                    logger,
                    "stage completed",
                    stage=name,
                    duration_seconds=round(elapsed, 4),
                    output_rows=rows,
                    peak_memory_kb=round(peak / 1024, 2),
                )
                return result_state
            except Exception as exc:  # noqa: BLE001 - deliberately broad; we log & re-raise
                elapsed = time.perf_counter() - t0
                log_error(
                    logger,
                    "stage failed",
                    stage=name,
                    duration_seconds=round(elapsed, 4),
                    error_type=type(exc).__name__,
                    error=str(exc),
                )
                perf[name] = {"duration_seconds": round(elapsed, 6), "error": str(exc)}
                raise
            finally:
                tracemalloc.stop()
                stage_var.reset(token)

        return wrapper  # type: ignore[return-value]

    return decorator


def build_performance_report(perf: dict[str, dict]) -> dict:
    """Summarizes per-stage timings into a single performance-indicators report:
    total wall time, slowest stage, and each stage's share of total time."""
    total = sum(s.get("duration_seconds", 0.0) for s in perf.values())
    stages = []
    for name, s in perf.items():
        duration = s.get("duration_seconds", 0.0)
        stages.append(
            {
                "stage": name,
                "duration_seconds": duration,
                "pct_of_total": round((duration / total * 100.0), 2) if total > 0 else 0.0,
                "output_rows": s.get("output_rows"),
                "peak_memory_kb": s.get("peak_memory_kb"),
                "error": s.get("error"),
            }
        )
    stages.sort(key=lambda s: s["duration_seconds"], reverse=True)
    return {
        "total_duration_seconds": round(total, 6),
        "stage_count": len(perf),
        "slowest_stage": stages[0]["stage"] if stages else None,
        "stages": stages,
    }
