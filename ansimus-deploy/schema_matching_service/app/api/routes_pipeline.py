from __future__ import annotations

import uuid
from datetime import datetime, timezone
from io import StringIO

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse

from app.api.safe import safe_json
from app.core import explain, persistence
from app.core.derived_metrics import DERIVED_OPERATIONS, FINAL_COLUMNS
from app.core.llm_layer import _KNOWN_PLANS
from app.core.transformation_plan import build_transformation_plan
from app.core.pipeline import run_pipeline
from app.core.run_store import RunRecord, run_store
from app.dependencies import get_run_or_404, get_succeeded_run_or_error
from app.logging_config import get_logger, log_error, log_info, run_id_var
from app.models.schemas import RunPipelineRequest, RunPipelineResponse, RunStatusResponse

router = APIRouter(prefix="/matching", tags=["matching"])
logger = get_logger("api.pipeline")


def _artifacts_for_persistence(result: dict) -> dict:
    """Everything a route serves that is not already in a dedicated SQLite table."""
    final_pd = result["final_table"].to_pandas()
    return {
        "final_table": {"columns": list(final_pd.columns), "rows": final_pd.to_dict(orient="records")},
        "retrieval_report": result["retrieval_report"],
        "source_values": result.get("source_values", []),
        "lineage": result.get("lineage", {}),
        "ledger_totals": result["ledger_totals"].to_dict(orient="records") if result.get("ledger_totals") is not None else [],
        "feeds": {name: frame.to_dict(orient="records") for name, frame in (result.get("feeds") or {}).items()},
        "months": result.get("months"),
    }


def _execute_and_store(run_id: str, seed: int, anomaly_z_threshold: float, persist: bool, months: int = 24) -> None:
    token = run_id_var.set(run_id)
    run_store.mark_running(run_id)
    try:
        result = run_pipeline(seed=seed, run_id=run_id, anomaly_z_threshold=anomaly_z_threshold, months=months)
        run_store.mark_succeeded(run_id, result)
        if persist:
            persistence.persist_run(
                run_id=run_id, seed=seed, status="succeeded",
                mapping_decisions=result["mapping_decisions"], ledger_category_map=result["ledger_category_map"],
                evidence_log=result["evidence_log"], validation_report=result["validation_report"],
                anomalies=result["anomalies"], final_table_pd=result["final_table"].to_pandas(),
                evaluation_report=result["evaluation_report"], performance_report=result["performance_report"],
                started_at=run_store.get(run_id).started_at, finished_at=datetime.now(timezone.utc).isoformat(),
                artifacts=_artifacts_for_persistence(result), summary=_summary(run_store.get(run_id)),
            )
        log_info(logger, "run finished and stored", run_id=run_id)
    except Exception as exc:  # noqa: BLE001
        log_error(logger, "run failed", run_id=run_id, error=str(exc))
        run_store.mark_failed(run_id, str(exc))
        if persist:
            persistence.persist_run(
                run_id=run_id, seed=seed, status="failed", mapping_decisions=[], ledger_category_map={},
                evidence_log=[], validation_report={}, anomalies=[], final_table_pd=None,
                evaluation_report={}, performance_report={},
                started_at=run_store.get(run_id).started_at, finished_at=datetime.now(timezone.utc).isoformat(),
                error=str(exc),
            )
    finally:
        run_id_var.reset(token)


@router.post("/run", response_model=RunPipelineResponse, status_code=202)
def start_run(payload: RunPipelineRequest, background_tasks: BackgroundTasks) -> RunPipelineResponse:
    """Kicks off one full pipeline run (profile -> retrieve -> rerank -> GL
    rollup -> execute -> fuse/validate -> derive metrics -> evaluate) in the
    background and returns immediately with a run_id to poll."""
    run_id = str(uuid.uuid4())
    run_store.create(run_id, seed=payload.seed)
    background_tasks.add_task(_execute_and_store, run_id, payload.seed, payload.anomaly_z_threshold, payload.persist, payload.months)
    log_info(logger, "run queued", run_id=run_id, seed=payload.seed)
    return RunPipelineResponse(run_id=run_id, status="queued", message="Pipeline run started; poll GET /matching/runs/{run_id}")


