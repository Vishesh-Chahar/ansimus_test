"""Structured logging configuration.

Produces one JSON object per log line (or human-readable text, via
LOG_FORMAT=text) with a correlation id (request_id and/or run_id) attached,
so every debug tracelog emitted anywhere in the pipeline can be grepped back
to the HTTP request or pipeline run that produced it.
"""
from __future__ import annotations

import contextvars
import json
import logging
import sys
import time
from typing import Any

from app.config import get_settings

# Correlation ids propagated implicitly through the call stack via contextvars,
# so deeply nested pipeline functions don't need to thread a logger/run_id
# through every function signature.
request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id", default=None)
run_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("run_id", default=None)
stage_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("stage", default=None)


class CorrelationFilter(logging.Filter):
    """Injects request_id / run_id / stage from contextvars onto every record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        record.run_id = run_id_var.get()
        record.stage = stage_var.get()
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": round(time.time(), 6),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", None),
            "run_id": getattr(record, "run_id", None),
            "stage": getattr(record, "stage", None),
        }
        # Any structured fields passed via `extra={"data": {...}}`
        extra_data = getattr(record, "data", None)
        if extra_data:
            payload["data"] = extra_data
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


class TextFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        base = super().format(record)
        corr_bits = []
        if getattr(record, "request_id", None):
            corr_bits.append(f"req={record.request_id}")
        if getattr(record, "run_id", None):
            corr_bits.append(f"run={record.run_id}")
        if getattr(record, "stage", None):
            corr_bits.append(f"stage={record.stage}")
        corr = f" [{' '.join(corr_bits)}]" if corr_bits else ""
        extra_data = getattr(record, "data", None)
        data_str = f" | {json.dumps(extra_data, default=str)}" if extra_data else ""
        return f"{base}{corr}{data_str}"


def configure_logging() -> None:
    settings = get_settings()
    root = logging.getLogger()
    root.setLevel(settings.log_level.upper())

    # Clear any pre-existing handlers (uvicorn installs its own by default).
    root.handlers.clear()

    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(CorrelationFilter())
    if settings.log_format.lower() == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(TextFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(handler)

    # Tame noisy third-party loggers while keeping our own at the configured level.
    for noisy in ("httpx", "httpcore", "urllib3", "sentence_transformers", "groq"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


def log_debug(logger: logging.Logger, message: str, **data: Any) -> None:
    """Convenience wrapper for structured debug tracelogs: log_debug(logger, "loaded source",
    rows=123, source="tally")."""
    logger.debug(message, extra={"data": data} if data else None)


def log_info(logger: logging.Logger, message: str, **data: Any) -> None:
    logger.info(message, extra={"data": data} if data else None)


def log_warning(logger: logging.Logger, message: str, **data: Any) -> None:
    logger.warning(message, extra={"data": data} if data else None)


def log_error(logger: logging.Logger, message: str, **data: Any) -> None:
    logger.error(message, extra={"data": data} if data else None)
