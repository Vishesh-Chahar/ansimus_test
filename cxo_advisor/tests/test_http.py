"""The new data endpoints, called over HTTP (not just through the runtime)."""
import json, os, sys, tempfile
from pathlib import Path

os.environ.setdefault("ANSIMUS_DATA_DIR", tempfile.mkdtemp(prefix="ax-http-"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient  # noqa: E402
import main  # noqa: E402

FX = Path(__file__).parent / "fixtures" / "pilot_export_24.json"


def test_series_and_baseline_over_http():
    c = TestClient(main.app)
    r = c.post("/cxo/ingest", json={**json.loads(FX.read_text()), "consolidate_as": "Meridian Works Ltd"})
    assert r.status_code == 200, r.text
    s = c.get("/cxo/series", params={"company": "Meridian Works Ltd"})
    assert s.status_code == 200 and s.json()["months"] == 24
    assert 30 < s.json()["rows"][-1]["GrossMargin_pct"] < 50
    b = c.get("/cxo/baseline", params={"company": "Meridian Works Ltd"})
    assert b.status_code == 200 and b.json()["n"] == 23 and len(b.json()["nps"]) == 24
    assert c.get("/cxo/series", params={"company": "Nobody Ltd"}).status_code == 422
    # bootstrap is a no-op when data exists, and must not try to reach a pilot
    boot = c.post("/cxo/bootstrap", json={})
    assert boot.status_code == 200 and boot.json()["seeded"] is False
