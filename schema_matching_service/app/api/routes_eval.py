from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from app.api.safe import safe_json

from app.core.run_store import RunRecord
from app.dependencies import get_succeeded_run_or_error

router = APIRouter(prefix="/matching", tags=["evaluation"])


@router.get("/runs/{run_id}/evaluation")
def get_evaluation(run: RunRecord = Depends(get_succeeded_run_or_error)) -> JSONResponse:
    """Full evaluation report for the run: reranker precision/recall/F1
    against known ground-truth column mappings, retrieval recall@k and MRR,
    GL-rollup classification accuracy, and end-to-end numeric error (MAE /
    RMSE / MAPE) of the final table versus the synthetic ground truth."""
    return safe_json(run.result["evaluation_report"])


@router.get("/runs/{run_id}/evaluation/mapping")
def get_mapping_evaluation(run: RunRecord = Depends(get_succeeded_run_or_error)) -> JSONResponse:
    return safe_json(run.result["evaluation_report"]["mapping"])


@router.get("/runs/{run_id}/evaluation/retrieval")
def get_retrieval_evaluation(run: RunRecord = Depends(get_succeeded_run_or_error)) -> JSONResponse:
    return safe_json(run.result["evaluation_report"]["retrieval"])


@router.get("/runs/{run_id}/evaluation/gl-rollup")
def get_gl_rollup_evaluation(run: RunRecord = Depends(get_succeeded_run_or_error)) -> JSONResponse:
    return safe_json(run.result["evaluation_report"]["gl_rollup"])


@router.get("/runs/{run_id}/evaluation/final-table")
def get_final_table_evaluation(run: RunRecord = Depends(get_succeeded_run_or_error)) -> JSONResponse:
    return safe_json(run.result["evaluation_report"]["final_table"])


@router.get("/runs/{run_id}/performance")
def get_performance(run: RunRecord = Depends(get_succeeded_run_or_error)) -> JSONResponse:
    """Per-stage duration, peak memory, and output row counts, plus total
    wall-clock time and which optional backends (live LLM, real embeddings)
    were actually used for this run."""
    return safe_json(run.result["performance_report"])
