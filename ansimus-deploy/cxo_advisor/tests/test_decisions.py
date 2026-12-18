"""Decision packs: structure, honesty rules, and agreement with the scenario endpoint (over HTTP)."""
import json, math, os, sys, tempfile
from pathlib import Path

os.environ.setdefault("ANSIMUS_DATA_DIR", tempfile.mkdtemp(prefix="ax-dec-"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
import main  # noqa: E402

FX = Path(__file__).parent / "fixtures" / "pilot_export_24.json"


@pytest.fixture(scope="module")
def client():
    c = TestClient(main.app)
    r = c.post("/cxo/ingest", json={**json.loads(FX.read_text()), "consolidate_as": "Meridian Works Ltd"})
    assert r.status_code == 200, r.text
    return c


def pack(c, chair, **kw):
    r = c.get("/cxo/decision-pack", params={"chair": chair, "company": "Meridian Works Ltd", **kw})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("chair", ["ops", "finance", "commercial"])
def test_pack_shape_and_json_clean(client, chair):
    p = pack(client, chair)
    json.dumps(p, allow_nan=False)
    assert p["horizon"] == 6 and len(p["periods"]) == 6
    assert p["scenarios"][0]["kind"] == "baseline" and p["belief"]["claim"] and p["belief"]["finding"] and len(p["tiles"]) == 3
    for s in p["scenarios"][1:]:
        if s["kind"] == "option":
            assert s["confidence"] in ("low", "medium", "high") and s["run_id"] and len(s["months"]) == 6 and len(s["band_months"]) == 6
            assert s["evidence"] in ("data", "assumed") and s["requires"]["first_effect"]


@pytest.mark.parametrize("chair", ["ops", "finance", "commercial"])
def test_outcomes_are_the_scenario_engines_not_the_packs(client, chair):
    """The pack must report exactly what POST /cxo/scenario returns for the same moves."""
    p = pack(client, chair)
    s = next(x for x in p["scenarios"] if x["kind"] == "option")
    direct = client.post("/cxo/scenario", json={"company": "Meridian Works Ltd", "horizon_months": 6, "moves": s["moves"]}).json()
    assert direct["scenario_run_id"] == s["run_id"]
    assert math.isclose(direct["path"][-1]["OperatingIncome_000s"], s["final"]["OperatingIncome_000s"], rel_tol=1e-6)
    assert math.isclose(direct["path"][-1]["GrossMargin_pct"], s["final"]["GrossMargin_pct"], rel_tol=1e-6)
    assert direct["confidence"] == s["confidence"]                 # the engine's own rating, not a label written by hand


def test_ranking_is_sorted_and_assumed_effects_are_down_weighted(client):
    p = pack(client, "ops")
    scores = [a["rank_score"] for a in p["actions"]]
    assert scores == sorted(scores, reverse=True) and p["actions"][0].get("best")
    price = next(a for a in p["actions"] if a["scenario_id"] == "price")
    assert price["evidence"] == "assumed" and price["rank_score"] <= price["score"] * 0.5 + 1e-9


def test_finance_across_is_computed_by_running_the_parts(client):
    a = pack(client, "finance")["across"]
    assert a["parts"] and math.isclose(a["added_up_000s"], sum(x["effect_000s"] for x in a["parts"]), rel_tol=1e-9)
    assert math.isclose(a["counted_twice_000s"], a["added_up_000s"] - a["run_together_000s"], rel_tol=1e-9, abs_tol=1e-9)


def test_unmodelled_levers_are_listed_not_invented(client):
    names = [n["name"] for n in pack(client, "commercial")["not_modelled"]]
    assert "New customer push" in names and "Retention offer to existing accounts" in names
    assert not any("push" in s["name"].lower() for s in pack(client, "commercial")["scenarios"])


def test_bad_inputs(client):
    assert client.get("/cxo/decision-pack", params={"chair": "cto"}).status_code == 422
    assert client.get("/cxo/decision-pack", params={"chair": "ops", "horizon_months": 99}).status_code == 422
