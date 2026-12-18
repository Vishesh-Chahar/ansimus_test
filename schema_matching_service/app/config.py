"""Centralized application configuration.

All configuration is read from environment variables (optionally via a `.env`
file). Nothing sensitive is hardcoded here — in particular, the Groq API key
must be supplied through the environment (`GROQ_API_KEY`). If it is absent,
the LLM layer transparently falls back to deterministic rule-based logic.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- App identity ---
    app_name: str = "schema-matching-service"
    environment: str = "development"

    # --- Logging ---
    log_level: str = "INFO"
    log_format: str = "json"  # "json" or "text"

    # --- LLM (Groq) ---
    groq_api_key: str | None = None
    groq_model: str = "llama-3.3-70b-versatile"
    groq_timeout_seconds: float = 30.0

    # --- Pipeline defaults ---
    retrieval_top_k: int = 5
    anomaly_z_threshold: float = 2.5
    default_seed: int = 42

    # --- Storage ---
    data_dir: str = "./var/data"
    db_path: str = "./var/db/pipeline_registry.sqlite"

    # --- Server ---
    host: str = "0.0.0.0"
    port: int = 8000  # AnsimusAi.CxO (the advisor) uses 8001 so both can run together
    cors_origins: str = "*"

    @property
    def cors_origin_list(self) -> list[str]:
        if self.cors_origins.strip() == "*":
            return ["*"]
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def ensure_dirs(self) -> None:
        Path(self.data_dir).mkdir(parents=True, exist_ok=True)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_dirs()
    return settings
