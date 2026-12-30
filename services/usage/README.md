# Nexus Usage & Cost Aggregator

Consumes `nexus.usage.logged` events from Kafka, aggregates daily token counts, cache hits, latency, and USD cost into PostgreSQL (`ai_usage_daily`), and updates Redis monthly spend counters for fast budget enforcement.

## Local Development

```bash
python -m venv .venv
pip install -e ".[dev]"
uvicorn app.main:app --port 8003
```

## Testing & Linting

```bash
ruff check app tests
pytest
```
