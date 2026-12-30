"""Application settings loaded strictly from environment variables."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Core API configuration."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    service_name: str = "nexus-core-api"
    environment: str = "development"
    log_level: str = "INFO"

    database_url: str = "postgresql+asyncpg://nexus:change_me_in_env@localhost:5432/nexus"
    redis_url: str = "redis://localhost:6379/0"

    # OIDC verification (used when direct Bearer tokens are verified by Core API)
    oidc_issuer_url: str = "http://localhost:5556/dex"
    oidc_jwks_url: str = "http://localhost:5556/dex/keys"
    oidc_audience: str = "nexus-web"

    # Shared HMAC secret for gateway-asserted identity headers (optional in direct-JWT mode)
    internal_auth_secret: str | None = None

    # Kafka event bus
    kafka_bootstrap_servers: str = "localhost:19092"
    kafka_enabled: bool = False

    # OpenTelemetry
    otel_exporter_otlp_endpoint: str | None = None
    otel_enabled: bool = True

    # Default quotas for newly created organizations
    default_max_workspaces: int = 10
    default_max_pages: int = 500
    default_max_requests_per_minute: int = 300
    default_monthly_ai_budget_usd: float = 25.0


@lru_cache
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()

