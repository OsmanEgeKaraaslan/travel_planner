import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, ConfigDict, Field, StrictBool, model_validator

from app.search_contracts import Citation, Contract, FiniteNumber, Radius, SearchResponse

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


class ResultMetadata(Contract):
    status: Literal["ok", "partial", "error", "unsupported"]
    code: str | None = None
    warnings: list[str] = Field(default_factory=list)
    mode: Literal["local", "live", "demo", "unsupported"] = "local"
    provider: str | None = None
    checked_at: datetime | None = None


class Envelope(ResultMetadata):
    """Internal JSON envelope; typed receipts validate selected tool payloads at dispatch."""

    data: dict[str, Any] | None = None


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
    adults: int = Field(default=1, ge=1, le=8, strict=True)


class WebSearch(Contract):
    query: str = Field(min_length=1, max_length=400)
    purpose: Literal["official_hours", "official_tickets", "cultural_context"]
    place_id: uuid.UUID | None = None
    limit: int = Field(default=3, ge=1, le=5, strict=True)


class Restaurants(Radius):
    km: FiniteNumber = Field(default=1, ge=0.1, le=3)
    cuisine: str | None = Field(default=None, min_length=1, max_length=80)
    limit: int = Field(default=5, ge=1, le=5, strict=True)
    # OpenStreetMap diet tags via Geoapify conditions; tags can be missing or outdated.
    diet: list[Literal["vegetarian", "vegan", "halal", "kosher", "gluten_free"]] = Field(
        default_factory=list, max_length=5
    )
    wheelchair: StrictBool = False  # Geoapify `wheelchair.yes`; conditions combine with AND.


class Point(Contract):
    latitude: FiniteNumber = Field(ge=-90, le=90)
    longitude: FiniteNumber = Field(ge=-180, le=180)


class Routes(Contract):
    points: list[Point] = Field(min_length=2, max_length=8)
    mode: Literal["walk", "drive", "transit"] = "walk"
    request: Literal["legs", "matrix"] = "legs"
    depart_at: AwareDatetime | None = None
    leg_departures: list[AwareDatetime] | None = Field(default=None, max_length=7)
    walking_cap_m: int | None = Field(default=None, strict=True, ge=0, le=10000)
    walking_total_cap_m: int | None = Field(default=None, strict=True, ge=0, le=40000)
    step_free: StrictBool = False  # TfL accessibility preference for transit legs.

    @model_validator(mode="after")
    def departure_count(self) -> "Routes":
        if self.leg_departures is not None and (
            self.mode != "transit"
            or self.request != "legs"
            or len(self.leg_departures) != len(self.points) - 1
        ):
            raise ValueError("Supply one departure time per transit connection")
        return self


class UnsupportedPlan(Contract):
    action: Literal["create", "replace", "reorder", "load", "save"] = "create"
    itinerary_id: uuid.UUID | None = None


class ConversationInput(Contract):
    title: str = Field(default="Cultural discovery", min_length=1, max_length=120)


class MutationIntent(Contract):
    """Exact client-requested persistent operation; never inferred from source/model prose."""

    tool: Literal["generate_or_optimize_itinerary", "save_itinerary"]
    arguments: dict[str, Any]

    @model_validator(mode="after")
    def persistent_action(self) -> "MutationIntent":
        from app.tool_registry import validate_model_arguments

        self.arguments = validate_model_arguments(self.tool, self.arguments)
        if self.tool == "generate_or_optimize_itinerary" and self.arguments["action"] != "edit":
            raise ValueError("Mutation intent requires an edit or save")
        return self


class ActiveItinerary(Contract):
    id: uuid.UUID
    revision: int = Field(strict=True, ge=1)


class TurnInput(Contract):
    message: str = Field(min_length=1, max_length=4000)
    mode: Literal["local", "live"] = "local"
    task: ToolName | Literal["auto"] = "auto"
    arguments: dict[str, Any] = Field(default_factory=dict)
    allow_estimated_walking: StrictBool = False
    accept_provisional: StrictBool = False
    mutation_intents: list[MutationIntent] = Field(default_factory=list, max_length=3)
    active_itinerary: ActiveItinerary | None = None


class ToolChoice(Contract):
    tool: ToolName
    arguments: dict[str, Any]

    @model_validator(mode="after")
    def validated_arguments(self) -> "ToolChoice":
        # Late import avoids the Point/planning-contract dependency cycle.
        from app.tool_registry import validate_model_arguments

        self.arguments = validate_model_arguments(self.tool, self.arguments)
        return self


class FinishChoice(Contract):
    result_indices: list[Annotated[int, Field(strict=True, ge=0, le=11)]] = Field(
        default_factory=list, max_length=12
    )
    clarification: (
        Literal["destination", "dates", "party", "interest", "unsupported_planning"] | None
    ) = None


class Counters(Contract):
    steps: int = Field(ge=0, le=12)
    llm_calls: int = Field(ge=0, le=4)
    tools: int = Field(ge=0, le=12)
    external_attempts: int = Field(ge=0, le=20)
    input_token_upper_bound: int = Field(ge=0, le=128000)
    output_token_upper_bound: int = Field(ge=0, le=6000)


