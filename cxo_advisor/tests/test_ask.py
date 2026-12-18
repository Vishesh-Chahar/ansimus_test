"""/cxo/ask: what the API returns without a key, and with a (stubbed) model, so the screen always has something to show."""
import json, os, sys, tempfile
from pathlib import Path

os.environ.setdefault("ANSIMUS_DATA_DIR", tempfile.mkdtemp(prefix="ax-ask-"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
import main  # noqa: E402

FX = Path(__file__).parent / "fixtures" / "pilot_export_24.json"


@pytest.fixture(scope="module")
def client():
    c = TestClient(main.app)
    assert c.post("/cxo/ingest", json={**json.loads(FX.read_text()), "consolidate_as": "Meridian Works Ltd"}).status_code == 200
    return c


def test_without_a_key_the_api_says_so_in_the_check_reason(client, monkeypatch):
    monkeypatch.setattr(main.MERIDIAN.ctx, "groq_ready", lambda: False)
    r = client.post("/cxo/ask", json={"question": "Why did margin fall?"})
    j = r.json()
    assert r.status_code == 200 and j["route"] == "unavailable" and j["headline"] == ""
    assert "GROQ_API_KEY" in j["check"]["reason"]


def test_with_a_model_the_answer_carries_readable_evidence(client, monkeypatch):
    rt = main.MERIDIAN
    scn = rt.scenario("Meridian Works Ltd", [{"type": "change_cost_of_revenue", "payload": {"percent": -2}}], 6)

    def fake_chat(message, session_id, background_tasks):
        return {"reply": "Holding cost of revenue lifts margin. The scenario engine puts gross margin higher by June. Treat it as direction, not a forecast.",
                "trace": [{"tool": "run_meridian_scenario", "args": {"moves": []}, "result": json.dumps(scn, default=str)}]}

    monkeypatch.setattr(rt.ctx, "groq_ready", lambda: True)
    monkeypatch.setattr(rt.ctx, "chat", fake_chat)
    j = client.post("/cxo/ask", json={"question": "What if we cut cost of revenue by 2%?"}).json()
    assert j["route"] == "what_if" and j["check"]["passed"] is True
    assert j["headline"].startswith("Holding cost of revenue lifts margin.")
    ev = json.loads(j["evidence"][0]["summary"])                  # parseable, not a 300-character cut of the full JSON
    assert ev["scenario_run_id"] == scn["scenario_run_id"] and ev["final"]["GrossMargin_pct"] == scn["path"][-1]["GrossMargin_pct"]
    assert any("confidence" in x.lower() for x in j["limits"]) and j["answer_run_id"].startswith("ask_")
