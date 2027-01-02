"""Configuration for Anomaly Detector service."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Anomaly detector configuration."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    service_name: str = "nexus-anomaly"
    environment: str = "development"
    log_level: str = "INFO"

    kafka_bootstrap_servers: str = "localhost:19092"
    kafka_group_id: str = "nexus-anomaly-v1"
    kafka_enabled: bool = True

    incident_engine_url: str = "http://localhost:8006"

    z_score_threshold: float = 2.5
    error_rate_slo: float = 0.05
    p95_latency_slo_ms: float = 800.0
    ai_spend_slo_usd: float = 5.0
    baseline_window: int = 30

    otel_exporter_otlp_endpoint: str | None = None
    otel_enabled: bool = True


@lru_cache
def get_settings() -> Settings:
    """Return cached settings."""
    return Settings()
