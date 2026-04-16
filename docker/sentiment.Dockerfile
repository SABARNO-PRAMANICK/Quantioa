# ─── Sentiment Service Dockerfile ───────────────────────────────────────────
# Runs the Perplexity Sonar Pro sentiment refresh loop (no HTTP server).
# Writes results to Redis every SENTIMENT_INTERVAL_HOURS.

FROM python:3.11-slim

LABEL maintainer="Quantioa Team"

RUN groupadd -r quantioa && useradd -r -g quantioa -m quantioa

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src/ ./src/

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir "."

ENV PYTHONPATH=/app/src
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

USER quantioa

# No HTTP server — runs the sentiment refresh loop directly as a module
CMD ["python", "-m", "quantioa.services.sentiment.service"]
