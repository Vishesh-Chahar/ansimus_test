from __future__ import annotations

from fastapi import APIRouter

from app.config import get_settings
from app.core.data_generator import generate_synthetic_sources
from app.models.schemas import GenerateDataRequest, GenerateDataResponse

router = APIRouter(prefix="/data", tags=["data"])


@router.post("/generate", response_model=GenerateDataResponse)
def generate_data(payload: GenerateDataRequest) -> GenerateDataResponse:
    """Generates the four synthetic source systems (Tally, Zoho, Postgres
    extract, Excel KPI workbook) for a given seed, optionally writing them to
    disk under DATA_DIR. Useful for inspecting raw inputs independent of a
    full pipeline run."""
    settings = get_settings()
    outdir = f"{settings.data_dir}/seed_{payload.seed}" if payload.write_to_disk else None
    bundle = generate_synthetic_sources(seed=payload.seed, outdir=outdir)
    return GenerateDataResponse(
        seed=payload.seed,
        shapes={k: list(v.shape) for k, v in bundle.sources.items()},
        written_paths=bundle.written_paths,
    )
