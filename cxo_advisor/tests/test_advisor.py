import sys, json, copy
import pathlib
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parent))
import adv_harness as H, meridian_data as MD, meridian_engine as ME, pandas as pd, numpy as np

def ent(months=24, name="Meridian Works Ltd"):
    p = json.load(open(str(HERE / "fixtures" / f"pilot_export_{months}.json")))
    e = MD.build_entities(p, name)[name.upper()]
    return e, MD.compute_hash(p["rows"])

def run(moves, months=24, horizon=3, force=False):
    e, h = ent(months)
    return ME.run_scenario(lambda steps: H.replay_core(steps, force=force), e["monthly"], e["supplier"], moves, horizon, h, force=force)

def test_no_change_forecast_is_accepted_and_bounded():
    r = run([])
    assert r["accepted"] and len(r["path"]) == 3
    assert r["path"] == r["baseline_path"], "with no moves the scenario must equal the baseline"
    lo, hi = r["range"]["OperatingIncome_000s"]; mid = r["path"][-1]["OperatingIncome_000s"]
    assert lo < mid < hi

def test_confidence_is_capped_by_history():
    assert run([], months=12)["confidence"] == "low"
    r24 = run([], months=24)
    assert r24["confidence"] in ("low", "medium") and any("24 months" in x for x in r24["confidence_reasons"])

def test_supplier_switch_improves_margin_after_its_lead_time_and_costs_retention():
    r = run([{"type": "switch_supplier", "payload": {}}], horizon=6)
    assert r["accepted"]
    gm = [p["GrossMargin_pct"] - b["GrossMargin_pct"] for p, b in zip(r["path"], r["baseline_path"])]
    nrr = [p["NRR_pct"] - b["NRR_pct"] for p, b in zip(r["path"], r["baseline_path"])]
    assert gm[0] == 0 and gm[1] == 0, "lead time is 2 months: no effect before month 3"
    assert gm[2] > 0 and gm[5] >= gm[2], "margin improves once the move ramps in"
    assert nrr[5] < 0, "longer lead time should cost retention (assumed link)"

def test_price_rise_adds_revenue_and_profit():
    r = run([{"type": "raise_price", "payload": {"percent": 3}}], horizon=3)
    d = r["path"][-1]["Revenue_000s"] - r["baseline_path"][-1]["Revenue_000s"]
    assert d > 0 and r["path"][-1]["OperatingIncome_000s"] > r["baseline_path"][-1]["OperatingIncome_000s"]

def test_moves_are_netted_not_summed():
    a = run([{"type": "switch_supplier", "payload": {}}], horizon=6)
    b = run([{"type": "improve_plant_yield", "payload": {"percent": 1.5}}], horizon=6)
    both = run([{"type": "switch_supplier", "payload": {}}, {"type": "improve_plant_yield", "payload": {"percent": 1.5}}], horizon=6)
    eff = lambda r: r["path"][-1]["OperatingIncome_000s"] - r["baseline_path"][-1]["OperatingIncome_000s"]
    assert abs(eff(both)) > abs(eff(a)) and abs(eff(both)) > abs(eff(b))
    assert abs(eff(both) - (eff(a) + eff(b))) > 1e-6, "combined effect differs from the sum: multiplicative overlap is netted"

def test_hard_guardrail_cannot_be_forced():
    r = run([{"type": "change_cost_of_revenue", "payload": {"percent": -95}}])
    assert r["accepted"] is False and r["forceable"] is False and "plausible cost structure" in r["reason"]
    r2 = run([{"type": "change_cost_of_revenue", "payload": {"percent": -95}}], force=True)
    assert r2["accepted"] is False, "force must not bypass a hard rule"

def test_soft_guardrail_blocks_then_yields_to_a_stated_override():
    mv = [{"type": "raise_price", "payload": {"percent": 14}}]
    blocked = run(mv)
    assert blocked["accepted"] is False and blocked["forceable"] is True and "price rise" in blocked["reason"]
    assert run(mv, force=True)["accepted"] is True

def test_same_inputs_give_identical_results_and_ids():
    mv = [{"type": "switch_supplier", "payload": {"price_saving_pct": 5}}]
    a, b = run(mv), run(mv)
    assert a["input_hash"] == b["input_hash"] and a["path"] == b["path"] and a["bands"] == b["bands"]
    assert run(mv, horizon=4)["input_hash"] != a["input_hash"]

def test_flat_legacy_contract_keys_are_understood():
    r = run({"cost_of_revenue_change_pct": -1.6, "cost_of_revenue_trend": 0})
    assert r["accepted"] and any("cost_of_revenue_trend" in a for a in r["assumptions"])
    assert r["path"][-1]["GrossMargin_pct"] > r["baseline_path"][-1]["GrossMargin_pct"]

def test_unknown_move_is_refused_with_the_valid_list():
    r = run([{"type": "buy_a_yacht", "payload": {}}])
    assert r["accepted"] is False and "switch_supplier" in r["valid_moves"]

def test_workspace_hash_is_content_based():
    base = ME.baseline_engine_inputs(ent()[0]["monthly"])
    s1 = H.replay_core([("a", "baseline", base), ("x1", "raise_price", {"percent": 3})])
    s2 = H.replay_core([("a", "baseline", base), ("DIFFERENT_ID", "raise_price", {"percent": 3})])
    s3 = H.replay_core([("a", "baseline", base), ("x1", "raise_price", {"percent": 4})])
    assert s1["hash"] == s2["hash"] != s3["hash"]

def test_a_move_without_a_baseline_is_reported_not_silently_applied():
    r = H.replay_core([("x1", "switch_supplier", {})])
    assert any("failed to apply" in c for c in r["changelog"])
