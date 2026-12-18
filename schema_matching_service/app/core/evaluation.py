"""Evaluation harness for the schema-matching pipeline.

Because the pipeline runs against *synthetically generated* data
(app.core.data_generator), we actually know the ground truth for every stage:

  * which raw column was designed to map to which target field
    (`EXPECTED_COLUMN_MAPPING`)
  * which ledger line belongs to which P&L category
    (`data_generator.LEDGER_NAME_TO_CATEGORY`)
  * the true economic figures each row should reconcile to
    (`SourceBundle.truth`)

This lets us score the pipeline the way a schema-matching paper would:
retrieval recall@k, reranker precision/recall/F1 against a labeled mapping
set, rollup-classification accuracy, and end-to-end numeric error (MAE/RMSE/
MAPE) on the assembled output versus ground truth — rather than only
eyeballing the result.
"""
from __future__ import annotations

import math

import pandas as pd

from app.core.data_generator import LEDGER_NAME_TO_CATEGORY
from app.core.llm_layer import MappingDecision
from app.logging_config import get_logger, log_info

logger = get_logger("pipeline.evaluation")

# Ground-truth column -> target-field mapping, keyed by (source, column).
# `None` target_field means the column is intentionally noise (NO_MATCH).
# "GL_ROLLUP" is a sentinel meaning "this column feeds the value-level rollup
# classifier rather than a single target field" (Ledger Name / Under Grp).
EXPECTED_COLUMN_MAPPING: dict[tuple[str, str], dict] = {
    ("tally", "Cmp Cd"): {"target_field": "Company", "mapping_type": "1:1"},
    ("tally", "Vch Date"): {"target_field": "Period", "mapping_type": "1:1"},
    ("tally", "Ledger Name"): {"target_field": "GL_ROLLUP", "mapping_type": "requires_rollup"},
    ("tally", "Under Grp"): {"target_field": "GL_ROLLUP", "mapping_type": "requires_rollup"},
    ("tally", "Debit Amt"): {"target_field": "GL_ROLLUP", "mapping_type": "requires_rollup"},
    ("tally", "Credit Amt"): {"target_field": "GL_ROLLUP", "mapping_type": "requires_rollup"},
    ("tally", "Narration"): {"target_field": None, "mapping_type": "NO_MATCH"},
    ("excel", "Co"): {"target_field": "Company", "mapping_type": "1:1"},
    ("excel", "Mth"): {"target_field": "Period", "mapping_type": "1:1"},
    ("excel", "Op Cash Flw (Lacs)"): {"target_field": "OCF_000s", "mapping_type": "requires_transformation"},
    ("excel", "Capex (Lacs)"): {"target_field": "FCF_000s", "mapping_type": "requires_transformation"},
    ("excel", "NRR %"): {"target_field": "NRR_pct", "mapping_type": "requires_transformation"},
    ("excel", "HC"): {"target_field": "Headcount", "mapping_type": "requires_transformation"},
    ("excel", "Remarks"): {"target_field": None, "mapping_type": "NO_MATCH"},
    ("zoho", "Contact ID"): {"target_field": None, "mapping_type": "NO_MATCH"},
    ("zoho", "Contact Name"): {"target_field": None, "mapping_type": "NO_MATCH"},
    ("zoho", "Branch"): {"target_field": "Company", "mapping_type": "1:1"},
    ("zoho", "Status"): {"target_field": "Customers", "mapping_type": "requires_transformation"},
    ("zoho", "Onboard Date"): {"target_field": None, "mapping_type": "NO_MATCH"},
    ("zoho", "Churn Date"): {"target_field": None, "mapping_type": "NO_MATCH"},
    ("postgres", "employee_id"): {"target_field": None, "mapping_type": "NO_MATCH"},
    ("postgres", "plant_id"): {"target_field": "Headcount", "mapping_type": "requires_transformation"},
    ("postgres", "join_date"): {"target_field": None, "mapping_type": "NO_MATCH"},
    ("postgres", "exit_date"): {"target_field": None, "mapping_type": "NO_MATCH"},
}

# Maps the base-table / final-table column name to the corresponding ground
# truth column produced by the data generator's `TRUTH` frame, for numeric
# accuracy scoring. `None` means "not directly comparable" (e.g. the field is
# a ratio computed only in the pipeline).
FINAL_TO_TRUTH_COLUMN = {
    "Revenue_000s": "Revenue",
    "CostOfRevenue_000s": "COGS",
    "RD_000s": "RD",
    "SM_000s": "SM",
    "GA_000s": "GA",
    "Headcount": "Headcount",
    "Customers": "Customers",
    "NRR_pct": "NRR_pct",
}


