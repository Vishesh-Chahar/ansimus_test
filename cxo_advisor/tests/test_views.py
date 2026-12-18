"""History and baseline views over the 24-month pilot fixture."""
import json, math, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import meridian_data as MD
import meridian_views as MV

FX = Path(__file__).parent / "fixtures" / "pilot_export_24.json"


def _ent():
    payload = json.loads(FX.read_text())
    name, e = next(iter(MD.build_entities(payload, "Meridian Works Ltd").items()))
    e = {**e, "data_hash": MD.compute_hash(payload["rows"]), "pilot_run_id": "t"}
    return name, e


def test_series_is_json_clean_and_in_percent():
    name, e = _ent()
    s = MV.series_payload(name, e)
    json.dumps(s, allow_nan=False)                       # no NaN anywhere
    assert s["months"] == 24 and len(s["rows"]) == 24
    last = s["rows"][-1]
    assert 30 < last["GrossMargin_pct"] < 50             # percent, not a fraction
    assert abs(last["GrossMargin_pct"] - last["GrossProfit_000s"] / last["Revenue_000s"] * 100) < 1e-3
    assert s["rows"][0]["YoY_Rev_Growth"] is None and s["rows"][12]["YoY_Rev_Growth"] is not None
    assert s["supplier_spend"] and "NPS" in s["columns"]


def test_baseline_matches_the_ui_formulas():
    name, e = _ent()
    b = MV.baseline_payload(name, e)
    json.dumps(b, allow_nan=False)
    r = MV.history_frame(e["monthly"]).to_dict("records")
    n = len(r) - 1
    assert b["n"] == n and b["L"]["Period"] == r[n]["Period"] and b["six"]["Period"] == r[n - 6]["Period"]
    assert math.isclose(b["growth_per_month"], sum(r[i]["Revenue_000s"] / r[i - 1]["Revenue_000s"] - 1 for i in (n - 2, n - 1, n)) / 3, abs_tol=1e-6)
    br = b["margin_bridge"]                              # the bridge must add up: start + steps = end
    assert math.isclose(br[0]["value"] + sum(x["value"] for x in br[1:-1]), br[-1]["value"], abs_tol=1e-6)
    assert b["nps_source"] == "ingested feed" and len(b["nps"]) == 24
