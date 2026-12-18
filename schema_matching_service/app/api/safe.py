"""JSON-safe responses for artifact endpoints.

Pipeline artifacts come out of pandas/polars, so they routinely contain NaN,
+/-inf, NaT and numpy scalars. Starlette serialises with ``allow_nan=False``,
which turns a single NaN (e.g. ``YoY_Rev_Growth`` for each company's first
month, or a missing Excel headcount in the evidence log) into an HTTP 500 for
the whole endpoint. ``safe_json`` converts those values to ``null`` first.
"""
from __future__ import annotations

from typing import Any

from fastapi.responses import JSONResponse

from app.core.jsonable import sanitize as _sanitize


sanitize = _sanitize


def safe_json(payload: Any, status_code: int = 200) -> JSONResponse:
    return JSONResponse(content=sanitize(payload), status_code=status_code)
