from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class RunPipelineRequest(BaseModel):
    seed: int = Field(42, description="Random seed for synthetic source generation; same seed -> identical inputs.")
    anomaly_z_threshold: float = Field(2.5, gt=0, description="Z-score threshold for the month-over-month anomaly detector.")
    persist: bool = Field(True, description="Whether to durably persist this run's results to SQLite.")
    months: int = Field(24, ge=3, le=60, description="Months of synthetic history ending 2024-12. Use 13 or more for year-on-year metrics.")


class RunPipelineResponse(BaseModel):
    run_id: str
    status: Literal["queued", "running", "succeeded", "failed"]
    message: str


class RunStatusResponse(BaseModel):
    run_id: str
    seed: int
    status: Literal["queued", "running", "succeeded", "failed"]
    started_at: str
    finished_at: Optional[str] = None
    error: Optional[str] = None
    summary: Optional[dict[str, Any]] = None


class MappingDecisionOut(BaseModel):
    source: str
    column: str
    target_field: Optional[str]
    mapping_type: str
    confidence: float
    reasoning: str


class RetrievalCandidateOut(BaseModel):
    target_field: str
    lexical: float
    semantic: float
    structural: float
    fused: float


class RetrievalRowOut(BaseModel):
    source: str
    column: str
    serialized: str
    candidates: list[RetrievalCandidateOut]


class EvidenceRowOut(BaseModel):
    Company: str
    Period: str
    field: str
    chosen_value: Optional[float]
    confidence: float
    note: str
    postgres_value: Optional[float] = None
    excel_manual_value: Optional[float] = None


class AnomalyOut(BaseModel):
    Company: str
    Period: str
    field: str
    z_score: float
    note: str


class GenerateDataRequest(BaseModel):
    seed: int = Field(42, description="Random seed for synthetic source generation.")
    write_to_disk: bool = Field(False, description="If true, also write CSV/XLSX files under the configured data directory.")


class GenerateDataResponse(BaseModel):
    seed: int
    shapes: dict[str, list[int]]
    written_paths: dict[str, str] = Field(default_factory=dict)


class ErrorResponse(BaseModel):
    error: str
    detail: Optional[str] = None
    request_id: Optional[str] = None
