"""LLM layer: served by Groq (fast Llama/other OSS models on Groq's LPU stack).

Three distinct LLM responsibilities against one model, deliberately kept as
the single LLM reasoning boundary in the pipeline — everything downstream of
these functions is deterministic Python/Polars:

1. Column-level match reranking (Magneto-style: cheap retrieval already gave
   top-k candidates; the LLM reranks / confirms / rejects them and decides
   whether a column needs a transformation rather than a plain 1:1 copy).
2. Value-level rollup classification (LLMatch-style Rollup->Drilldown): many
   raw ledger line items collapse into one of a handful of target financial
   categories.
3. Transformation planning (Auto-Tables-style): given a confirmed mapping
   that needs a transformation, the LLM proposes a structured Transformation
   IR object; a deterministic validator + Polars executor actually run it.

If no Groq API key is configured, every function below transparently falls
back to a deterministic rule-based stand-in, so the service still runs (and
is fully testable) end-to-end offline. Swap in a real key and nothing else
needs to change.

The API key is never read from a hardcoded value in source — only from
`Settings.groq_api_key`, which is itself sourced from the environment.
"""
from __future__ import annotations

import json
import re
import time
from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.config import get_settings
from app.core.timing import LLM_CALLS_TOTAL, LLM_CALL_DURATION
from app.logging_config import get_logger, log_debug, log_info, log_warning

logger = get_logger("pipeline.llm_layer")


class GroqClientWrapper:
    """Thin, lazily-initialized wrapper so the Groq SDK is only imported/constructed
    when an API key is actually present, and so call sites don't each need their
    own try/except + logging boilerplate."""

    def __init__(self) -> None:
        settings = get_settings()
        self.model = settings.groq_model
        self.api_key = settings.groq_api_key
        self.timeout = settings.groq_timeout_seconds
        self.using_live_llm = bool(self.api_key)
        self._client = None
        if self.using_live_llm:
            try:
                from groq import Groq

                self._client = Groq(api_key=self.api_key, timeout=self.timeout)
                log_info(logger, "Groq client initialized", model=self.model)
            except Exception as exc:  # noqa: BLE001
                log_warning(logger, "Groq client init failed; falling back to rule-based mode", error=str(exc))
                self.using_live_llm = False

    def call_json(self, task: str, system: str, user: str) -> Optional[dict]:
        """Call Groq chat completion asking for strict JSON; return parsed dict or
        None on failure (caller is expected to fall back deterministically)."""
        if not self.using_live_llm:
            LLM_CALLS_TOTAL.labels(task=task, outcome="skipped_no_key").inc()
            return None
        t0 = time.perf_counter()
        try:
            resp = self._client.chat.completions.create(
                model=self.model,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                temperature=0,
                response_format={"type": "json_object"},
            )
            elapsed = time.perf_counter() - t0
            text = resp.choices[0].message.content
            parsed = json.loads(text)
            LLM_CALL_DURATION.labels(task=task).observe(elapsed)
            LLM_CALLS_TOTAL.labels(task=task, outcome="success").inc()
            log_debug(logger, "LLM call succeeded", task=task, duration_seconds=round(elapsed, 4))
            return parsed
        except Exception as exc:  # noqa: BLE001
            elapsed = time.perf_counter() - t0
            LLM_CALL_DURATION.labels(task=task).observe(elapsed)
            LLM_CALLS_TOTAL.labels(task=task, outcome="error").inc()
            log_warning(
                logger,
                "LLM call failed; using deterministic fallback for this step",
                task=task,
                duration_seconds=round(elapsed, 4),
                error=str(exc),
            )
            return None


# ---------------------------------------------------------------------------
# 1. Column-level match reranking
# ---------------------------------------------------------------------------
class MappingDecision(BaseModel):
    source: str
    column: str
    target_field: Optional[str]
    mapping_type: Literal["1:1", "requires_transformation", "requires_rollup", "NO_MATCH"]
    confidence: float
    reasoning: str


