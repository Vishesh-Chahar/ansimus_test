"""Read-only explanations built from a finished run: why a number is what it is, and the payload the
AnsimusAi.CxO advisor ingests. No data is changed here."""
from __future__ import annotations

import hashlib
import json

from app.core.derived_metrics import DERIVED_OPERATIONS, FINAL_COLUMNS
from app.core.jsonable import sanitize
from app.core.lineage import BASE_FIELDS
from app.core.transformation_plan import _inputs_from_formula

ADVISOR_BASE_FIELDS = ["Company", "Period"] + BASE_FIELDS + ["Capex_000s"]


def explain_metric(result: dict, metric: str, period: str | None = None, company: str | None = None) -> dict:
    final = result["final_table"].to_pandas()
    svs, lineage = result.get("source_values", []), result.get("lineage", {})
    is_base, is_derived = metric in BASE_FIELDS, metric in DERIVED_OPERATIONS
    if not (is_base or is_derived):
        return {"error": f"Unknown metric '{metric}'", "valid_base_fields": BASE_FIELDS, "valid_derived_fields": list(DERIVED_OPERATIONS)}
    rows = final
    if period:
        rows = rows[rows["Period"] == period]
    if company:
        rows = rows[rows["Company"] == company]
    sv_index = {(r["Company"], r["Period"], r["field"]): r for r in svs}
    results = []
    for _, row in rows.iterrows():
        c, p = row["Company"], row["Period"]
        if is_base:
            sv, lin = sv_index.get((c, p, metric), {}), lineage.get(f"{c}|{p}|{metric}")
            results.append({"company": c, "period": p, "metric": metric, "kind": "base", "chosen": sv.get("chosen"), "sources": sv.get("sources", []),
                            "confidence": sv.get("confidence"), "relation": sv.get("relation"), "rule": sv.get("rule"), "lineage": [lin] if lin else []})
        else:
            formula = DERIVED_OPERATIONS[metric]
            inputs, lin_entries = [], []
            for name in _inputs_from_formula(formula, set(FINAL_COLUMNS)):
                entry = {"field": name, "value": row.get(name)}
                if name in BASE_FIELDS:
                    sv = sv_index.get((c, p, name), {})
                    entry.update({"relation": sv.get("relation"), "sources": sv.get("sources", [])})
                    if lineage.get(f"{c}|{p}|{name}"):
                        lin_entries.append(lineage[f"{c}|{p}|{name}"])
                inputs.append(entry)
            results.append({"company": c, "period": p, "metric": metric, "kind": "derived", "chosen": row.get(metric), "sources": [],
                            "rule": "computed from the fused table; not matched from any source", "formula": formula, "inputs": inputs, "lineage": lin_entries})
    out = {"metric": metric, "period": period, "company": company, "results": sanitize(results)}
    if len(results) == 1:  # convenience: the common one-company, one-month question
        only = out["results"][0]
        out.update({k: only[k] for k in ("kind", "sources", "chosen", "rule", "lineage", "formula", "inputs") if k in only})
    return out


def data_hash(rows: list[dict]) -> str:
    canon = json.dumps(sanitize(rows), sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canon.encode()).hexdigest()


def export_for_advisor(result: dict, run_id: str) -> dict:
    final = result["final_table"].to_pandas()
    base = final[[c for c in ADVISOR_BASE_FIELDS if c in final.columns]].copy()
    feeds = result.get("feeds") or {}
    for name, cols_ in (("survey_nps", ["NPS"]), ("price_index", ["Avg_Price_Index", "List_Price_Change_pct"]), ("working_capital", ["Cash_Tied_000s"])):
        f = feeds.get(name)
        if f is not None and len(f):
            base = base.merge(f[["Company", "Period"] + cols_], on=["Company", "Period"], how="left")
    rows = sanitize(base.sort_values(["Company", "Period"]).to_dict(orient="records"))
    supplier = feeds.get("supplier_spend")
    return {"pilot_run_id": run_id, "data_hash": data_hash(rows), "currency": "INR",
            "units": {"money_fields": "thousands of INR (suffix _000s); multiply by 1000 for rupees",
                      "percent_fields": "NRR_pct and Avg_Price_Index are percent-style numbers (115 means 115%)", "periods": "monthly, YYYY-MM"},
            "months": result.get("months"), "companies": sorted(base["Company"].unique().tolist()), "periods": sorted(base["Period"].unique().tolist()),
            "rows": rows, "supplier_spend": sanitize(supplier.to_dict(orient="records")) if supplier is not None and len(supplier) else []}
