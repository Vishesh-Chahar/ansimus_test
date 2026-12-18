from __future__ import annotations

from fastapi import HTTPException

from app.core.run_store import RunRecord, run_store


def get_run_or_404(run_id: str) -> RunRecord:
    record = run_store.get(run_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"run_id '{run_id}' not found")
    return record


def get_succeeded_run_or_error(run_id: str) -> RunRecord:
    record = get_run_or_404(run_id)
    if record.status == "failed":
        raise HTTPException(status_code=422, detail=f"run '{run_id}' failed: {record.error}")
    if record.status in ("queued", "running"):
        raise HTTPException(status_code=409, detail=f"run '{run_id}' is still {record.status}; try again shortly")
    return record
