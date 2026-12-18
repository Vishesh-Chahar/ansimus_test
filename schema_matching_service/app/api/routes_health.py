from __future__ import annotations

from fastapi import APIRouter

from app.config import get_settings
from app.core.llm_layer import GroqClientWrapper
from app.core.schema_profiler import get_embed_backend

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict:
    """Liveness probe: process is up."""
    return {"status": "ok"}


@router.get("/health/ready")
def readiness() -> dict:
    """Readiness probe: reports which optional backends are actually active
    (live LLM vs deterministic fallback, real embeddings vs TF-IDF fallback)
    so operators can tell at a glance which mode the service is running in."""
    settings = get_settings()
    llm_client = GroqClientWrapper()
    return {
        "status": "ready",
        "environment": settings.environment,
        "using_live_llm": llm_client.using_live_llm,
        "llm_model": llm_client.model if llm_client.using_live_llm else None,
        "embedding_backend": get_embed_backend(),
    }
