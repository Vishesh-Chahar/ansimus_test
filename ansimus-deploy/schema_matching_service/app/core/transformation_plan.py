"""Assembles a human-readable transformation plan for one run.

Nothing here executes data. It restates, as structured records, what the
deterministic layer did: the GL rollup the classifier produced, the cleaning
plans (``llm_layer._KNOWN_PLANS``), the base P&L arithmetic in
``executor.clean_tally`` and the derived metrics in
``derived_metrics.DERIVED_OPERATIONS``. Kept free of polars/LLM imports so it is
trivially unit-testable.
"""
from __future__ import annotations

import re
from typing import Any, Mapping

# How executor.clean_tally turns a GL category into a canonical column.
CATEGORY_TARGET: dict[str, str] = {
    "Revenue": "Revenue_000s",
    "COGS": "CostOfRevenue_000s",
    "RD": "RD_000s",
    "SM": "SM_000s",
    "GA": "GA_000s",
    "OtherIncome": "NetIncome_000s",
    "Interest": "NetIncome_000s",
    "Tax": "NetIncome_000s",
}
_INCOME_CATEGORIES = {"Revenue", "OtherIncome"}

# Arithmetic applied in executor.clean_tally after the rollup.
BASE_FORMULAS: dict[str, str] = {
    "GrossProfit_000s": "Revenue_000s - CostOfRevenue_000s",
    "OperatingIncome_000s": "GrossProfit_000s - RD_000s - SM_000s - GA_000s",
    "NetIncome_000s": "OperatingIncome_000s + OtherIncome - Interest - Tax",
}

_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _inputs_from_formula(formula: str, known_columns: set[str]) -> list[str]:
    seen: list[str] = []
    for token in _TOKEN.findall(formula):
        if token in known_columns and token != "Company" and token not in seen:
            seen.append(token)
    return seen


def _plan_dict(plan: Any) -> dict:
    return plan.model_dump() if hasattr(plan, "model_dump") else dict(plan)


def build_transformation_plan(
    ledger_category_map: Mapping[str, str],
    known_plans: Mapping[str, Any],
    derived_operations: Mapping[str, str],
    final_columns: list[str],
) -> list[dict]:
    plan: list[dict] = []

    # 1. GL rollup: which ledgers were classified into which P&L category.
    by_category: dict[str, list[str]] = {}
    for ledger, category in ledger_category_map.items():
        by_category.setdefault(category, []).append(ledger)
    for category, ledgers in sorted(by_category.items(), key=lambda kv: (kv[0] not in CATEGORY_TARGET, kv[0])):
        target = CATEGORY_TARGET.get(category)
        sign = "credit - debit" if category in _INCOME_CATEGORIES else "debit - credit"
        plan.append(
            {
                "id": f"rollup:{category}",
                "kind": "gl_rollup",
                "title": f"GL category {category}",
                "target_field": target,
                "inputs": sorted(ledgers),
                "steps": [
                    {"op": "CLASSIFY", "params": {"ledgers": len(ledgers), "category": category}},
                    {"op": "AGGREGATE", "params": {"group_by": "Company, Period", "net_amount": sign}},
                ],
                "expected_effect": (
                    f"{len(ledgers)} ledger(s) are summed per company and month into {target}."
                    if target
                    else f"{len(ledgers)} ledger(s) were classified as '{category}', which the executor "
                         "does not use, so these lines are dropped from the output."
                ),
            }
        )

    # 2. Source cleaning plans (the transformation IR the pipeline falls back to).
    for output, known in known_plans.items():
        spec = _plan_dict(known)
        plan.append(
            {
                "id": f"clean:{output}",
                "kind": "source_cleaning",
                "title": f"Clean source for {output}",
                "target_field": spec.get("output", output),
                "inputs": list(spec.get("inputs", [])),
                "steps": [{"op": str(spec.get("op", "identity")).upper(), "params": spec.get("parameters", {})}],
                "expected_effect": None,
            }
        )

    # 3. Base P&L arithmetic, then 4. the derived metrics.
    known_columns = set(final_columns) | set(CATEGORY_TARGET) | {"OtherIncome", "Interest", "Tax"}
    for target, formula in BASE_FORMULAS.items():
        plan.append(
            {
                "id": f"base:{target}", "kind": "derived", "title": f"Base calculation {target}",
                "target_field": target, "inputs": _inputs_from_formula(formula, known_columns),
                "steps": [{"op": "COMPUTE", "params": {"formula": formula}}],
                "expected_effect": "Computed inside the GL rollup stage, before sources are fused.",
            }
        )
    for target, formula in derived_operations.items():
        plan.append(
            {
                "id": f"derived:{target}", "kind": "derived", "title": f"Derived metric {target}",
                "target_field": target, "inputs": _inputs_from_formula(formula, known_columns),
                "steps": [{"op": "COMPUTE", "params": {"formula": formula}}],
                "expected_effect": "Computed from the fused base table; not matched from any source.",
            }
        )
    return plan
