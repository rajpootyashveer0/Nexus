FROM python:3.13-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    RUNBOOKS_DIR=/app/runbooks

COPY services/incident-engine/pyproject.toml ./
RUN pip install --no-cache-dir .

COPY services/incident-engine/app ./app
COPY docs/runbooks ./runbooks

EXPOSE 8006

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8006"]
