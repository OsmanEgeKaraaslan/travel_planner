# Phase 1: implemented foundation

Approved by the user on 24 October 2026. This document records the Phase 1 handoff; subsequent ingestion work is documented in [Phase 2](PHASE_2.md). This is a local development foundation, not a publicly deployable travel planner.

## Implemented scope

- Python 3.12, FastAPI, SQLAlchemy 2, Pydantic settings, psycopg and Alembic. `backend/uv.lock` pins the full application/dev dependency graph; uv bootstrap version is pinned in Docker.
- PostgreSQL 17 with pgvector, pinned container digest, a reviewed explicit initial migration and ORM/schema drift checks. No `create_all` shortcut in application startup or integration fixtures.
- Destination/place/link skeletons with coordinate, status, relationship, uniqueness and FK constraints. No production content, source import, embedding generation or semantic search.
- Anonymous principal/session creation and revocation, 256-bit opaque bearer tokens stored as hashes, secure cookie default, exact Origin checks, HMAC-derived CSRF token and expiry enforcement. A small owned `drafts` resource verifies isolation without implementing conversations or itineraries prematurely.
- Liveness, readiness (database + migration revision + vector extension), bounded request bodies, safe structured errors and generated request IDs. OpenAPI is available at `/docs`.
- Internal budget accounts, per-scope allocations, idempotent reservations, fake dispatch exposure records, idempotent consumption, conservative unknown-outcome settlement, remainder release and expired-lease reconciliation. Sorted row locks and a transaction advisory lock serialize concurrent admission and repeated keys. Integer money/credits remain separate account units.
- Local Compose services for DB/API, one-off migration, and an isolated disposable PostgreSQL test database. Runtime containers use a non-root user. Git is initialized; changes are not committed automatically.

Budget methods are **internal primitives**, not public spending endpoints. The caller supplies trusted pre-created account IDs and approved pricing version. Future Phase 4 admission must compute all required scopes, validate current price configuration, enforce quotas/kill switch and reserve a bounded execution envelope before any actual provider dispatch. Phase 1 has no provider code or paid execution path. Conservative settlement cannot later be reduced via replay; audited billing adjustments are deferred rather than silently refunding unknown exposure.

`usage_dispatches` and `dispatch_exposures` are Phase 1 accounting records and do not pretend to be future agent/tool runs. Run/batch FK integration is deferred to its owning phase. Budget account provisioning is internal SQLAlchemy/service administration; no account-management UI/API exists. Draft creation is a foundation diagnostic resource, not the future idempotent itinerary-save contract.

## Start with Docker Compose

Prerequisites: Docker Desktop with Linux containers (or Linux Docker Engine), Compose v2+, free localhost ports 8000 and 55432. Run from the project root.

1. Copy `.env.example` to `.env` and replace `SESSION_SECRET` with a random value (at least 32 characters). The checked-in password is a local development example only. Never reuse it publicly.
2. Start PostgreSQL, build the backend, apply migrations and start API:

```sh
docker compose up -d --wait db
docker compose build api
docker compose --profile maintenance run --rm migrate
docker compose up -d api
```

Visit `http://localhost:8000/health/live`, `http://localhost:8000/health/ready`, and `http://localhost:8000/docs`. Readiness is 503 until migrations and vector are available. Migrations are explicit, not automatically run by each API worker. Only development loopback ports are published. `COOKIE_SECURE=false` is an explicit local HTTP exception; production config refuses insecure cookies/HTTP origins. Production deployment and restricted database roles belong to Phase 7.

Session creation requires `Origin: http://localhost:8000`. Its JSON response returns `csrf_token`; preserve the HTTP cookie and send `X-CSRF-Token` with future mutations. `POST /api/v1/drafts` accepts `{"title":"Trip idea"}`; `GET /api/v1/drafts/{id}` is owner scoped. `DELETE /api/v1/session` revokes the principal/all sessions and erases its drafts. The accounting identity is retained for later retention handling; this route does not claim to erase historical monetary records. Session creation reuses an unexpired cookie/identity on reload.

To stop development services without deleting the database:

```sh
docker compose stop api db
```

## Optional host Python development

Install Python 3.12 and uv 0.13.5. After preparing the root `.env`, add the example `DATABASE_URL` for localhost PostgreSQL. From `backend/`:

