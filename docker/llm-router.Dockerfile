# ─── LLM Router Dockerfile ──────────────────────────────────────────────────
# Runs the centralized LLM routing service with Redis-backed lease queue.
# This is the ONLY container that receives provider API keys.

FROM python:3.11-slim

LABEL maintainer="Quantioa Team"

RUN groupadd -r quantioa && useradd -r -g quantioa -m quantioa

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src/ ./src/
COPY config/ ./config/

# Install dependencies (includes PyYAML for manifest parsing)
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir "." pyyaml

ENV PYTHONPATH=/app/src
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

USER quantioa

HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD python -c "import httpx; r = httpx.get('http://localhost:8000/health'); r.raise_for_status()" || exit 1

EXPOSE 8000

CMD ["uvicorn", "quantioa.services.llm_router.main:app", "--host", "0.0.0.0", "--port", "8000"]
