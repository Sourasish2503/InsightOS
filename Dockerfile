# InsightOS churn API.
#
# The model is not in Git, so build it first (see docs/module4-api.md):
#   python -m insightos.models.churn --no-mlflow
#   python -m insightos.models.explain
# Then:
#   docker build -t insightos-api .
#   docker run --rm -p 8000:8000 insightos-api
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    INSIGHTOS_MODEL_DIR=/app/models

WORKDIR /app

# Dependencies first, so this layer is cached when only the code changes.
COPY requirements-api.txt .
RUN pip install -r requirements-api.txt

COPY pyproject.toml .
COPY src ./src
RUN pip install --no-deps .

# Only the three files the API reads.
COPY models/churn_pipeline_v1.joblib models/metrics_v1.json models/explain_background_v1.json ./models/

# Run as a normal user, not root.
RUN useradd --create-home --uid 1000 app
USER app

EXPOSE 8000

# The slim image has no curl, so the health check uses Python.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"

CMD ["uvicorn", "insightos.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
