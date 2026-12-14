"""Configuration shared by the CLI and server."""

import os
from pathlib import Path

from dotenv import dotenv_values
from pydantic import BaseModel, Field, SecretStr, model_validator

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class Settings(BaseModel):
    google_api_key: SecretStr = SecretStr("")
    gemini_model: str = "gemini-3.1-flash-lite"
    groq_api_key: SecretStr = SecretStr("")
    groq_model: str = "openai/gpt-oss-20b"
    adzuna_app_id: SecretStr = SecretStr("")
    adzuna_app_key: SecretStr = SecretStr("")
    theirstack_api_key: SecretStr = SecretStr("")
    llm_timeout: float = Field(35, gt=0, le=180)
    llm_attempts: int = Field(2, ge=1, le=4)
    jobs_timeout: float = Field(12, gt=0, le=60)
    jobs_attempts: int = Field(2, ge=1, le=4)
    min_postings: int = Field(20, ge=1, le=400)
    target_postings: int = Field(40, ge=1, le=400)
    jobs_page_size: int = Field(25, ge=1, le=50)
    tool_call_limit: int = Field(6, ge=1, le=15)
    batch_size: int = Field(16, ge=1, le=50)
    batch_workers: int = Field(2, ge=1, le=8)
    memory_path: Path = PROJECT_ROOT / ".talentscope" / "preferences.sqlite3"
    frontend_dist: Path = PROJECT_ROOT / "frontend" / "dist"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    max_request_bytes: int = Field(16_384, ge=4_096, le=65_536)
    run_starts_per_ip_hour: int = Field(12, ge=1, le=100)
    run_starts_per_hour: int = Field(40, ge=1, le=200)
    max_active_runs: int = Field(3, ge=1, le=8)
    run_ttl_seconds: int = Field(3_600, ge=60, le=14_400)

    @model_validator(mode="after")
    def check_sample_size(self):
        if self.min_postings > self.target_postings:
            raise ValueError("MIN_POSTINGS must be at most TARGET_POSTINGS")
        if self.target_postings > self.jobs_page_size * self.tool_call_limit * 3:
            raise ValueError("TARGET_POSTINGS exceeds the total search budget")
        return self

    @classmethod
    def load(cls) -> "Settings":
        source = {**dotenv_values(PROJECT_ROOT / ".env"), **os.environ}
        return cls(
            **{
                field: source[field.upper()]
                for field in cls.model_fields
                if source.get(field.upper()) not in (None, "")
                or (field == "cors_origins" and source.get(field.upper()) == "")
            }
        )

    @property
    def adzuna_configured(self) -> bool:
        return bool(
            self.adzuna_app_id.get_secret_value() and self.adzuna_app_key.get_secret_value()
        )

    @property
    def theirstack_configured(self) -> bool:
        return bool(self.theirstack_api_key.get_secret_value())

    @property
    def jobs_configured(self) -> bool:
        return self.adzuna_configured or self.theirstack_configured
