"""SQLite persistence layer for the mapping registry, evidence, validation,
evaluation, and performance results of every pipeline run. Every table is
keyed by run_id so multiple runs can be inspected/compared later instead of
overwriting each other.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager

import pandas as pd

from app.core.jsonable import sanitize
from app.config import get_settings
from app.logging_config import get_logger, log_debug

logger = get_logger("pipeline.persistence")

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY, seed INTEGER, status TEXT, started_at TEXT, finished_at TEXT, error TEXT
);
CREATE TABLE IF NOT EXISTS mappings (
    run_id TEXT, source TEXT, column_name TEXT, target_field TEXT, mapping_type TEXT,
    confidence REAL, reasoning TEXT
);
CREATE TABLE IF NOT EXISTS gl_rollup (run_id TEXT, ledger_name TEXT, category TEXT);
CREATE TABLE IF NOT EXISTS evidence (
    run_id TEXT, company TEXT, period TEXT, field TEXT, chosen_value REAL, confidence REAL,
    note TEXT, postgres_value REAL, excel_manual_value REAL
);
CREATE TABLE IF NOT EXISTS validation_report (run_id TEXT, field TEXT, row_count INTEGER, null_pct REAL);
CREATE TABLE IF NOT EXISTS anomalies (run_id TEXT, company TEXT, period TEXT, field TEXT, z_score REAL, note TEXT);
CREATE TABLE IF NOT EXISTS evaluation_report (run_id TEXT, report_json TEXT);
CREATE TABLE IF NOT EXISTS performance_report (run_id TEXT, report_json TEXT);
CREATE TABLE IF NOT EXISTS run_artifacts (run_id TEXT, name TEXT, payload TEXT, PRIMARY KEY (run_id, name));
"""


@contextmanager
def get_connection():
    settings = get_settings()
    conn = sqlite3.connect(settings.db_path)
    try:
        yield conn
    finally:
        conn.close()


def init_db() -> None:
    with get_connection() as conn:
        conn.executescript(SCHEMA)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(runs)").fetchall()}
        if "summary_json" not in cols:  # older databases predate the stored summary
            conn.execute("ALTER TABLE runs ADD COLUMN summary_json TEXT")
        conn.commit()
    log_debug(logger, "database schema ensured")


def persist_run(
    run_id: str,
    seed: int,
    status: str,
    mapping_decisions,
    ledger_category_map: dict,
    evidence_log: list[dict],
    validation_report: dict,
    anomalies: list[dict],
    final_table_pd: pd.DataFrame,
    evaluation_report: dict,
    performance_report: dict,
    started_at: str,
    finished_at: str,
    error: str | None = None,
    artifacts: dict | None = None,
    summary: dict | None = None,
) -> None:
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT OR REPLACE INTO runs (run_id, seed, status, started_at, finished_at, error, summary_json) VALUES (?,?,?,?,?,?,?)",
            (run_id, seed, status, started_at, finished_at, error, json.dumps(sanitize(summary)) if summary else None),
        )
        cur.execute("DELETE FROM run_artifacts WHERE run_id=?", (run_id,))
        for name, payload in (artifacts or {}).items():
            cur.execute("INSERT INTO run_artifacts VALUES (?,?,?)", (run_id, name, json.dumps(sanitize(payload))))
        cur.execute("DELETE FROM mappings WHERE run_id=?", (run_id,))
        cur.execute("DELETE FROM gl_rollup WHERE run_id=?", (run_id,))
        cur.execute("DELETE FROM evidence WHERE run_id=?", (run_id,))
        cur.execute("DELETE FROM validation_report WHERE run_id=?", (run_id,))
        cur.execute("DELETE FROM anomalies WHERE run_id=?", (run_id,))
        cur.execute("DELETE FROM evaluation_report WHERE run_id=?", (run_id,))
        cur.execute("DELETE FROM performance_report WHERE run_id=?", (run_id,))

        if mapping_decisions:
            cur.executemany(
                "INSERT INTO mappings VALUES (?,?,?,?,?,?,?)",
                [(run_id, d.source, d.column, d.target_field, d.mapping_type, d.confidence, d.reasoning) for d in mapping_decisions],
            )
        if ledger_category_map:
            cur.executemany(
                "INSERT INTO gl_rollup VALUES (?,?,?)",
                [(run_id, k, v) for k, v in ledger_category_map.items()],
            )
        if evidence_log:
            cur.executemany(
                "INSERT INTO evidence VALUES (?,?,?,?,?,?,?,?,?)",
                [
                    (run_id, e["Company"], e["Period"], e["field"], e["chosen_value"], e["confidence"], e["note"], e.get("postgres_value"), e.get("excel_manual_value"))
                    for e in evidence_log
                ],
            )
        if validation_report:
            cur.executemany(
                "INSERT INTO validation_report VALUES (?,?,?,?)",
                [(run_id, k, v["row_count"], v["null_pct"]) for k, v in validation_report.items()],
            )
        if anomalies:
            cur.executemany(
                "INSERT INTO anomalies VALUES (?,?,?,?,?,?)",
                [(run_id, a["Company"], a["Period"], a["field"], a["z_score"], a["note"]) for a in anomalies],
            )
        cur.execute("INSERT INTO evaluation_report VALUES (?,?)", (run_id, json.dumps(evaluation_report, default=str)))
        cur.execute("INSERT INTO performance_report VALUES (?,?)", (run_id, json.dumps(performance_report, default=str)))

        conn.commit()

        if final_table_pd is not None and not final_table_pd.empty:
            out = final_table_pd.copy()
            out.insert(0, "run_id", run_id)
            try:
                _ensure_columns(conn, "mapping_output", out)
                if _table_exists(conn, "mapping_output"):
                    conn.execute("DELETE FROM mapping_output WHERE run_id=?", (run_id,))
                out.to_sql("mapping_output", conn, if_exists="append", index=False)
                conn.commit()
            except Exception as exc:  # noqa: BLE001 - the JSON artifact is the source of truth for reloads
                logger.warning("mapping_output table write skipped: %s", exc)

    log_debug(logger, "run persisted to sqlite", run_id=run_id, status=status)


