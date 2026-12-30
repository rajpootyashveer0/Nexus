"""Configuration for Usage & Cost Aggregator service."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Usage service configuration."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    service_name: str = "nexus-usage"
    environment: str = "development"
    log_level: str = "INFO"

    database_url: str = "postgresql://nexus:change_me_in_env@localhost:5432/nexus"
    redis_url: str = "redis://localhost:6379/0"
    kafka_bootstrap_servers: str = "localhost:19092"
    kafka_group_id: str = "nexus-usage-v1"
    kafka_enabled: bool = True

    otel_exporter_otlp_endpoint: str | None = None
    otel_enabled: bool = True


@lru_cache
def get_settings() -> Settings:
    """Return cached settings."""
    return Settings()
