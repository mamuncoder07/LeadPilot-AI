"""Application configuration loaded from environment variables."""

import logging
from functools import lru_cache
from typing import Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for LeadPilot AI."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "LeadPilot AI"
    business_name: str = "LeadPilot AI"
    app_version: str = "0.2.0"
    app_env: str = "development"
    log_level: str = "INFO"

    database_url: str = "sqlite:///./leadpilot.db"

    gemini_api_key: Optional[str] = None
    gemini_model: str = "gemini-2.5-flash"
    qualification_prompt_version: str = "v2"

    auto_process_webhooks: bool = True
    automated_messages_per_24h: int = 3
    duplicate_outreach_window_hours: int = Field(default=24, ge=0, le=87600)
    clarification_timeout_hours: int = 24
    confidence_handover_threshold: float = 0.70

    @field_validator("business_name")
    @classmethod
    def normalize_business_name(cls, value: str) -> str:
        return " ".join(value.split()) or "LeadPilot AI"


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()


def configure_logging(log_level: str = "INFO") -> None:
    """Configure application-wide structured logging."""
    numeric_level = getattr(logging, log_level.upper(), logging.INFO)
    logging.basicConfig(
        level=numeric_level,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