def _lookup_expected(source: str, column: str) -> dict | None:
    return EXPECTED_COLUMN_MAPPING.get((source, column))


def evaluate_mapping_decisions(mapping_decisions: list[MappingDecision]) -> dict:
    """Precision / recall / F1 of the reranker (or its fallback) against the
    known ground-truth mapping, computed two ways:
      * target-field accuracy: exact match on the predicted target_field
      * mapping-type accuracy: exact match on 1:1 / requires_transformation /
        requires_rollup / NO_MATCH
    Columns with no ground-truth label (e.g. anything not in
    EXPECTED_COLUMN_MAPPING) are excluded and reported separately as
    "unlabeled".
    """
    labeled = []
    unlabeled = []
    for d in mapping_decisions:
        expected = _lookup_expected(d.source, d.column)
        if expected is None:
            unlabeled.append(f"{d.source}.{d.column}")
            continue
        labeled.append((d, expected))

    n = len(labeled)
    field_correct = sum(1 for d, exp in labeled if d.target_field == exp["target_field"])
    type_correct = sum(1 for d, exp in labeled if d.mapping_type == exp["mapping_type"])

    # NO_MATCH treated as the "negative" class for a simple precision/recall view
    # of "did we correctly identify irrelevant columns as irrelevant".
    tp = sum(1 for d, exp in labeled if exp["mapping_type"] != "NO_MATCH" and d.mapping_type != "NO_MATCH" and d.target_field == exp["target_field"])
    fp = sum(1 for d, exp in labeled if exp["mapping_type"] == "NO_MATCH" and d.mapping_type != "NO_MATCH")
    fn = sum(1 for d, exp in labeled if exp["mapping_type"] != "NO_MATCH" and (d.mapping_type == "NO_MATCH" or d.target_field != exp["target_field"]))

    precision = tp / (tp + fp) if (tp + fp) > 0 else None
    recall = tp / (tp + fn) if (tp + fn) > 0 else None
    f1 = (2 * precision * recall / (precision + recall)) if precision and recall and (precision + recall) > 0 else None

    per_column = [
        {
            "source": d.source, "column": d.column, "predicted_target_field": d.target_field,
            "expected_target_field": exp["target_field"], "predicted_mapping_type": d.mapping_type,
            "expected_mapping_type": exp["mapping_type"], "confidence": d.confidence,
            "target_field_correct": d.target_field == exp["target_field"],
            "mapping_type_correct": d.mapping_type == exp["mapping_type"],
        }
        for d, exp in labeled
    ]

    result = {
        "labeled_columns": n,
        "unlabeled_columns": unlabeled,
        "target_field_accuracy": round(field_correct / n, 4) if n else None,
        "mapping_type_accuracy": round(type_correct / n, 4) if n else None,
        "no_match_precision": round(precision, 4) if precision is not None else None,
        "no_match_recall": round(recall, 4) if recall is not None else None,
        "no_match_f1": round(f1, 4) if f1 is not None else None,
        "mean_confidence": round(sum(d.confidence for d, _ in labeled) / n, 4) if n else None,
        "per_column": per_column,
    }
    log_info(
        logger, "mapping decisions evaluated", labeled_columns=n,
        target_field_accuracy=result["target_field_accuracy"], mapping_type_accuracy=result["mapping_type_accuracy"],
    )
    return result


def evaluate_retrieval(retrieval_report: list[dict], k_values: tuple[int, ...] = (1, 3, 5)) -> dict:
    """Recall@k of the BM25+embedding retriever: for each column with a known,
    single expected target field (excludes GL_ROLLUP / NO_MATCH, which aren't
    single-target-field retrieval problems), does the expected target field
    appear in the top-k fused-score candidates?
    """
    evaluable = []
    for row in retrieval_report:
        expected = _lookup_expected(row["source"], row["column"])
        if expected is None or expected["target_field"] in (None, "GL_ROLLUP"):
            continue
        evaluable.append((row, expected["target_field"]))

    recall_at_k = {}
    for k in k_values:
        hits = 0
        for row, expected_field in evaluable:
            top_k_fields = [c["target_field"] for c in sorted(row["candidates"], key=lambda c: -c["fused"])[:k]]
            if expected_field in top_k_fields:
                hits += 1
        recall_at_k[f"recall_at_{k}"] = round(hits / len(evaluable), 4) if evaluable else None

    mean_reciprocal_rank = None
    if evaluable:
        reciprocal_ranks = []
        for row, expected_field in evaluable:
            ordered_fields = [c["target_field"] for c in sorted(row["candidates"], key=lambda c: -c["fused"])]
            if expected_field in ordered_fields:
                rank = ordered_fields.index(expected_field) + 1
                reciprocal_ranks.append(1.0 / rank)
            else:
                reciprocal_ranks.append(0.0)
        mean_reciprocal_rank = round(sum(reciprocal_ranks) / len(reciprocal_ranks), 4)

    result = {
        "evaluable_columns": len(evaluable),
        **recall_at_k,
        "mean_reciprocal_rank": mean_reciprocal_rank,
    }
    log_info(logger, "retrieval evaluated", **result)
    return result


