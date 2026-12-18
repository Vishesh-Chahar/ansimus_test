"""Service layer for the Meridian additions to the advisor: ingest from AnsimusAi.data, scenarios with
reproducible run records, belief-versus-data drivers, a structured /ask, and a decision log that is later
checked against what actually happened. FastAPI is imported only inside install(), so the runtime below
can be exercised without it."""

import hashlib
import json
import re
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

import meridian_data as MD
import meridian_engine as ME
import meridian_views as MV
import meridian_decisions as MDC

_SUFFIXES = {"LTD", "LIMITED", "PVT", "PRIVATE", "INC", "LLP", "CO", "LLC"}
_SCENARIO_TOOLS = {"run_engine", "run_cross_engine_cascade", "run_causal_pipeline", "run_meridian_scenario"}
_FACT_TOOLS = {"sql_query", "explain_drivers", "pdf_search"}


@dataclass
class Context:
    """Everything the runtime needs from main.py, passed in so this module never imports main."""
    db_path: Path
    csv_dir: Path
    get_df_real: Callable[[], pd.DataFrame]
    set_df_real: Callable[[pd.DataFrame], None]
    refresh_companies: Callable[[List[str], Dict[str, str]], None]
    reset_sql: Callable[[], None]
    replay_core: Callable[..., dict]
    create_workspace: Callable[..., dict]
    wdb: Callable[[], sqlite3.Connection]
    chat: Callable[..., dict]
    record_observed: Callable[[str, str, str, Optional[int]], None]
    groq_ready: Callable[[], bool]
    decision_library: Dict[str, dict] = field(default_factory=dict)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _h(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def aliases_for(name: str) -> Dict[str, str]:
    """'MERIDIAN WORKS LTD' is also matched as 'meridian works' (lower-case alias -> canonical name)."""
    tokens = name.split()
    while tokens and tokens[-1].upper().strip(".") in _SUFFIXES:
        tokens.pop()
    out = {name.lower(): name}
    if tokens:
        out[" ".join(tokens).lower()] = name
    return out


def _evidence_summary(tool: str, result_text: Optional[str]) -> str:
    """A tool result as the evidence line shown to the person. A scenario result is boiled down to the figures that matter
    (a 300-character cut of the full JSON is unreadable and cannot be parsed); everything else is cut as before."""
    text = result_text or ""
    if tool == "run_meridian_scenario":
        try:
            r = json.loads(text)
            if isinstance(r, dict) and r.get("path"):
                return json.dumps({"scenario_run_id": r.get("scenario_run_id"), "confidence": r.get("confidence"), "horizon_months": r.get("horizon_months"),
                                   "moves": [m.get("label") or m.get("type") for m in r.get("moves", [])], "final": r["path"][-1],
                                   "carrying_on_final": (r.get("baseline_path") or [None])[-1]}, default=str)
        except Exception:  # noqa: BLE001
            pass
    return text[:300]


class MeridianRuntime:
    def __init__(self, ctx: Context):
        self.ctx = ctx
        self.store = MD.MeridianStore(ctx.db_path)
        self.entities: Dict[str, dict] = {}
        self._boot_lock = threading.Lock()
        self._packs: Dict[tuple, dict] = {}
        with self._c() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS scenario_runs(scenario_run_id TEXT PRIMARY KEY, company TEXT, input_hash TEXT,
                result_hash TEXT, data_hash TEXT, request_json TEXT, result_json TEXT, created_at TEXT, run_count INTEGER DEFAULT 1);
            CREATE TABLE IF NOT EXISTS decision_meta(workspace_id TEXT, step_id TEXT, company TEXT, decision_type TEXT, label TEXT,
                owner TEXT, check_month TEXT, baseline_period TEXT, expected_json TEXT, simulated_json TEXT, created_at TEXT,
                actual_json TEXT, gap_json TEXT, compared_at TEXT, PRIMARY KEY(workspace_id, step_id));
            CREATE TABLE IF NOT EXISTS overrides(id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, scope TEXT, reason TEXT, payload TEXT);
            CREATE TABLE IF NOT EXISTS ask_runs(answer_run_id TEXT PRIMARY KEY, question TEXT, result_json TEXT, created_at TEXT);
            """)
        self.restore()

    def _c(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.ctx.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    # ---------------------------------------------------------------------------------------- data
    def restore(self) -> None:
        for ing in self.store.all():
            self._apply(MD.build_entities(ing["payload"], ing["consolidate_as"]), ing)

    def _apply(self, ents: Dict[str, dict], ing: dict) -> None:
        for name, e in ents.items():
            self.entities[name] = {**e, "ingest_id": ing["ingest_id"], "data_hash": ing["data_hash"], "pilot_run_id": ing["pilot_run_id"],
                                   "consolidate_as": ing["consolidate_as"]}
        self.ctx.set_df_real(MD.merge_into_df_real(self.ctx.get_df_real(), {n: e["quarterly"] for n, e in ents.items()}))
        pd.concat([e["monthly"] for e in self.entities.values()], ignore_index=True).to_csv(self.ctx.csv_dir / "meridian_monthly.csv", index=False)
        sup = [e["supplier"] for e in self.entities.values() if len(e["supplier"])]
        if sup:
            pd.concat(sup, ignore_index=True).to_csv(self.ctx.csv_dir / "meridian_supplier_spend.csv", index=False)
        self.ctx.reset_sql()
        al: Dict[str, str] = {}
        for n in self.entities:
            al.update(aliases_for(n))
        self.ctx.refresh_companies(list(self.entities), al)

    def ingest(self, payload: dict, consolidate_as: Optional[str] = None) -> dict:
        problems = MD.validate_payload(payload)
        if problems:
            return {"ok": False, "problems": problems}
        saved = self.store.save(payload, consolidate_as, _now())
        ing = next(i for i in self.store.all() if i["ingest_id"] == saved["ingest_id"])
        ents = MD.build_entities(payload, consolidate_as)
        self._apply(ents, ing)
        return {"ok": True, **saved, "pilot_run_id": payload.get("pilot_run_id"), "currency": MD.CURRENCY,
                "entities": {n: {"months": len(e["monthly"]), "complete_quarters": len(e["quarterly"]), "first": e["monthly"]["Period"].min(),
                                 "last": e["monthly"]["Period"].max(), "notes": e["notes"],
                                 "feeds": [c for c in MD.OPTIONAL if c in e["monthly"].columns and e["monthly"][c].notna().any()],
                                 "supplier_rows": len(e["supplier"])} for n, e in ents.items()},
                "warnings": self._data_warnings(ents)}

    @staticmethod
    def _data_warnings(ents: Dict[str, dict]) -> List[str]:
        w = []
        for n, e in ents.items():
            months = len(e["monthly"])
            if months < 13:
                w.append(f"{n}: {months} months, so year-on-year metrics are empty and confidence is capped at 'low'")
            elif months < 18:
                w.append(f"{n}: {months} months, confidence is capped at 'low' until 18")
        return w


    def bootstrap(self, pilot_url: str, months: int = 24, consolidate_as: str = "Meridian Works Ltd", force: bool = False,
                  timeout_s: float = 180.0) -> dict:
        """Load business data without anyone posting it: ask AnsimusAi.data (the pilot) for a run, wait, and ingest its export.
        Idempotent: if data is already loaded nothing happens unless ``force``. One load at a time."""
        import httpx
        with self._boot_lock:
            if self.entities and not force:
                return {"ok": True, "seeded": False, "reason": "data already loaded", **self.status()}
            base = pilot_url.rstrip("/")
            try:
                r = httpx.post(f"{base}/matching/run", json={"months": months}, timeout=30)
                r.raise_for_status()
                run_id = r.json()["run_id"]
                deadline, status = time.time() + timeout_s, "queued"
                while time.time() < deadline:
                    st = httpx.get(f"{base}/matching/runs/{run_id}", timeout=30).json()
                    status = st.get("status")
                    if status in ("succeeded", "failed", "completed", "error"):
                        break
                    time.sleep(1.0)
                if status not in ("succeeded", "completed"):
                    return {"ok": False, "error": f"pilot run {run_id} ended as '{status}'", "pilot_run_id": run_id}
                ex = httpx.get(f"{base}/matching/runs/{run_id}/export/advisor", timeout=60)
                ex.raise_for_status()
                payload = ex.json()
            except Exception as e:  # noqa: BLE001
                return {"ok": False, "error": f"could not load data from {base}: {e}"}
            out = self.ingest(payload, consolidate_as)
            return {**out, "seeded": out.get("ok", False), "pilot_url": base}

    def series(self, company: Optional[str]) -> dict:
        name, ent, err = self.resolve(company)
        if err:
            return {"error": err}
        return MV.series_payload(name, ent)

    def baseline(self, company: Optional[str]) -> dict:
        name, ent, err = self.resolve(company)
        if err:
            return {"error": err}
        return MV.baseline_payload(name, ent)

    def decision_pack(self, chair: str, company: Optional[str], horizon: int = 6) -> dict:
        """Everything a director screen shows after the history charts. Cached per data version; runs go through the scenario engine."""
        name, ent, err = self.resolve(company)
        if err:
            return {"error": err}
        key = (chair, name, ent["data_hash"], horizon, ME.ENGINE_VERSION, ME.ASSUMPTIONS_VERSION)
        if key not in self._packs:
            pack = MDC.build_pack(self, chair, name, horizon)
            if "error" in pack:
                return pack
            self._packs[key] = pack
        return self._packs[key]

    def resolve(self, company: Optional[str]) -> Tuple[Optional[str], Optional[dict], Optional[str]]:
        if not self.entities:
            return None, None, "No business data has been ingested yet. POST /cxo/ingest first."
        if company:
            key = company.strip().upper()
            if key in self.entities:
                return key, self.entities[key], None
            for n in self.entities:
                if company.lower() in aliases_for(n):
                    return n, self.entities[n], None
            return None, None, f"Unknown company '{company}'. Ingested: {sorted(self.entities)}"
        if len(self.entities) == 1:
            n = next(iter(self.entities))
            return n, self.entities[n], None
        consolidated = [n for n, e in self.entities.items() if e.get("consolidate_as") and n == e["consolidate_as"].upper()]
        if len(consolidated) == 1:
            return consolidated[0], self.entities[consolidated[0]], None
        return None, None, f"Several companies are ingested; say which: {sorted(self.entities)}"

    def has_period(self, company: str, period: str) -> bool:
        _, e, _ = self.resolve(company)
        return bool(e is not None and period in set(e["monthly"]["Period"]))

    def status(self) -> dict:
        return {"entities": {n: {"months": len(e["monthly"]), "last": e["monthly"]["Period"].max(), "data_hash": e["data_hash"][:12], "pilot_run_id": e["pilot_run_id"]}
                             for n, e in self.entities.items()}}

    def log_override(self, scope: str, reason: str, payload: Any) -> None:
        with self._c() as c:
            c.execute("INSERT INTO overrides(at,scope,reason,payload) VALUES (?,?,?,?)", (_now(), scope, reason, json.dumps(payload, default=str)))

    # -------------------------------------------------------------------------------------- scenario
    def _run(self, ent: dict, moves: Any, horizon: int, force: bool, data_hash: Optional[str] = None) -> dict:
        replay = lambda steps: self.ctx.replay_core(steps, force=force)  # noqa: E731
        return ME.run_scenario(replay, ent["monthly"], ent["supplier"], moves, horizon, data_hash or ent["data_hash"], force=force)

    def scenario(self, company: Optional[str], moves: Any, horizon: int = 3, override_reason: Optional[str] = None) -> dict:
        name, ent, err = self.resolve(company)
        if err:
            return {"accepted": False, "reason": err}
        force = bool(override_reason and override_reason.strip())
        res = self._run(ent, moves, horizon, force)
        if res.get("accepted") is False:
            return res
        if force:
            res["overridden"], res["override_reason"] = True, override_reason
            self.log_override("scenario", override_reason, {"company": name, "moves": moves})
        res.update({"company": name, "data_hash": ent["data_hash"], "pilot_run_id": ent["pilot_run_id"], "engine_version": ME.ENGINE_VERSION,
                    "assumptions_version": ME.ASSUMPTIONS_VERSION, "scenario_run_id": "sr_" + res["input_hash"][:12]})
        res["result_hash"] = _h({k: v for k, v in res.items() if k != "result_hash"})
        with self._c() as c:
            row = c.execute("SELECT run_count FROM scenario_runs WHERE scenario_run_id=?", (res["scenario_run_id"],)).fetchone()
            c.execute("INSERT OR REPLACE INTO scenario_runs VALUES (?,?,?,?,?,?,?,?,?)",
                      (res["scenario_run_id"], name, res["input_hash"], res["result_hash"], ent["data_hash"],
                       json.dumps({"company": name, "moves": moves, "horizon": horizon, "override_reason": override_reason}),
                       json.dumps(res, default=str), _now(), (row["run_count"] + 1) if row else 1))
        return res

    def get_scenario(self, run_id: str) -> Optional[dict]:
        with self._c() as c:
            row = c.execute("SELECT * FROM scenario_runs WHERE scenario_run_id=?", (run_id,)).fetchone()
        return None if row is None else {**json.loads(row["result_json"]), "run_count": row["run_count"], "stored_at": row["created_at"]}

    def rerun(self, run_id: str) -> dict:
        with self._c() as c:
            row = c.execute("SELECT * FROM scenario_runs WHERE scenario_run_id=?", (run_id,)).fetchone()
        if row is None:
            return {"error": f"scenario run '{run_id}' not found"}
        req = json.loads(row["request_json"])
        ing = next((i for i in self.store.all() if i["data_hash"] == row["data_hash"]), None)
        if ing is None:
            return {"scenario_run_id": run_id, "identical": None, "reason": "the data this run used is no longer stored, so it cannot be reproduced"}
        e = MD.build_entities(ing["payload"], ing["consolidate_as"]).get(req["company"])
        if e is None:
            return {"scenario_run_id": run_id, "identical": None, "reason": "company not found in the stored data"}
        force = bool(req.get("override_reason"))
        res = self._run(e, req["moves"], req["horizon"], force, data_hash=row["data_hash"])
        res.update({"company": req["company"], "data_hash": row["data_hash"], "pilot_run_id": ing["pilot_run_id"], "engine_version": ME.ENGINE_VERSION,
                    "assumptions_version": ME.ASSUMPTIONS_VERSION, "scenario_run_id": run_id})
        if force:
            res["overridden"], res["override_reason"] = True, req["override_reason"]
        res["result_hash"] = _h({k: v for k, v in res.items() if k != "result_hash"})
        cur = self.entities.get(req["company"])
        return {"scenario_run_id": run_id, "identical": res["result_hash"] == row["result_hash"], "original_result_hash": row["result_hash"],
                "new_result_hash": res["result_hash"], "data_changed_since": bool(cur and cur["data_hash"] != row["data_hash"])}

    # -------------------------------------------------------------------------------------- workspaces
    def create_workspace(self, name: str, company: Optional[str]) -> dict:
        """A workspace whose first step is the company's real baseline, so every replay starts from the business, not from SaaS defaults."""
        cname, ent, err = self.resolve(company)
        if err:
            return {"error": err}
        ws = self.ctx.create_workspace(name or f"{cname} plan", None)
        base = ME.baseline_engine_inputs(ent["monthly"], ent["supplier"])
        base["meta"].update({"company": cname, "data_hash": ent["data_hash"]})
        step_id = "base_" + _h([ws["id"], base])[:10]
        res = self.ctx.replay_core([(step_id, "baseline", base)])
        with self.ctx.wdb() as conn:
            conn.execute("INSERT INTO step_cache(step_id,type,payload,created_at) VALUES(?,?,?,?)", (step_id, "baseline", json.dumps(base), _now()))
            rev = (conn.execute("SELECT MAX(revision) r FROM workspace_states WHERE workspace_id=?", (ws["id"],)).fetchone()["r"] or 0) + 1
            conn.execute("INSERT INTO workspace_states(workspace_id,revision,step_ids,metrics,changelog,hash,created_at) VALUES(?,?,?,?,?,?,?)",
                         (ws["id"], rev, json.dumps([step_id]), json.dumps(res["metrics"]), json.dumps(res["changelog"]), res["hash"], _now()))
        return {"workspace_id": ws["id"], "company": cname, "baseline_step": step_id, "data_hash": ent["data_hash"], "flags": base["meta"]["flags"]}

    # ----------------------------------------------------------------------------------------- drivers
    def drivers(self, company: Optional[str], metric: str, months_back: int, belief: Optional[str]) -> dict:
        name, ent, err = self.resolve(company)
        if err:
            return {"error": err}
        out = ME.drivers(ent["monthly"], ent["supplier"], metric, months_back, belief)
        out.update({"company": name, "data_hash": ent["data_hash"], "known_beliefs": ME.BELIEFS})
        return out

    # --------------------------------------------------------------------------------------- agent tools
    def tool_scenario(self, args: dict) -> str:
        res = self.scenario(args.get("company"), args.get("moves") or [], int(args.get("horizon_months", 3)))
        if res.get("accepted") is False:
            return json.dumps({"status": "rejected", "reason": res.get("reason"), "forceable": res.get("forceable")})
        keep = {k: res[k] for k in ("scenario_run_id", "company", "horizon_months", "path", "baseline_path", "range", "confidence", "confidence_reasons", "warnings", "assumptions")}
        return json.dumps(keep, default=str)[:3800]

    def tool_drivers(self, args: dict) -> str:
        return json.dumps(self.drivers(args.get("company"), args.get("metric", "GrossMargin_pct"), int(args.get("months_back", 5)), args.get("belief")), default=str)[:3800]

    # ------------------------------------------------------------------------------------------- ask
    def ask(self, question: str, session_id: str = "default") -> dict:
        if not self.ctx.groq_ready():
            return {"route": "unavailable", "check": {"passed": False, "reason": "GROQ_API_KEY is not set, so questions cannot be answered"},
                    "headline": "", "mechanism": "", "evidence": [], "limits": [], "answer_run_id": None}
        out = self.ctx.chat(question, session_id, None)
        return self.structure_answer(question, out, [{"company": n, "data_hash": e["data_hash"]} for n, e in sorted(self.entities.items())])

    def structure_answer(self, question: str, out: dict, data_refs: Optional[list] = None) -> dict:
        trace = out.get("trace") or []
        tools = [t["tool"] for t in trace]
        parsed = []
        for t in trace:
            try:
                parsed.append((t["tool"], json.loads(t["result"])))
            except Exception:  # noqa: BLE001
                parsed.append((t["tool"], {}))
        stopped, why = [], []
        for tool, r in parsed:
            if isinstance(r, dict) and (r.get("method") == "rejected_by_guardrail" or r.get("status") == "rejected"):
                stopped.append(tool)
                why.append(r.get("reason") or "; ".join(r.get("warnings", [])) or r.get("explanation", ""))
            if isinstance(r, dict) and r.get("error") and tool != "sql_query":
                why.append(str(r["error"])[:200])
        route = ("clarify" if out.get("clarification_needed") else "decision" if out.get("committed") else
                 "what_if" if any(t in _SCENARIO_TOOLS for t in tools) else "facts" if any(t in _FACT_TOOLS for t in tools) else "answer")
        reply = (out.get("reply") or "").strip()
        headline = re.split(r"(?<=[.!?])\s", reply, maxsplit=1)[0][:240] if reply else ""
        mech: List[str] = []
        for _, r in parsed:
            if isinstance(r, dict):
                for k in ("causal_chain", "explanation"):
                    if r.get(k) and r[k] not in mech:
                        mech.append(r[k])
        evidence = [{"tool": t["tool"], "args": t.get("args"), "summary": _evidence_summary(t["tool"], t["result"])} for t in trace]
        limits: List[str] = []
        for tool, r in parsed:
            if tool == "run_meridian_scenario" and isinstance(r, dict) and r.get("confidence"):
                limits.append(f"Scenario confidence is {r['confidence']}: " + "; ".join(r.get("confidence_reasons", [])))
                limits += list(r.get("assumptions", []))[:4]
            if tool == "run_engine":
                limits.append("The engines are hand-built rules, several calibrated for B2B SaaS; read results as direction and size of change.")
            if isinstance(r, dict):
                limits += [f"Engine warning: {w}" for w in r.get("warnings", []) if isinstance(w, str)][:3]
        if not trace and route == "answer":
            limits.append("No tool was used: this answer is the language model's own reading and is not backed by a calculation.")
        limits.append("The wording comes from a language model; the figures come from the tool results listed as evidence.")
        answer_id = "ask_" + _h({"q": question, "tools": [(t["tool"], t.get("args"), t["result"]) for t in trace], "data": data_refs or [], "engine": ME.ENGINE_VERSION})[:12]
        result = {"route": route, "check": {"passed": not out.get("clarification_needed") and not stopped, "stopped_by": stopped,
                                            "reason": "; ".join(dict.fromkeys(w for w in why if w)) or out.get("reason") or None,
                                            "better_question": out.get("reply") if out.get("clarification_needed") else None, "options": out.get("options") or []},
                  "headline": headline, "mechanism": " | ".join(mech), "evidence": evidence, "limits": list(dict.fromkeys(limits)), "reply": reply,
                  "committed": out.get("committed", False), "revision": out.get("revision"), "answer_run_id": answer_id,
                  "answer_run_note": "The id covers the question, the tools called, their results and the data used; the wording may differ between runs."}
        with self._c() as c:
            c.execute("INSERT OR REPLACE INTO ask_runs VALUES (?,?,?,?)", (answer_id, question, json.dumps(result, default=str), _now()))
        return result

    # ------------------------------------------------------------------------------------ decision log
    def set_decision_meta(self, workspace_id: str, step_id: str, company: Optional[str], owner: str, check_month: str, expected: Optional[dict] = None) -> dict:
        name, ent, err = self.resolve(company)
        if err:
            return {"error": err}
        with self.ctx.wdb() as conn:
            row = conn.execute("SELECT type, payload FROM step_cache WHERE step_id=?", (step_id,)).fetchone()
        if row is None:
            return {"error": f"step '{step_id}' not found"}
        dtype, payload = row["type"], json.loads(row["payload"])
        last = ent["monthly"]["Period"].max()
        horizon = (pd.Period(check_month, freq="M") - pd.Period(last, freq="M")).n
        if not 1 <= horizon <= 12:
            return {"error": f"check_month must be 1 to 12 months after the latest data ({last}); got {check_month}"}
        simulated = None
        if dtype in ME.MOVE_CATALOG:
            sim = self._run(ent, [{"type": dtype, "payload": payload}], horizon, False)
            if sim.get("accepted") is False:
                return {"error": "the simulation for this decision is rejected: " + str(sim.get("reason"))}
            simulated = {"path": sim["path"], "baseline_path": sim["baseline_path"], "confidence": sim["confidence"]}
            if expected is None:
                a, b = sim["path"][-1], sim["baseline_path"][-1]
                expected = {k: round(a[k] - b[k], 3) for k in ("GrossMargin_pct", "OperatingIncome_000s", "NRR_pct", "Revenue_000s")}
        if expected is None:
            return {"error": f"'{dtype}' is not a Meridian move, so expected_effect must be supplied"}
        label = (self.ctx.decision_library.get(dtype, {}).get("label") or (lambda p: dtype))(payload)
        with self._c() as c:
            c.execute("INSERT OR REPLACE INTO decision_meta VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL,NULL,NULL)",
                      (workspace_id, step_id, name, dtype, label, owner, check_month, last, json.dumps(expected), json.dumps(simulated), _now()))
        return {"workspace_id": workspace_id, "step_id": step_id, "decision": label, "owner": owner, "check_month": check_month, "baseline_period": last,
                "expected_effect": expected, "simulation_confidence": (simulated or {}).get("confidence")}

    def decision_log(self, company: Optional[str] = None) -> List[dict]:
        latest = {n: e["monthly"]["Period"].max() for n, e in self.entities.items()}
        with self._c() as c:
            rows = c.execute("SELECT * FROM decision_meta ORDER BY created_at").fetchall()
        out = []
        for r in rows:
            if company and r["company"] != company.upper():
                continue
            status = "compared" if r["compared_at"] else ("due" if latest.get(r["company"], "") >= r["check_month"] else "waiting")
            out.append({"workspace_id": r["workspace_id"], "step_id": r["step_id"], "company": r["company"], "decision": r["label"], "type": r["decision_type"],
                        "owner": r["owner"], "check_month": r["check_month"], "status": status, "expected_effect": json.loads(r["expected_json"]),
                        "actual": json.loads(r["actual_json"]) if r["actual_json"] else None, "gap": json.loads(r["gap_json"]) if r["gap_json"] else None})
        return out

    def compare(self, company: Optional[str] = None) -> dict:
        done, skipped = [], []
        with self._c() as c:
            rows = c.execute("SELECT * FROM decision_meta WHERE compared_at IS NULL").fetchall()
        for r in rows:
            if company and r["company"] != company.upper():
                continue
            ent = self.entities.get(r["company"])
            if ent is None:
                skipped.append({"step_id": r["step_id"], "why": "company data not loaded"})
                continue
            hit = ent["monthly"][ent["monthly"]["Period"] == r["check_month"]]
            if hit.empty:
                skipped.append({"step_id": r["step_id"], "why": f"no data for {r['check_month']} yet"})
                continue
            row = hit.iloc[0]
            actual = {"GrossMargin_pct": float(row["GrossMargin_pct"] * 100), "OperatingIncome_000s": float(row["OperatingIncome_000s"]),
                      "NRR_pct": float(row["NRR_pct"]), "Revenue_000s": float(row["Revenue_000s"])}
            sim = json.loads(r["simulated_json"]) if r["simulated_json"] else None
            expected, gap = json.loads(r["expected_json"]), {}
            base = next((p for p in sim["baseline_path"] if p["period"] == r["check_month"]), None) if sim else None
            if base:
                for k in actual:
                    realised, exp = actual[k] - base[k], expected.get(k)
                    gap[k] = {"expected_effect": exp, "realised_effect": round(realised, 3), "gap": None if exp is None else round(realised - exp, 3),
                              "baseline_forecast": base[k], "actual": round(actual[k], 3)}
            with self._c() as c:
                c.execute("UPDATE decision_meta SET actual_json=?, gap_json=?, compared_at=? WHERE workspace_id=? AND step_id=?",
                          (json.dumps(actual), json.dumps(gap), _now(), r["workspace_id"], r["step_id"]))
            try:
                self.ctx.record_observed(r["workspace_id"], r["label"], f"Observed in {r['check_month']}: " + ", ".join(f"{k}={v:.1f}" for k, v in actual.items()), None)
            except Exception:  # noqa: BLE001 - memory is best effort
                pass
            done.append({"step_id": r["step_id"], "decision": r["label"], "check_month": r["check_month"], "gap": gap})
        return {"compared": done, "skipped": skipped}

    def learning(self) -> dict:
        by_type: Dict[str, Dict[str, List[float]]] = {}
        for d in self.decision_log():
            if d["status"] != "compared" or not d["gap"]:
                continue
            for k, g in d["gap"].items():
                if g.get("gap") is not None and g.get("expected_effect") not in (None, 0):
                    by_type.setdefault(d["type"], {}).setdefault(k, []).append(g["realised_effect"] / g["expected_effect"])
        return {"by_decision_type": {t: {k: {"n": len(v), "mean_realised_over_expected": round(float(np.mean(v)), 3)} for k, v in ms.items()} for t, ms in by_type.items()},
                "reading": "A ratio below 1 means the effect arrived smaller than simulated; above 1, larger. Use it to adjust the move assumptions in MOVE_CATALOG, not as a forecast."}


def install(app, ctx: Context) -> MeridianRuntime:
    from fastapi import APIRouter, HTTPException
    from pydantic import BaseModel

    rt = MeridianRuntime(ctx)
    router = APIRouter(prefix="/cxo", tags=["meridian"])

    class IngestReq(BaseModel):
        rows: List[dict]
        pilot_run_id: Optional[str] = None
        data_hash: Optional[str] = None
        months: Optional[int] = None
        supplier_spend: Optional[List[dict]] = None
        consolidate_as: Optional[str] = None
        currency: Optional[str] = None
        units: Optional[dict] = None
        companies: Optional[List[str]] = None
        periods: Optional[List[str]] = None

    class PilotReq(BaseModel):
        pilot_url: str = __import__("os").environ.get("ANSIMUS_PILOT_URL", "http://localhost:8000")
        run_id: str
        consolidate_as: Optional[str] = None

    class BootReq(BaseModel):
        pilot_url: str = __import__("os").environ.get("ANSIMUS_PILOT_URL", "http://localhost:8000")
        months: int = 24
        consolidate_as: str = "Meridian Works Ltd"
        force: bool = False

    class ScenarioReq(BaseModel):
        company: Optional[str] = None
        horizon_months: int = 3
        moves: Any = []
        override_reason: Optional[str] = None

    class WsReq(BaseModel):
        name: Optional[str] = None
        company: Optional[str] = None

    class AskReq(BaseModel):
        question: str
        session_id: str = "default"

    class MetaReq(BaseModel):
        company: Optional[str] = None
        owner: str
        check_month: str
        expected_effect: Optional[dict] = None

    @router.post("/ingest")
    def ingest(req: IngestReq):
        d = req.model_dump(exclude_none=True)
        out = rt.ingest(d, d.pop("consolidate_as", None))
        if not out["ok"]:
            raise HTTPException(status_code=422, detail=out)
        return out

    @router.post("/ingest/from-pilot")
    def ingest_from_pilot(req: PilotReq):
        import httpx
        url = f"{req.pilot_url.rstrip('/')}/matching/runs/{req.run_id}/export/advisor"
        try:
            r = httpx.get(url, timeout=30)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=f"could not reach {url}: {e}")
        if r.status_code != 200:
            raise HTTPException(status_code=502, detail=f"Pilot answered {r.status_code}: {r.text[:300]}")
        out = rt.ingest(r.json(), req.consolidate_as)
        if not out["ok"]:
            raise HTTPException(status_code=422, detail=out)
        return out

    @router.post("/bootstrap")
    def bootstrap(req: Optional[BootReq] = None):
        req = req or BootReq()
        out = rt.bootstrap(req.pilot_url, req.months, req.consolidate_as, req.force)
        if not out.get("ok"):
            raise HTTPException(status_code=502, detail=out)
        return out

    @router.get("/series")
    def series(company: Optional[str] = None):
        out = rt.series(company)
        if "error" in out:
            raise HTTPException(status_code=409 if "No business data" in out["error"] else 422, detail=out["error"])
        return out

    @router.get("/baseline")
    def baseline(company: Optional[str] = None):
        out = rt.baseline(company)
        if "error" in out:
            raise HTTPException(status_code=409 if "No business data" in out["error"] else 422, detail=out["error"])
        return out

    @router.get("/decision-pack")
    def decision_pack(chair: str, company: Optional[str] = None, horizon_months: int = 6):
        if not 1 <= horizon_months <= 12:
            raise HTTPException(status_code=422, detail="horizon_months must be between 1 and 12")
        out = rt.decision_pack(chair, company, horizon_months)
        if "error" in out:
            raise HTTPException(status_code=409 if "No business data" in out["error"] else 422, detail=out["error"])
        return out

    @router.get("/companies")
    def companies():
        return rt.status()

    @router.get("/moves")
    def moves():
        return {"meridian_moves": ME.MOVE_CATALOG, "status": "lead times, ramps, people and costs are assumptions to agree with the team", "legacy_keys": ME.LEGACY_MOVE_KEYS}

    @router.post("/workspaces")
    def workspaces(req: WsReq):
        out = rt.create_workspace(req.name or "", req.company)
        if "error" in out:
            raise HTTPException(status_code=422, detail=out["error"])
        return out

    @router.post("/scenario")
    def scenario(req: ScenarioReq):
        return rt.scenario(req.company, req.moves, req.horizon_months, req.override_reason)  # a refusal is a normal answer, with its reason

    @router.get("/scenario/{run_id}")
    def get_scenario(run_id: str):
        out = rt.get_scenario(run_id)
        if out is None:
            raise HTTPException(status_code=404, detail=f"scenario run '{run_id}' not found")
        return out

    @router.post("/scenario/{run_id}/rerun")
    def rerun(run_id: str):
        out = rt.rerun(run_id)
        if "error" in out:
            raise HTTPException(status_code=404, detail=out["error"])
        return out

    @router.get("/drivers")
    def drivers(company: Optional[str] = None, metric: str = "GrossMargin_pct", months_back: int = 5, belief: Optional[str] = None):
        out = rt.drivers(company, metric, months_back, belief)
        if "error" in out:
            raise HTTPException(status_code=422, detail=out["error"])
        return out

    @router.post("/ask")
    def ask(req: AskReq):
        return rt.ask(req.question, req.session_id)

    @router.post("/decisions/{workspace_id}/{step_id}/meta")
    def decision_meta(workspace_id: str, step_id: str, req: MetaReq):
        out = rt.set_decision_meta(workspace_id, step_id, req.company, req.owner, req.check_month, req.expected_effect)
        if "error" in out:
            raise HTTPException(status_code=422, detail=out["error"])
        return out

    @router.get("/decisions/log")
    def decision_log(company: Optional[str] = None):
        return rt.decision_log(company)

    @router.post("/decisions/compare")
    def decisions_compare(company: Optional[str] = None):
        return rt.compare(company)

    @router.get("/decisions/learning")
    def decisions_learning():
        return rt.learning()

    app.include_router(router)
    return rt