_FALLBACK_COLUMN_RULES = [
    (r"cmp.?cd|branch|^co$", "Company", "1:1"),
    (r"vch.?date|txn.?date|^mth$", "Period", "1:1"),
    (r"^hc$|headcount|employee_id|plant_id", "Headcount", "requires_transformation"),
    (r"nrr", "NRR_pct", "requires_transformation"),
    (r"status|contact|customer", "Customers", "requires_transformation"),
    (r"op cash flw|ocf", "OCF_000s", "requires_transformation"),
    (r"capex", "FCF_000s", "requires_transformation"),
    (r"ledger name|under grp", "GL_ROLLUP", "requires_rollup"),
    (r"debit|credit", "GL_ROLLUP", "requires_rollup"),
    (r"narration|remarks|contact name|contact id", None, "NO_MATCH"),
    (r"join_date|exit_date|onboard date|churn date", None, "NO_MATCH"),
    (r"amount|account|^type$", "NRR_pct", "requires_transformation"),
]


def rerank_match(
    client: GroqClientWrapper, col_serialized: str, source: str, column: str, candidates: list[dict]
) -> MappingDecision:
    if client.using_live_llm:
        system = (
            "You are a precise schema-matching assistant for a financial data-integration "
            "pipeline. You NEVER invent target fields outside the candidate list. Respond "
            "with strict JSON only."
        )
        user = (
            f"Source column profile: {col_serialized}\n"
            f"Retrieved candidate target fields (from a BM25+embedding retriever, may be noisy): "
            f"{json.dumps(candidates)}\n\n"
            "Decide the best mapping. If the column's raw value can be copied directly to a "
            "target field with no math, use mapping_type '1:1'. If it needs unit conversion, "
            "aggregation, joins, or date parsing before it lands in one target field, use "
            "'requires_transformation'. If it is a categorical/ledger-style column whose *values* "
            "(not the column itself) roll up into several different target concepts, use "
            "'requires_rollup'. If it's irrelevant noise (free text remarks, surrogate IDs, raw "
            "dates only used for joins), use 'NO_MATCH' with target_field null.\n"
            'Return JSON: {"target_field": str|null, "mapping_type": str, "confidence": '
            'float 0-1, "reasoning": short string}'
        )
        result = client.call_json("rerank_match", system, user)
        if result:
            try:
                return MappingDecision(source=source, column=column, **result)
            except Exception as exc:  # noqa: BLE001
                log_warning(logger, "LLM rerank response failed validation; using fallback", error=str(exc))

    for pattern, target, mtype in _FALLBACK_COLUMN_RULES:
        if re.search(pattern, column, re.IGNORECASE):
            conf = 0.6 if mtype != "NO_MATCH" else 0.9
            return MappingDecision(
                source=source, column=column, target_field=target, mapping_type=mtype, confidence=conf,
                reasoning=f"[fallback rule] matched pattern /{pattern}/",
            )
    top = candidates[0] if candidates else None
    if top and top["fused"] > 0.7:
        return MappingDecision(
            source=source, column=column, target_field=top["target_field"], mapping_type="1:1",
            confidence=top["fused"], reasoning="[fallback] accepted top retrieval candidate above threshold",
        )
    return MappingDecision(
        source=source, column=column, target_field=None, mapping_type="NO_MATCH", confidence=0.5,
        reasoning="[fallback] no candidate cleared threshold",
    )


# ---------------------------------------------------------------------------
# 2. Value-level GL rollup classification (LLMatch Rollup -> Drilldown)
# ---------------------------------------------------------------------------
GL_CATEGORIES = ["Revenue", "COGS", "RD", "SM", "GA", "OtherIncome", "Interest", "Tax"]

_FALLBACK_LEDGER_KEYWORDS = [
    (r"sales accounts|domestic sales", "Revenue"),
    (r"r&d|research|testing", "RD"),
    (r"sales team|dealer commission", "SM"),
    (r"\badmin|\brent|\butilities", "GA"),
    (r"scrap sales|indirect income", "OtherIncome"),
    (r"bank loan interest", "Interest"),
    (r"provision for income tax", "Tax"),
    (r"purchase|power & fuel|\bdirect expense", "COGS"),
]


