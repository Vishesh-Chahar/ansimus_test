from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="module")
def client():
    # Using the context-manager form ensures the lifespan (which creates the
    # SQLite schema via init_db()) actually runs before any request is made.
    with TestClient(app) as c:
        yield c


def test_health(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_readiness(client):
    resp = client.get("/health/ready")
    assert resp.status_code == 200
    body = resp.json()
    assert "using_live_llm" in body
    assert "embedding_backend" in body


def test_generate_data(client):
    resp = client.post("/data/generate", json={"seed": 3, "write_to_disk": False})
    assert resp.status_code == 200
    body = resp.json()
    assert body["seed"] == 3
    assert "tally" in body["shapes"]


def _wait_for_completion(client, run_id: str, timeout_s: float = 60.0) -> dict:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        resp = client.get(f"/matching/runs/{run_id}")
        body = resp.json()
        if body["status"] in ("succeeded", "failed"):
            return body
        time.sleep(0.5)
    raise TimeoutError(f"run {run_id} did not finish within {timeout_s}s")


def test_full_run_lifecycle(client):
    start = client.post("/matching/run", json={"seed": 42, "persist": True})
    assert start.status_code == 202
    run_id = start.json()["run_id"]

    status = _wait_for_completion(client, run_id)
    assert status["status"] == "succeeded", status

    mappings = client.get(f"/matching/runs/{run_id}/mappings")
    assert mappings.status_code == 200
    assert len(mappings.json()) > 0

    retrieval = client.get(f"/matching/runs/{run_id}/retrieval")
    assert retrieval.status_code == 200
    assert len(retrieval.json()) > 0
    assert "candidates" in retrieval.json()[0]

    evaluation = client.get(f"/matching/runs/{run_id}/evaluation")
    assert evaluation.status_code == 200
    assert "mapping" in evaluation.json()
    assert "retrieval" in evaluation.json()

    performance = client.get(f"/matching/runs/{run_id}/performance")
    assert performance.status_code == 200
    assert performance.json()["total_wall_clock_seconds"] > 0

    result = client.get(f"/matching/runs/{run_id}/result?limit=5")
    assert result.status_code == 200
    assert len(result.json()["rows"]) <= 5

    download = client.get(f"/matching/runs/{run_id}/download")
    assert download.status_code == 200
    assert download.headers["content-type"].startswith("text/csv")


def test_metrics_endpoint_exposes_prometheus_format(client):
    resp = client.get("/metrics")
    assert resp.status_code == 200
    assert b"http_requests_total" in resp.content or b"# HELP" in resp.content


def test_unknown_run_returns_404(client):
    resp = client.get("/matching/runs/does-not-exist")
    assert resp.status_code == 404
