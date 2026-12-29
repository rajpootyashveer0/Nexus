# Nexus AI Service

Hybrid search (vector + keyword + RRF + reranking), RAG chat with clickable citations, summarize/rewrite endpoints, strict in-query ACL filtering, and a golden-set evaluation harness (`evals/run_evals.py`).

## Local Development

```bash
python -m venv .venv
pip install -e ".[dev]"
uvicorn app.main:app --port 8001
```

## Testing & Evaluation Gate

```bash
ruff check app evals tests
pytest
python -m evals.run_evals --min-recall 0.85 --max-leaks 0
```
