# Nexus Indexer Worker

Consumes `nexus.page.updated`, `nexus.page.shared`, and `nexus.index.requested` events from Kafka, chunks page content, generates embeddings, attaches authoritative `acl_tags`, and writes to `document_chunks` (`pgvector` + PostgreSQL FTS, plus optional OpenSearch).

## Local Development

```bash
python -m venv .venv
pip install -e ".[dev]"
uvicorn app.main:app --port 8002
```

## Testing & Linting

```bash
ruff check app tests
pytest
```
