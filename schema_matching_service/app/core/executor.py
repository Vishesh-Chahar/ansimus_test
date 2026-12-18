"""Deterministic execution layer. The LLM never touches data directly -- it only
produces (a) column-level mapping decisions, (b) a ledger->category rollup
dictionary, and (c) transformation plans. Everything here is plain
Python/Polars that *executes* those decisions, then runs runtime validation
and produces an evidence/confidence record per target field per (Company,
Period).
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import polars as pl

from app.core import data_generator as _gen
from app.logging_config import get_logger, log_debug, log_warning

logger = get_logger("pipeline.executor")

COMPANY_NORMALIZE = _gen.COMPANY_NORMALIZE


def normalize_company(raw: str | None) -> str | None:
    if raw is None:
        return None
    key = str(raw).strip().lower()
    return COMPANY_NORMALIZE.get(key)


def normalize_period(raw) -> str | None:
    """Handle the three messy date/period formats found across sources."""
    if raw is None or (isinstance(raw, float) and np.isnan(raw)):
        return None
    s = str(raw).strip()
    for fmt in ("%d-%m-%Y", "%b-%y", "%Y-%m", "%B %Y"):
        try:
            return pd.to_datetime(s, format=fmt).strftime("%Y-%m")
        except ValueError:
            continue
    try:
        return pd.to_datetime(s).strftime("%Y-%m")
    except Exception:
        return None


def parse_indian_number(raw) -> float:
    if raw is None:
        return 0.0
    s = str(raw).strip()
    if s in ("", "-", "nan", "None"):
        return 0.0
    neg = s.startswith("-")
    s = s.lstrip("-").replace(",", "")
    try:
        v = float(s)
    except ValueError:
        return 0.0
    return -v if neg else v


def parse_pct(raw) -> float | None:
    if raw is None or (isinstance(raw, float) and np.isnan(raw)):
        return None
    s = str(raw).strip().replace("%", "")
    try:
        return float(s)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Source-specific cleaning -> long/tidy frames keyed by (Company, Period, ...)
# ---------------------------------------------------------------------------
def clean_tally(tally_pd: pd.DataFrame, ledger_category_map: dict[str, str]) -> pd.DataFrame:
    df = tally_pd.copy()
    rows_in = len(df)
    # Exact duplicate vouchers (every column identical) are export artefacts, not real double entries.
    # Left in, one duplicated cost line inflated a month's cost of revenue by almost half.
    df = df.drop_duplicates()
    duplicates_removed = rows_in - len(df)
    if duplicates_removed:
        log_warning(logger, "exact duplicate tally vouchers removed", count=duplicates_removed)
    rows_in = len(df)
    df["Company"] = df["Cmp Cd"].apply(normalize_company)
    df["Period"] = df["Vch Date"].apply(normalize_period)
    df["debit"] = df["Debit Amt"].apply(parse_indian_number)
    df["credit"] = df["Credit Amt"].apply(parse_indian_number)
    df["category"] = df["Ledger Name"].map(ledger_category_map)
    unmapped = df[df["category"].isna()]["Ledger Name"].unique().tolist()
    if unmapped:
        log_warning(logger, "ledger lines with no GL category mapping (dropped)", ledgers=unmapped)
    income_cats = {"Revenue", "OtherIncome"}
    df["net_amount"] = np.where(
        df["category"].isin(income_cats), df["credit"] - df["debit"], df["debit"] - df["credit"]
    )
    df = df.dropna(subset=["Company", "Period", "category"])
    dropped = rows_in - len(df)
    agg = df.groupby(["Company", "Period", "category"], as_index=False)["net_amount"].sum()
    pivot = agg.pivot(index=["Company", "Period"], columns="category", values="net_amount").reset_index()
    pivot = pivot.fillna(0.0)
    for cat in ["Revenue", "COGS", "RD", "SM", "GA", "OtherIncome", "Interest", "Tax"]:
        if cat not in pivot.columns:
            pivot[cat] = 0.0
    pivot["CostOfRevenue_000s"] = pivot["COGS"]
    pivot["GrossProfit_000s"] = pivot["Revenue"] - pivot["COGS"]
    pivot["RD_000s"] = pivot["RD"]
    pivot["SM_000s"] = pivot["SM"]
    pivot["GA_000s"] = pivot["GA"]
    pivot["OperatingIncome_000s"] = pivot["GrossProfit_000s"] - pivot["RD"] - pivot["SM"] - pivot["GA"]
    pivot["NetIncome_000s"] = pivot["OperatingIncome_000s"] + pivot["OtherIncome"] - pivot["Interest"] - pivot["Tax"]
    pivot["Revenue_000s"] = pivot["Revenue"]
    keep = [
        "Company", "Period", "Revenue_000s", "CostOfRevenue_000s", "GrossProfit_000s", "RD_000s",
        "SM_000s", "GA_000s", "OperatingIncome_000s", "NetIncome_000s",
    ]
    log_debug(logger, "clean_tally complete", rows_in=rows_in, rows_dropped=dropped, rows_out=len(pivot))
    return pivot[keep]


def clean_postgres_headcount(plants_pd: pd.DataFrame, employees_pd: pd.DataFrame, periods: list[str]) -> pd.DataFrame:
    plant_to_company = dict(zip(plants_pd["plant_id"], plants_pd["company_code"]))
    code_to_company = _gen.CODE_TO_COMPANY
    emp = employees_pd.copy()
    emp["Company"] = emp["plant_id"].map(plant_to_company).map(code_to_company)
    emp["join_date"] = pd.to_datetime(emp["join_date"])
    emp["exit_date"] = pd.to_datetime(emp["exit_date"])
    rows = []
    for period in periods:
        period_end = pd.Period(period).end_time
        active = emp[(emp["join_date"] <= period_end) & (emp["exit_date"].isna() | (emp["exit_date"] > period_end))]
        counts = active.groupby("Company").size()
        for company, count in counts.items():
            rows.append({"Company": company, "Period": period, "Headcount": int(count), "_headcount_source": "postgres_employees"})
    out = pd.DataFrame(rows)
    log_debug(logger, "clean_postgres_headcount complete", periods=len(periods), rows_out=len(out))
    return out


def clean_zoho_customers(contacts_pd: pd.DataFrame, periods: list[str]) -> pd.DataFrame:
    branch_to_company = _gen.BRANCH_TO_COMPANY
    c = contacts_pd.copy()
    c["Company"] = c["Branch"].map(branch_to_company)
    c["Onboard Date"] = pd.to_datetime(c["Onboard Date"])
    c["Churn Date"] = pd.to_datetime(c["Churn Date"])
    rows = []
    for period in periods:
        period_end = pd.Period(period).end_time
        active = c[(c["Onboard Date"] <= period_end) & (c["Churn Date"].isna() | (c["Churn Date"] > period_end))]
        counts = active.groupby("Company").size()
        for company, count in counts.items():
            rows.append({"Company": company, "Period": period, "Customers": int(count)})
    out = pd.DataFrame(rows)
    log_debug(logger, "clean_zoho_customers complete", periods=len(periods), rows_out=len(out))
    return out


def clean_zoho_nrr(zoho_gl_pd: pd.DataFrame) -> pd.DataFrame:
    """Zoho Books carries a monthly 'Recurring Revenue - NRR Tracker' info line. It is the only other
    system that reports NRR, so it cross-checks (and fills gaps in) the Excel workbook."""
    branch_to_company = _gen.BRANCH_TO_COMPANY
    gl = zoho_gl_pd.copy()
    gl = gl[gl["Account"].astype(str).str.contains("NRR", case=False, na=False)]
    gl["Company"] = gl["Branch"].map(branch_to_company)
    gl["Period"] = gl["Txn Date"].apply(normalize_period)
    gl["NRR_zoho"] = pd.to_numeric(gl["Amount"], errors="coerce")
    out = gl.dropna(subset=["Company", "Period"]).drop_duplicates(subset=["Company", "Period"], keep="last")
    log_debug(logger, "clean_zoho_nrr complete", rows_out=len(out))
    return out[["Company", "Period", "NRR_zoho"]]


def clean_excel_kpi(excel_pd: pd.DataFrame) -> pd.DataFrame:
    df = excel_pd.dropna(how="all").copy()
    rows_in = len(df)
    df["Company"] = df["Co"].apply(normalize_company)
    df["Period"] = df["Mth"].apply(normalize_period)
    df = df.dropna(subset=["Company", "Period"])
    df["Capex_000s"] = df["Capex (Lacs)"].astype(float) * 100.0
    df["OCF_000s"] = df["Op Cash Flw (Lacs)"].astype(float) * 100.0
    df["FCF_000s"] = df["OCF_000s"] - df["Capex_000s"]
    df["NRR_pct"] = df["NRR %"].apply(parse_pct)
    df["Headcount_manual"] = df["HC"]
    before_dedup = len(df)
    df = df.drop_duplicates(subset=["Company", "Period"], keep="last")
    log_debug(
        logger, "clean_excel_kpi complete", rows_in=rows_in, rows_after_null_period_drop=before_dedup,
        duplicates_removed=before_dedup - len(df), rows_out=len(df),
    )
    return df[["Company", "Period", "OCF_000s", "Capex_000s", "FCF_000s", "NRR_pct", "Headcount_manual"]]


# ---------------------------------------------------------------------------
# Fuse everything into the base 14-column target table, with evidence/confidence
# ---------------------------------------------------------------------------
# One rule per field that has more than one possible source. Kept here so the evidence API can quote it.
RESOLUTION_RULES = {
    "Headcount": "Postgres employees active at month end (0.97); else Excel manual headcount (0.55); else empty (0.0)",
    "NRR_pct": "Zoho Books NRR tracker (0.90); else Excel manual NRR (0.60); else empty (0.0)",
}


def build_base_table(tally_agg, pg_headcount, zoho_customers, excel_kpi, zoho_nrr=None) -> tuple[pl.DataFrame, list[dict]]:
    evidence_log: list[dict] = []
    excel_kpi = excel_kpi.rename(columns={"NRR_pct": "NRR_excel"})
    base = tally_agg.merge(excel_kpi, on=["Company", "Period"], how="left")
    if zoho_nrr is not None and len(zoho_nrr):
        base = base.merge(zoho_nrr, on=["Company", "Period"], how="left")
    else:
        base["NRR_zoho"] = np.nan
    # NRR: prefer the accounting system; fall back to the hand-kept workbook.
    base["NRR_pct"] = base["NRR_zoho"].where(base["NRR_zoho"].notna(), base["NRR_excel"])
    base = base.drop(columns=["NRR_zoho", "NRR_excel"])
    base = base.merge(pg_headcount, on=["Company", "Period"], how="left")
    base = base.merge(zoho_customers, on=["Company", "Period"], how="left")

    def resolve_headcount(row):
        pg_val = row.get("Headcount")
        manual_val = row.get("Headcount_manual")
        if pd.notna(pg_val):
            chosen, conf, note = pg_val, 0.97, "postgres system-of-record"
        elif pd.notna(manual_val):
            chosen, conf, note = manual_val, 0.55, "excel manual fallback (postgres missing)"
        else:
            chosen, conf, note = None, 0.0, "no source available"
        evidence_log.append(
            {
                "Company": row["Company"], "Period": row["Period"], "field": "Headcount",
                "chosen_value": chosen, "confidence": conf, "note": note,
                "postgres_value": pg_val, "excel_manual_value": manual_val,
            }
        )
        return chosen

    base["Headcount"] = base.apply(resolve_headcount, axis=1)
    base = base.drop(columns=["Headcount_manual"])
    base = base.sort_values(["Company", "Period"]).reset_index(drop=True)
    disagreements = sum(
        1 for e in evidence_log
        if pd.notna(e["postgres_value"]) and pd.notna(e["excel_manual_value"]) and e["postgres_value"] != e["excel_manual_value"]
    )
    log_debug(
        logger, "build_base_table complete", rows_out=len(base), evidence_rows=len(evidence_log),
        headcount_disagreements=disagreements,
    )
    return pl.from_pandas(base), evidence_log


def runtime_validate(base_pd: pd.DataFrame) -> dict:
    report = {}
    n = len(base_pd)
    for col in base_pd.columns:
        if col in ("Company", "Period"):
            continue
        null_pct = base_pd[col].isna().mean()
        report[col] = {"row_count": n, "null_pct": round(float(null_pct), 4)}
    high_null_fields = [k for k, v in report.items() if v["null_pct"] > 0.1]
    if high_null_fields:
        log_warning(logger, "fields with >10% nulls after fusion", fields=high_null_fields)
    return report


def detect_anomalies(base_pd: pd.DataFrame, cols=None, z_thresh: float = 2.5) -> list[dict]:
    """Cheap month-over-month drift check per Company on the core P&L lines. Flags rows whose
    MoM % change is an outlier relative to that company's own volatility -- a deterministic
    runtime check rather than a second LLM pass."""
    cols = cols or ["Revenue_000s", "CostOfRevenue_000s", "GrossProfit_000s", "OperatingIncome_000s", "NetIncome_000s"]
    flags = []
    df = base_pd.sort_values(["Company", "Period"]).copy()
    for company, grp in df.groupby("Company"):
        for col in cols:
            pct_change = grp[col].pct_change()
            mu, sigma = pct_change.mean(), pct_change.std()
            if sigma == 0 or np.isnan(sigma):
                continue
            z = (pct_change - mu) / sigma
            mask = z.abs() > z_thresh
            for idx in grp.index[mask]:
                flags.append(
                    {
                        "Company": company, "Period": grp.loc[idx, "Period"], "field": col,
                        "z_score": round(float(z.loc[idx]), 2),
                        "note": "MoM change is a statistical outlier for this company/field",
                    }
                )
    if flags:
        log_debug(logger, "anomalies detected", count=len(flags), z_thresh=z_thresh)
    return flags
