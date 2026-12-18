"""Generate Meridian Works Ltd's sources, clean them through the pipeline, and load the result into the advisor.

    python scripts/seed_meridian.py --advisor http://localhost:8001 --months 24

Runs the pipeline in-process (no pilot server needed) and POSTs the same payload that
GET /matching/runs/{id}/export/advisor returns to the advisor's /cxo/ingest.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx  # noqa: E402

from app.core import explain  # noqa: E402
from app.core.pipeline import run_pipeline  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--advisor", default="http://localhost:8001")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--months", type=int, default=24)
    ap.add_argument("--dry-run", action="store_true", help="write meridian_payload.json instead of posting")
    a = ap.parse_args()
    result = run_pipeline(seed=a.seed, run_id=f"meridian-{a.seed}-{a.months}", months=a.months)
    payload = explain.export_for_advisor(result, result["run_id"])
    if a.dry_run:
        Path("meridian_payload.json").write_text(json.dumps(payload))
        print("wrote meridian_payload.json", payload["companies"], payload["months"], "months")
        return
    r = httpx.post(f"{a.advisor.rstrip('/')}/cxo/ingest", json=payload, timeout=60)
    print(r.status_code, json.dumps(r.json(), indent=2)[:1500])


if __name__ == "__main__":
    main()
