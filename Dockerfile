FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# System dependencies: PostgreSQL client lib, curl for healthchecks, Tesseract OCR (EN + AR)
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    libpq5 \
    tesseract-ocr \
    tesseract-ocr-ara \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies first for better layer caching
COPY pyproject.toml requirements.txt ./
RUN pip install --upgrade pip && pip install --no-cache-dir -r requirements.txt

# Copy application code, verified knowledge base, synthetic test docs, eval data, and scripts
ENV APP_ROOT=/app
COPY src/ ./src/
COPY data/knowledge_base/ ./data/knowledge_base/
COPY data/synthetic_docs/ ./data/synthetic_docs/
COPY data/eval/ ./data/eval/
COPY scripts/ ./scripts/

# Install package in editable mode pointing to /app/src without re-downloading deps
RUN pip install --no-cache-dir --no-deps --no-build-isolation -e .

# Create non-root runtime user and writable uploads directory
RUN useradd --create-home --shell /bin/bash appuser \
    && mkdir -p /app/data/uploads \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000 8501

HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/health || exit 1

CMD ["uvicorn", "egypt_navigator.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
