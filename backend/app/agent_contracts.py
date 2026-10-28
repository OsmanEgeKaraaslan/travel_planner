import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import Field, model_validator

from app.search_contracts import Contract, Radius

ToolName = Literal[
    "search_destinations",
    "search_places",
    "get_place_details",
    "web_search",
    "check_visiting_info",
    "check_ticket_options",
    "search_restaurants",
    "calculate_routes",
    "generate_or_optimize_itinerary",
    "load_itinerary",
    "save_itinerary",
]


class Envelope(Contract):
    status: Literal["ok", "partial", "error", "unsupported"]
    data: dict[str, Any] | None = None
    code: str | None = None
    warnings: list[str] = Field(default_factory=list)
    mode: Literal["local", "live", "demo", "unsupported"] = "local"
    provider: str | None = None
    checked_at: datetime | None = None


class Fact(Contract):
    value: Any = None
    evidence: Literal[
        "official_checked", "provider_reported", "estimated", "unknown", "conflicting"
    ] = "unknown"
    citations: list[dict[str, Any]] = Field(default_factory=list, max_length=10)
    checked_at: datetime | None = None

    @model_validator(mode="after")
    def supported(self) -> "Fact":
        if self.evidence == "unknown" and self.value is not None:
            raise ValueError("Unknown facts must have null values")
        if self.evidence != "unknown" and (self.value is None or not self.citations):
            raise ValueError("Supported facts require values and citations")
        return self


class PlaceIds(Contract):
    place_ids: list[uuid.UUID] = Field(min_length=1, max_length=10)


class Visiting(PlaceIds):
    place_ids: list[uuid.UUID] = Field(min_length=1, max_length=6)
    date_from: date
    date_to: date

    @model_validator(mode="after")
    def dates(self) -> "Visiting":
        if not 0 <= (self.date_to - self.date_from).days <= 4:
            raise ValueError("At most five ordered dates")
        return self


class Tickets(Contract):
    place_ids: list[uuid.UUID] = Field(min_length=1, max_length=3)
    visit_date: date
    adults: int = Field(default=1, ge=1, le=8)


class WebSearch(Contract):
    query: str = Field(min_length=1, max_length=400)
    purpose: Literal["official_hours", "official_tickets", "cultural_context"]
    place_id: uuid.UUID | None = None
    limit: int = Field(default=3, ge=1, le=5)


class Restaurants(Radius):
    km: float = Field(default=1, ge=0.1, le=3, allow_inf_nan=False)
    cuisine: str | None = Field(default=None, min_length=1, max_length=80)
    limit: int = Field(default=5, ge=1, le=5)


class Point(Contract):
    latitude: float = Field(ge=-90, le=90, allow_inf_nan=False)
    longitude: float = Field(ge=-180, le=180, allow_inf_nan=False)


class Routes(Contract):
    points: list[Point] = Field(min_length=2, max_length=8)
    mode: Literal["walk", "drive", "transit"] = "walk"
    request: Literal["legs", "matrix"] = "legs"
    depart_at: datetime | None = None


class UnsupportedPlan(Contract):
    action: Literal["create", "replace", "reorder", "load", "save"] = "create"
    itinerary_id: uuid.UUID | None = None


class ConversationInput(Contract):
    title: str = Field(default="Cultural discovery", min_length=1, max_length=120)


class TurnInput(Contract):
    message: str = Field(min_length=1, max_length=4000)
    mode: Literal["local", "live"] = "local"
    task: ToolName | Literal["auto"] = "auto"
    arguments: dict[str, Any] = Field(default_factory=dict)
    allow_estimated_walking: bool = False
    accept_provisional: bool = False


class ToolChoice(Contract):
    tool: ToolName
    arguments: dict[str, Any]


class FinishChoice(Contract):
    result_indices: list[int] = Field(default_factory=list, max_length=12)
    clarification: (
        Literal["destination", "dates", "party", "interest", "unsupported_planning"] | None
    ) = None


class Counters(Contract):
    steps: int = Field(ge=0, le=12)
    llm_calls: int = Field(ge=0, le=4)
    tools: int = Field(ge=0, le=12)
    external_attempts: int = Field(ge=0, le=20)
    input_token_upper_bound: int = Field(ge=0, le=24000)
    output_token_upper_bound: int = Field(ge=0, le=6000)


class ToolReceipt(Envelope):
    tool: ToolName


class RunResult(Contract):
    status: str
    summary: str | None = None
    results: list[ToolReceipt] = Field(default_factory=list, max_length=12)
    code: str | None = None
    warnings: list[str] = Field(default_factory=list)
    counters: Counters | None = None


class RunView(Contract):
    id: uuid.UUID
    conversation_id: uuid.UUID
    status: Literal[
        "queued", "running", "completed", "partial", "failed", "cancelled", "interrupted"
    ]
    mode: Literal["local", "live"]
    cancel_requested: bool
    created_at: datetime
    deadline: datetime
    finished_at: datetime | None
    result: RunResult | None


class Submission(Contract):
    run_id: uuid.UUID
    events_url: str
    status_url: str
    replayed: bool


class ConversationView(ConversationInput):
    id: uuid.UUID
    created_at: datetime


class MessageView(Contract):
    id: uuid.UUID
    run_id: uuid.UUID
    role: Literal["user", "assistant"]
    text: str
    created_at: datetime


class ConversationHistory(ConversationView):
    messages: list[MessageView]
    older_than: uuid.UUID | None
