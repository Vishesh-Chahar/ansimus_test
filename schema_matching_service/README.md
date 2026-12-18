# Schema Matching & Transformation Pipeline — FastAPI Service

A full FastAPI conversion of the original notebook prototype: a retrieval-then-rerank
schema-matching pipeline (BM25 + embeddings → Groq LLM reranker → deterministic
Polars executor) for consolidating messy multi-source financial data (Tally, Zoho
Books, a PostgreSQL HR extract, and a manual Excel KPI workbook) into one clean
33-column financial-KPI table.

Beyond the notebook, this service adds:

- **A real evaluation harness** (`app/core/evaluation.py`) — because the pipeline
  runs on synthetically generated data, the ground truth is known, so the service
  scores itself: reranker precision/recall/F1 against a labeled column-mapping
  set, retrieval recall@k / MRR, GL-rollup classification accuracy, and end-to-end
  numeric error (MAE/RMSE/MAPE) of the final table vs. the true economics.
- **Retrieval scores exposed via API** — the raw lexical/semantic/structural/fused
  BM25+embedding scores per source column, before LLM reranking, so you can see
  *why* a column did or didn't retrieve the right candidate.
- **Performance indicators** — per-stage duration, peak memory, and output row
  counts for every pipeline run, plus Prometheus metrics at `/metrics`.
- **Structured debug tracelogs** — every stage, LLM call, and HTTP request emits
  a JSON log line carrying a `request_id`/`run_id`/`stage` correlation id, so a
  single run can be traced end-to-end through the logs.
- **A proper async job API** — `POST /matching/run` returns immediately with a
  `run_id`; results, mappings, retrieval diagnostics, evidence, validation,
  anomalies, evaluation, and performance are all fetched via separate endpoints
  and persisted to SQLite.

## ⚠️ Security note

The original notebook had a **live-looking Groq API key hardcoded in a cell**.
That key has been removed entirely from this codebase — the service only ever
reads `GROQ_API_KEY` from the environment (see `.env.example`), and falls back
to deterministic rule-based logic if it's unset. **If that key is real, rotate
it in the Groq console** — treat it as compromised since it was committed to a
notebook file.

## Project layout

```
app/
  main.py                 FastAPI app: middleware, routers, /metrics, lifespan
  config.py                Settings (env vars / .env)
  logging_config.py         Structured JSON logging + correlation ids
  dependencies.py            Shared FastAPI dependencies (run lookup, etc.)
  models/schemas.py           Pydantic request/response models
  core/
    timing.py                  Stage timing decorator + Prometheus metrics
    data_generator.py           Synthetic source generator (seedable) + ground truth
    schema_profiler.py           Column profiling, schema graph, BM25+embedding retrieval
    llm_layer.py                  Groq LLM calls (reranker, GL classifier, transform planner) + fallbacks
    executor.py                    Deterministic cleaning/fusion/validation/anomaly detection
    derived_metrics.py              Base 14-column table -> final 33-column table
    evaluation.py                    Ground-truth evaluation harness (NEW)
    pipeline.py                       LangGraph orchestration of all of the above
    persistence.py                     SQLite persistence, keyed by run_id
    run_store.py                        In-memory async job status/result cache
  api/
    routes_health.py, routes_data.py, routes_pipeline.py, routes_eval.py
tests/
  test_pipeline.py           Unit tests for core modules
  test_api.py                  Integration tests against the FastAPI app
```

## Running locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # fill in GROQ_API_KEY if you want live LLM calls; leave blank to use fallbacks
uvicorn app.main:app --reload
```

Then open `http://localhost:8000/docs` for interactive Swagger docs.

### Running with Docker

```bash
docker build -t schema-matching-service .
docker run -p 8000:8000 --env-file .env schema-matching-service
```

### Running tests

```bash
pytest -v
```

## API walkthrough

1. **Generate raw sources only** (optional, for inspection):
   `POST /data/generate {"seed": 42, "write_to_disk": true}`

2. **Start a full pipeline run**:
   `POST /matching/run {"seed": 42, "persist": true}` → `{"run_id": "...", "status": "queued"}`

3. **Poll status**: `GET /matching/runs/{run_id}` until `"status": "succeeded"`.

4. **Inspect results**:
   - `GET /matching/runs/{run_id}/mappings` — every column's mapping decision
   - `GET /matching/runs/{run_id}/retrieval` — raw BM25+embedding candidate scores
   - `GET /matching/runs/{run_id}/gl-rollup` — ledger→P&L-category classifications
   - `GET /matching/runs/{run_id}/evidence` — Postgres-vs-Excel headcount conflict log
   - `GET /matching/runs/{run_id}/validation` — null-rate report per field
   - `GET /matching/runs/{run_id}/anomalies` — MoM statistical outliers
   - `GET /matching/runs/{run_id}/result?limit=&offset=` — paginated final table
   - `GET /matching/runs/{run_id}/download` — final table as CSV

