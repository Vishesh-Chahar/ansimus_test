import sys, json, sqlite3, tempfile, pathlib, copy
import pathlib
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parent))
import adv_harness as H, meridian_data as MD, meridian_engine as ME, meridian_api as API, pandas as pd

FIX = str(HERE / "fixtures" / "pilot_export_%d.json")
def payload(months=24, upto=None):
    p = json.load(open(FIX % months))
    if upto:
        p["rows"] = [r for r in p["rows"] if r["Period"] <= upto]
        p["supplier_spend"] = [r for r in p["supplier_spend"] if r["Period"] <= upto]
        p["data_hash"] = MD.compute_hash(p["rows"])
    return p

class World:
    """A stand-in for main.py: the pieces MeridianRuntime needs, backed by a temp sqlite file."""
    def __init__(self, tmp=None):
        self.tmp = pathlib.Path(tmp or tempfile.mkdtemp())
        self.df = pd.DataFrame(columns=MD.CXO_COLUMNS); self.df.loc[0] = ["DDOG", "2024-Q1"] + [1.0] * 32
        self.vocab, self.aliases, self.sql_resets, self.observed = [], {}, 0, []
        self.db = self.tmp / "meridian.db"
        with sqlite3.connect(self.db) as c:
            c.executescript("""CREATE TABLE IF NOT EXISTS workspaces(id TEXT PRIMARY KEY, name TEXT);
              CREATE TABLE IF NOT EXISTS step_cache(step_id TEXT PRIMARY KEY, type TEXT, payload TEXT, created_at TEXT);
              CREATE TABLE IF NOT EXISTS workspace_states(workspace_id TEXT, revision INTEGER, step_ids TEXT, metrics TEXT, changelog TEXT, hash TEXT, created_at TEXT);""")
    def wdb(self):
        c = sqlite3.connect(self.db); c.row_factory = sqlite3.Row; return c
    def create_workspace(self, name, _):
        with self.wdb() as c: c.execute("INSERT INTO workspaces VALUES (?,?)", ("ws1", name))
        return {"id": "ws1"}
    def runtime(self):
        def setdf(d): self.df = d
        def refresh(names, al): self.vocab = names; self.aliases.update(al)
        def reset(): self.sql_resets += 1
        ctx = API.Context(db_path=self.db, csv_dir=self.tmp, get_df_real=lambda: self.df, set_df_real=setdf, refresh_companies=refresh, reset_sql=reset,
                          replay_core=H.replay_core, create_workspace=self.create_workspace, wdb=self.wdb, chat=lambda q, s, b: {}, 
                          record_observed=lambda w, l, t, r: self.observed.append((w, l, t)), groq_ready=lambda: True, decision_library=H.DECISION_LIBRARY)
        return API.MeridianRuntime(ctx)

def test_ingest_registers_entities_everywhere_they_are_needed():
    w = World(); rt = w.runtime(); out = rt.ingest(payload(12), "Meridian Works Ltd")
    assert out["ok"] and "MERIDIAN WORKS LTD" in out["entities"] and out["entities"]["MERIDIAN WORKS LTD"]["months"] == 12
    assert any("12 months" in x for x in out["warnings"])
    assert "MERIDIAN WORKS LTD" in set(w.df.Company) and "DDOG" in set(w.df.Company), "advisor table gains Meridian rows and keeps the SEC rows"
    assert (w.tmp / "meridian_monthly.csv").exists() and w.sql_resets >= 1
    assert w.aliases["meridian works"] == "MERIDIAN WORKS LTD" and "MERIDIAN WORKS LTD" in w.vocab

def test_company_resolution_by_alias_and_default():
    rt = World().runtime(); rt.ingest(payload(12), "Meridian Works Ltd")
    assert rt.resolve("Meridian Works")[0] == "MERIDIAN WORKS LTD"
    assert rt.resolve(None)[0] == "MERIDIAN WORKS LTD", "with several units ingested, the consolidated business is the default"
    assert rt.resolve("Nobody")[2].startswith("Unknown company")

def test_bad_payloads_are_rejected_with_reasons():
    rt = World().runtime(); p = payload(12); p["rows"][0]["Period"] = "Dec-24"
    out = rt.ingest(p); assert out["ok"] is False and any("not monthly" in x for x in out["problems"])
    p2 = payload(12); p2["rows"][2]["Revenue_000s"] += 5
    assert any("data_hash" in x for x in rt.ingest(p2)["problems"])

def test_entities_survive_a_restart():
    w = World(); w.runtime().ingest(payload(24), "Meridian Works Ltd")
    w2 = World(w.tmp); rt2 = w2.runtime()
    assert "MERIDIAN WORKS LTD" in rt2.entities and "MERIDIAN WORKS LTD" in set(w2.df.Company)

def test_scenario_records_are_reproducible():
    w = World(); rt = w.runtime(); rt.ingest(payload(24), "Meridian Works Ltd")
    mv = [{"type": "switch_supplier", "payload": {}}]
    a, b = rt.scenario(None, mv, 3), rt.scenario(None, mv, 3)
    assert a["accepted"] and a["scenario_run_id"] == b["scenario_run_id"] and a["result_hash"] == b["result_hash"]
    assert rt.get_scenario(a["scenario_run_id"])["run_count"] == 2
    r = rt.rerun(a["scenario_run_id"]); assert r["identical"] is True and r["data_changed_since"] is False
    rt.ingest(payload(24, upto="2024-10"), "Meridian Works Ltd")    # new data arrives
    r2 = rt.rerun(a["scenario_run_id"]); assert r2["identical"] is True and r2["data_changed_since"] is True, "reproduces from the stored data, and says the live data has moved on"

