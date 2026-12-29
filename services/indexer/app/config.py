"""Environment configuration for the Nexus Indexer Worker."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Indexer configuration."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    service_name: str = "nexus-indexer"
    environment: str = "development"
    log_level: str = "INFO"

    database_url: str = "postgresql://nexus:change_me_in_env@localhost:5432/nexus"
    kafka_bootstrap_servers: str = "localhost:19092"
    kafka_group_id: str = "nexus-indexer-v1"
    kafka_enabled: bool = True

    embedding_provider: str = "local"
    embedding_model: str = "local-hash-384"
    embedding_api_base: str = "https://api.openai.com/v1"
    embedding_api_key: str | None = None
    embedding_dim: int = 384

    opensearch_url: str | None = None
    opensearch_index: str = "nexus_chunks"

    chunk_size: int = 500
    chunk_overlap: int = 80

    otel_exporter_otlp_endpoint: str | None = None
    otel_enabled: bool = True


@lru_cache
def get_settings() -> Settings:
    """Return cached settings."""
    return Settings()
