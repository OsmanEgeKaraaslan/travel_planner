"""Owned API slice; no frontend or provider activation."""

import threading
import uuid
from collections.abc import Callable
from typing import Any

from fastapi import Depends, FastAPI, Header, Request

from app.models import Principal
from app.planning_contracts import (
    EditRequest,
    GenerateRequest,
    ItineraryView,
    ProposalView,
    SaveRequest,
)
from app.planning_service import PlanError, PlanningService


def install_planning_api(
    app: FastAPI, service: PlanningService, principal: Callable[..., Principal]
) -> None:
    slots = threading.BoundedSemaphore(2)

    @app.exception_handler(PlanError)
    async def planning_error(request: Request, exc: PlanError) -> Any:
        from fastapi.responses import JSONResponse

        return JSONResponse(
            status_code=exc.status,
            content={
                "code": exc.code,
                "message": exc.code.replace("_", " ").capitalize(),
                "retryable": False,
                "request_id": request.state.request_id,
                "details": {"state_changed": False} if exc.status == 409 else {},
            },
        )

    def admission(request: Request) -> None:
        limits = app.state.search_admission
        if not limits.admit(request.client.host if request.client else "unknown"):
            raise PlanError(429, "PLANNING_LIMIT")

    @app.post("/api/v1/itinerary-proposals", response_model=ProposalView, status_code=201)
    def propose(
        body: GenerateRequest, request: Request, owner: Principal = Depends(principal)
    ) -> ProposalView:
        admission(request)
        if not slots.acquire(blocking=False):
            raise PlanError(429, "PLANNING_BUSY")
        try:
            return service.propose(owner.id, body)
        finally:
            slots.release()

    @app.post("/api/v1/itineraries", response_model=ItineraryView, status_code=201)
    def save(body: SaveRequest, owner: Principal = Depends(principal)) -> ItineraryView:
        return service.save(owner.id, body)

    @app.get("/api/v1/itinerary-proposals/{proposal_id}", response_model=ProposalView)
    def proposal(proposal_id: uuid.UUID, owner: Principal = Depends(principal)) -> ProposalView:
        return service.proposal(owner.id, proposal_id)

    @app.get("/api/v1/itineraries/{itinerary_id}", response_model=ItineraryView)
    def load(
        itinerary_id: uuid.UUID,
        revision: int | None = None,
        owner: Principal = Depends(principal),
    ) -> ItineraryView:
        if revision is not None and revision < 1:
            raise PlanError(422, "INVALID_REVISION")
        return service.load(owner.id, itinerary_id, revision)

    @app.post("/api/v1/itineraries/{itinerary_id}/edits", response_model=ItineraryView)
    def edit(
        itinerary_id: uuid.UUID,
        body: EditRequest,
        request: Request,
        idempotency_key: str = Header(min_length=8, max_length=100, pattern=r"^[A-Za-z0-9_-]+$"),
        owner: Principal = Depends(principal),
    ) -> ItineraryView:
        admission(request)
        if not slots.acquire(blocking=False):
            raise PlanError(429, "PLANNING_BUSY")
        try:
            return service.edit(owner.id, itinerary_id, body, idempotency_key)
        finally:
            slots.release()