```sh
uv sync --frozen --group dev
uv run --env-file ../.env alembic upgrade head
uv run uvicorn app.main:app --factory --reload --host 127.0.0.1 --port 8000
uv run ruff check app tests migrations
uv run ruff format --check app tests migrations
uv run mypy app
```

Settings read `../.env` when the backend is the working directory; environment variables override it. Alembic intentionally needs `DATABASE_URL` in the process environment; `uv run --env-file` provides it. No AI/search/ticket/provider keys are needed. Uvicorn uses an application factory so importing service/model modules never requires secrets.

## Run the real PostgreSQL tests

The recommended Linux-container workflow needs no host Python:

```sh
docker compose --profile test build test
docker compose --profile test run --rm test
```

`db-test` is a separate tmpfs database named `travel_test` with no host port and no production volume. The fixture **drops and recreates the public schema** of the database designated by `TEST_DATABASE_URL`. It refuses database names not ending in `_test`. Never point it at valuable data, even if named with that suffix. Tests run serially; pytest-xdist against one database is unsupported.

Host pytest can use an explicitly disposable PostgreSQL instance with pgvector. Set `TEST_DATABASE_URL=postgresql+psycopg://.../travel_test`, then run `uv run pytest -q` from `backend/`. With no test URL, integration tests are skipped with a visible reason; this does not count as acceptance. No SQLite substitutions and no paid/external API calls are used.

Schema fixtures migrate from empty using Alembic and check model/migration parity. Other tests cover invalid coordinates/status/FKs, real vector operations, readiness failures, session expiry/revocation/isolation, Origin/CSRF/body limits, scope-atomic accounting, duplicate keys/conflicting replays, 20 concurrent reservations, multiple-process admission, repeated settlement, uncertain crash exposure, zero usage, multi-unit budgets and period rollover.

## Verification record

Verified on 24 October 2026:

| Actual command/check | Result |
| --- | --- |
| `ruff check app tests migrations` | Passed |
| `ruff format --check app tests migrations` | Passed; all 13 Python files formatted |
| `mypy app` | Passed, strict mode, 6 application modules |
| Initial host `pytest -q` with explicit disposable `TEST_DATABASE_URL` | 29 passed before adding the final process/settlement/readiness cases |
| `docker compose build api test` | Passed with locked dependencies on Linux Python 3.12.15 |
| `docker compose --profile test run --rm test` | **33 passed**, no skips, in 3.87 seconds against real PostgreSQL 17/pgvector |
| `docker compose up -d --wait db` | Passed |
| `docker compose --profile maintenance run --rm migrate` | Passed, migration from empty development database |
| `docker compose up -d api` | Passed; HTTP liveness `ok`, readiness `ready` |
| HTTP session → draft → API restart → reload → revoke | Passed; draft persisted, revocation returned 204 |

The final Linux suite includes all 5 configuration cases and 28 PostgreSQL/API/accounting cases, including two separate OS processes contending for budget. The single remaining warning is upstream Starlette's deprecation of its `httpx` TestClient transport; behavior works with the locked dependencies. Migrating the test transport can be handled with the next dependency update. No application error or failed test remains from this warning.

On the repeated Phase 1 request, verification was rerun with `docker compose --profile test run --rm --build test`: **33 passed, no skips, 1 upstream deprecation warning, in 2.85 seconds**. Ruff lint, formatting checks and strict mypy also passed again. The disposable test database was stopped afterward; Phase 2 remained unstarted.

The local Windows bootstrap used the bundled Python 3.12.14 because the WindowsApps `python` alias was unusable. The documented Docker path needs no host Python installation. Docker engine and local DB connections required sandbox elevation in this Codex environment; the runs completed successfully. No paid API request was made.

The development API is left running on `http://localhost:8000` with loopback-only published ports. The disposable standalone and Compose test database containers are stopped/removed after verification. Development PostgreSQL data is retained in the named volume; session smoke-test drafts were deleted through the API. No Git commit was created. `.env` contains a generated local secret and is ignored; do not include it in exports.

Provider smoke tests are out of scope; neither mocks nor the fake dispatch primitive are represented as live integrations.

## Boundaries for the next phase

Stop before Phase 2. Automated discovery/import, source provenance/assertion/document tables and local embedding batches require its explicit approval. The existing documents continue to describe later target architecture, not functioning features.
