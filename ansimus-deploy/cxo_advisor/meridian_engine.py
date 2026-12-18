"""Scenario engine for Meridian-style (manufacturing) businesses.

How a scenario is produced
1. A BASELINE FORECAST: a ridge VAR on month-on-month changes (revenue, cost of revenue, S&M, headcount, NRR)
   projects the business forward with no change of plan. Residual bootstrapping gives a range.
2. MOVES: each move changes the advisor's engine inputs (cost of revenue, price, supplier terms, ...). Every
   move has a lead time and a ramp, so its effect arrives gradually. For each future month the stack of moves
   is replayed through the engines at that month's strength, so moves that touch the same line are netted.
3. The path is baseline + (engine result with moves - engine result without), month by month.

What it is not: a causal estimate. The engines are hand-built rules (several calibrated on B2B SaaS), used only
for the DIRECTION AND SIZE OF CHANGE against their own baseline, never for absolute values. Every response
carries the assumptions and a confidence level capped by how much history exists.
Pure numpy/pandas; the engine replay is injected, so this can be tested on its own.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

ENGINE_VERSION = "meridian-engine-1"
ASSUMPTIONS_VERSION = "2026-11-draft"
NPS_PER_LEAD_DAY = 0.5   # assumed NPS points lost per extra day of supplier lead time
DEFAULT_NPS = 35.0       # used only when no survey feed exists; flagged in the response
LEVELS = ["low", "medium", "high"]

# Everything here is a placeholder to agree with the leadership team (checklist item 28).
MOVE_CATALOG: Dict[str, dict] = {
    "change_cost_of_revenue": {"label": "Change cost of revenue", "engine": "operating", "scale": ["percent"], "lead_months": 1, "ramp_months": 2,
        "defaults": {"percent": -2.0}, "owner": "Operations Director", "people": "Plant manager and purchasing lead, about 2 hours a week",
        "process": "Monthly review of cost of revenue against standard cost", "technology": "Cost variance report from AnsimusAi.data",
        "cost_note": "No spend assumed; the improvement effort itself is not priced", "gives_up": "Management attention; risk of quality trade-offs if cuts are made carelessly"},
    "switch_supplier": {"label": "Switch supplier", "engine": "operating", "scale": ["price_saving_pct", "lead_time_days_delta"], "lead_months": 2, "ramp_months": 2,
        "defaults": {"share_of_cost_pct": 34.0, "price_saving_pct": 6.0, "lead_time_days_delta": 10.0}, "owner": "Purchasing lead",
        "people": "Purchasing lead and a quality engineer to qualify the supplier", "process": "Supplier qualification, trial order, then volume transfer",
        "technology": "Supplier register with on-time and lead-time history", "cost_note": "Qualification and trial costs not included",
        "gives_up": f"Longer lead times can reach customer delivery dates and sentiment (modelled at {NPS_PER_LEAD_DAY} NPS points per extra day, an assumption)"},
    "raise_price": {"label": "Raise price", "engine": "operating", "scale": ["percent"], "lead_months": 1, "ramp_months": 1,
        "defaults": {"percent": 3.0, "elasticity": 0.5}, "owner": "Commercial Director", "people": "Sales team briefing plus key-account conversations",
        "process": "Price-list change with customer notice period", "technology": "Price list and quote tooling", "cost_note": "No cost assumed",
        "gives_up": "Volume: elasticity is the share of the price rise lost as volume (an assumption), and higher prices add to churn pressure in the retention engine"},
    "improve_plant_yield": {"label": "Improve plant yield (cut scrap)", "engine": "operating", "scale": ["percent"], "lead_months": 2, "ramp_months": 3,
        "defaults": {"percent": 1.5}, "owner": "Operations Director", "people": "Production supervisors and a process engineer",
        "process": "Scrap root-cause review and first-pass-yield targets per line", "technology": "Scrap and rework capture at the line (not in the data today)",
        "cost_note": "Engineering time not priced", "gives_up": "Line downtime during trials"},
    "cut_overheads": {"label": "Cut operating expenses", "engine": "operating", "scale": ["percent"], "lead_months": 1, "ramp_months": 2,
        "defaults": {"percent": 3.0}, "owner": "Finance Director", "people": "Finance Director and department heads", "process": "Line-by-line overhead review",
        "technology": "None", "cost_note": "Severance or contract exit costs not included", "gives_up": "Capacity for growth and support functions"},
    "improve_delivery_reliability": {"label": "Improve on-time delivery", "engine": "persistence", "scale": ["nps_delta"], "lead_months": 3, "ramp_months": 3,
        "defaults": {"nps_delta": 6.0}, "owner": "Operations Director", "people": "Logistics lead and customer service",
        "process": "Weekly late-order review and customer updates", "technology": "Dispatch tracking", "cost_note": "Possible expediting cost not included",
        "gives_up": "Inventory buffer carrying cost"},
}
LEGACY_MOVE_KEYS = {"cost_of_revenue_change_pct": ("change_cost_of_revenue", "percent"), "price_change_pct": ("raise_price", "percent"),
                    "scrap_reduction_pct": ("improve_plant_yield", "percent"), "overhead_change_pct": ("cut_overheads", "percent")}


def _need(b: dict, key: str, move: str) -> float:
    v = b.get(key)
    if v is None:
        raise ValueError(f"'{move}' needs a Meridian baseline (missing {key}); create the workspace with POST /cxo/workspaces")
    return float(v)


def build_decisions() -> Dict[str, dict]:
    """Entries for DECISION_LIBRARY. ``side_effects`` apply to a second engine (the library originally allowed one)."""
    return {
        "change_cost_of_revenue": {"engine": "operating",
            "apply": lambda b, percent=-2.0: {**b, "cost_of_revenue": _need(b, "cost_of_revenue", "change_cost_of_revenue") * (1 + percent / 100)},
            "label": lambda p: f"Change cost of revenue by {p.get('percent', -2.0)}%"},
        "switch_supplier": {"engine": "operating",
            "apply": lambda b, share_of_cost_pct=34.0, price_saving_pct=6.0, lead_time_days_delta=10.0: {
                **b, "cost_of_revenue": _need(b, "cost_of_revenue", "switch_supplier") * (1 - share_of_cost_pct / 100 * price_saving_pct / 100)},
            "side_effects": [{"engine": "persistence", "apply": lambda b, lead_time_days_delta=10.0: {
                **b, "customer_score": max(-100.0, b.get("customer_score", DEFAULT_NPS) - NPS_PER_LEAD_DAY * lead_time_days_delta)}}],
            "label": lambda p: (f"Switch supplier covering {p.get('share_of_cost_pct', 34.0)}% of cost: {p.get('price_saving_pct', 6.0)}% cheaper, "
                                f"{p.get('lead_time_days_delta', 10.0):+g} days lead time")},
        "raise_price": {"engine": "operating",
            "apply": lambda b, percent=3.0, elasticity=0.5: {**b,
                "total_revenue": _need(b, "total_revenue", "raise_price") * (1 + percent / 100) * (1 - elasticity * percent / 100),
                "cost_of_revenue": _need(b, "cost_of_revenue", "raise_price") * (1 - elasticity * percent / 100)},
            "side_effects": [{"engine": "persistence", "apply": lambda b, percent=3.0: {**b, "price_change": min(0.2, b.get("price_change", 0.03) + percent / 100)}}],
            "label": lambda p: f"Raise price by {p.get('percent', 3.0)}% (elasticity {p.get('elasticity', 0.5)})"},
        "improve_plant_yield": {"engine": "operating",
            "apply": lambda b, percent=1.5: {**b, "cost_of_revenue": _need(b, "cost_of_revenue", "improve_plant_yield") * (1 - percent / 100)},
            "label": lambda p: f"Cut scrap: cost of revenue {p.get('percent', 1.5)}% lower"},
        "cut_overheads": {"engine": "operating",
            "apply": lambda b, percent=3.0: {**b, "operating_expenses": _need(b, "operating_expenses", "cut_overheads") * (1 - percent / 100)},
            "label": lambda p: f"Cut operating expenses by {p.get('percent', 3.0)}%"},
        "improve_delivery_reliability": {"engine": "persistence",
            "apply": lambda b, nps_delta=6.0: {**b, "customer_score": min(100.0, b.get("customer_score", DEFAULT_NPS) + nps_delta)},
            "label": lambda p: f"Improve on-time delivery (NPS +{p.get('nps_delta', 6.0)})"},
    }


def ramp(lead: float, ramp_months: float, h: int) -> float:
    """0 until the lead time has passed, then rises linearly to 1 over ``ramp_months``."""
    return 0.0 if h <= lead else float(min(1.0, (h - lead) / max(ramp_months, 1e-9)))


def normalize_moves(moves: Any) -> Tuple[List[Tuple[str, dict]], List[str]]:
    """Accepts [{'type','payload'}] or the flat {'cost_of_revenue_change_pct': -1.6} form."""
    notes: List[str] = []
    out: List[Tuple[str, dict]] = []
    if isinstance(moves, dict):
        for key, val in moves.items():
            if key in LEGACY_MOVE_KEYS:
                mtype, field = LEGACY_MOVE_KEYS[key]
                if val not in (0, None):
                    out.append((mtype, {field: float(val)}))
            else:
                notes.append(f"ignored unknown move key '{key}'")
    else:
        for m in moves or []:
            out.append((m.get("type"), dict(m.get("payload") or {})))
    return out, notes


def scaled_payload(mtype: str, payload: dict, r: float) -> dict:
    cat = MOVE_CATALOG.get(mtype)
    full = {**(cat["defaults"] if cat else {}), **payload}
    if not cat:
        return full
    return {k: (v * r if k in cat["scale"] and isinstance(v, (int, float)) else v) for k, v in full.items()}


def baseline_engine_inputs(monthly: pd.DataFrame, supplier: Optional[pd.DataFrame] = None) -> dict:
    """Engine inputs from the company's own last three months, annualised, in rupees."""
    m = monthly.sort_values("Period").tail(3)
    ann = lambda col: float(m[col].mean() * 12 * 1000)  # noqa: E731  (000s per month -> INR per year)
    rev, cogs = ann("Revenue_000s"), ann("CostOfRevenue_000s")
    opex = ann("RD_000s") + ann("SM_000s") + ann("GA_000s")
    allm = monthly.sort_values("Period")
    growth = float(np.clip(allm["Revenue_000s"].pct_change().tail(6).mean() * 12, -0.5, 3.0)) if len(allm) > 2 else 0.0
    nps = float(allm["NPS"].dropna().iloc[-1]) if "NPS" in allm and allm["NPS"].notna().any() else DEFAULT_NPS
    price_change, flags = 0.03, []
    if "Avg_Price_Index" in allm and allm["Avg_Price_Index"].notna().sum() >= 2:
        s = allm["Avg_Price_Index"].dropna()
        price_change = float(np.clip(s.iloc[-1] / s.iloc[max(0, len(s) - 12)] - 1, 0, 0.2))
    else:
        flags.append("no price feed: price_change left at the engine default 0.03")
    if "NPS" not in allm or allm["NPS"].isna().all():
        flags.append(f"no survey feed: customer_score left at the default {DEFAULT_NPS}")
    flags.append("persistence engine coefficients are calibrated on B2B SaaS; used for direction and size of change only")
    return {"engine_inputs": {"operating": {"total_revenue": rev, "cost_of_revenue": cogs, "operating_expenses": opex, "growth_rate": growth,
                                            "headcount": int(m["Headcount"].iloc[-1])},
                              "persistence": {"customer_score": float(np.clip(nps, -100, 100)), "price_change": price_change, "existing_revenue": rev}},
            "meta": {"basis": "last three months, annualised", "periods": [str(p) for p in m["Period"]], "flags": flags}}


