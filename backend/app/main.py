import asyncio
import hashlib
import hmac
import logging
import secrets
import uuid
from collections.abc import Generator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app.agent import AgentError, AgentService
from app.agent_api import install_agent_api
from app.agent_models import AgentRun
from app.agent_policy import MODELS
from app.config import Settings
from app.db import create_database
from app.demo import load as load_demo
from app.execution import ExecutionTimeout
from app.models import BrowserSession, Draft, Principal
from app.planning_api import install_planning_api
from app.planning_service import PlanningService
from app.search import QueryEncoder, SearchService
from app.search_contracts import DestinationSearch, PlaceSearch, SearchResponse
from app.search_limits import SearchAdmission
from app.telemetry import Telemetry

log = logging.getLogger(__name__)
SCHEMA_REVISION = "0008_opening_hours"


class DraftInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=120)


class DraftOutput(DraftInput):
    id: uuid.UUID


class SessionOutput(BaseModel):
    principal_id: uuid.UUID
    csrf_token: str
    expires_at: datetime


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings or Settings()
    telemetry = Telemetry(config.telemetry_enabled)
    engine, sessions = create_database(
        config.database_url, pool_size=config.db_pool_size, max_overflow=config.db_max_overflow
    )

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> Any:
        if config.search_model_dir:
            try:
                with telemetry.span("model.load"):
                    application.state.search.encoder = QueryEncoder(
                        config.search_model_dir,
                        telemetry=telemetry,
                        cache_capacity=config.embedding_cache_capacity,
                        cache_ttl_seconds=config.embedding_cache_ttl_seconds,
                    )
            except Exception:
                log.warning("Local search model unavailable; lexical fallback enabled")
        application.state.agent.start()

        async def janitor() -> None:
            while True:
                await asyncio.sleep(300)
                try:
                    await asyncio.to_thread(application.state.agent.maintenance)
                except Exception:
                    log.warning("Agent maintenance deferred")

        cleanup = asyncio.create_task(janitor())
        yield
        cleanup.cancel()
        with suppress(asyncio.CancelledError):
            await cleanup
        application.state.agent.close()
        engine.dispose()
        telemetry.close()

    # Caddy also hides these paths; production disables them in the app as well.
    public_docs = config.app_env != "production"
    application = FastAPI(
        title="AI Cultural Travel Planner",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs" if public_docs else None,
        redoc_url="/redoc" if public_docs else None,
        openapi_url="/openapi.json" if public_docs else None,
    )
    application.state.engine = engine
    application.state.sessions = sessions
    application.state.telemetry = telemetry
    application.state.search = SearchService(sessions, None, telemetry)
    application.state.search_admission = SearchAdmission(config.session_secret.get_secret_value())
    # Each new session inserts rows; bound anonymous identity creation per client address.
    application.state.session_admission = SearchAdmission(
        config.session_secret.get_secret_value(), per_minute=10
    )
    application.state.agent = AgentService(config, application.state.search)
    application.state.demo = load_demo()

    def db_session() -> Generator[Session, None, None]:
        with sessions() as db:
            yield db

    def token_hash(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def csrf_for(token: str) -> str:
        return hmac.new(
            config.session_secret.get_secret_value().encode(), token.encode(), hashlib.sha256
        ).hexdigest()

    def principal(request: Request, db: Session = Depends(db_session)) -> Principal:
        token = request.cookies.get("travel_session", "")
        if not 20 <= len(token) <= 128:
            raise HTTPException(401, "Session required")
        now = datetime.now(UTC)
        owner = db.scalar(
            select(Principal)
            .join(BrowserSession)
            .where(
                BrowserSession.token_hash == token_hash(token),
                BrowserSession.revoked_at.is_(None),
                BrowserSession.expires_at > now,
                Principal.revoked_at.is_(None),
                Principal.expires_at > now,
            )
        )
        if owner is None:
            raise HTTPException(401, "Session expired or revoked")
        if request.method not in {"GET", "HEAD"}:
            supplied = request.headers.get("x-csrf-token", "")
            if not hmac.compare_digest(supplied, csrf_for(token)):
                raise HTTPException(403, "CSRF validation failed")
        return owner

    def error(request: Request, status: int, code: str, message: str) -> JSONResponse:
        request.state.trace_error_code = code
        return JSONResponse(
            status_code=status,
            content={
                "code": code,
                "message": message,
                "retryable": status == 503,
                "request_id": request.state.request_id,
                "details": {},
            },
        )

    @application.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        codes = {
            401: "UNAUTHENTICATED",
            403: "FORBIDDEN",
            404: "NOT_FOUND",
            413: "TOO_LARGE",
            429: "SEARCH_LIMIT",
            503: "SEARCH_UNAVAILABLE",
        }
        return error(
            request, exc.status_code, codes.get(exc.status_code, "INVALID_REQUEST"), str(exc.detail)
        )

    @application.exception_handler(AgentError)
    async def agent_error(request: Request, exc: AgentError) -> JSONResponse:
        return error(request, exc.status, exc.code, exc.code.replace("_", " ").capitalize())

    @application.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Do not echo input values, credentials, or internal exceptions.
        return error(request, 422, "INVALID_INPUT", "Request does not match the API contract")

    @application.exception_handler(SQLAlchemyError)
    async def database_error(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        log.error("Database operation failed request_id=%s", request.state.request_id)
        return error(request, 503, "DATABASE_UNAVAILABLE", "Database unavailable")

    @application.middleware("http")
    async def boundary(request: Request, call_next: Any) -> Response:
        request.state.request_id = str(uuid.uuid4())
        with (
            telemetry.bind(request_id=request.state.request_id),
            telemetry.span("http.request", method=request.method) as span,
        ):
            if request.method not in {"GET", "HEAD", "OPTIONS"} and (
                request.headers.get("origin") != config.allowed_origin
            ):
                response: Response = error(request, 403, "FORBIDDEN", "Origin is not allowed")
            else:
                # Bound streaming bodies as well as Content-Length, before parsing JSON.
                body = bytearray()
                async for chunk in request.stream():
                    body.extend(chunk)
                    if len(body) > 32768:
                        break
                if len(body) > 32768:
                    response = error(request, 413, "TOO_LARGE", "Request body exceeds 32 KB")
                else:
                    request._body = bytes(body)
                    try:
                        response = await call_next(request)
                    except Exception:
                        log.error("Unhandled error request_id=%s", request.state.request_id)
                        response = error(request, 500, "INTERNAL_ERROR", "Unexpected server error")
            response.headers["X-Request-ID"] = request.state.request_id
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Cache-Control"] = "no-store"
            route = request.scope.get("route")
            span.set(route=getattr(route, "path", "unmatched"), status_code=response.status_code)
            if response.status_code >= 400:
                span.fail(getattr(request.state, "trace_error_code", "INTERNAL_ERROR"))
            return response

    @application.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "ok"}

    @application.get("/health/ready")
    def ready(request: Request) -> Response:
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
                revision = connection.scalar(text("SELECT version_num FROM alembic_version"))
                vector = connection.scalar(
                    text("SELECT extversion FROM pg_extension WHERE extname='vector'")
                )
            if revision != SCHEMA_REVISION or vector is None:
                return error(request, 503, "NOT_READY", "Schema or extension is not ready")
        except SQLAlchemyError:
            return error(request, 503, "NOT_READY", "Database is not ready")
        return JSONResponse({"status": "ready", "schema_revision": revision})

    @application.get("/api/v1/capabilities")
    def capabilities() -> dict[str, object]:
        return {
            "phase": 6,
            "frontend": bool(
                config.frontend_dir and (config.frontend_dir / "index.html").is_file()
            ),
            "search": True,
            "search_mode": "hybrid" if application.state.search.encoder else "lexical_only",
            "live_ai": application.state.agent.live_enabled()
            and application.state.agent.providers.available(config.llm_provider),
            "turnstile": {
                "required_for_live": not application.state.agent.turnstile.bypassed,
                "site_key": config.turnstile_site_key
                if application.state.agent.turnstile.configured
                and not application.state.agent.turnstile.bypassed
                else None,
                "action": "live_ai",
            },
            "llm_provider": config.llm_provider,
            "llm_model": MODELS[config.llm_provider],
            "agent_runs": application.state.agent.running,
            "demo": application.state.demo is not None,
            "tools": application.state.agent.tools.capabilities(),
            "ingestion": False,
            "ingestion_cli": True,
            "planning": True,
            "mutation_reviews": True,
            "planning_mode": "local_provisional",
        }

    def run_search(body: PlaceSearch | DestinationSearch, request: Request) -> SearchResponse:
        admission = application.state.search_admission
        # The direct peer. In the release, uvicorn's --proxy-headers rewrites it from
        # X-Forwarded-For only for connections from the private proxy subnet (Caddy).
        address = request.client.host if request.client else "unknown"
        if not admission.admit(address) or not admission.slots.acquire(blocking=False):
            raise HTTPException(429, "Search rate or concurrency limit reached")
        try:
            service: SearchService = application.state.search
            return service.search(body)
        except ExecutionTimeout:
            raise HTTPException(503, "Search deadline exceeded") from None
        finally:
            admission.slots.release()

    @application.post("/api/v1/search/places", response_model=SearchResponse)
    def search_places(body: PlaceSearch, request: Request) -> SearchResponse:
        return run_search(body, request)

    @application.post("/api/v1/search/destinations", response_model=SearchResponse)
    def search_destinations(body: DestinationSearch, request: Request) -> SearchResponse:
        return run_search(body, request)

    @application.post("/api/v1/sessions", response_model=SessionOutput, status_code=201)
    def new_session(
        request: Request, response: Response, db: Session = Depends(db_session)
    ) -> SessionOutput | JSONResponse:
        # Reuse a valid session to avoid orphaning owned resources on reload.
        old_token = request.cookies.get("travel_session", "")
        now = datetime.now(UTC)
        old = (
            db.scalar(
                select(BrowserSession)
                .join(Principal)
                .where(
                    BrowserSession.token_hash == token_hash(old_token),
                    BrowserSession.revoked_at.is_(None),
                    BrowserSession.expires_at > now,
                    Principal.revoked_at.is_(None),
                    Principal.expires_at > now,
                )
            )
            if old_token
            else None
        )
        if old:
            return SessionOutput(
                principal_id=old.principal_id,
                csrf_token=csrf_for(old_token),
                expires_at=old.expires_at,
            )
        address = request.client.host if request.client else "unknown"
        if not application.state.session_admission.admit(address):
            return error(request, 429, "SESSION_LIMIT", "Too many new sessions; retry shortly")
        token = secrets.token_urlsafe(32)
        expires = now + timedelta(days=config.session_days)
        owner = Principal(expires_at=expires)
        db.add(owner)
        db.flush()
        db.add(
            BrowserSession(principal_id=owner.id, token_hash=token_hash(token), expires_at=expires)
        )
        db.commit()
        response.set_cookie(
            "travel_session",
            token,
            max_age=config.session_days * 86400,
            secure=config.cookie_secure,
            httponly=True,
            samesite="lax",
            path="/",
        )
        return SessionOutput(principal_id=owner.id, csrf_token=csrf_for(token), expires_at=expires)

    @application.delete("/api/v1/session", status_code=204)
    def revoke_session(
        response: Response, owner: Principal = Depends(principal), db: Session = Depends(db_session)
    ) -> None:
        now = datetime.now(UTC)
        owner.revoked_at = now
        for row in db.scalars(
            select(BrowserSession).where(BrowserSession.principal_id == owner.id)
        ):
            row.revoked_at = now
        db.execute(delete(Draft).where(Draft.principal_id == owner.id))
        db.execute(
            update(AgentRun)
            .where(AgentRun.principal_id == owner.id, AgentRun.status.in_(["queued", "running"]))
            .values(cancel_requested=True)
        )
        db.commit()
        application.state.agent.executor.submit(application.state.agent.maintenance)
        response.delete_cookie(
            "travel_session", path="/", secure=config.cookie_secure, httponly=True, samesite="lax"
        )

    @application.post("/api/v1/drafts", response_model=DraftOutput, status_code=201)
    def new_draft(
        payload: DraftInput,
        owner: Principal = Depends(principal),
        db: Session = Depends(db_session),
    ) -> DraftOutput:
        draft = Draft(principal_id=owner.id, title=payload.title)
        db.add(draft)
        db.commit()
        return DraftOutput(id=draft.id, title=draft.title)

    @application.get("/api/v1/drafts/{draft_id}", response_model=DraftOutput)
    def get_draft(
        draft_id: uuid.UUID,
        owner: Principal = Depends(principal),
        db: Session = Depends(db_session),
    ) -> DraftOutput:
        draft = db.scalar(select(Draft).where(Draft.id == draft_id, Draft.principal_id == owner.id))
        if draft is None:
            raise HTTPException(404, "Resource not found")
        return DraftOutput(id=draft.id, title=draft.title)

    install_agent_api(application, application.state.agent, principal)
    install_planning_api(application, PlanningService(application.state.search), principal)
    if config.frontend_dir and (config.frontend_dir / "index.html").is_file():
        # Mount only the explicitly configured compiled artifact, after all API routes.
        application.mount(
            "/", StaticFiles(directory=config.frontend_dir, html=True), name="frontend"
        )
    telemetry.exporter.routes = frozenset(
        route.path for route in application.routes if hasattr(route, "path")
    )
    return application


# Uvicorn uses a factory so importing schemas/services never requires environment secrets.
def app() -> FastAPI:
    return create_app()