@router.get("/runs", response_model=list[RunStatusResponse])
def list_runs() -> list[RunStatusResponse]:
    records = run_store.list()
    return [
        RunStatusResponse(
            run_id=r.run_id, seed=r.seed, status=r.status, started_at=r.started_at, finished_at=r.finished_at,
            error=r.error, summary=_summary(r) if r.status == "succeeded" else None,
        )
        for r in records
    ]


def _summary(record: RunRecord) -> dict:
    if record.result is None and record.summary:
        return record.summary  # listed from disk; the full result is only loaded when one run is opened
    result = record.result or {}
    final_table = result.get("final_table")
    perf = result.get("performance_report", {})
    return {
        "mapping_decisions": len(result.get("mapping_decisions", [])),
        "gl_categories_classified": len(result.get("ledger_category_map", {})),
        "final_rows": final_table.height if final_table is not None else None,
        "final_columns": final_table.width if final_table is not None else None,
        "anomalies_flagged": len(result.get("anomalies", [])),
        "total_wall_clock_seconds": perf.get("total_wall_clock_seconds"),
        "using_live_llm": perf.get("using_live_llm"),
        "llm_model": perf.get("llm_model"),
        "embedding_backend": perf.get("embedding_backend"),
    }


@router.get("/runs/{run_id}", response_model=RunStatusResponse)
def get_run(run: RunRecord = Depends(get_run_or_404)) -> RunStatusResponse:
    return RunStatusResponse(
        run_id=run.run_id, seed=run.seed, status=run.status, started_at=run.started_at, finished_at=run.finished_at,
        error=run.error, summary=_summary(run) if run.status == "succeeded" else None,
    )


@router.get("/runs/{run_id}/mappings")
def get_mappings(run: RunRecord = Depends(get_succeeded_run_or_error)) -> JSONResponse:
    return safe_json([d.model_dump() for d in run.result["mapping_decisions"]])


@router.get("/runs/{run_id}/retrieval")
def get_retrieval(run: RunRecord = Depends(get_succeeded_run_or_error)) -> JSONResponse:
    """Raw lexical/semantic/structural/fused retrieval scores per source
    column, before LLM reranking — useful for diagnosing why a column did or
    didn't surface the right target field candidate."""
    return safe_json(run.result["retrieval_report"])


@router.get("/runs/{run_id}/gl-rollup")
def get_gl_rollup(run: RunRecord = Depends(get_succeeded_run_or_error)) -> JSONResponse:
    return safe_json(run.result["ledger_category_map"])


@router.get("/runs/{run_id}/evidence")
def get_evidence(run: RunRecord = Depends(get_succeeded_run_or_error), metric: str | None = None, period: str | None = None, company: str | None = None) -> JSONResponse:
    """Without query parameters: the headcount resolution log (unchanged, for existing clients).
    With ``metric`` (and optionally ``period``, ``company``): what each source said, the value chosen,
    the rule applied, and the source rows or formula behind it."""
    if metric is None:
        return safe_json(run.result["evidence_log"])
    out = explain.explain_metric(run.result, metric, period, company)
    if "error" in out:
        raise HTTPException(status_code=422, detail=out)
    if not out["results"]:
        raise HTTPException(status_code=404, detail=f"no rows for metric '{metric}' with the given period/company")
    return safe_json(out)


@router.get("/runs/{run_id}/source-values")
def get_source_values(run: RunRecord = Depends(get_succeeded_run_or_error), field: str | None = None, relation: str | None = None) -> JSONResponse:
    """Every source's value for every field and month, before fusion. Filter by field or relation (single_source, agree, conflict, fallback, missing)."""
    return safe_json([r for r in run.result.get("source_values", []) if (field is None or r["field"] == field) and (relation is None or r["relation"] == relation)])


