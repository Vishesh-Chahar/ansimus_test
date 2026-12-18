"""Audit trail for the fused table: what every source said (per-source values) and which source rows fed each
base field (lineage). Pure pandas, read-only: nothing here changes a number.

* ``source_values``  one record per (company, period, field): every source's value before fusion, the value
                     chosen, the rule that chose it, and how the sources relate.
* ``lineage``        one record per (company, period, field): the source tables, columns and row ids (capped),
                     or the formula and inputs for computed fields.
* ``ledger_totals``  net amount per ledger per month, so category totals can be split further.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from app.core import data_generator as _gen
from app.core.executor import RESOLUTION_RULES, normalize_company, normalize_period, parse_indian_number
from app.core.transformation_plan import BASE_FORMULAS, CATEGORY_TARGET, _inputs_from_formula

ROW_ID_CAP = 30
SOURCE_CONFIDENCE = {"tally": 0.99, "zoho_books": 0.90, "zoho_contacts": 0.90, "postgres": 0.97, "excel": 0.60}  # by source type, not estimated
HEADCOUNT_EXCEL_CONFIDENCE = 0.55  # equal to the original headcount evidence record
TALLY_FIELDS = {"Revenue_000s": ["Revenue"], "CostOfRevenue_000s": ["COGS"], "RD_000s": ["RD"], "SM_000s": ["SM"], "GA_000s": ["GA"]}
BASE_FIELDS = ["Revenue_000s", "CostOfRevenue_000s", "GrossProfit_000s", "RD_000s", "SM_000s", "GA_000s", "OperatingIncome_000s",
               "NetIncome_000s", "OCF_000s", "FCF_000s", "NRR_pct", "Customers", "Headcount"]
_COMPANY_BY_CODE = _gen.CODE_TO_COMPANY
_BRANCH = _gen.BRANCH_TO_COMPANY


def _num(v):
    return None if v is None or pd.isna(v) else float(v)


def _same(a: float, b: float) -> bool:
    return abs(a - b) <= 1e-6 * max(1.0, abs(a), abs(b))


def build_source_values(base_pd, tally_agg, pg_headcount, zoho_customers, excel_kpi, zoho_nrr) -> list[dict]:
    """``excel_kpi`` is the cleaned workbook (NRR_pct, Headcount_manual); ``zoho_nrr`` the cleaned tracker."""
    key = ["Company", "Period"]
    ix = {"tally": tally_agg.set_index(key), "pg": pg_headcount.set_index(key) if len(pg_headcount) else pd.DataFrame(),
          "zc": zoho_customers.set_index(key) if len(zoho_customers) else pd.DataFrame(), "xl": excel_kpi.set_index(key),
          "zn": zoho_nrr.set_index(key) if zoho_nrr is not None and len(zoho_nrr) else pd.DataFrame()}

    def get(frame, k, col):
        try:
            return _num(frame.at[k, col]) if len(frame) else None
        except KeyError:
            return None

    out: list[dict] = []
    for _, row in base_pd.iterrows():
        k = (row["Company"], row["Period"])
        for field in BASE_FIELDS:
            chosen = _num(row.get(field))
            if field in TALLY_FIELDS or field in BASE_FORMULAS:
                srcs = [("tally", "ledger_export", get(ix["tally"], k, field), SOURCE_CONFIDENCE["tally"])]
            elif field in ("OCF_000s", "FCF_000s"):
                srcs = [("excel", "manual_kpi", get(ix["xl"], k, field), SOURCE_CONFIDENCE["excel"])]
            elif field == "Customers":
                srcs = [("zoho_contacts", "contacts", get(ix["zc"], k, "Customers"), SOURCE_CONFIDENCE["zoho_contacts"])]
            elif field == "NRR_pct":
                srcs = [("zoho_books", "gl", get(ix["zn"], k, "NRR_zoho"), SOURCE_CONFIDENCE["zoho_books"]),
                        ("excel", "manual_kpi", get(ix["xl"], k, "NRR_pct"), SOURCE_CONFIDENCE["excel"])]
            else:
                srcs = [("postgres", "employees", get(ix["pg"], k, "Headcount"), SOURCE_CONFIDENCE["postgres"]),
                        ("excel", "manual_kpi", get(ix["xl"], k, "Headcount_manual"), HEADCOUNT_EXCEL_CONFIDENCE)]
            present = [s for s in srcs if s[2] is not None]
            if not present:
                relation, confidence = "missing", 0.0
            elif len(srcs) == 1:
                relation, confidence = "single_source", present[0][3]
            elif len(present) == 1:
                relation = "single_source" if present[0] is srcs[0] else "fallback"
                confidence = present[0][3]
            else:
                relation = "agree" if all(_same(present[0][2], s[2]) for s in present[1:]) else "conflict"
                confidence = present[0][3]
            out.append({"Company": row["Company"], "Period": row["Period"], "field": field,
                        "sources": [{"system": s[0], "table": s[1], "value": s[2], "used": bool(present) and s is present[0]} for s in srcs],
                        "chosen": chosen, "confidence": confidence, "relation": relation,
                        "rule": RESOLUTION_RULES.get(field, f"single source: {srcs[0][0]}.{srcs[0][1]}" if len(srcs) == 1 else "")})
    return out


def _tally_index(tally_pd: pd.DataFrame, ledger_category_map: dict[str, str]) -> pd.DataFrame:
    df = tally_pd.copy()
    df["row_id"] = df.index
    df["is_duplicate"] = tally_pd.duplicated(keep="first")
    df["Company"] = df["Cmp Cd"].apply(normalize_company)
    df["Period"] = df["Vch Date"].apply(normalize_period)
    df["Ledger"] = df["Ledger Name"]
    df["category"] = df["Ledger Name"].map(ledger_category_map)
    debit, credit = df["Debit Amt"].apply(parse_indian_number), df["Credit Amt"].apply(parse_indian_number)
    income = df["category"].isin({"Revenue", "OtherIncome"})
    df["net_amount"] = np.where(income, credit - debit, debit - credit)
    return df.dropna(subset=["Company", "Period", "category"])


def ledger_totals(tally_pd: pd.DataFrame, ledger_category_map: dict[str, str]) -> pd.DataFrame:
    """Net amount per ledger per month (duplicates excluded), same sign convention as the P&L."""
    df = _tally_index(tally_pd, ledger_category_map)
    df = df[~df["is_duplicate"]]
    out = df.groupby(["Company", "Period", "Ledger", "category"], as_index=False).agg(Amount_000s=("net_amount", "sum"), Vouchers=("row_id", "count"))
    return out.rename(columns={"category": "Category"})


def build_lineage(sources: dict, ledger_category_map: dict[str, str], base_pd: pd.DataFrame) -> dict:
    """Keyed ``"Company|Period|field"``. Row ids are positions in the raw source tables."""
    tally = _tally_index(sources["tally"], ledger_category_map)
    kept, dropped = tally[~tally["is_duplicate"]], tally[tally["is_duplicate"]]
    by_cat = {k: g for k, g in kept.groupby(["Company", "Period", "category"])}
    dup_by_cat = {k: g for k, g in dropped.groupby(["Company", "Period", "category"])}
    emp = sources["employees"].copy()
    plants = dict(zip(sources["plants"]["plant_id"], sources["plants"]["company_code"]))
    emp["Company"] = emp["plant_id"].map(plants).map(_COMPANY_BY_CODE)
    emp["join_date"], emp["exit_date"] = pd.to_datetime(emp["join_date"]), pd.to_datetime(emp["exit_date"])
    con = sources["zoho_contacts"].copy()
    con["Company"] = con["Branch"].map(_BRANCH)
    con["Onboard Date"], con["Churn Date"] = pd.to_datetime(con["Onboard Date"]), pd.to_datetime(con["Churn Date"])
    xl = sources["excel_kpi"].dropna(how="all").copy()
    xl["row_id"] = xl.index
    xl["Company"], xl["Period"] = xl["Co"].apply(normalize_company), xl["Mth"].apply(normalize_period)
    xl = xl.dropna(subset=["Company", "Period"])
    xl_groups = {k: g for k, g in xl.groupby(["Company", "Period"])}
    gl = sources["zoho_gl"].copy()
    gl["row_id"] = gl.index
    gl["Company"], gl["Period"] = gl["Branch"].map(_BRANCH), gl["Txn Date"].apply(normalize_period)
    gl = gl[gl["Account"].astype(str).str.contains("NRR", case=False, na=False)].dropna(subset=["Company", "Period"])
    gl_groups = {k: g for k, g in gl.groupby(["Company", "Period"])}

    def ref(system, table, columns, ids, note=None):
        ids = [int(i) for i in ids]
        r = {"system": system, "table": table, "columns": columns, "row_count": len(ids), "row_ids": ids[:ROW_ID_CAP]}
        if len(ids) > ROW_ID_CAP:
            r["truncated"] = True
        if note:
            r["note"] = note
        return r

    def tally_ref(company, period, cat):
        g = by_cat.get((company, period, cat))
        if g is None:
            return None
        r = ref("tally", "ledger_export", ["Ledger Name", "Debit Amt", "Credit Amt"], g["row_id"], f"category {cat}; ledgers: {', '.join(sorted(g['Ledger'].unique()))}")
        d = dup_by_cat.get((company, period, cat))
        if d is not None:
            r["duplicates_dropped"] = [int(i) for i in d["row_id"]][:ROW_ID_CAP]
        return r

    out: dict[str, dict] = {}
    for _, row in base_pd.iterrows():
        company, period = row["Company"], row["Period"]
        end = pd.Period(period).end_time

        def put(field, **entry):
            out[f"{company}|{period}|{field}"] = {"Company": company, "Period": period, "field": field, **entry}

        for field, cats in TALLY_FIELDS.items():
            put(field, kind="source", refs=[r for r in (tally_ref(company, period, c) for c in cats) if r])
        for field, formula in BASE_FORMULAS.items():
            extra = [r for r in (tally_ref(company, period, c) for c in ("OtherIncome", "Interest", "Tax")) if field == "NetIncome_000s" and r]
            put(field, kind="computed", formula=formula, inputs=_inputs_from_formula(formula, set(BASE_FIELDS) | set(CATEGORY_TARGET)), refs=extra)
        e = emp[(emp["Company"] == company) & (emp["join_date"] <= end) & (emp["exit_date"].isna() | (emp["exit_date"] > end))]
        hc_refs = [ref("postgres", "employees", ["employee_id", "plant_id", "join_date", "exit_date"], sources["employees"].loc[e.index, "employee_id"], "employees active at month end")]
        c = con[(con["Company"] == company) & (con["Onboard Date"] <= end) & (con["Churn Date"].isna() | (con["Churn Date"] > end))]
        xg = xl_groups.get((company, period))
        if xg is not None:
            hc_refs.append(ref("excel", "manual_kpi", ["HC"], xg["row_id"], "manual headcount (fallback only)" + ("; duplicate rows, last kept" if len(xg) > 1 else "")))
        put("Headcount", kind="source", refs=hc_refs)
        put("Customers", kind="source", refs=[ref("zoho_contacts", "contacts", ["Contact ID", "Onboard Date", "Churn Date"],
                                                  sources["zoho_contacts"].loc[c.index, "Contact ID"].map(lambda s: int(str(s).split("-")[-1])), "contacts active at month end")])
        for field, cols in (("OCF_000s", ["Op Cash Flw (Lacs)"]), ("FCF_000s", ["Op Cash Flw (Lacs)", "Capex (Lacs)"])):
            put(field, kind="source", refs=[ref("excel", "manual_kpi", cols, xg["row_id"], "values in Lacs, converted to 000s")] if xg is not None else [])
        nrr_refs = []
        gg = gl_groups.get((company, period))
        if gg is not None:
            nrr_refs.append(ref("zoho_books", "gl", ["Amount"], gg["row_id"], "NRR tracker line"))
        if xg is not None:
            nrr_refs.append(ref("excel", "manual_kpi", ["NRR %"], xg["row_id"], "fallback only"))
        put("NRR_pct", kind="source", refs=nrr_refs)
    return out