def test_override_needs_a_reason_and_is_logged():
    rt = World().runtime(); rt.ingest(payload(24), "Meridian Works Ltd")
    mv = [{"type": "raise_price", "payload": {"percent": 14}}]
    assert rt.scenario(None, mv, 3)["accepted"] is False
    ok = rt.scenario(None, mv, 3, override_reason="Board approved test of a large rise")
    assert ok["accepted"] and ok["overridden"]
    with rt._c() as c: assert c.execute("SELECT COUNT(*) FROM overrides").fetchone()[0] == 1

def test_workspace_is_anchored_to_the_business_baseline():
    w = World(); rt = w.runtime(); rt.ingest(payload(24), "Meridian Works Ltd")
    ws = rt.create_workspace("Margin plan", None)
    with w.wdb() as c:
        row = c.execute("SELECT type, payload FROM step_cache WHERE step_id=?", (ws["baseline_step"],)).fetchone()
        assert row["type"] == "baseline" and json.loads(row["payload"])["meta"]["data_hash"] == ws["data_hash"]
        assert c.execute("SELECT COUNT(*) FROM workspace_states WHERE workspace_id=?", (ws["workspace_id"],)).fetchone()[0] == 1

def test_decision_is_simulated_then_compared_with_what_happened():
    w = World(); rt = w.runtime(); rt.ingest(payload(24, upto="2024-09"), "Meridian Works Ltd")
    ws = rt.create_workspace("plan", None)
    with w.wdb() as c: c.execute("INSERT INTO step_cache VALUES (?,?,?,?)", ("s1", "switch_supplier", json.dumps({}), "now"))
    m = rt.set_decision_meta(ws["workspace_id"], "s1", None, "Purchasing lead", "2024-12")
    assert m["expected_effect"]["GrossMargin_pct"] > 0 and m["baseline_period"] == "2024-09"
    assert rt.decision_log()[0]["status"] == "waiting"
    assert "error" in rt.set_decision_meta(ws["workspace_id"], "s1", None, "x", "2026-01"), "check month must be within 12 months"
    assert rt.compare()["skipped"], "nothing to compare before December exists"
    rt.ingest(payload(24), "Meridian Works Ltd")                    # December arrives
    assert rt.decision_log()[0]["status"] == "due"
    out = rt.compare()["compared"][0]; g = out["gap"]["GrossMargin_pct"]
    assert {"expected_effect", "realised_effect", "gap", "baseline_forecast", "actual"} <= set(g)
    assert rt.decision_log()[0]["status"] == "compared" and w.observed, "an observed outcome is written to memory"
    assert rt.learning()["by_decision_type"] == {} or "switch_supplier" in rt.learning()["by_decision_type"]

def test_a_non_meridian_decision_needs_an_explicit_expectation():
    w = World(); rt = w.runtime(); rt.ingest(payload(24, upto="2024-09"), "Meridian Works Ltd")
    with w.wdb() as c: c.execute("INSERT INTO step_cache VALUES (?,?,?,?)", ("s2", "reduce_headcount", json.dumps({"count": 5}), "now"))
    assert "expected_effect must be supplied" in rt.set_decision_meta("ws1", "s2", None, "HR", "2024-12")["error"]
    assert "expected_effect" in rt.set_decision_meta("ws1", "s2", None, "HR", "2024-12", {"OperatingIncome_000s": 100})

def test_structured_answer_for_a_what_if_with_limits():
    rt = World().runtime()
    scen = {"scenario_run_id": "sr_1", "confidence": "low", "confidence_reasons": ["24 months of history caps confidence at 'medium'"], "assumptions": ["Baseline: last three months"], "warnings": []}
    out = rt.structure_answer("What if we switch supplier?", {"reply": "Margin improves by about 1.2 points from March. It costs some retention.", "trace": [{"tool": "run_meridian_scenario", "args": {}, "result": json.dumps(scen)}]})
    assert out["route"] == "what_if" and out["check"]["passed"] and out["headline"].startswith("Margin improves")
    assert any("confidence is low" in x for x in out["limits"]) and out["answer_run_id"].startswith("ask_")

def test_structured_answer_when_a_guardrail_stops_the_question():
    rt = World().runtime()
    out = rt.structure_answer("Cut cost of revenue by 95%", {"reply": "That is not a plausible input.", "trace": [{"tool": "run_engine", "args": {}, "result": json.dumps({"method": "rejected_by_guardrail", "warnings": ["Cost of revenue outside 5%-120% of revenue is not a plausible cost structure"]})}]})
    assert out["route"] == "what_if" and out["check"]["passed"] is False and "run_engine" in out["check"]["stopped_by"] and "plausible" in out["check"]["reason"]

def test_structured_answer_for_clarification_and_untooled_answers():
    rt = World().runtime()
    c = rt.structure_answer("What about margin?", {"reply": "Which month do you mean?", "clarification_needed": True, "options": ["2024-11", "2024-12"], "trace": []})
    assert c["route"] == "clarify" and c["check"]["passed"] is False and c["check"]["options"] == ["2024-11", "2024-12"]
    u = rt.structure_answer("Hello", {"reply": "Hi.", "trace": []})
    assert any("not backed by a calculation" in x for x in u["limits"])

def test_same_question_and_evidence_give_the_same_answer_id():
    rt = World().runtime(); out = {"reply": "x.", "trace": [{"tool": "sql_query", "args": {"q": "a"}, "result": "[1]"}]}
    assert rt.structure_answer("q", out)["answer_run_id"] == rt.structure_answer("q", copy.deepcopy(out))["answer_run_id"]
    assert rt.structure_answer("q", out)["answer_run_id"] != rt.structure_answer("different", out)["answer_run_id"]
