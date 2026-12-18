"""Runs the REAL engine/guardrail/replay code from the patched main.py without FastAPI or pydantic,
by extracting those definitions with ast. Only `run_engine` is replaced by a thin wrapper (the real one
validates with pydantic, which is not installable in this sandbox)."""
import ast, hashlib, inspect, json, sys, typing
from typing import Any, Dict, List, Optional, Tuple
import pathlib
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import meridian_engine

SRC = open(ROOT / "main.py", encoding="utf-8").read()
TREE = ast.parse(SRC)
WANT_FUNCS = {"_run_commercial", "_run_persistence", "_run_operating", "_run_macro", "check_guardrails", "guardrails_forceable", "_replay_core"}
WANT_ASSIGN = {"GUARDRAIL_RULES", "ENGINE_ORDER", "DECISION_LIBRARY"}
WANT_CLASS = {"CrossEngineStateGraph"}

import numpy as np, math
ns: Dict[str, Any] = {"np": np, "math": math, "inspect": inspect, "json": json, "hashlib": hashlib, "meridian_engine": meridian_engine,
                      "List": List, "Dict": Dict, "Tuple": Tuple, "Optional": Optional, "Any": Any}
for node in TREE.body:
    keep = ((isinstance(node, ast.FunctionDef) and node.name in WANT_FUNCS) or
            (isinstance(node, ast.ClassDef) and node.name in WANT_CLASS) or
            (isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in WANT_ASSIGN for t in node.targets)) or
            (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id in WANT_ASSIGN))
    if keep:
        exec(compile(ast.Module([node], []), "main.py", "exec"), ns)
        if isinstance(node, ast.Assign) and node.targets[0].id == "ENGINE_ORDER":
            ns["DECISION_LIBRARY"].update(meridian_engine.build_decisions())   # same order main.py uses

RUNNERS = {"commercial": ns["_run_commercial"], "persistence": ns["_run_persistence"], "operating": ns["_run_operating"], "macro": ns["_run_macro"]}

def run_engine(engine: str, raw: dict, force: bool = False) -> dict:
    """Thin stand-in for main.run_engine: same guardrails and runners, minimal range validation."""
    if engine not in RUNNERS:
        return {"error": f"Unknown engine '{engine}'"}
    inp = {k: v for k, v in raw.items() if v is not None}
    if engine == "persistence" and (inp.get("price_change", 0) > 0.20 or not -100 <= inp.get("customer_score", 0) <= 100):
        return {"error": "validation", "method": "rejected_by_validation"}
    ok, warnings = ns["check_guardrails"](inp, force=force)
    if not ok:
        return {"method": "rejected_by_guardrail", "warnings": warnings, "forceable": ns["guardrails_forceable"](inp),
                "explanation": "Inputs failed guardrails: " + "; ".join(warnings)}
    out = RUNNERS[engine](inp)
    out["warnings"] = warnings
    return out

ns["run_engine"] = run_engine
replay_core = ns["_replay_core"]
DECISION_LIBRARY = ns["DECISION_LIBRARY"]
