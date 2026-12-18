"""LangGraph orchestration. Each node is a plain Python function, not an
autonomous agent -- there is exactly one LLM reasoning boundary (three
prompts against one Groq model in app.core.llm_layer), and everything else
is deterministic Python/Polars. Every node is wrapped with `timed_stage` for
duration/row-count/memory tracelogs and Prometheus metrics.
"""
from __future__ import annotations

import time
import uuid
from typing import Any, TypedDict

import pandas as pd
import polars as pl
from langgraph.graph import END, StateGraph

from app.core import evaluation, executor, lineage
from app.core.data_generator import SourceBundle, generate_synthetic_sources
from app.core.derived_metrics import apply_derived_metrics
from app.core.llm_layer import GroqClientWrapper, classify_gl_rollup, rerank_match
from app.core.schema_profiler import TARGET_FIELDS, RetrievalIndex, get_embed_backend, profile_polars_df
from app.core.timing import PIPELINE_RUNS_TOTAL, build_performance_report, timed_stage
from app.logging_config import get_logger, log_info, run_id_var

logger = get_logger("pipeline.orchestrator")


class PipelineState(TypedDict, total=False):
    run_id: str
    seed: int
    sources: dict[str, Any]
    truth: Any
    profiles: list
    retrieval_report: list[dict]
    mapping_decisions: list
    ledger_category_map: dict
    tally_agg: Any
    pg_headcount: Any
    zoho_customers: Any
    excel_kpi: Any
    excel_kpi_clean: Any
    zoho_nrr: Any
    source_values: list
    lineage: dict
    ledger_totals: Any
    feeds: dict
    base_table: Any
    evidence_log: list[dict]
    validation_report: dict
    anomalies: list[dict]
    final_table: Any
    evaluation_report: dict
    _perf: dict


@timed_stage("load_and_profile")
def node_load_and_profile(state: PipelineState) -> PipelineState:
    src = state["sources"]
    profiles = []
    profiles += profile_polars_df(pl.from_pandas(src["tally"]), "tally", "ledger_export")
    profiles += profile_polars_df(pl.from_pandas(src["excel_kpi"]), "excel", "manual_kpi")
    profiles += profile_polars_df(pl.from_pandas(src["zoho_contacts"]), "zoho", "contacts")
    profiles += profile_polars_df(pl.from_pandas(src["zoho_gl"]), "zoho", "gl")
    profiles += profile_polars_df(pl.from_pandas(src["employees"]), "postgres", "employees")
    profiles += profile_polars_df(pl.from_pandas(src["plants"]), "postgres", "plants")
    state["profiles"] = profiles
    state["load_and_profile"] = profiles
    return state


@timed_stage("retrieve_candidates")
def node_retrieve_candidates(state: PipelineState) -> PipelineState:
    idx = RetrievalIndex(TARGET_FIELDS)
    report = []
    for p in state["profiles"]:
        cands = idx.retrieve(p, top_k=5)
        report.append({"source": p.source, "column": p.name, "serialized": p.serialize(), "candidates": cands})
    state["retrieval_report"] = report
    state["retrieve_candidates"] = report
    log_info(logger, "candidate retrieval complete", embed_backend=get_embed_backend(), columns=len(report))
    return state


@timed_stage("match_columns")
def node_match_columns(state: PipelineState, llm_client: GroqClientWrapper) -> PipelineState:
    decisions = []
    for row in state["retrieval_report"]:
        decision = rerank_match(llm_client, row["serialized"], row["source"], row["column"], row["candidates"])
        decisions.append(decision)
    state["mapping_decisions"] = decisions
    state["match_columns"] = decisions
    return state


@timed_stage("classify_gl_rollup")
def node_classify_gl_rollup(state: PipelineState, llm_client: GroqClientWrapper) -> PipelineState:
    tally = state["sources"]["tally"]
    unique_ledgers = tally[["Ledger Name", "Under Grp"]].drop_duplicates().to_dict("records")
    state["ledger_category_map"] = classify_gl_rollup(llm_client, unique_ledgers)
    state["classify_gl_rollup"] = state["ledger_category_map"]
    return state


@timed_stage("execute_transformations")
def node_execute_transformations(state: PipelineState) -> PipelineState:
    src = state["sources"]
    tally_agg = executor.clean_tally(src["tally"], state["ledger_category_map"])
    periods = sorted(tally_agg["Period"].unique().tolist())
    pg_hc = executor.clean_postgres_headcount(src["plants"], src["employees"], periods)
    zoho_cust = executor.clean_zoho_customers(src["zoho_contacts"], periods)
    excel_clean = executor.clean_excel_kpi(src["excel_kpi"])
    state["zoho_nrr"] = executor.clean_zoho_nrr(src["zoho_gl"])
    state["tally_agg"], state["pg_headcount"] = tally_agg, pg_hc
    state["zoho_customers"], state["excel_kpi_clean"] = zoho_cust, excel_clean
    state["execute_transformations"] = tally_agg
    return state


