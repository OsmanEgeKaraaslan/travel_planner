FROM python:3.12-slim@sha256:a0f57064cbdcd6285fa45f51237ab0b35ea8ebaed06a1f5973e89e19dfb86704 AS base
WORKDIR /app
RUN pip install --no-cache-dir uv==0.13.5
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY app ./app
COPY alembic.ini ./
COPY migrations ./migrations
COPY data ./data
ENV PATH="/app/.venv/bin:$PATH"
ENV PYTHONPATH="/app" PYTHONDONTWRITEBYTECODE=1
RUN useradd --create-home travel
USER travel
CMD ["uvicorn", "app.main:app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]

FROM base AS test
USER root
RUN uv sync --frozen --all-extras --group dev --no-install-project
COPY tests ./tests
USER travel
CMD ["pytest", "-q", "-p", "no:cacheprovider"]

FROM base AS ingest
USER root
RUN uv sync --frozen --extra embeddings --no-dev --no-install-project \
    && mkdir -p /models /reports && chown travel:travel /models /reports
USER travel
ENTRYPOINT ["python", "-m", "app.ingestion.cli"]

FROM ingest AS search
ENTRYPOINT []
CMD ["uvicorn", "app.main:app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
