"""Configuration for Telemetry Processor service."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Telemetry processor settings loaded from environment variables."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    service_name: str = "nexus-telemetry-processor"
    environment: str = "development"
    log_level: str = "INFO"

    kafka_bootstrap_servers: str = "localhost:19092"
    kafka_group_id: str = "nexus-telemetry-processor-v1"
    kafka_enabled: bool = True

    anomaly_service_url: str = "http://localhost:8005"
    error_rate_slo: float = 0.05
    p95_latency_slo_ms: float = 800.0
    window_size: int = 200

    otel_exporter_otlp_endpoint: str | None = None
    otel_enabled: bool = True


@lru_cache
def get_settings() -> Settings:
    """Return cached settings."""
    return Settings()
