"""Configuration for Incident Engine service."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_RUNBOOKS_DIR = str(Path(__file__).resolve().parents[3] / "docs" / "runbooks")


class Settings(BaseSettings):
    """Incident engine configuration."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    service_name: str = "nexus-incident-engine"
    environment: str = "development"
    log_level: str = "INFO"

    database_url: str = ""
    kafka_bootstrap_servers: str = "localhost:19092"
    kafka_group_id: str = "nexus-incident-engine-v1"
    kafka_enabled: bool = True

    remediator_url: str = "http://localhost:8007"
    internal_auth_secret: str | None = None
    runbooks_dir: str = DEFAULT_RUNBOOKS_DIR

    otel_exporter_otlp_endpoint: str | None = None
    otel_enabled: bool = True


@lru_cache
def get_settings() -> Settings:
    """Return cached settings."""
    return Settings()
