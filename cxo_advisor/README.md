# AnsimusAi.CxO (the advisor)

Original service plus the Meridian additions. See `BUILD_NOTES.md` (one level up) for what was verified and what was not.

## Run

```
pip install -r requirements.txt
cp .env.example .env        # add GROQ_API_KEY to enable /chat and /cxo/ask
python main.py              # listens on 8001; AnsimusAi.data stays on 8000
```
Without a Groq key everything except `/chat` and `/cxo/ask` works, and `/health` says so.

## Connect it to AnsimusAi.data

```
# 1. In AnsimusAi.data: start a run with 24 months and note the run id
curl -X POST localhost:8000/matching/run -H 'content-type: application/json' -d '{"months": 24}'

# 2. Pull it into the advisor (units, periods and metric definitions are converted for you)
curl -X POST localhost:8001/cxo/ingest/from-pilot -H 'content-type: application/json' \
     -d '{"run_id": "<run id>", "consolidate_as": "Meridian Works Ltd"}'

# 3. Ask for a scenario: moves is a list; an empty list is the no-change forecast
curl -X POST localhost:8001/cxo/scenario -H 'content-type: application/json' \
     -d '{"horizon_months": 6, "moves": [{"type": "switch_supplier", "payload": {}}]}'
```

## New endpoints (`/cxo`)

`POST /ingest`, `POST /ingest/from-pilot`, `GET /companies`, `GET /moves`, `POST /workspaces`,
`POST /scenario`, `GET /scenario/{id}`, `POST /scenario/{id}/rerun`, `GET /drivers`, `POST /ask`,
`POST /decisions/{workspace}/{step}/meta`, `GET /decisions/log`, `POST /decisions/compare`, `GET /decisions/learning`.

## Behaviour worth knowing

* A scenario is a no-change forecast (small ridge VAR) plus engine-estimated effects that arrive after each move's lead time.
  The engines are hand-built rules, several calibrated for B2B SaaS; they are used for direction and size of change only.
* Confidence is capped by history (under 18 months: low; under 36: medium) and downgraded if the forecast fails a backtest
  against "nothing changes". The range reflects forecast uncertainty only.
* `placebo_passed` is a backtest result, not the DoWhy placebo refutation. The field name is kept for contract compatibility.
* Guardrails: **hard** rules can never be forced; **soft** rules need `override_reason`, which is logged. The language model can never force.
* Every scenario has an id derived from its inputs and data hash; `rerun` recomputes from the stored data and says whether the result is identical.
* The workspace baseline is a protected first step. Moves that cannot be applied are now rejected instead of being recorded as applied.
* Memory now labels engine outputs as **simulated**. Only `POST /decisions/compare` writes an **observed** outcome.
* Ingested entities are added beside the SEC data and excluded from the SEC-only analyses (`ALL`, the DoubleML fit, `real_all`).
* Move lead times, ramps, people, process and costs in `MOVE_CATALOG` are placeholders to agree with the team.

Tests: `python -m pytest tests -q` (see `tests/README.md`).
`main.py.diff` shows every change made to the original `main.py`.

## Running on its own (with the React UI and the data service as separate processes)

    pip install -r requirements.txt          # or the lean set: fastapi uvicorn pandas numpy scipy scikit-learn statsmodels networkx httpx python-dotenv groq langgraph
    uvicorn main:app --port 8001

On first use the UI calls `POST /cxo/bootstrap`. That asks the data service (`ANSIMUS_PILOT_URL`, default
`http://localhost:8000`) for a synthetic Meridian run, ingests it, and the screens then read:

- `GET /cxo/series`    monthly history, derived metrics in percent, supplier spend
- `GET /cxo/baseline`  cost/admin/S&M shares, trends, volatility, cash conversion, margin bridge, NPS

`ANSIMUS_DATA_DIR` moves the `data/` folder (default: next to `main.py`). Start the data service first.
Tests: `python -m pytest tests -q`.

### Decision packs (director screens)

`GET /cxo/decision-pack?chair=ops|finance|commercial&horizon_months=6` returns everything a director screen shows after the history charts:
the belief set against the data, the options, each option's projected outcome, the engine's own confidence and its range, what each option
takes, how it touches the other functions, the ranked next actions, what was left out and why. Code: `meridian_decisions.py`.

- **Outcomes come only from the scenario engine** (`POST /cxo/scenario`); the pack never simulates. The same run ids work with `/cxo/scenario/{id}/rerun`.
- **Sizes come from the data where they can**: cost-of-revenue drift of the last six months, supplier share of cost from the supplier records,
  the rise in admin cost (3-month averages; no option is offered if admin has not risen). Percent price/saving figures are named proposals and the pack says so (`sizing`).
- **Confidence is the engine's** (history length, backtest against "nothing changes", range width). Options that rest on an assumed response
  (price elasticity, the customer-score effect of on-time delivery) are marked `evidence: "assumed"` and weighted 0.5 in the ranking.
- Each option reports whether its effect is larger than the forecast's own range (`distinguishable_from_noise`).
- Levers with no calibrated engine (retention offer, new-customer push, interviews) appear under `not_modelled` with the reason, never with an invented effect.
- Free cash flow is derived (operating income x the latest cash conversion); the response says so under `provenance`.