@timed_stage("fuse_and_validate")
def node_fuse_and_validate(state: PipelineState) -> PipelineState:
    settings_z = state.get("anomaly_z_threshold", 2.5)
    base, evidence = executor.build_base_table(
        state["tally_agg"], state["pg_headcount"], state["zoho_customers"], state["excel_kpi_clean"], state["zoho_nrr"]
    )
    base_pd = base.drop("_headcount_source").to_pandas()
    # Audit trail: what every source said before fusion, and which source rows fed each value.
    state["source_values"] = lineage.build_source_values(
        base_pd, state["tally_agg"], state["pg_headcount"], state["zoho_customers"], state["excel_kpi_clean"], state["zoho_nrr"]
    )
    state["lineage"] = lineage.build_lineage(state["sources"], state["ledger_category_map"], base_pd)
    state["ledger_totals"] = lineage.ledger_totals(state["sources"]["tally"], state["ledger_category_map"])
    state["base_table"] = pl.from_pandas(base_pd)
    state["evidence_log"] = evidence
    state["validation_report"] = executor.runtime_validate(base_pd)
    state["anomalies"] = executor.detect_anomalies(base_pd, z_thresh=settings_z)
    state["fuse_and_validate"] = state["base_table"]
    return state


@timed_stage("derive_metrics")
def node_derive_metrics(state: PipelineState) -> PipelineState:
    state["final_table"] = apply_derived_metrics(state["base_table"])
    state["derive_metrics"] = state["final_table"]
    return state


@timed_stage("evaluate")
def node_evaluate(state: PipelineState) -> PipelineState:
    final_pd = state["final_table"].to_pandas()
    report = evaluation.build_evaluation_report(
        mapping_decisions=state["mapping_decisions"],
        retrieval_report=state["retrieval_report"],
        ledger_category_map=state["ledger_category_map"],
        final_pd=final_pd,
        truth_pd=state["truth"],
    )
    state["evaluation_report"] = report
    state["evaluate"] = report
    return state


def build_graph(llm_client: GroqClientWrapper):
    g = StateGraph(PipelineState)
    g.add_node("load_and_profile", node_load_and_profile)
    g.add_node("retrieve_candidates", node_retrieve_candidates)
    g.add_node("match_columns", lambda s: node_match_columns(s, llm_client))
    g.add_node("classify_gl_rollup", lambda s: node_classify_gl_rollup(s, llm_client))
    g.add_node("execute_transformations", node_execute_transformations)
    g.add_node("fuse_and_validate", node_fuse_and_validate)
    g.add_node("derive_metrics", node_derive_metrics)
    g.add_node("evaluate", node_evaluate)

    g.set_entry_point("load_and_profile")
    g.add_edge("load_and_profile", "retrieve_candidates")
    g.add_edge("retrieve_candidates", "match_columns")
    g.add_edge("match_columns", "classify_gl_rollup")
    g.add_edge("classify_gl_rollup", "execute_transformations")
    g.add_edge("execute_transformations", "fuse_and_validate")
    g.add_edge("fuse_and_validate", "derive_metrics")
    g.add_edge("derive_metrics", "evaluate")
    g.add_edge("evaluate", END)
    return g.compile()


def run_pipeline(seed: int = 42, run_id: str | None = None, anomaly_z_threshold: float = 2.5, months: int = 24) -> dict:
    """Runs the full pipeline synchronously and returns a plain-dict result
    bundle. Intended to be invoked from a background task / thread pool by
    the API layer, which owns run-status tracking."""
    run_id = run_id or str(uuid.uuid4())
    token = run_id_var.set(run_id)
    t0 = time.perf_counter()
    log_info(logger, "pipeline run starting", run_id=run_id, seed=seed)
    PIPELINE_RUNS_TOTAL.labels(status="started").inc()
    try:
        bundle: SourceBundle = generate_synthetic_sources(seed=seed, months=months)
        llm_client = GroqClientWrapper()

        state: PipelineState = {
            "run_id": run_id,
            "seed": seed,
            "sources": bundle.sources,
            "truth": bundle.truth,
            "anomaly_z_threshold": anomaly_z_threshold,
            "_perf": {},
        }
        pipeline = build_graph(llm_client)
        result = pipeline.invoke(state)

        total_elapsed = time.perf_counter() - t0
        performance_report = build_performance_report(result.get("_perf", {}))
        performance_report["total_wall_clock_seconds"] = round(total_elapsed, 4)
        performance_report["using_live_llm"] = llm_client.using_live_llm
        performance_report["llm_model"] = llm_client.model if llm_client.using_live_llm else None
        performance_report["embedding_backend"] = get_embed_backend()

        PIPELINE_RUNS_TOTAL.labels(status="succeeded").inc()
        log_info(logger, "pipeline run succeeded", run_id=run_id, duration_seconds=round(total_elapsed, 4))

        return {
            "run_id": run_id,
            "seed": seed,
            "status": "succeeded",
            "mapping_decisions": result["mapping_decisions"],
            "retrieval_report": result["retrieval_report"],
            "ledger_category_map": result["ledger_category_map"],
            "evidence_log": result["evidence_log"],
            "source_values": result["source_values"],
            "lineage": result["lineage"],
            "ledger_totals": result["ledger_totals"],
            "feeds": bundle.feeds,
            "months": months,
            "validation_report": result["validation_report"],
            "anomalies": result["anomalies"],
            "final_table": result["final_table"],
            "truth_table": bundle.truth,
            "evaluation_report": result["evaluation_report"],
            "performance_report": performance_report,
        }
    except Exception as exc:  # noqa: BLE001
        PIPELINE_RUNS_TOTAL.labels(status="failed").inc()
        log_info(logger, "pipeline run failed", run_id=run_id, error=str(exc))
        raise
    finally:
        run_id_var.reset(token)