def load_run_summary(run_id: str) -> dict | None:
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT run_id, seed, status, started_at, finished_at, error FROM runs WHERE run_id=?", (run_id,))
        row = cur.fetchone()
        if not row:
            return None
        return {"run_id": row[0], "seed": row[1], "status": row[2], "started_at": row[3], "finished_at": row[4], "error": row[5]}


def list_runs(limit: int = 50) -> list[dict]:
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT run_id, seed, status, started_at, finished_at, error FROM runs ORDER BY started_at DESC LIMIT ?",
            (limit,),
        )
        return [
            {"run_id": r[0], "seed": r[1], "status": r[2], "started_at": r[3], "finished_at": r[4], "error": r[5]}
            for r in cur.fetchall()
        ]


def _table_exists(conn, table: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def _ensure_columns(conn, table: str, frame: pd.DataFrame) -> None:
    """The output table gains columns when metric definitions change; add them instead of failing."""
    if not _table_exists(conn, table):
        return
    have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    for col in frame.columns:
        if col not in have:
            conn.execute(f'ALTER TABLE {table} ADD COLUMN "{col}"')


def load_run_summary_json(run_id: str) -> dict | None:
    with get_connection() as conn:
        row = conn.execute("SELECT summary_json FROM runs WHERE run_id=?", (run_id,)).fetchone()
    return json.loads(row[0]) if row and row[0] else None


def load_run_result(run_id: str) -> dict | None:
    """Rebuilds the same result dict a live pipeline run produces, from what was persisted.
    Returns None when the run's artifacts are incomplete, so callers never serve half a run."""
    from app.core.llm_layer import MappingDecision  # needed only on reload

    with get_connection() as conn:
        art = {n: json.loads(p) for n, p in conn.execute("SELECT name, payload FROM run_artifacts WHERE run_id=?", (run_id,))}
        if "final_table" not in art or "retrieval_report" not in art:
            return None
        run = conn.execute("SELECT seed FROM runs WHERE run_id=?", (run_id,)).fetchone()
        mappings = [MappingDecision(source=r[0], column=r[1], target_field=r[2], mapping_type=r[3], confidence=r[4], reasoning=r[5])
                    for r in conn.execute("SELECT source, column_name, target_field, mapping_type, confidence, reasoning FROM mappings WHERE run_id=?", (run_id,))]
        ledger = dict(conn.execute("SELECT ledger_name, category FROM gl_rollup WHERE run_id=?", (run_id,)).fetchall())
        evidence = [{"Company": r[0], "Period": r[1], "field": r[2], "chosen_value": r[3], "confidence": r[4], "note": r[5], "postgres_value": r[6], "excel_manual_value": r[7]}
                    for r in conn.execute("SELECT company, period, field, chosen_value, confidence, note, postgres_value, excel_manual_value FROM evidence WHERE run_id=?", (run_id,))]
        validation = {r[0]: {"row_count": r[1], "null_pct": r[2]} for r in conn.execute("SELECT field, row_count, null_pct FROM validation_report WHERE run_id=?", (run_id,))}
        anomalies = [{"Company": r[0], "Period": r[1], "field": r[2], "z_score": r[3], "note": r[4]}
                     for r in conn.execute("SELECT company, period, field, z_score, note FROM anomalies WHERE run_id=?", (run_id,))]
        ev = conn.execute("SELECT report_json FROM evaluation_report WHERE run_id=?", (run_id,)).fetchone()
        pf = conn.execute("SELECT report_json FROM performance_report WHERE run_id=?", (run_id,)).fetchone()
    import polars as pl

    ft = art["final_table"]
    return {"run_id": run_id, "seed": run[0] if run else None, "status": "succeeded", "mapping_decisions": mappings,
            "retrieval_report": art["retrieval_report"], "ledger_category_map": ledger, "evidence_log": evidence,
            "validation_report": validation, "anomalies": anomalies,
            "final_table": pl.from_pandas(pd.DataFrame(ft["rows"], columns=ft["columns"])), "truth_table": None,
            "evaluation_report": json.loads(ev[0]) if ev else {}, "performance_report": json.loads(pf[0]) if pf else {},
            "source_values": art.get("source_values", []), "lineage": art.get("lineage", {}),
            "ledger_totals": pd.DataFrame(art.get("ledger_totals", [])),
            "feeds": {name: pd.DataFrame(rows) for name, rows in art.get("feeds", {}).items()}, "months": art.get("months")}
