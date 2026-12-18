"""Checks for run persistence, per-source values, lineage, feeds and the corrected data handling.
They use the real synthetic generator and cleaners, so they also guard against regressions in them."""
from __future__ import annotations

import numpy as np
import pandas as pd

from app.core import data_generator as gen
from app.core import executor as ex
from app.core import lineage as L


def _clean(seed=42, months=12):
    bundle = gen.generate_synthetic_sources(seed=seed, months=months)
    s, cat = bundle.sources, gen.LEDGER_NAME_TO_CATEGORY
    tally = ex.clean_tally(s["tally"], cat)
    periods = sorted(tally["Period"].unique())
    pg = ex.clean_postgres_headcount(s["plants"], s["employees"], periods)
    zc = ex.clean_zoho_customers(s["zoho_contacts"], periods)
    xl = ex.clean_excel_kpi(s["excel_kpi"])
    zn = ex.clean_zoho_nrr(s["zoho_gl"])
    base, evidence = ex.build_base_table(tally, pg, zc, xl, zn)
    return bundle, cat, tally, pg, zc, xl, zn, (base.to_pandas() if hasattr(base, "to_pandas") else base).drop(columns=["_headcount_source"]), evidence


def test_default_months_keeps_the_original_twelve_month_window():
    assert [str(p) for p in gen.make_periods(12)] == [f"2024-{m:02d}" for m in range(1, 13)]
    assert len(gen.make_periods(24)) == 24 and str(gen.make_periods(24)[0]) == "2023-01"


def test_duplicate_tally_vouchers_do_not_inflate_the_pnl():
    bundle, _, tally, *_ = _clean()
    merged = tally.merge(bundle.truth[["Company", "Period", "Revenue", "COGS"]], on=["Company", "Period"])
    assert (merged["Revenue_000s"] - merged["Revenue"]).abs().max() < 0.05
    assert (merged["CostOfRevenue_000s"] - merged["COGS"]).abs().max() < 0.05


def test_nrr_gaps_are_filled_from_the_second_source_without_changing_agreed_values():
    _, _, tally, pg, zc, xl, zn, base, _ = _clean()
    assert base["NRR_pct"].isna().mean() == 0.0
    without, _ = ex.build_base_table(tally, pg, zc, xl)  # Excel only
    without = without.to_pandas() if hasattr(without, "to_pandas") else without
    both = without["NRR_pct"].notna()
    assert np.allclose(without.loc[both, "NRR_pct"], base.loc[both, "NRR_pct"])


def test_source_values_cover_every_field_and_agree_with_the_evidence_log():
    _, _, tally, pg, zc, xl, zn, base, evidence = _clean()
    sv = L.build_source_values(base, tally, pg, zc, xl, zn)
    assert len(sv) == len(base) * len(L.BASE_FIELDS)
    conflicts = sum(1 for r in sv if r["field"] == "Headcount" and r["relation"] == "conflict")
    legacy = sum(1 for e in evidence if pd.notna(e["postgres_value"]) and pd.notna(e["excel_manual_value"]) and e["postgres_value"] != e["excel_manual_value"])
    assert conflicts == legacy
    idx = base.set_index(["Company", "Period"])
    for r in sv:
        if r["chosen"] is not None:
            assert np.isclose(r["chosen"], idx.at[(r["Company"], r["Period"]), r["field"]], equal_nan=True)


def test_lineage_cites_the_real_rows_that_add_up_to_the_value():
    bundle, cat, _, _, _, _, _, base, _ = _clean()
    lineage = L.build_lineage(bundle.sources, cat, base)
    # The generator plants three duplicate vouchers at random; find a figure one landed in.
    key = next(k for k, v in lineage.items() if any(r.get("duplicates_dropped") for r in v["refs"]))
    field = key.split("|")[2]
    ledger_cat = {"CostOfRevenue_000s": "COGS", "SM_000s": "SM", "GA_000s": "GA", "RD_000s": "RD", "Revenue_000s": "Revenue"}[field]
    ref = next(r for r in lineage[key]["refs"] if r.get("duplicates_dropped"))
    company, period = key.split("|")[:2]
    rows = bundle.sources["tally"].loc[ref["row_ids"]]
    assert rows["Ledger Name"].map(cat).eq(ledger_cat).all()
    assert np.isclose(ex.clean_tally(rows, cat)[field].sum(),
                      base.set_index(["Company", "Period"]).at[(company, period), field])
    assert company == "Meridian Works Ltd"


def test_supplier_split_reconciles_to_cost_of_revenue():
    bundle = gen.generate_synthetic_sources(seed=42, months=24)
    split = bundle.feeds["supplier_spend"].groupby(["Company", "Period"])["Amount_000s"].sum()
    truth = bundle.truth.set_index(["Company", "Period"])["COGS"]
    assert (split - truth).abs().max() < 0.05


def test_feeds_do_not_change_core_sources_for_a_seed():
    a, b = gen.generate_synthetic_sources(seed=5), gen.generate_synthetic_sources(seed=5)
    for name in a.sources:
        pd.testing.assert_frame_equal(a.sources[name], b.sources[name])


def test_run_survives_a_restart(tmp_path, monkeypatch):
    from app.config import get_settings
    from app.core import persistence
    from app.core.run_store import RunStore

    monkeypatch.setenv("DB_PATH", str(tmp_path / "t.sqlite"))
    get_settings.cache_clear()
    persistence.init_db()
    bundle, cat, tally, pg, zc, xl, zn, base, evidence = _clean()
    arts = {"final_table": {"columns": list(base.columns), "rows": base.to_dict(orient="records")}, "retrieval_report": [],
            "source_values": L.build_source_values(base, tally, pg, zc, xl, zn), "lineage": L.build_lineage(bundle.sources, cat, base),
            "ledger_totals": L.ledger_totals(bundle.sources["tally"], cat).to_dict(orient="records"),
            "feeds": {k: v.to_dict(orient="records") for k, v in bundle.feeds.items()}, "months": 12}
    persistence.persist_run("r1", 42, "succeeded", [], cat, evidence, {}, [], base, {}, {}, "2024-01-01", "2024-01-02", artifacts=arts)
    restored = RunStore().get("r1")  # a fresh store stands in for a restarted process
    assert restored is not None and restored.status == "succeeded"
    assert len(restored.result["source_values"]) == len(arts["source_values"])
    assert set(restored.result["feeds"]) == set(bundle.feeds)
