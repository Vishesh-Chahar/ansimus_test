"""In-memory registry of pipeline runs, keyed by run_id.

Holds live Python objects (DataFrames, Pydantic models) for fast API access
while a run is in flight or shortly after it finishes. Durable, queryable
history lives in SQLite (app.core.persistence) — this store is a cache, not
the source of truth, and is fine to lose on process restart.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

RunStatus = Literal["queued", "running", "succeeded", "failed"]


@dataclass
class RunRecord:
    run_id: str
    seed: int
    status: RunStatus = "queued"
    started_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    finished_at: str | None = None
    error: str | None = None
    result: dict[str, Any] | None = None
    summary: dict[str, Any] | None = None  # kept for runs listed from disk, whose result is not loaded


class RunStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._runs: dict[str, RunRecord] = {}

    def create(self, run_id: str, seed: int) -> RunRecord:
        record = RunRecord(run_id=run_id, seed=seed, status="queued")
        with self._lock:
            self._runs[run_id] = record
        return record

    def mark_running(self, run_id: str) -> None:
        with self._lock:
            if run_id in self._runs:
                self._runs[run_id].status = "running"

    def mark_succeeded(self, run_id: str, result: dict[str, Any]) -> None:
        with self._lock:
            if run_id in self._runs:
                self._runs[run_id].status = "succeeded"
                self._runs[run_id].result = result
                self._runs[run_id].finished_at = datetime.now(timezone.utc).isoformat()

    def mark_failed(self, run_id: str, error: str) -> None:
        with self._lock:
            if run_id in self._runs:
                self._runs[run_id].status = "failed"
                self._runs[run_id].error = error
                self._runs[run_id].finished_at = datetime.now(timezone.utc).isoformat()

    def get(self, run_id: str) -> RunRecord | None:
        with self._lock:
            record = self._runs.get(run_id)
        if record is not None:
            return record
        # Not in memory (for example after a restart): rebuild it from SQLite.
        record = self._load_from_disk(run_id)
        if record is not None:
            with self._lock:
                self._runs.setdefault(run_id, record)
        return record

    @staticmethod
    def _load_from_disk(run_id: str) -> RunRecord | None:
        try:
            from app.core import persistence

            summary = persistence.load_run_summary(run_id)
            if summary is None:
                return None
            record = RunRecord(run_id=summary["run_id"], seed=summary["seed"], status=summary["status"],
                               started_at=summary["started_at"], finished_at=summary["finished_at"], error=summary["error"])
            if record.status == "succeeded":
                record.result = persistence.load_run_result(run_id)
                if record.result is None:  # artifacts missing: treat as failed rather than serving half a run
                    record.status, record.error = "failed", "stored results could not be loaded"
            return record
        except Exception:  # noqa: BLE001 - disk problems must never break the API
            return None

    def list(self) -> list[RunRecord]:
        with self._lock:
            records = dict(self._runs)
        try:
            from app.core import persistence

            for row in persistence.list_runs():
                if row["run_id"] not in records:
                    records[row["run_id"]] = RunRecord(run_id=row["run_id"], seed=row["seed"], status=row["status"], started_at=row["started_at"],
                                                       finished_at=row["finished_at"], error=row["error"], summary=persistence.load_run_summary_json(row["run_id"]))
        except Exception:  # noqa: BLE001
            pass
        return sorted(records.values(), key=lambda r: r.started_at, reverse=True)


# Process-wide singleton. Fine for a single-worker deployment; for multi-worker
# deployments, back this with Redis/DB instead of switching workers to 1.
run_store = RunStore()