@router.get("/runs/{run_id}/lineage")
def get_lineage(run: RunRecord = Depends(get_succeeded_run_or_error), field: str | None = None, period: str | None = None, company: str | None = None) -> JSONResponse:
    return safe_json([e for e in run.result.get("lineage", {}).values()
                      if (field is None or e["field"] == field) and (period is None or e["Period"] == period) and (company is None or e["Company"] == company)])


@router.get("/runs/{run_id}/feeds")
def list_feeds(run: RunRecord = Depends(get_succeeded_run_or_error)) -> JSONResponse:
    feeds = run.result.get("feeds") or {}
    return safe_json({"synthetic": True, "note": "Supplementary feeds bypass schema matching and are synthetic. Supplier amounts reconcile to cost of revenue.",
                      "feeds": {name: {"rows": len(f), "columns": list(f.columns)} for name, f in feeds.items()}})


@router.get("/runs/{run_id}/feeds/{name}")
def get_feed(name: str, run: RunRecord = Depends(get_succeeded_run_or_error)) -> JSONResponse:
    feeds = run.result.get("feeds") or {}
    if name not in feeds:
        raise HTTPException(status_code=404, detail=f"feed '{name}' not found; available: {sorted(feeds)}")
    return safe_json(feeds[name].to_dict(orient="records"))


@router.get("/runs/{run_id}/ledger-totals")
def get_ledger_totals(run: RunRecord = Depends(get_succeeded_run_or_error)) -> JSONResponse:
    """Net amount per ledger per month, from the Tally export (exact duplicate vouchers excluded)."""
    totals = run.result.get("ledger_totals")
    return safe_json(totals.to_dict(orient="records") if totals is not None else [])


@router.get("/runs/{run_id}/export/advisor")
def export_for_advisor(run: RunRecord = Depends(get_succeeded_run_or_error)) -> JSONResponse:
    """Payload for AnsimusAi.CxO's POST /cxo/ingest: base fields in Pilot units plus a data hash."""
    return safe_json(explain.export_for_advisor(run.result, run.run_id))


@router.get("/runs/{run_id}/validation")
def get_validation(run: RunRecord = Depends(get_succeeded_run_or_error)) -> JSONResponse:
    return safe_json(run.result["validation_report"])


@router.get("/runs/{run_id}/anomalies")
def get_anomalies(run: RunRecord = Depends(get_succeeded_run_or_error)) -> JSONResponse:
    return safe_json(run.result["anomalies"])


@router.get("/runs/{run_id}/transformations")
def get_transformations(run: RunRecord = Depends(get_succeeded_run_or_error)) -> JSONResponse:
    """Structured restatement of what the deterministic layer did: GL rollup
    per category, source-cleaning plans, base P&L arithmetic and the derived
    metrics. Read-only; nothing here is re-executed."""
    return safe_json(
        build_transformation_plan(
            ledger_category_map=run.result["ledger_category_map"],
            known_plans=_KNOWN_PLANS,
            derived_operations=DERIVED_OPERATIONS,
            final_columns=FINAL_COLUMNS,
        )
    )


@router.get("/runs/{run_id}/result")
def get_result(run: RunRecord = Depends(get_succeeded_run_or_error), limit: int = 500, offset: int = 0) -> JSONResponse:
    """Paginated JSON view of the final output table."""
    final_pd = run.result["final_table"].to_pandas()
    page = final_pd.iloc[offset : offset + limit]
    return safe_json(
        {
            "total_rows": len(final_pd),
            "offset": offset,
            "limit": limit,
            "columns": list(final_pd.columns),
            "rows": page.to_dict(orient="records"),
        }
    )


@router.get("/runs/{run_id}/download")
def download_result(run: RunRecord = Depends(get_succeeded_run_or_error)) -> StreamingResponse:
    """Streams the full final output table as a CSV download."""
    final_pd = run.result["final_table"].to_pandas()
    buf = StringIO()
    final_pd.to_csv(buf, index=False)
    buf.seek(0)
    filename = f"manufacturing_kpi_output_{run.run_id}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]), media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
