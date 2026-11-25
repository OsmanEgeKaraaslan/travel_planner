FROM python:3.12-slim@sha256:a0f57064cbdcd6285fa45f51237ab0b35ea8ebaed06a1f5973e89e19dfb86704 AS base
ENV UV_NO_CACHE=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
RUN pip install --no-cache-dir uv==0.13.5
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --extra embeddings --no-install-project
COPY backend/app ./app
COPY backend/migrations ./migrations
COPY backend/alembic.ini ./
COPY backend/data/demo ./data/demo
# Frozen retrieval benchmark: the catalogue refresh re-runs its gates after ingestion.
COPY docs/evaluation/batch3-queries-v2.json ./data/evaluation/
ENV PATH="/app/.venv/bin:$PATH" PYTHONPATH="/app" PYTHONDONTWRITEBYTECODE=1
RUN useradd --uid 10001 --create-home travel
USER 10001:10001

FROM base AS api
CMD ["uvicorn", "app.main:app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]

FROM base AS operations
USER root
# Major version pinned only: Debian drops superseded point releases, so an exact
# pin (e.g. 17.11-0+deb13u1) stops building after each security update.
RUN apt-get update -qq && apt-get install -y --no-install-recommends postgresql-client-17 \
    && rm -rf /var/lib/apt/lists/* \
    && uv sync --frozen --no-dev --extra embeddings --extra operations --no-install-project
USER 10001:10001
ENTRYPOINT ["python", "-m", "app.release_ops"]

FROM caddy:2.11.7-alpine@sha256:eb4d35b7452d1ab6171fbdbe8d9275b2301dad6dad92115d91e19fb9b24d510f AS web
USER root
COPY frontend/dist /srv
COPY deploy/caddy /etc/caddy
RUN test -f /srv/index.html && chown -R 10001:10001 /data /config /etc/caddy
USER 10001:10001
CMD ["caddy", "run", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"]