class NumericFact(Fact):
    value: Annotated[FiniteNumber, Field(ge=0)] | None = None
    evidence: Literal["provider_reported", "unknown"] = "unknown"


class LinkFact(Fact):
    value: str = Field(min_length=1)


class DetailSection(Contract):
    text: str
    citations: list[Citation]


class PlaceDetails(Point):
    id: uuid.UUID
    name: str
    category: str
    sections: list[DetailSection] = Field(max_length=2)
    official_links: list[LinkFact] = Field(max_length=3)
    visiting_facts: Fact
    coverage: Literal["cultural_knowledge_only"]


class DetailsData(Contract):
    places: list[PlaceDetails] = Field(max_length=10)


class TypedResultMetadata(ResultMetadata):
    @model_validator(mode="after")
    def successful_payload(self) -> "TypedResultMetadata":
        if self.status == "ok" and getattr(self, "data", None) is None:
            raise ValueError("Successful tool results require typed data")
        return self


class DetailsEnvelope(TypedResultMetadata):
    data: DetailsData | None = None


class JourneySegment(Contract):
    mode: str = Field(min_length=1, max_length=32)
    distance_m: int | None = Field(default=None, ge=0, le=1000000)
    departure_at: AwareDatetime | None = None
    arrival_at: AwareDatetime | None = None


class RouteLeg(Contract):
    model_config = ConfigDict(serialize_by_alias=True)

    from_: int = Field(alias="from", ge=0, le=7, strict=True)
    to: int = Field(ge=0, le=7, strict=True)
    duration_s: NumericFact
    distance_m: NumericFact
    segments: list[JourneySegment] = Field(default_factory=list, max_length=24)
    requested_at: AwareDatetime | None = None
    step_free_requested: StrictBool = False


class RouteData(Contract):
    legs: list[RouteLeg] = Field(max_length=64)
    profile: Literal["walk", "drive", "transit"]
    points: list[Point] = Field(min_length=2, max_length=8)

    @model_validator(mode="after")
    def references(self) -> "RouteData":
        if any(max(leg.from_, leg.to) >= len(self.points) for leg in self.legs):
            raise ValueError("Route leg must reference a supplied point")
        return self


class WebLead(Contract):
    url: str
    evidence: Literal["unknown"]
    provider: Literal["brave", "tavily"]
    checked_at: datetime
    official_domain_match: StrictBool


class WebData(Contract):
    results: list[WebLead] = Field(max_length=5)


class SearchReceipt(TypedResultMetadata):
    tool: Literal["search_places", "search_destinations"]
    data: SearchResponse | None = None

    @model_validator(mode="after")
    def kind_matches(self) -> "SearchReceipt":
        expected = "place" if self.tool == "search_places" else "destination"
        if self.data and self.data.kind != expected:
            raise ValueError("Search result kind must match its tool")
        return self


class DetailsReceipt(DetailsEnvelope):
    tool: Literal["get_place_details"]


class RouteReceipt(TypedResultMetadata):
    tool: Literal["calculate_routes"]
    data: RouteData | None = None


class WebReceipt(TypedResultMetadata):
    tool: Literal["web_search"]
    data: WebData | None = None


class LegacyReceipt(Envelope):
    """Remaining payload families are migrated incrementally, not falsely typed."""

    tool: Literal[
        "check_visiting_info",
        "check_ticket_options",
        "search_restaurants",
        "generate_or_optimize_itinerary",
        "load_itinerary",
        "save_itinerary",
    ]


class TripReceipt(Envelope):
    """Server-recorded understand/select/narrate steps of a live trip request."""

    tool: Literal[
        "understand_trip",
        "select_trip",
        "narrate_trip",
        "suggest_experiences",
        "trip_planning_blocked",
        "trip_edit_review",
    ]


ToolReceipt = Annotated[
    SearchReceipt | DetailsReceipt | RouteReceipt | WebReceipt | LegacyReceipt | TripReceipt,
    Field(discriminator="tool"),
]


class ModelUsageSummary(Contract):
    reported_input_tokens: int = Field(ge=0, le=128000, strict=True)
    reported_output_tokens: int = Field(ge=0, le=6000, strict=True)
    reported_calls: int = Field(ge=0, le=4, strict=True)
    unknown_calls: int = Field(ge=0, le=4, strict=True)
    invalid_calls: int = Field(ge=0, le=4, strict=True)
    http_attempted_calls: int = Field(ge=0, le=4, strict=True)
    dispatch_recorded_calls: int = Field(ge=0, le=4, strict=True)
    attempted_input_upper_bound: int = Field(ge=0, le=128000, strict=True)
    attempted_output_upper_bound: int = Field(ge=0, le=6000, strict=True)
    complete: StrictBool


class RunResult(Contract):
    status: str
    summary: str | None = None
    results: list[ToolReceipt] = Field(default_factory=list, max_length=12)
    code: str | None = None
    warnings: list[str] = Field(default_factory=list)
    counters: Counters | None = None
    review_ids: list[uuid.UUID] = Field(default_factory=list, max_length=1)
    model_usage: ModelUsageSummary | None = None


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
