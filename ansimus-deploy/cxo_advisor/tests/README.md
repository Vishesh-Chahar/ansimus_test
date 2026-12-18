# Advisor tests

Run from `cxo_advisor/`:  `python -m pytest tests -q`

They need only numpy, pandas and pytest. `adv_harness.py` extracts the REAL engine, guardrail, cascade-edge,
replay and decision-library code out of `main.py` with `ast` and runs it, so these tests exercise the shipped code
without FastAPI, pydantic, Groq or langgraph. Only `run_engine` is a thin stand-in (the real one validates inputs
with pydantic). Fixtures are real exports from AnsimusAi.data (`GET /matching/runs/{id}/export/advisor`).

Not covered (needs the real stack): application start-up, the HTTP routes, and `/ask` against a live model.