def evaluate_gl_rollup(ledger_category_map: dict[str, str]) -> dict:
    """Accuracy of the value-level ledger -> P&L-category classifier against
    the ground truth used to synthesize the Tally export."""
    n = 0
    correct = 0
    mistakes = []
    for ledger_name, predicted_category in ledger_category_map.items():
        expected_category = LEDGER_NAME_TO_CATEGORY.get(ledger_name)
        if expected_category is None:
            continue
        n += 1
        if predicted_category == expected_category:
            correct += 1
        else:
            mistakes.append({"ledger_name": ledger_name, "predicted": predicted_category, "expected": expected_category})
    result = {
        "evaluated_ledgers": n,
        "accuracy": round(correct / n, 4) if n else None,
        "mistakes": mistakes,
    }
    log_info(logger, "GL rollup evaluated", evaluated_ledgers=n, accuracy=result["accuracy"])
    return result


def _safe_mape(actual: pd.Series, predicted: pd.Series) -> float | None:
    mask = actual.abs() > 1e-6
    if mask.sum() == 0:
        return None
    return float((((actual[mask] - predicted[mask]).abs()) / actual[mask].abs()).mean() * 100)


def evaluate_final_table(final_pd: pd.DataFrame, truth_pd: pd.DataFrame) -> dict:
    """End-to-end numeric accuracy: join the pipeline's final output back to
    the ground-truth economics table on (Company, Period) and compute MAE /
    RMSE / MAPE per comparable field, plus overall row coverage."""
    merged = final_pd.merge(truth_pd, on=["Company", "Period"], how="outer", suffixes=("_pred", "_truth"), indicator=True)

    coverage = {
        "truth_rows": len(truth_pd),
        "final_rows": len(final_pd),
        "matched_rows": int((merged["_merge"] == "both").sum()),
        "missing_from_final": int((merged["_merge"] == "right_only").sum()),
        "unexpected_in_final": int((merged["_merge"] == "left_only").sum()),
    }

    both = merged[merged["_merge"] == "both"]
    field_errors = {}
    for final_col, truth_col in FINAL_TO_TRUTH_COLUMN.items():
        pred_col = f"{final_col}_pred" if final_col in truth_pd.columns else final_col
        actual_col = f"{truth_col}_truth" if truth_col in final_pd.columns else truth_col
        if pred_col not in both.columns or actual_col not in both.columns:
            continue
        pred = pd.to_numeric(both[pred_col], errors="coerce")
        actual = pd.to_numeric(both[actual_col], errors="coerce")
        pair_mask = pred.notna() & actual.notna()
        if pair_mask.sum() == 0:
            continue
        diff = pred[pair_mask] - actual[pair_mask]
        mae = float(diff.abs().mean())
        rmse = float(math.sqrt((diff**2).mean()))
        mape = _safe_mape(actual[pair_mask], pred[pair_mask])
        field_errors[final_col] = {
            "n": int(pair_mask.sum()),
            "mae": round(mae, 4),
            "rmse": round(rmse, 4),
            "mape_pct": round(mape, 4) if mape is not None else None,
        }

    result = {"coverage": coverage, "field_errors": field_errors}
    log_info(
        logger, "final table evaluated against ground truth", matched_rows=coverage["matched_rows"],
        truth_rows=coverage["truth_rows"], fields_scored=list(field_errors.keys()),
    )
    return result


def build_evaluation_report(
    mapping_decisions: list[MappingDecision],
    retrieval_report: list[dict],
    ledger_category_map: dict[str, str],
    final_pd: pd.DataFrame,
    truth_pd: pd.DataFrame,
) -> dict:
    """Top-level entry point: runs every evaluation and assembles one report."""
    return {
        "mapping": evaluate_mapping_decisions(mapping_decisions),
        "retrieval": evaluate_retrieval(retrieval_report),
        "gl_rollup": evaluate_gl_rollup(ledger_category_map),
        "final_table": evaluate_final_table(final_pd, truth_pd),
    }
