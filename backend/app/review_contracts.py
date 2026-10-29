import uuid
from datetime import datetime
from typing import Literal

from pydantic import Field, StrictBool

from app.agent_contracts import MutationIntent
from app.planning_contracts import ItineraryView, Snapshot, TripDiff
from app.search_contracts import Contract


class ReviewRequest(MutationIntent):
    pass


class ReviewDecision(Contract):
    action_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    approved: StrictBool
    accept_provisional: StrictBool = False


class ReviewView(Contract):
    id: uuid.UUID
    run_id: uuid.UUID | None
    tool: Literal["generate_or_optimize_itinerary", "save_itinerary"]
    action_hash: str
    status: Literal["pending", "expired", "applied", "rejected"]
    expires_at: datetime
    snapshot: Snapshot
    before: Snapshot | None
    diff: TripDiff | None
    result: ItineraryView | None