def classify_gl_rollup(client: GroqClientWrapper, unique_ledgers: list[dict]) -> dict[str, str]:
    """unique_ledgers: [{'Ledger Name':..., 'Under Grp':...}, ...] -> {ledger_name: category}"""
    if client.using_live_llm:
        system = (
            "You are a management accountant categorizing a manufacturing company's chart of "
            "accounts into a standard P&L structure. Categories: " + ", ".join(GL_CATEGORIES) +
            '. Respond with strict JSON: {"classifications": [{"ledger_name": str, "category": str}]}'
        )
        user = "Ledger lines:\n" + json.dumps(unique_ledgers)
        result = client.call_json("classify_gl_rollup", system, user)
        if result and "classifications" in result:
            return {c["ledger_name"]: c["category"] for c in result["classifications"]}

    out = {}
    for row in unique_ledgers:
        text = f"{row.get('Ledger Name', '')} {row.get('Under Grp', '')}".lower()
        cat = "GA"
        for pattern, category in _FALLBACK_LEDGER_KEYWORDS:
            if re.search(pattern, text):
                cat = category
                break
        out[row["Ledger Name"]] = cat
    return out


# ---------------------------------------------------------------------------
# 3. Transformation planning (Auto-Tables-style structured IR)
# ---------------------------------------------------------------------------
class Transformation(BaseModel):
    op: Literal["unit_convert", "aggregate", "join", "date_normalize", "concat", "identity", "compute"]
    inputs: list[str]
    output: str
    parameters: dict = Field(default_factory=dict)


_KNOWN_PLANS = {
    "OCF_000s": Transformation(
        op="unit_convert", inputs=["Op Cash Flw (Lacs)"], output="OCF_000s",
        parameters={"factor": 100.0, "from_unit": "Lacs", "to_unit": "000s"},
    ),
    "FCF_000s": Transformation(
        op="compute", inputs=["OCF_000s", "Capex_000s"], output="FCF_000s",
        parameters={"formula": "OCF_000s - Capex_000s"},
    ),
    "Headcount": Transformation(
        op="aggregate", inputs=["employees.join_date", "employees.exit_date"], output="Headcount",
        parameters={"method": "count_active_at_period_end"},
    ),
    "Customers": Transformation(
        op="aggregate", inputs=["contacts.Onboard Date", "contacts.Churn Date"], output="Customers",
        parameters={"method": "count_active_at_period_end"},
    ),
    "NRR_pct": Transformation(
        op="unit_convert", inputs=["NRR %"], output="NRR_pct",
        parameters={"from_unit": "percent_string", "to_unit": "float"},
    ),
}


def plan_transformation(client: GroqClientWrapper, target_field: str, evidence: dict) -> Transformation:
    """Ask the LLM to propose a transformation plan for a field that the reranker flagged as
    'requires_transformation'/'requires_rollup'. Falls back to a known-good deterministic plan
    (still expressed as the same Transformation IR) if no live LLM is available or if the LLM's
    proposal doesn't validate."""
    if target_field in _KNOWN_PLANS and not client.using_live_llm:
        return _KNOWN_PLANS[target_field]

    if client.using_live_llm:
        system = (
            "You design a strict JSON Transformation IR for a deterministic Python/Polars "
            "executor. Allowed ops: unit_convert, aggregate, join, date_normalize, concat, "
            'identity, compute. Respond with JSON matching: {"op":str,"inputs":[str],'
            '"output":str,"parameters":{}}'
        )
        user = f"Target field: {target_field}\nEvidence about the source column(s): {json.dumps(evidence)}"
        result = client.call_json("plan_transformation", system, user)
        if result:
            try:
                return Transformation(**result)
            except Exception as exc:  # noqa: BLE001
                log_warning(logger, "LLM transformation plan failed validation; using fallback", error=str(exc))
    return _KNOWN_PLANS.get(
        target_field, Transformation(op="identity", inputs=[target_field], output=target_field, parameters={})
    )
