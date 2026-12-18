"""Strictly JSON-compliant conversion for pandas/numpy payloads (NaN, inf, NaT, numpy scalars -> null/native)."""
from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd


def sanitize(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool)):
        return value
    if hasattr(value, "model_dump"):
        return sanitize(value.model_dump())
    if isinstance(value, dict):
        return {str(k): sanitize(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [sanitize(v) for v in value]
    if isinstance(value, pd.DataFrame):
        return sanitize(value.to_dict(orient="records"))
    if isinstance(value, np.generic):
        return sanitize(value.item())
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, int):
        return value
    if isinstance(value, pd.Timestamp):
        return None if pd.isna(value) else value.isoformat()
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return str(value)