5. **Inspect evaluation & performance**:
   - `GET /matching/runs/{run_id}/evaluation` — full report (mapping / retrieval / GL rollup / final-table accuracy)
   - `GET /matching/runs/{run_id}/evaluation/mapping` — reranker precision/recall/F1 + per-column detail
   - `GET /matching/runs/{run_id}/evaluation/retrieval` — recall@1/@3/@5, MRR
   - `GET /matching/runs/{run_id}/evaluation/gl-rollup` — rollup classifier accuracy + mistakes
   - `GET /matching/runs/{run_id}/evaluation/final-table` — row coverage + per-field MAE/RMSE/MAPE
   - `GET /matching/runs/{run_id}/performance` — per-stage timing/memory/throughput

6. **Operational endpoints**: `GET /health`, `GET /health/ready` (shows whether
   live LLM / real embeddings are active), `GET /metrics` (Prometheus).

## Notes and honest caveats (carried over from the original notebook)

- If `GROQ_API_KEY` is unset, every LLM-backed step (column reranking, GL rollup
  classification, transformation planning) transparently falls back to
  deterministic rule-based logic — the service is fully testable offline.
- `sentence-transformers` needs HuggingFace-hosted weights; if unreachable, the
  retrieval layer automatically falls back to TF-IDF cosine similarity, which is
  meaningfully weaker at catching non-lexical synonyms (e.g. `HC` ↔ `Headcount`).
  `GET /health/ready` reports which backend is actually active.
- Two Postgres tables (`employees`, `plants`) share a column name (`plant_id`),
  so their profiled columns collide under the same `source="postgres"` label in
  the mapping-evaluation ground truth — a known limitation of the synthetic
  schema, not the matcher.
- The evaluation ground truth (`EXPECTED_COLUMN_MAPPING` in `evaluation.py`) only
  covers the columns the generator deliberately labels; a handful of low-signal
  columns (e.g. `Zoho GL`'s `Account`/`Amount`/`Type`) are reported as
  "unlabeled" rather than scored, since there's no unambiguous ground truth for
  them either.


---

## Changes for the leadership demo (AnsimusAi.data)

**Runs survive a restart.** Every run's results are persisted (SQLite) and rebuilt on demand, so a run id in a
URL keeps working after the service restarts. A run whose stored artifacts are incomplete is reported as failed,
never half-served.

**Audit trail.** New read-only endpoints under `/matching/runs/{id}`:

| Endpoint | What it returns |
|---|---|
| `GET /evidence?metric=&period=&company=` | What each source said, the value chosen, the rule, and the source rows or formula behind it. Without parameters it still returns the headcount log, so existing clients work. |
| `GET /source-values?field=&relation=` | Every source's value before fusion, for every field and month (`single_source`, `agree`, `conflict`, `fallback`, `missing`). |
| `GET /lineage?field=&period=&company=` | Source table, columns and row ids (capped at 30) behind each base value; formula and inputs for computed ones. |
| `GET /ledger-totals` | Net amount per ledger per month from Tally. |
| `GET /feeds`, `GET /feeds/{name}` | Synthetic supplementary feeds: `survey_nps`, `price_index`, `supplier_spend`, `working_capital`. They bypass schema matching. Supplier amounts reconcile to cost of revenue. |
| `GET /export/advisor` | The payload AnsimusAi.CxO ingests (`POST /cxo/ingest`), with a data hash. |

**Months.** `POST /matching/run` accepts `months` (3 to 60, default 12, window always ends 2024-12). Use 13 or more
for year-on-year metrics; 24 or more for the advisor to give anything above "low" confidence.

**Two data fixes** (both change numbers):
1. Exact duplicate Tally vouchers are now removed. One duplicate previously inflated a month's cost of revenue by almost half.
2. NRR is read from Zoho Books first and the Excel workbook second. Missing NRR fell from about 14% to 0% where both agree.

**Metric definitions** now mean what they say and match the advisor: `YoY_Rev_Growth` is 12 months back (empty for the
first 12 months), `MoM_Rev_Growth` is the old behaviour, `SM_Efficiency` is revenue / S&M, `SM_Incremental_Efficiency`
is the old `SM_Efficiency`, and `Rule_of_40` is YoY growth + operating margin.

Port: this service uses 8000; the advisor uses 8001.

Tests: `tests/test_audit_trail.py` (real generator and cleaners). Run `python -m pytest tests -q` with the full requirements installed.

---

## The live data is Meridian Works Ltd

The generator now simulates one company, **Meridian Works Ltd** (auto components; plants in Pune, Chennai and
Aurangabad), instead of three placeholder firms. Its name, source-system codes and spellings live in one place
(`COMPANY`, `COMPANY_CODE`, `BRANCH_ALIAS`, `COMPANY_NORMALIZE` in `app/core/data_generator.py`); the executor and
lineage read from there. History defaults to 24 months (ending 2024-12) so year-on-year metrics exist and the advisor's
confidence is not capped. Customer and headcount sources now track the ground-truth counts month by month.

Load it into the advisor: `python scripts/seed_meridian.py --advisor http://localhost:8001`.

## Used by the CxO advisor

`cxo_advisor` calls `POST /matching/run`, `GET /matching/runs/{id}` and `GET /matching/runs/{id}/export/advisor`
on this service (default port 8000) to obtain the synthetic Meridian data. Start this service first.