class RidgeVAR:
    """Small VAR with a ridge penalty, for very short series. Works on standardised changes."""

    def __init__(self, lags: int = 1, alpha: float = 1.0):
        self.p, self.alpha = lags, alpha

    def fit(self, X: np.ndarray) -> "RidgeVAR":
        self.mu, self.sd = X.mean(0), X.std(0) + 1e-9
        Z = (X - self.mu) / self.sd
        T = len(Z)
        Phi = np.hstack([Z[self.p - k:T - k] for k in range(1, self.p + 1)])
        Y = Z[self.p:]
        self.B = np.linalg.solve(Phi.T @ Phi + self.alpha * np.eye(Phi.shape[1]), Phi.T @ Y)
        self.resid, self.Z = Y - Phi @ self.B, Z
        return self

    def _next(self, hist: list) -> np.ndarray:
        return np.concatenate([hist[-k] for k in range(1, self.p + 1)]) @ self.B

    def forecast(self, H: int, shocks: Optional[np.ndarray] = None) -> np.ndarray:
        hist, out = list(self.Z[-self.p:]), []
        for h in range(H):
            z = self._next(hist) + (shocks[h] if shocks is not None else 0.0)
            hist.append(z)
            out.append(z)
        return np.array(out) * self.sd + self.mu


