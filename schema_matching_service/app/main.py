"""FastAPI application entrypoint.

Run with:  uvicorn app.main:app --reload
Docs at:   /docs (Swagger) and /redoc
Metrics:   /metrics (Prometheus exposition format)
"""
from __future__ import annotations

import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.responses import Response

from app.api import routes_data, routes_eval, routes_health, routes_pipeline
from app.config import get_settings
from app.core.persistence import init_db
from app.core.timing import HTTP_REQUEST_DURATION, HTTP_REQUESTS_TOTAL
from app.logging_config import configure_logging, get_logger, log_error, log_info, request_id_var

logger = get_logger("api.main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    settings = get_settings()
    init_db()
    log_info(
        logger, "service starting", app_name=settings.app_name, environment=settings.environment,
        log_level=settings.log_level,
    )
    yield
    log_info(logger, "service shutting down")


app = FastAPI(
    title="Schema Matching & Transformation Pipeline API",
    description=(
        "FastAPI service wrapping a retrieval-then-rerank schema-matching pipeline "
        "(BM25 + embeddings -> Groq LLM reranker -> deterministic Polars executor), "
        "with built-in evaluation against synthetic ground truth, retrieval "
        "diagnostics, and per-stage performance instrumentation."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

settings = get_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_context_middleware(request: Request, call_next):
    """Assigns a request_id to every request (propagated via contextvars so
    every log line emitted while handling this request — including deep
    inside the pipeline — carries it), and emits a structured debug tracelog
    with method/path/status/duration for every call."""
    request_id = request.headers.get("x-request-id", str(uuid.uuid4()))
    token = request_id_var.set(request_id)
    t0 = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception as exc:  # noqa: BLE001
        elapsed = time.perf_counter() - t0
        log_error(
            logger, "unhandled exception while processing request", method=request.method,
            path=request.url.path, duration_seconds=round(elapsed, 4), error=str(exc),
        )
        HTTP_REQUESTS_TOTAL.labels(method=request.method, path=request.url.path, status_code=500).inc()
        return JSONResponse(status_code=500, content={"error": "internal_server_error", "detail": str(exc), "request_id": request_id})
    else:
        elapsed = time.perf_counter() - t0
        HTTP_REQUESTS_TOTAL.labels(method=request.method, path=request.url.path, status_code=response.status_code).inc()
        HTTP_REQUEST_DURATION.labels(method=request.method, path=request.url.path).observe(elapsed)
        log_info(
            logger, "request handled", method=request.method, path=request.url.path,
            status_code=response.status_code, duration_seconds=round(elapsed, 4),
        )
        response.headers["x-request-id"] = request_id
        return response
    finally:
        request_id_var.reset(token)


@app.get("/metrics", include_in_schema=False)
def metrics() -> Response:
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/", tags=["health"])
def root() -> dict:
    return {
        "service": settings.app_name,
        "docs": "/docs",
        "metrics": "/metrics",
        "endpoints": {
            "generate_data": "POST /data/generate",
            "start_run": "POST /matching/run",
            "list_runs": "GET /matching/runs",
            "run_status": "GET /matching/runs/{run_id}",
            "run_result": "GET /matching/runs/{run_id}/result",
            "run_download": "GET /matching/runs/{run_id}/download",
            "run_evaluation": "GET /matching/runs/{run_id}/evaluation",
            "run_performance": "GET /matching/runs/{run_id}/performance",
        },
    }


app.include_router(routes_health.router)
app.include_router(routes_data.router)
app.include_router(routes_pipeline.router)
app.include_router(routes_eval.router)
