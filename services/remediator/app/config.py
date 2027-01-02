"""Configuration for Remediator service."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Safe remediator configuration."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    service_name: str = "nexus-remediator"
    environment: str = "development"
    log_level: str = "INFO"

    database_url: str = ""
    redis_url: str = ""
    kafka_bootstrap_servers: str = "localhost:19092"
    kafka_enabled: bool = False

    incident_engine_url: str = "http://localhost:8006"
    internal_auth_secret: str | None = None

    otel_exporter_otlp_endpoint: str | None = None
    otel_enabled: bool = True


@lru_cache
def get_settings() -> Settings:
    """Return cached settings."""
    return Settings()
