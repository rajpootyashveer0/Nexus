"""Environment settings for Nexus AI Service."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """AI Service configuration."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    service_name: str = "nexus-ai"
    environment: str = "development"
    log_level: str = "INFO"

    database_url: str = "postgresql://nexus:change_me_in_env@localhost:5432/nexus"
    redis_url: str = "redis://localhost:6379/0"
    core_api_url: str = "http://localhost:8000"
    internal_auth_secret: str | None = None
    kafka_bootstrap_servers: str = "localhost:19092"
    kafka_enabled: bool = False

    embedding_provider: str = "local"
    embedding_model: str = "local-hash-384"
    embedding_api_base: str = "https://api.openai.com/v1"
    embedding_api_key: str | None = None
    embedding_dim: int = 384

    llm_provider: str = "local"
    llm_model: str = "local-extractive-v1"
    llm_api_base: str = "https://api.openai.com/v1"
    llm_api_key: str | None = None

    opensearch_url: str | None = None
    opensearch_index: str = "nexus_chunks"

    otel_exporter_otlp_endpoint: str | None = None
    otel_enabled: bool = True


@lru_cache
def get_settings() -> Settings:
    """Return cached settings."""
    return Settings()