def _changes(monthly: pd.DataFrame) -> np.ndarray:
    g = lambda c: np.diff(np.log(np.maximum(monthly[c].astype(float).values, 1e-9)))  # noqa: E731
    return np.column_stack([g("Revenue_000s"), g("CostOfRevenue_000s"), g("SM_000s"), g("Headcount"), np.diff(monthly["NRR_pct"].astype(float).values)])


def _levels(last: np.ndarray, diffs: np.ndarray) -> np.ndarray:
    """diffs (..., H, 5) -> levels: log-changes cumulate multiplicatively, NRR additively."""
    out = np.empty_like(diffs)
    out[..., :4] = last[:4] * np.exp(np.cumsum(diffs[..., :4], axis=-2))
    out[..., 4] = last[4] + np.cumsum(diffs[..., 4], axis=-1)
    return out


def baseline_forecast(monthly: pd.DataFrame, horizon: int, seed: int, n_sims: int = 300) -> dict:
    m = monthly.sort_values("Period").reset_index(drop=True)
    X = _changes(m)
    if len(X) < 6:
        raise ValueError(f"need at least 7 months of history to forecast, have {len(m)}")
    p = 1 if len(X) < 14 else 2
    model = RidgeVAR(lags=p, alpha=0.5 * len(X)).fit(X)
    last = m[["Revenue_000s", "CostOfRevenue_000s", "SM_000s", "Headcount", "NRR_pct"]].astype(float).iloc[-1].values
    central = _levels(last, model.forecast(horizon))
    rng = np.random.default_rng(seed)
    sims = np.array([_levels(last, model.forecast(horizon, shocks=model.resid[rng.integers(0, len(model.resid), horizon)] * model.sd)) for _ in range(n_sims)])
    tail = m.tail(3)
    return {"central": central, "sims": sims, "lags": p, "n_obs": len(m),
            "ratios": {"rd": float((tail["RD_000s"] / tail["Revenue_000s"]).mean()), "ga": float((tail["GA_000s"] / tail["Revenue_000s"]).mean())}}


