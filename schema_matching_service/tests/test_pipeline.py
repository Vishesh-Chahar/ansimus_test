from __future__ import annotations

from app.core.data_generator import generate_synthetic_sources
from app.core.derived_metrics import FINAL_COLUMNS, apply_derived_metrics
from app.core.executor import (
    build_base_table,
    clean_excel_kpi,
    clean_postgres_headcount,
    clean_tally,
    clean_zoho_customers,
    detect_anomalies,
    parse_indian_number,
    runtime_validate,
)
from app.core.llm_layer import GroqClientWrapper, classify_gl_rollup, rerank_match
from app.core.pipeline import run_pipeline
from app.core.schema_profiler import TARGET_FIELDS, RetrievalIndex, profile_polars_df
import polars as pl


def test_synthetic_generation_is_deterministic():
    b1 = generate_synthetic_sources(seed=7)
    b2 = generate_synthetic_sources(seed=7)
    assert b1.sources["tally"].equals(b2.sources["tally"])
    assert b1.truth.equals(b2.truth)


def test_parse_indian_number():
    assert parse_indian_number("12,34,567.89") == 1234567.89
    assert parse_indian_number("-1,000.00") == -1000.0
    assert parse_indian_number("-") == 0.0
    assert parse_indian_number(None) == 0.0


def test_retrieval_index_returns_ranked_candidates():
    bundle = generate_synthetic_sources(seed=1)
    profiles = profile_polars_df(pl.from_pandas(bundle.sources["tally"]), "tally", "ledger_export")
    idx = RetrievalIndex(TARGET_FIELDS)
    cands = idx.retrieve(profiles[0], top_k=3)
    assert len(cands) == 3
    assert all(c["fused"] >= 0 for c in cands)
    assert cands[0]["fused"] >= cands[-1]["fused"]


def test_llm_layer_fallback_without_api_key(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    from app.config import get_settings

    get_settings.cache_clear()
    client = GroqClientWrapper()
    assert client.using_live_llm is False

    decision = rerank_match(client, "table=tally column=Cmp Cd", "tally", "Cmp Cd", [])
    assert decision.target_field == "Company"
    assert decision.mapping_type == "1:1"

    categories = classify_gl_rollup(client, [{"Ledger Name": "Domestic Sales - Auto Components", "Under Grp": "Sales Accounts"}])
    assert categories["Domestic Sales - Auto Components"] == "Revenue"


def test_full_pipeline_runs_end_to_end_offline(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    from app.config import get_settings

    get_settings.cache_clear()
    result = run_pipeline(seed=42)
    assert result["status"] == "succeeded"
    final = result["final_table"]
    assert final.height > 0
    assert list(final.columns) == FINAL_COLUMNS

    evaluation = result["evaluation_report"]
    assert evaluation["mapping"]["labeled_columns"] > 0
    assert evaluation["retrieval"]["evaluable_columns"] > 0
    assert evaluation["gl_rollup"]["evaluated_ledgers"] > 0
    assert evaluation["final_table"]["coverage"]["matched_rows"] > 0

    perf = result["performance_report"]
    assert perf["total_wall_clock_seconds"] > 0
    assert len(perf["stages"]) >= 7


def test_derived_metrics_math():
    df = pl.DataFrame(
        {
            "Company": ["A", "A"], "Period": ["2024-01", "2024-02"],
            "Revenue_000s": [100.0, 110.0], "CostOfRevenue_000s": [60.0, 65.0],
            "GrossProfit_000s": [40.0, 45.0], "RD_000s": [5.0, 5.0], "SM_000s": [8.0, 8.0],
            "GA_000s": [6.0, 6.0], "OperatingIncome_000s": [21.0, 26.0], "NetIncome_000s": [15.0, 18.0],
            "OCF_000s": [20.0, 22.0], "FCF_000s": [15.0, 16.0], "NRR_pct": [95.0, 96.0],
            "Customers": [50, 52], "Headcount": [200, 205],
        }
    )
    out = apply_derived_metrics(df)
    row2 = out.filter(pl.col("Period") == "2024-02").to_dicts()[0]
    assert round(row2["GrossMargin_pct"], 2) == round(45.0 / 110.0 * 100, 2)
    # month on month is the old behaviour; year on year needs a value 12 months back
    assert round(row2["MoM_Rev_Growth"], 2) == round((110.0 - 100.0) / 100.0 * 100, 2)
    assert row2["YoY_Rev_Growth"] is None
    assert round(row2["SM_Efficiency"], 4) == round(110.0 / 8.0, 4)
    assert round(row2["SM_Incremental_Efficiency"], 4) == round((110.0 - 100.0) / 8.0, 4)


def test_yoy_uses_twelve_month_lag():
    periods = [f"2023-{m:02d}" for m in range(1, 13)] + ["2024-01"]
    n = len(periods)
    df = pl.DataFrame({"Company": ["A"] * n, "Period": periods, "Revenue_000s": [100.0 + i for i in range(n)],
                       "CostOfRevenue_000s": [60.0] * n, "GrossProfit_000s": [40.0] * n, "RD_000s": [5.0] * n, "SM_000s": [8.0] * n,
                       "GA_000s": [6.0] * n, "OperatingIncome_000s": [20.0] * n, "NetIncome_000s": [15.0] * n, "OCF_000s": [20.0] * n,
                       "FCF_000s": [15.0] * n, "NRR_pct": [95.0] * n, "Customers": [50] * n, "Headcount": [200] * n})
    out = apply_derived_metrics(df).filter(pl.col("Period") == "2024-01").to_dicts()[0]
    assert round(out["YoY_Rev_Growth"], 4) == round((112.0 - 100.0) / 100.0 * 100, 4)
    assert round(out["Rule_of_40"], 4) == round(out["YoY_Rev_Growth"] + out["OpMargin_pct"], 4)
