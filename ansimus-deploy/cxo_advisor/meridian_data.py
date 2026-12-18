"""Bridge between AnsimusAi.data (Pilot) and the advisor: validates a Pilot export, converts it to the
advisor's conventions, and keeps it so it survives a restart.

Conversions (Pilot -> advisor):
  money        ``X_000s`` is kept; the dollar-style columns (Revenue, SM_Spend, ...) are X_000s * 1000
               (currency is INR throughout; the engines' "$" text is cosmetic)
  percentages  Pilot 34.2 -> advisor 0.342 for the *_pct ratio columns; NRR_pct stays 115-style
  periods      monthly ``2024-03`` is kept as a monthly frame AND rolled up to complete quarters ``2024-Q1``
  definitions  every derived metric is RECOMPUTED here with the advisor's own formulas rather than trusted
               from Pilot, so the two services can never disagree about what a name means
Pure pandas/sqlite: no FastAPI, so it can be tested on its own.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

CURRENCY = "INR"
FLOWS = ["Revenue_000s", "CostOfRevenue_000s", "GrossProfit_000s", "RD_000s", "SM_000s", "GA_000s",
         "OperatingIncome_000s", "NetIncome_000s", "OCF_000s", "FCF_000s"]
REQUIRED = ["Company", "Period"] + FLOWS + ["NRR_pct", "Customers", "Headcount"]
OPTIONAL = ["Capex_000s", "NPS", "Avg_Price_Index", "List_Price_Change_pct", "Cash_Tied_000s"]
CXO_COLUMNS = [  # identical, in order, to the advisor's SEC loader (verified against main.py)
    "Company", "Period", "Revenue_000s", "CostOfRevenue_000s", "GrossProfit_000s", "RD_000s", "SM_000s", "GA_000s",
    "OperatingIncome_000s", "NetIncome_000s", "OCF_000s", "FCF_000s", "NRR_pct", "Customers", "Headcount",
    "GrossMargin_pct", "RD_pct_Rev", "SM_pct_Rev", "GA_pct_Rev", "OpMargin_pct", "FCF_Margin_pct", "Revenue",
    "GrossProfit", "RD_Spend", "SM_Spend", "GA_Spend", "OperatingIncome", "NetIncome", "FCF", "YoY_Rev_Growth",
    "Rev_per_HC", "Total_OpEx", "Rule_of_40", "SM_Efficiency",
]
_PERIOD = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _clean(v: Any) -> Any:
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_clean(x) for x in v]
    return v


def compute_hash(rows: List[dict]) -> str:
    """Same canonical form Pilot uses (explain.data_hash), so a sender's hash can be re-verified here."""
    return hashlib.sha256(json.dumps(_clean(rows), sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def validate_payload(payload: dict) -> List[str]:
    """Returns a list of problems; empty means the payload is acceptable."""
    problems: List[str] = []
    rows = payload.get("rows")
    if not isinstance(rows, list) or not rows:
        return ["'rows' must be a non-empty list"]
    cols = set().union(*(r.keys() for r in rows))
    missing = [c for c in REQUIRED if c not in cols]
    if missing:
        return [f"missing required columns: {missing}"]
    seen = set()
    for i, r in enumerate(rows):
        if not r.get("Company"):
            problems.append(f"row {i}: Company is empty")
        if not _PERIOD.match(str(r.get("Period", ""))):
            problems.append(f"row {i}: Period '{r.get('Period')}' is not monthly YYYY-MM")
        key = (r.get("Company"), r.get("Period"))
        if key in seen:
            problems.append(f"row {i}: duplicate {key}")
        seen.add(key)
        if len(problems) >= 10:
            return problems + ["... stopping after 10 problems"]
    nrr = pd.to_numeric(pd.Series([r.get("NRR_pct") for r in rows]), errors="coerce").dropna()
    if len(nrr) and nrr.abs().max() < 3:
        problems.append("NRR_pct looks like a ratio (values below 3); expected percent-style values such as 105")
    claimed = payload.get("data_hash")
    if claimed and claimed != compute_hash(rows):
        problems.append("data_hash does not match the rows: the payload was altered or hashed differently")
    return problems


def derive_cxo(df: pd.DataFrame, yoy_lag: int) -> pd.DataFrame:
    """The advisor's own derived-metric formulas (identical to its SEC loader). ``yoy_lag`` is 4 for quarterly
    data and 12 for monthly data, so YoY always means 'same period a year earlier'."""
    df = df.sort_values(["Company", "Period"]).reset_index(drop=True).copy()
    for col in FLOWS + ["Headcount", "Customers", "NRR_pct"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["GrossMargin_pct"] = (df["GrossProfit_000s"] / df["Revenue_000s"]).round(4)
    df["RD_pct_Rev"] = (df["RD_000s"] / df["Revenue_000s"]).round(4)
    df["SM_pct_Rev"] = (df["SM_000s"] / df["Revenue_000s"]).round(4)
    df["GA_pct_Rev"] = (df["GA_000s"] / df["Revenue_000s"]).round(4)
    df["OpMargin_pct"] = (df["OperatingIncome_000s"] / df["Revenue_000s"]).round(4)
    df["FCF_Margin_pct"] = (df["FCF_000s"] / df["Revenue_000s"]).round(4)
    for raw, col in [("Revenue_000s", "Revenue"), ("GrossProfit_000s", "GrossProfit"), ("RD_000s", "RD_Spend"), ("SM_000s", "SM_Spend"),
                     ("GA_000s", "GA_Spend"), ("OperatingIncome_000s", "OperatingIncome"), ("NetIncome_000s", "NetIncome"), ("FCF_000s", "FCF")]:
        df[col] = df[raw] * 1000
    df["CostOfRevenue"] = df["CostOfRevenue_000s"] * 1000
    df["YoY_Rev_Growth"] = df.groupby("Company")["Revenue"].pct_change(yoy_lag, fill_method=None).round(4)
    df["Rev_per_HC"] = (df["Revenue"] / df["Headcount"].replace(0, np.nan)).round(0)
    df["Total_OpEx"] = df[["RD_Spend", "SM_Spend", "GA_Spend"]].fillna(0).sum(axis=1)
    df["Rule_of_40"] = (df["YoY_Rev_Growth"].fillna(0) * 100 + df["OpMargin_pct"] * 100).round(2)
    df["SM_Efficiency"] = (df["Revenue"] / df["SM_Spend"].replace(0, np.nan)).round(4)
    return df


def to_monthly_frame(rows: List[dict]) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    for col in REQUIRED[2:] + OPTIONAL:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return derive_cxo(df, yoy_lag=12)


def monthly_to_quarterly(monthly: pd.DataFrame) -> Tuple[pd.DataFrame, List[str]]:
    """Complete quarters only. Flows are summed, headcount and customers are the quarter's last month, NRR is the mean."""
    notes: List[str] = []
    m = monthly.copy()
    m["Quarter"] = [f"{p.year}-Q{p.quarter}" for p in pd.PeriodIndex(m["Period"], freq="M")]
    out = []
    for (company, q), g in m.groupby(["Company", "Quarter"], sort=True):
        if len(g) < 3:
            notes.append(f"{company} {q}: only {len(g)} of 3 months, quarter dropped")
            continue
        g = g.sort_values("Period")
        row = {"Company": company, "Period": q}
        for col in FLOWS:
            row[col] = g[col].sum(min_count=3)
        row["Headcount"], row["Customers"], row["NRR_pct"] = g["Headcount"].iloc[-1], g["Customers"].iloc[-1], g["NRR_pct"].mean()
        out.append(row)
    if not out:
        return pd.DataFrame(columns=CXO_COLUMNS), notes + ["no complete quarter in the data"]
    return derive_cxo(pd.DataFrame(out), yoy_lag=4)[CXO_COLUMNS], notes


def consolidate(rows: List[dict], name: str) -> List[dict]:
    """Treat several Pilot companies as one business: sum flows and headcount/customers, weight the rest."""
    df = pd.DataFrame(rows)
    n_companies = df["Company"].nunique()
    out = []
    for period, g in df.groupby("Period"):
        if g["Company"].nunique() < n_companies:
            continue  # a month with a unit missing would understate the total
        row = {"Company": name, "Period": period}
        for col in FLOWS + ["Headcount", "Customers"] + [c for c in ("Capex_000s", "Cash_Tied_000s") if c in g]:
            row[col] = float(g[col].sum()) if g[col].notna().all() else None
        w = g["Revenue_000s"].astype(float)
        row["NRR_pct"] = float(np.average(g["NRR_pct"], weights=w)) if g["NRR_pct"].notna().all() else None
        if "Avg_Price_Index" in g:
            row["Avg_Price_Index"] = float(np.average(g["Avg_Price_Index"], weights=w)) if g["Avg_Price_Index"].notna().all() else None
        if "List_Price_Change_pct" in g:
            row["List_Price_Change_pct"] = float(np.average(g["List_Price_Change_pct"].fillna(0), weights=w))
        if "NPS" in g:
            row["NPS"] = float(np.average(g["NPS"], weights=g["Customers"])) if g["NPS"].notna().all() and g["Customers"].sum() > 0 else None
        out.append(row)
    return out


def merge_into_df_real(df_real: pd.DataFrame, quarterly_frames: Dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Replace any existing rows for these entities and append the new quarterly rows."""
    keep = df_real[~df_real["Company"].isin(quarterly_frames.keys())]
    frames = [keep] + [f.reindex(columns=df_real.columns) for f in quarterly_frames.values() if len(f)]
    return pd.concat(frames, ignore_index=True).sort_values(["Company", "Period"]).reset_index(drop=True)


class MeridianStore:
    """Persists ingested Pilot exports so entities are restored on restart. The id derives from the data hash,
    so ingesting the same data twice is a no-op."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        with self._c() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS ingests(ingest_id TEXT PRIMARY KEY, pilot_run_id TEXT, data_hash TEXT, months INTEGER,
                consolidate_as TEXT, ingested_at TEXT, payload TEXT)""")

    def _c(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def save(self, payload: dict, consolidate_as: Optional[str], now: str) -> dict:
        data_hash = payload.get("data_hash") or compute_hash(payload["rows"])
        ingest_id = "ing_" + hashlib.sha256(f"{data_hash}|{consolidate_as or ''}".encode()).hexdigest()[:12]
        with self._c() as c:
            c.execute("INSERT OR REPLACE INTO ingests VALUES (?,?,?,?,?,?,?)",
                      (ingest_id, payload.get("pilot_run_id"), data_hash, payload.get("months"), consolidate_as, now, json.dumps(payload)))
        return {"ingest_id": ingest_id, "data_hash": data_hash}

    def all(self) -> List[dict]:
        with self._c() as c:
            rows = c.execute("SELECT * FROM ingests ORDER BY ingested_at").fetchall()
        return [{**dict(r), "payload": json.loads(r["payload"])} for r in rows]


def build_entities(payload: dict, consolidate_as: Optional[str]) -> Dict[str, dict]:
    """entity name -> {monthly, quarterly, notes, supplier}. Per company, plus the consolidated business if asked."""
    rows = payload["rows"]
    names = sorted({r["Company"] for r in rows})
    groups = {n.upper(): [r for r in rows if r["Company"] == n] for n in names}
    if consolidate_as and len(names) > 1:
        groups[consolidate_as.upper()] = consolidate(rows, consolidate_as.upper())
    supplier = pd.DataFrame(payload.get("supplier_spend") or [])
    out: Dict[str, dict] = {}
    for ent, r in groups.items():
        if not r:
            continue
        r = [{**x, "Company": ent} for x in r]
        monthly = to_monthly_frame(r)
        quarterly, notes = monthly_to_quarterly(monthly)
        sup = pd.DataFrame()
        if len(supplier):
            if ent in {n.upper() for n in names}:
                sup = supplier[supplier["Company"].str.upper() == ent]
            else:
                sup = supplier.groupby(["Period", "Supplier", "Category"], as_index=False).agg(
                    Amount_000s=("Amount_000s", "sum"), OTIF_pct=("OTIF_pct", "mean"), Lead_days=("Lead_days", "mean"), Single_Source=("Single_Source", "max"))
                sup["Company"] = ent
        out[ent] = {"monthly": monthly, "quarterly": quarterly, "notes": notes, "supplier": sup}
    return out


class SqliteDict:
    """A dict-like store of JSON values that survives restarts. Used for pending clarification questions,
    which used to live in a plain dict and vanish whenever the service restarted."""

    def __init__(self, db_path: Path, table: str):
        self.db_path, self.table = Path(db_path), re.sub(r"\W", "", table)
        with self._c() as c:
            c.execute(f"CREATE TABLE IF NOT EXISTS {self.table}(k TEXT PRIMARY KEY, v TEXT)")

    def _c(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path, check_same_thread=False)

    def __getitem__(self, key: str):
        with self._c() as c:
            row = c.execute(f"SELECT v FROM {self.table} WHERE k=?", (key,)).fetchone()
        if row is None:
            raise KeyError(key)
        return json.loads(row[0])

    def __setitem__(self, key: str, value) -> None:
        with self._c() as c:
            c.execute(f"INSERT OR REPLACE INTO {self.table} VALUES (?,?)", (key, json.dumps(value)))

    def __delitem__(self, key: str) -> None:
        with self._c() as c:
            if c.execute(f"DELETE FROM {self.table} WHERE k=?", (key,)).rowcount == 0:
                raise KeyError(key)

    def __contains__(self, key) -> bool:
        try:
            self[key]
            return True
        except KeyError:
            return False

    def get(self, key, default=None):
        try:
            return self[key]
        except KeyError:
            return default

    def pop(self, key, *default):
        try:
            value = self[key]
        except KeyError:
            if default:
                return default[0]
            raise
        del self[key]
        return value

    def __len__(self) -> int:
        with self._c() as c:
            return c.execute(f"SELECT COUNT(*) FROM {self.table}").fetchone()[0]

    def __iter__(self):
        with self._c() as c:
            keys = [r[0] for r in c.execute(f"SELECT k FROM {self.table}")]
        return iter(keys)
