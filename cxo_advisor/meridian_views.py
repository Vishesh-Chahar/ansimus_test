"""Read-only views of ingested business data, shaped for the UI.

Conventions (all values are plain JSON; missing is null, never NaN):
  * money columns end in ``_000s`` (thousands of rupees), as in the pilot export
  * every ``*_pct`` column here is in PERCENT (38.8 means 38.8%), matching the scenario endpoint
    (the advisor's internal frame stores margins as fractions; this module converts once, here)
Pure pandas / numpy, no FastAPI, so it can be tested on its own.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

RAW = ["Revenue_000s", "CostOfRevenue_000s", "GrossProfit_000s", "RD_000s", "SM_000s", "GA_000s", "OperatingIncome_000s",
       "NetIncome_000s", "OCF_000s", "FCF_000s", "NRR_pct", "Customers", "Headcount"]
OPTIONAL = ["NPS", "Avg_Price_Index", "List_Price_Change_pct", "Cash_Tied_000s", "Capex_000s"]

DEFINITIONS = {
    "percent": "Every *_pct field is in percent.",
    "GrossMargin_pct": "GrossProfit_000s / Revenue_000s * 100",
    "OpMargin_pct": "OperatingIncome_000s / Revenue_000s * 100",
    "FCF_Margin_pct": "FCF_000s / Revenue_000s * 100 (null when FCF is missing)",
    "CostShare_pct": "CostOfRevenue_000s / Revenue_000s * 100",
    "YoY_Rev_Growth": "Revenue against the same month a year earlier, in percent (null for the first 12 months)",
    "MoM_Rev_Growth": "Revenue against the previous month, in percent",
    "RevPerEmployee": "Revenue_000s / Headcount (thousands of rupees per person per month)",
    "Total_OpEx": "RD_000s + SM_000s + GA_000s",
    "SM_Efficiency": "Change in revenue since the previous month divided by SM_000s",
    "Rule_of_40": "YoY_Rev_Growth + OpMargin_pct (null while YoY is not available)",
}


def _j(v: Any, nd: int = 4) -> Any:
    """numpy / NaN safe JSON scalar."""
    if v is None:
        return None
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (float, np.floating)):
        return None if (math.isnan(v) or math.isinf(v)) else round(float(v), nd)
    if isinstance(v, (pd.Timestamp,)):
        return str(v)
    return v


def _ratio(a: pd.Series, b: pd.Series) -> pd.Series:
    return (a / b.replace(0, np.nan)) * 100.0


def history_frame(monthly: pd.DataFrame) -> pd.DataFrame:
    """One company's monthly frame -> raw columns + derived columns in the UI's convention."""
    m = monthly.sort_values("Period").reset_index(drop=True)
    cols = [c for c in RAW + OPTIONAL if c in m.columns]
    df = m[["Period"] + cols].copy()
    for c in cols:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    rev = df["Revenue_000s"]
    df["GrossMargin_pct"] = _ratio(df["GrossProfit_000s"], rev)
    df["OpMargin_pct"] = _ratio(df["OperatingIncome_000s"], rev)
    df["FCF_Margin_pct"] = _ratio(df["FCF_000s"], rev)
    df["CostShare_pct"] = _ratio(df["CostOfRevenue_000s"], rev)
    df["RD_pct_Rev"] = _ratio(df["RD_000s"], rev)
    df["SM_pct_Rev"] = _ratio(df["SM_000s"], rev)
    df["GA_pct_Rev"] = _ratio(df["GA_000s"], rev)
    df["MoM_Rev_Growth"] = rev.pct_change(1, fill_method=None) * 100.0
    df["YoY_Rev_Growth"] = rev.pct_change(12, fill_method=None) * 100.0
    df["RevPerEmployee"] = rev / df["Headcount"].replace(0, np.nan)
    df["Total_OpEx"] = df[["RD_000s", "SM_000s", "GA_000s"]].sum(axis=1, min_count=3)
    df["SM_Efficiency"] = rev.diff() / df["SM_000s"].replace(0, np.nan)
    df["Rule_of_40"] = df["YoY_Rev_Growth"] + df["OpMargin_pct"]
    return df


def _rows(df: pd.DataFrame) -> List[dict]:
    return [{k: _j(v, 6) for k, v in rec.items()} for rec in df.to_dict(orient="records")]


def series_payload(name: str, ent: dict) -> dict:
    df = history_frame(ent["monthly"])
    sup = ent.get("supplier")
    supplier = []
    if sup is not None and len(sup):
        s = sup.copy()
        keep = [c for c in ["Period", "Supplier", "Category", "Amount_000s", "OTIF_pct", "Lead_days", "Single_Source"] if c in s.columns]
        supplier = [{k: (bool(v) if k == "Single_Source" and v is not None and not (isinstance(v, float) and math.isnan(v)) else _j(v)) for k, v in rec.items()}
                    for rec in s[keep].sort_values(["Period", "Supplier"]).to_dict(orient="records")]
    return {
        "company": name, "currency": "INR", "units": "thousands of rupees (_000s); *_pct in percent",
        "data_hash": ent["data_hash"], "pilot_run_id": ent.get("pilot_run_id"),
        "periods": list(df["Period"]), "months": len(df),
        "columns": list(df.columns), "rows": _rows(df), "supplier_spend": supplier,
        "missing": {c: int(df[c].isna().sum()) for c in df.columns if df[c].isna().any()},
        "definitions": DEFINITIONS,
    }


def _avg(a: List[float]) -> float:
    return float(sum(a) / len(a)) if a else 0.0


def _diffs(a: List[float]) -> List[float]:
    return [a[i + 1] - a[i] for i in range(len(a) - 1)]


def _sd(a: List[float]) -> float:
    if not a:
        return 0.0
    m = _avg(a)
    return math.sqrt(_avg([(x - m) ** 2 for x in a]))


def baseline_payload(name: str, ent: dict) -> dict:
    """What the business looks like now against six months ago: the starting point for every scenario."""
    df = history_frame(ent["monthly"])
    r = df.to_dict(orient="records")
    n = len(r) - 1
    if n < 6:
        return {"company": name, "error": f"{len(r)} months is too few for a six-month comparison"}
    L, six = r[n], r[max(0, n - 6)]
    col = lambda k: [x[k] for x in r]  # noqa: E731
    cr, ga, sm = col("CostShare_pct"), col("GA_pct_Rev"), col("SM_pct_Rev")

    growth = [r[i]["Revenue_000s"] / r[i - 1]["Revenue_000s"] - 1 for i in range(max(1, n - 2), n + 1)]  # last three months
    k = 0.66
    k_from = None
    for i in range(n, -1, -1):
        f, oi = r[i]["FCF_000s"], r[i]["OperatingIncome_000s"]
        if f is not None and not math.isnan(f) and oi:
            k, k_from = f / oi, r[i]["Period"]
            break

    early = r[: max(6, n - 5)]

    def vol(key: str) -> float:
        vals = [x[key] for x in early if x[key] is not None and not (isinstance(x[key], float) and math.isnan(x[key]))]
        return _sd(_diffs(vals))

    has_nps = "NPS" in df.columns and df["NPS"].notna().any()
    nps = [None if (v is None or (isinstance(v, float) and math.isnan(v))) else float(v) for v in col("NPS")] if has_nps else None
    nps_vol = None
    if nps:
        nn = [x for x in nps[: max(6, n - 5)] if x is not None]
        nps_vol = _sd(_diffs(nn))

    d_op = six["OpMargin_pct"] - L["OpMargin_pct"]
    prod_share = ((cr[n] - six["CostShare_pct"]) / d_op * 100.0) if d_op else None

    bridge = [
        {"label": "start", "period": six["Period"], "value": six["OpMargin_pct"]},
        {"label": "Cost to make", "value": -(cr[n] - six["CostShare_pct"])},
        {"label": "Admin", "value": -(ga[n] - six["GA_pct_Rev"])},
        {"label": "Sales and marketing", "value": -(sm[n] - six["SM_pct_Rev"])},
        {"label": "R&D", "value": -(L["RD_pct_Rev"] - six["RD_pct_Rev"])},
        {"label": "end", "period": L["Period"], "value": L["OpMargin_pct"]},
    ]
    missing_ocf = [x["Period"] for x in r if x["OCF_000s"] is None or (isinstance(x["OCF_000s"], float) and math.isnan(x["OCF_000s"]))]

    out = {
        "company": name, "data_hash": ent["data_hash"], "stamp": f"MW-{L['Period'].replace('-', '')[2:]}-{ent['data_hash'][:6]}",
        "months": len(r), "n": n, "latest": L["Period"], "six_months_ago": six["Period"],
        "L": L, "six": six,
        "cost_share_pct": cr, "admin_share_pct": ga, "sm_share_pct": sm,
        "slope_per_month": {"cost_share": _avg(_diffs(cr[-6:])), "admin_share": _avg(_diffs(ga[-6:])), "sm_share": _avg(_diffs(sm[-6:])),
                            "nrr": (L["NRR_pct"] - r[max(0, n - 6)]["NRR_pct"]) / 6},
        "growth_per_month": _avg(growth),
        "rd_ratio": L["RD_000s"] / L["Revenue_000s"],
        "cash_conversion": k, "cash_conversion_from": k_from,
        "volatility": {"gm": vol("GrossMargin_pct"), "om": vol("OpMargin_pct"), "oi": vol("OperatingIncome_000s"),
                       "nrr": vol("NRR_pct"), "rev": vol("Revenue_000s"), "nps": nps_vol},
        "nps": nps, "nps_source": "ingested feed" if has_nps else None,
        "production_share_of_margin_fall_pct": prod_share,
        "margin_bridge": bridge,
        "months_without_cash_figure": missing_ocf,
    }
    return json_safe(out)


def json_safe(o: Any, nd: int = 8) -> Any:
    """Baseline values feed simulations, so they keep 8 decimals (growth is a small fraction)."""
    if isinstance(o, dict):
        return {k: json_safe(v, nd) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [json_safe(v, nd) for v in o]
    return _j(o, nd)