def backtest(monthly: pd.DataFrame, hold: int = 3) -> dict:
    """Fit on all but the last ``hold`` months; compare the forecast with what happened, against 'nothing changes'."""
    m = monthly.sort_values("Period").reset_index(drop=True)
    if len(m) < 9:
        return {"passed": None, "reason": f"only {len(m)} months; need 9 to hold out {hold}", "detail": {}}
    train, test = m.iloc[:-hold], m.iloc[-hold:]
    f = baseline_forecast(train, hold, seed=0, n_sims=1)["central"]
    truth = {"Revenue_000s": test["Revenue_000s"].values, "NRR_pct": test["NRR_pct"].values, "GrossMargin_pct": (1 - test["CostOfRevenue_000s"] / test["Revenue_000s"]).values * 100}
    model = {"Revenue_000s": f[:, 0], "NRR_pct": f[:, 4], "GrossMargin_pct": (1 - f[:, 1] / f[:, 0]) * 100}
    lt = train.iloc[-1]
    naive = {"Revenue_000s": np.full(hold, lt["Revenue_000s"]), "NRR_pct": np.full(hold, lt["NRR_pct"]),
             "GrossMargin_pct": np.full(hold, (1 - lt["CostOfRevenue_000s"] / lt["Revenue_000s"]) * 100)}
    detail = {}
    for k in truth:
        a, b = float(np.mean(np.abs(model[k] - truth[k]))), float(np.mean(np.abs(naive[k] - truth[k])))
        detail[k] = {"model_mae": round(a, 3), "naive_mae": round(b, 3), "beats_naive": a < b}
    wins = sum(v["beats_naive"] for v in detail.values())
    return {"passed": wins >= 2, "holdout_months": hold, "wins": wins, "of": len(detail), "detail": detail}


def assess_confidence(n_obs: int, bt: dict, rel_width: float, guardrail_warnings: List[str]) -> Tuple[str, List[str]]:
    idx = 0 if n_obs < 18 else 1 if n_obs < 36 else 2
    reasons = [f"{n_obs} months of history caps confidence at '{LEVELS[idx]}'"]
    if bt["passed"] is None:
        idx = 0
        reasons.append("forecast could not be backtested: " + bt.get("reason", ""))
    elif not bt["passed"]:
        idx = 0
        reasons.append(f"forecast beat 'nothing changes' on only {bt['wins']} of {bt['of']} held-out measures")
    if rel_width > 0.5:
        idx = max(0, idx - 1)
        reasons.append(f"operating-income range is {rel_width:.0%} of its central value")
    if guardrail_warnings:
        idx = max(0, idx - 1)
        reasons.append("inputs triggered guardrail warnings")
    return LEVELS[idx], reasons


def next_months(last: str, h: int) -> List[str]:
    p = pd.Period(last, freq="M")
    return [str(p + i) for i in range(1, h + 1)]


def _hash(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


Replay = Callable[[List[Tuple[str, str, dict]]], dict]


def run_scenario(replay: Replay, monthly: pd.DataFrame, supplier: Optional[pd.DataFrame], moves: Any, horizon: int = 3,
                 data_hash: str = "", n_sims: int = 300, force: bool = False) -> dict:
    steps_in, notes = normalize_moves(moves)
    for mtype, _ in steps_in:
        if mtype not in MOVE_CATALOG:
            return {"accepted": False, "reason": f"unknown move '{mtype}'", "valid_moves": list(MOVE_CATALOG)}
    if not 1 <= horizon <= 12:
        return {"accepted": False, "reason": "horizon_months must be between 1 and 12"}
    input_hash = _hash({"data": data_hash, "horizon": horizon, "moves": steps_in, "engine": ENGINE_VERSION,
                        "assumptions": ASSUMPTIONS_VERSION, "sims": n_sims, "force": force})
    seed = int(input_hash[:8], 16)
    m = monthly.sort_values("Period").reset_index(drop=True)
    base_step = ("baseline", "baseline", baseline_engine_inputs(m, supplier))
    zero = replay([base_step])
    full = replay([base_step] + [(f"m{i}", t, scaled_payload(t, p, 1.0)) for i, (t, p) in enumerate(steps_in)])
    rejected = [(e, r) for e, r in full["engine_results"].items() if r.get("method") == "rejected_by_guardrail"]
    if rejected:
        return {"accepted": False, "reason": "; ".join(w for _, r in rejected for w in r.get("warnings", [])),
                "forceable": all(r.get("forceable", True) for _, r in rejected), "assumptions": [], "input_hash": input_hash}
    warnings = sorted({w for r in full["engine_results"].values() for w in r.get("warnings", [])})
    ignored = [c for c in full["changelog"] if "ignored invalid" in c or "failed to apply" in c or "skipped" in c]

    fc = baseline_forecast(m, horizon, seed, n_sims)
    ei0 = zero["engine_inputs"]
    cogs_ratio0 = ei0["operating"]["cost_of_revenue"] / ei0["operating"]["total_revenue"]
    labels = next_months(str(m["Period"].iloc[-1]), horizon)

    def lines(c, dRev, dCogs, dOpex, dNrr):
        rev, cogs, sm, nrr = c[..., 0] + dRev, c[..., 1] + dCogs, c[..., 2], c[..., 4] + dNrr
        rd, ga = fc["ratios"]["rd"] * c[..., 0], fc["ratios"]["ga"] * c[..., 0]
        return {"Revenue_000s": rev, "CostOfRevenue_000s": cogs, "GrossMargin_pct": (1 - cogs / rev) * 100,
                "OperatingIncome_000s": rev - cogs - rd - sm - ga + dOpex, "NRR_pct": nrr}

    path, base_path, bands = [], [], []
    for h in range(1, horizon + 1):
        active = []
        for i, (t, p) in enumerate(steps_in):
            r = ramp(MOVE_CATALOG[t]["lead_months"], MOVE_CATALOG[t]["ramp_months"], h)
            if r > 0:
                active.append((f"m{i}", t, scaled_payload(t, p, r)))
        res = replay([base_step] + active) if active else zero
        eih = res["engine_inputs"]
        dRev = (eih["operating"]["total_revenue"] - ei0["operating"]["total_revenue"]) / 12 / 1000
        dCogs = (eih["operating"]["cost_of_revenue"] - ei0["operating"]["cost_of_revenue"]) / 12 / 1000
        dOpex = -(eih["operating"].get("operating_expenses", 0) - ei0["operating"].get("operating_expenses", 0)) / 12 / 1000
        pn, pz = res["metrics"].get("persistence", {}), zero["metrics"].get("persistence", {})
        dRet = (pn.get("retained_revenue", 0) - pz.get("retained_revenue", 0)) / 12 / 1000 if pn and pz else 0.0
        dNrr = (pn.get("net_revenue_retained_pct", 0) - pz.get("net_revenue_retained_pct", 0)) * 100 if pn and pz else 0.0
        dRevT, dCogsT = dRev + dRet, dCogs + cogs_ratio0 * dRet
        c = fc["central"][h - 1]
        scen, base = lines(c, dRevT, dCogsT, dOpex, dNrr), lines(c, 0.0, 0.0, 0.0, 0.0)
        sim_lines = lines(fc["sims"][:, h - 1, :], dRevT, dCogsT, dOpex, dNrr)
        pt = lambda d: {k: round(float(v), 3) for k, v in d.items()}  # noqa: E731
        path.append({"period": labels[h - 1], **pt(scen)})
        base_path.append({"period": labels[h - 1], **pt(base)})
        bands.append({"period": labels[h - 1], **{k: [round(float(scen[k] + np.percentile(sim_lines[k], 10) - np.percentile(sim_lines[k], 50)), 3),
                                                      round(float(scen[k] + np.percentile(sim_lines[k], 90) - np.percentile(sim_lines[k], 50)), 3)]
                                                  for k in ("GrossMargin_pct", "OperatingIncome_000s", "NRR_pct", "Revenue_000s")}})
    final, oi = bands[-1], path[-1]["OperatingIncome_000s"]
    width = (final["OperatingIncome_000s"][1] - final["OperatingIncome_000s"][0]) / max(abs(oi), 1e-9)
    bt = backtest(m)
    confidence, why = assess_confidence(len(m), bt, width, warnings)
    assumptions = [f"Baseline: last three months annualised ({', '.join(base_step[2]['meta']['periods'])}).", *base_step[2]["meta"]["flags"],
                   "Each move takes effect after its lead time and ramps in linearly; the stack is replayed each month so overlaps are netted.",
                   f"Supplier lead time costs {NPS_PER_LEAD_DAY} NPS points per extra day (assumption).",
                   "Engine rules give direction and size of change against their own baseline; absolute engine values are not used.",
                   "The range reflects baseline forecast uncertainty only; the size of each move's effect is treated as known.", *notes]
    return {"accepted": True, "reason": None, "horizon_months": horizon, "input_hash": input_hash, "path": path, "baseline_path": base_path, "bands": bands,
            "range": {k: final[k] for k in ("GrossMargin_pct", "OperatingIncome_000s", "NRR_pct")}, "confidence": confidence, "confidence_reasons": why,
            "placebo_passed": bt["passed"],
            "placebo_note": "A backtest against a 'nothing changes' forecast stands in for the placebo refutation, which needs DoWhy and a causal treatment series.",
            "backtest": bt, "warnings": warnings + ignored,
            "moves": [{"type": t, "payload": {**MOVE_CATALOG[t]["defaults"], **p},
                       **{k: MOVE_CATALOG[t][k] for k in ("label", "owner", "people", "process", "technology", "cost_note", "gives_up", "lead_months", "ramp_months")}}
                      for t, p in steps_in],
            "cascade": {"commercial": None, "retention": round(path[-1]["NRR_pct"] - base_path[-1]["NRR_pct"], 3),
                        "operating": round(path[-1]["OperatingIncome_000s"] - base_path[-1]["OperatingIncome_000s"], 3), "valuation": None},
            "cascade_note": "Commercial and valuation engines are not calibrated for Meridian and are left out.", "assumptions": assumptions}


BELIEFS = {"price_rise_should_restore_margin": "The price rise should be restoring margin",
           "suppliers_are_the_cause": "Supplier prices are the cause of the margin fall",
           "plant_is_the_cause": "The plant (yield, scrap, downtime) is the cause of the margin fall",
           "rising_customer_count_means_happy_customers": "A rising customer count means customers are happy"}


def drivers(monthly: pd.DataFrame, supplier: Optional[pd.DataFrame] = None, metric: str = "GrossMargin_pct", months_back: int = 5, belief: Optional[str] = None) -> dict:
    """Exact additive split of a margin change over a window, plus a check of one stated belief against the data."""
    if metric not in ("GrossMargin_pct", "OpMargin_pct"):
        return {"error": f"drivers are supported for GrossMargin_pct and OpMargin_pct, not '{metric}'"}
    m = monthly.sort_values("Period").reset_index(drop=True)
    months_back = max(1, min(months_back, len(m) - 1))
    a, b = m.iloc[-1 - months_back], m.iloc[-1]
    change = float(b[metric] - a[metric]) * 100
    ratio = lambda row, v: float(row[v] / row["Revenue_000s"])  # noqa: E731
    drivers_: List[dict] = []
    reconciles, basis, cat_rows = None, "cost of revenue only", None
    if supplier is not None and len(supplier):
        sp = supplier.groupby(["Period", "Category"])["Amount_000s"].sum().unstack(fill_value=0)
        if a["Period"] in sp.index and b["Period"] in sp.index:
            cat_rows = sp
    if cat_rows is not None:
        basis = "supplier spend by category"
        reconciles = bool(abs(cat_rows.loc[b["Period"]].sum() - b["CostOfRevenue_000s"]) / b["CostOfRevenue_000s"] < 0.01)
        for cat in cat_rows.columns:
            d = -(cat_rows.loc[b["Period"], cat] / b["Revenue_000s"] - cat_rows.loc[a["Period"], cat] / a["Revenue_000s"]) * 100
            drivers_.append({"driver": cat, "kind": "cost of revenue", "contribution_pts": round(float(d), 2)})
    else:
        drivers_.append({"driver": "Cost of revenue", "kind": "cost of revenue", "contribution_pts": round(-(ratio(b, "CostOfRevenue_000s") - ratio(a, "CostOfRevenue_000s")) * 100, 2)})
    if metric == "OpMargin_pct":
        for col, name in (("RD_000s", "R&D"), ("SM_000s", "Sales & marketing"), ("GA_000s", "Admin (G&A)")):
            drivers_.append({"driver": name, "kind": "operating expense", "contribution_pts": round(-(ratio(b, col) - ratio(a, col)) * 100, 2)})
    drivers_.sort(key=lambda d: abs(d["contribution_pts"]), reverse=True)
    total = sum(d["contribution_pts"] for d in drivers_)
    for d in drivers_:
        d["share_of_change"] = round(d["contribution_pts"] / total, 3) if abs(total) > 1e-9 else None
    price = float(b["Avg_Price_Index"] / a["Avg_Price_Index"] - 1) if "Avg_Price_Index" in m and m["Avg_Price_Index"].notna().all() else None
    d0, d1 = float(a[metric]) * 100, float(b[metric]) * 100
    top = drivers_[0]
    says = (f"{'Gross' if metric == 'GrossMargin_pct' else 'Operating'} margin moved {change:+.1f} pts between {a['Period']} and {b['Period']} ({d0:.1f}% to {d1:.1f}%). "
            f"The largest driver is {top['driver']} at {top['contribution_pts']:+.1f} pts" + (f". Prices moved {price * 100:+.1f}% over the same months." if price is not None else "."))
    out = {"metric": metric, "from": a["Period"], "to": b["Period"], "from_value": round(d0, 2), "to_value": round(d1, 2), "change_pts": round(change, 2),
           "drivers": drivers_, "basis": basis, "reconciles_to_ledger": reconciles, "price_change_pct": None if price is None else round(price * 100, 2), "data_says": says,
           "limits": ["The split is exact arithmetic on the data, not a causal estimate.", "Spend by category cannot separate price from quantity: there is no volume data."]}
    if belief:
        out["belief"] = test_belief(belief, a, b, m, drivers_, change, price, supplier)
    return out


def test_belief(key: str, a, b, m: pd.DataFrame, drivers_: List[dict], change: float, price: Optional[float], supplier) -> dict:
    text = BELIEFS.get(key)
    if text is None:
        return {"belief": key, "supported": None, "reason": f"unknown belief; choose from {list(BELIEFS)}"}
    if key == "price_rise_should_restore_margin":
        if price is None:
            return {"belief": text, "supported": None, "reason": "no price data, so the claim cannot be tested"}
        gain = (1 - a["CostOfRevenue_000s"] / (a["Revenue_000s"] * (1 + price)) - a["GrossMargin_pct"]) * 100
        ok = change > 0
        return {"belief": text, "supported": ok, "reason": f"Prices rose {price * 100:+.1f}%, worth about {gain:+.1f} pts of margin if costs had stayed put, yet gross margin moved {change:+.1f} pts. "
                + ("Margin did recover." if ok else "Cost increases outweighed the price effect, so the price rise alone is not restoring margin.")}
    if key == "suppliers_are_the_cause":
        if supplier is None or not len(supplier):
            return {"belief": text, "supported": None, "reason": "no supplier spend data"}
        rise = [d for d in drivers_ if d["contribution_pts"] < 0]
        if not rise:
            return {"belief": text, "supported": False, "reason": "no cost category took margin over this window"}
        share = rise[0]["contribution_pts"] / sum(d["contribution_pts"] for d in rise)
        return {"belief": text, "supported": share >= 0.5, "reason": f"{rise[0]['driver']} accounts for {share:.0%} of the margin taken by rising cost lines ({rise[0]['contribution_pts']:+.1f} pts). "
                "Spend data cannot say whether that is price or usage, so confirm with purchase prices before acting."}
    if key == "plant_is_the_cause":
        return {"belief": text, "supported": None, "reason": "there is no scrap, yield or downtime data, so the plant cannot be separated from suppliers"}
    parts = {"customers": float(b["Customers"] - a["Customers"]), "NRR_pts": float(b["NRR_pct"] - a["NRR_pct"])}
    if "NPS" in m and m["NPS"].notna().all():
        parts["NPS_pts"] = float(b["NPS"] - a["NPS"])
    worse = [k for k in ("NRR_pts", "NPS_pts") if k in parts and parts[k] < 0]
    ok = parts["customers"] > 0 and not worse
    return {"belief": text, "supported": ok if parts["customers"] > 0 else None,
            "reason": f"Customers moved {parts['customers']:+.0f} while " + ", ".join(f"{k.replace('_pts', '')} moved {parts[k]:+.1f}" for k in parts if k != "customers")
            + (". Satisfaction signals are falling, so growth in count is not evidence of happy customers." if worse else ".")}
