"""Typed allowlisted tools. Source excerpts and provider text are untrusted data."""

import json
import math
import re
import time
import uuid
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select, text

from app.action_policy import authorized
from app.agent_contracts import (
    Envelope,
    Fact,
    JourneySegment,
    MutationIntent,
    PlaceIds,
    Restaurants,
    Routes,
    Tickets,
    ToolChoice,
    ToolReceipt,
    Visiting,
    WebSearch,
)
from app.agent_models import AgentRun, ToolExecution
from app.execution import ExecutionTimeout
from app.ingestion.sources import safe_official_url
from app.knowledge import SourceAssertion, SourceRecord
from app.mutation_reviews import MutationReviews
from app.planning import segment_walks
from app.planning_contracts import LoadRequest, PlanCommand, SaveRequest, Snapshot
from app.planning_service import PlanError, PlanningService
from app.provider_http import Guard, PaidHTTP, ProviderFault
from app.search import SearchService, eligible_sql
from app.search_contracts import DestinationSearch, PlaceSearch
from app.telemetry import DISABLED, observed
from app.tool_registry import SCHEMAS, TOOL_PROVIDERS

RECEIPTS: TypeAdapter[ToolReceipt] = TypeAdapter(ToolReceipt)

# Seconds of run time kept free after fetching transit legs.
ROUTE_RESERVE_S = 30.0

CAPS = {
    "search_destinations": 2,
    "search_places": 3,
    "get_place_details": 3,
    "web_search": 2,
    "check_visiting_info": 2,
    "check_ticket_options": 1,
    "search_restaurants": 3,
    "calculate_routes": 3,
    "generate_or_optimize_itinerary": 2,
    "load_itinerary": 2,
    "save_itinerary": 1,
}


def unknown() -> dict[str, Any]:
    return Fact().model_dump(mode="json")


def planning_summary(snapshot: Snapshot, focus_day: int = 1) -> dict[str, Any]:
    """Bound model observations; the owned HTTP resource carries the full facts/report."""
    report = snapshot.report
    return {
        "day_index": [
            {"number": n + 1, "id": str(d.id), "date": str(d.date)}
            for n, d in enumerate(snapshot.days)
        ],
        "report": {
            "status": report.status,
            "hard_violations": [i.model_dump() for i in report.hard_violations[:5]],
            "unknown_codes": sorted({i.code for i in report.unknowns}),
            "unknown_count": len(report.unknowns),
            "assumptions": report.assumptions,
            "totals_by_day": {k: v.model_dump() for k, v in report.totals_by_day.items()},
            "warnings": report.warnings,
        },
        "days": [
            {
                "id": str(d.id),
                "date": str(d.date),
                "items": [
                    {
                        "id": str(i.id),
                        "place_id": str(i.place_id) if i.place_id else None,
                        "name": i.name,
                        "start": i.start.isoformat(),
                        "end": i.end.isoformat(),
                        "locked": i.locked,
                        "kind": i.kind,
                        "citations": [url for url in i.citations[:1] if len(url) <= 500],
                    }
                    for i in d.items
                ],
            }
            for d in snapshot.days[focus_day - 1 : focus_day]
        ],
    }


def distance(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    return (
        6371008.8
        * 2
        * math.asin(
            math.sqrt(
                min(
                    1,
                    math.sin((lat2 - lat1) / 2) ** 2
                    + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2,
                )
            )
        )
    )


# OpenStreetMap cuisine values that satisfy a requested cuisine.
CUISINE_TAGS = {
    "british": {"british", "english", "fish_and_chips", "pie", "scottish"},
    "chinese": {"chinese", "cantonese", "dim_sum", "sichuan", "szechuan", "dumpling", "hong_kong"},
    "indian": {"indian", "curry", "south_indian", "punjabi"},
    "japanese": {"japanese", "sushi", "ramen"},
    "sushi": {"sushi", "japanese"},
    "middle_eastern": {"middle_eastern", "lebanese", "syrian", "persian", "arab"},
    "fish_and_chips": {"fish_and_chips", "british"},
}


class Tools:
    def __init__(self, search: SearchService, http: PaidHTTP):
        self.search, self.http = search, http
        self.telemetry = getattr(search, "telemetry", DISABLED)

    def capabilities(self) -> dict[str, str]:
        return {
            name: (
                ("configured" if self.http.settings.tool_available(name) else "unsupported")
                if name in TOOL_PROVIDERS
                else "local"
            )
            for name in SCHEMAS
        }

    @observed("agent.tool")
    def invoke(self, name: str, arguments: dict[str, Any], guard: Guard) -> Envelope:
        result = self._invoke(name, arguments, guard)
        if name not in SCHEMAS:
            return result
        try:
            receipt = RECEIPTS.validate_python({"tool": name, **result.model_dump(mode="json")})
        except ValidationError:
            # A malformed successful adapter result must not become persisted evidence.
            return Envelope(status="error", code="INVALID_TOOL_RESULT")
        payload = receipt.model_dump(mode="json", by_alias=True)
        payload.pop("tool")
        return Envelope.model_validate(payload)

    def _invoke(self, name: str, arguments: dict[str, Any], guard: Guard) -> Envelope:
        guard.check()
        if name not in SCHEMAS:
            return Envelope(status="error", code="INVALID_TOOL")
        try:
            value = SCHEMAS[name].model_validate(arguments)
        except ValidationError:
            return Envelope(status="error", code="INVALID_INPUT")
        try:
            if isinstance(value, (PlaceSearch, DestinationSearch)):
                # Tool context is smaller than the independent public search page.
                value.limit = min(value.limit, 5)
                data = self.search.search(value, check=guard.check).model_dump(mode="json")
                while len(json.dumps(data).encode()) > 20000 and data["results"]:
                    data["results"].pop()
                return Envelope(status="ok", data=data)
            if isinstance(value, (PlanCommand, LoadRequest, SaveRequest)):
                return self.planning(value, guard)
            if isinstance(value, Tickets):
                return self.tickets(value)
            if isinstance(value, Visiting):
                return self.visiting(value, guard)
            if isinstance(value, PlaceIds):
                return Envelope(status="ok", data={"places": self.details(value.place_ids)})
            if isinstance(value, WebSearch):
                return self.web(value, guard)
            if isinstance(value, Restaurants):
                return self.restaurants(value, guard)
            if isinstance(value, Routes):
                return self.routes(value, guard)
        except PlanError as exc:
            return Envelope(status="error", code=exc.code)
        except ExecutionTimeout:
            return Envelope(status="error", code="TIMEOUT")
        except ProviderFault as exc:
            return Envelope(
                status="unsupported" if exc.code == "UNSUPPORTED" else "error",
                mode="unsupported" if exc.code == "UNSUPPORTED" else "live",
                code=exc.code,
            )
        except (KeyError, TypeError, ValueError, IndexError):
            return Envelope(status="error", code="BAD_PROVIDER_RESPONSE")
        return Envelope(status="unsupported", code="UNSUPPORTED", mode="unsupported")

    def planning(self, value: PlanCommand | LoadRequest | SaveRequest, guard: Guard) -> Envelope:
        # Ownership comes exclusively from the authorized run, never model arguments.
        with self.search.sessions() as db:
            run = db.get(AgentRun, guard.run_id)
            if not run:
                raise PlanError(404, "NOT_FOUND")
            owner = run.principal_id
            name = (
                "save_itinerary"
                if isinstance(value, SaveRequest)
                else "load_itinerary"
                if isinstance(value, LoadRequest)
                else "generate_or_optimize_itinerary"
            )
            scoped = authorized(
                run.request, ToolChoice(tool=name, arguments=value.model_dump(mode="json"))
            )
            receipts = [
                row.result
                for row in db.scalars(
                    select(ToolExecution)
                    .where(
                        ToolExecution.run_id == guard.run_id,
                        ToolExecution.tool.in_(["check_visiting_info", "calculate_routes"]),
                    )
                    .order_by(text("CAST(split_part(logical_key, ':', 2) AS integer)"))
                )
                if row.result.get("provider") in self.http.settings.policies
                and self.http.settings.policies[
                    row.result["provider"]
                ].durable_itinerary_storage_permitted
                and self.http.settings.available(row.result["provider"])
            ]
            if run.request.get("task") == "auto":
                # The model cannot grant itself permission to relax uncertainty policy.
                if (
                    isinstance(value, PlanCommand)
                    and value.create
                    and (
                        value.create.constraints.allow_estimated_walking
                        and not run.request.get("allow_estimated_walking", False)
                    )
                ):
                    raise PlanError(409, "ESTIMATED_WALKING_CONSENT_REQUIRED")
                accepting = (
                    value.accept_provisional
                    if isinstance(value, SaveRequest)
                    else bool(value.edit and value.edit.accept_provisional)
                    if isinstance(value, PlanCommand)
                    else False
                )
                if accepting and not scoped and not run.request.get("accept_provisional", False):
                    raise PlanError(409, "PROVISIONAL_ACCEPTANCE_REQUIRED")
        service = PlanningService(self.search)
        persistent = (
            isinstance(value, SaveRequest)
            or isinstance(value, PlanCommand)
            and value.action == "edit"
        )
        if persistent and not scoped:
            review = MutationReviews(service).prepare(
                owner,
                MutationIntent(tool=name, arguments=value.model_dump(mode="json")),
                guard.run_id,
                guard.check,
            )
            return Envelope(
                status="partial",
                code="APPROVAL_REQUIRED",
                data={
                    "review_id": str(review.id),
                    "review_url": f"/api/v1/mutation-reviews/{review.id}",
                },
                warnings=[
                    "The requested mutation exceeds the initiating turn's exact scope; "
                    "review required."
                ],
            )
        if isinstance(value, LoadRequest):
            result = service.load(owner, value.itinerary_id, value.revision)
            if value.day > len(result.snapshot.days):
                raise PlanError(422, "DAY_NOT_FOUND")
        elif isinstance(value, SaveRequest):
            result = service.save(
                owner, value, check=guard.check, write_guard=getattr(guard, "lock_write", None)
            )
        elif value.action == "create":
            assert value.create
            proposal = service.propose(
                owner,
                value.create,
                receipts,
                check=guard.check,
                write_guard=getattr(guard, "lock_write", None),
            )
            return Envelope(
                status="ok" if proposal.snapshot.report.status == "validated" else "partial",
                data={
                    "proposal_id": str(proposal.id),
                    "details_url": f"/api/v1/itinerary-proposals/{proposal.id}",
                    **planning_summary(proposal.snapshot),
                },
            )
        else:
            assert value.itinerary_id and value.edit
            from app.budgets import fingerprint

            result = service.edit(
                owner,
                value.itinerary_id,
                value.edit,
                "agent-"
                + fingerprint({"run": str(guard.run_id), "edit": value.model_dump(mode="json")}),
                receipts,
                check=guard.check,
                write_guard=getattr(guard, "lock_write", None),
            )
        return Envelope(
            status="ok" if result.snapshot.report.status == "validated" else "partial",
            data={
                "itinerary_id": str(result.id),
                "revision": result.revision,
                "details_url": f"/api/v1/itineraries/{result.id}?revision={result.revision}",
                **planning_summary(
                    result.snapshot, value.day if isinstance(value, LoadRequest) else 1
                ),
                "diff": {
                    "base_revision": result.diff.base_revision,
                    "added_item_ids": [str(i) for i in result.diff.added_item_ids],
                    "removed_item_ids": [str(i) for i in result.diff.removed_item_ids],
                    "changed_item_ids": [str(i.id) for i in result.diff.changed_items],
                    "preserved_item_ids": [str(i) for i in result.diff.preserved_item_ids],
                }
                if result.diff
                else None,
            },
        )

    def details(self, ids: list[uuid.UUID]) -> list[dict[str, Any]]:
        sql, params = eligible_sql(PlaceSearch(query="details"))
        params["ids"] = [str(i) for i in ids]
        grouped: dict[uuid.UUID, dict[str, Any]] = {}
        with self.search.sessions() as db:
            rows = db.execute(
                text(
                    sql + "SELECT * FROM eligible WHERE entity_id=ANY(CAST(:ids AS uuid[])) "
                    "ORDER BY entity_id,doc_id"
                ),
                params,
            ).mappings()
            for row in rows:
                eid = row["entity_id"]
                if eid not in grouped:
                    wd = db.scalar(
                        select(SourceRecord).where(
                            SourceRecord.place_id == eid, SourceRecord.provider == "wikidata"
                        )
                    )
                    assert wd
                    websites = (
                        db.scalar(
                            select(SourceAssertion.value).where(
                                SourceAssertion.source_id == wd.id,
                                SourceAssertion.revision == wd.revision,
                                SourceAssertion.key == "official_websites",
                            )
                        )
                        or []
                    )
                    links = [
                        Fact(
                            value=url, evidence="provider_reported", citations=[row["manifest"][0]]
                        ).model_dump(mode="json")
                        for raw in websites
                        if (url := safe_official_url(raw))
                    ][:3]
                    grouped[eid] = {
                        "id": str(eid),
                        "name": row["name"],
                        "latitude": row["latitude"],
                        "longitude": row["longitude"],
                        "category": row["category"],
                        "sections": [],
                        "official_links": links,
                        "visiting_facts": unknown(),
                        "coverage": "cultural_knowledge_only",
                    }
                if len(grouped[eid]["sections"]) < 2:
                    grouped[eid]["sections"].append(
                        {"text": row["text"], "citations": row["manifest"]}
                    )
        return list(grouped.values())

    def tickets(self, request: Tickets) -> Envelope:
        places = {p["id"]: p for p in self.details(request.place_ids)}
        options = []
        for pid in request.place_ids:
            place = places.get(str(pid))
            options.append(
                {
                    "place_id": str(pid),
                    "official_url": place["official_links"][0]
                    if place and place["official_links"]
                    else unknown(),
                    "price": unknown(),
                    "availability": unknown(),
                    "inventory_status": "unknown",
                }
            )
        return Envelope(
            status="partial",
            data={"options": options},
            warnings=[
                "Source-listed official links only. No inventory, price, booking "
                "or opening verification."
            ],
        )

    def web(self, request: WebSearch, guard: Guard) -> Envelope:
        if not guard.live:
            raise ProviderFault("UNSUPPORTED")
        if re.search(r"@|\b\d{7,}\b", request.query):
            raise ProviderFault("PRIVATE_QUERY_REJECTED")
        provider = self.http.settings.tool_provider("web_search") or "brave"
        query = request.query
        official_hosts = set()
        if request.place_id:
            places = self.details([request.place_id])
            if not places:
                raise ProviderFault("NOT_FOUND")
            official_hosts = {
                urlsplit(link["value"]).hostname for link in places[0]["official_links"]
            }
            query = places[0]["name"] + " " + request.purpose.replace("_", " ")
            if official_hosts and provider == "brave":
                query += " " + " OR ".join("site:" + str(host) for host in sorted(official_hosts))
        if provider == "tavily":
            body: dict[str, object] = {
                "query": query,
                "max_results": request.limit,
                "search_depth": "basic",  # 1 credit; "advanced" would cost 2.
                "safe_search": True,
                "include_answer": False,
                "include_raw_content": False,
                "include_images": False,
            }
            if official_hosts:
                body["include_domains"] = sorted(str(host) for host in official_hosts)
            payload = self.http.call(guard, "tavily", "tavily", body=body)
            rows = payload.get("results", [])
        else:
            payload = self.http.call(
                guard,
                "brave",
                "brave",
                params={"q": query, "count": request.limit, "safesearch": "strict"},
            )
            rows = payload.get("web", {}).get("results", [])
        results = []
        for row in rows[: request.limit] if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            url = safe_official_url(row.get("url"))
            if not url:
                continue
            if official_hosts and urlsplit(url).hostname not in official_hosts:
                continue
            # Search titles/snippets are omitted from durable results; URLs are leads, not facts.
            results.append(
                {
                    "url": url,
                    "evidence": "unknown",
                    "provider": provider,
                    "checked_at": datetime.now(UTC).isoformat(),
                    "official_domain_match": bool(official_hosts),
                }
            )
        return Envelope(
            status="ok",
            mode="live",
            provider=provider,
            data={"results": results},
            warnings=["Search leads do not verify page contents, opening or ticket availability."],
        )

    def visiting(self, request: Visiting, guard: Guard) -> Envelope:
        places = {p["id"]: p for p in self.details(request.place_ids)}
        items = []
        available = guard.live and self.http.settings.available("geoapify")
        for pid in request.place_ids:
            place = places.get(str(pid))
            item = {
                "place_id": str(pid),
                "hours": unknown(),
                "admission": unknown(),
                "closure": unknown(),
                "booking_required": unknown(),
                "reported_schedule": unknown(),
            }
            if available and place:
                payload = self.http.call(
                    guard,
                    "geoapify",
                    "geoapify",
                    params={
                        "categories": "tourism",
                        "filter": f"circle:{place['longitude']},{place['latitude']},100",
                        "limit": 10,
                    },
                )
                schedules = []
                with self.search.sessions() as db:
                    qid = db.scalar(
                        select(SourceRecord.external_id).where(
                            SourceRecord.place_id == pid, SourceRecord.provider == "wikidata"
                        )
                    )
                for feature in payload.get("features", [])[:10]:
                    properties = feature.get("properties", {})
                    raw = properties.get("datasource", {}).get("raw", {})
                    coords = feature.get("geometry", {}).get("coordinates", [])
                    if raw.get("wikidata") != qid or len(coords) != 2:
                        continue
                    if (
                        distance(
                            (place["latitude"], place["longitude"]),
                            (float(coords[1]), float(coords[0])),
                        )
                        > 100
                    ):
                        continue
                    hours = properties.get("opening_hours") or raw.get("opening_hours")
                    if isinstance(hours, str) and len(hours) <= 500:
                        schedules.append(hours)
                if schedules:
                    citation = {
                        "provider": "geoapify",
                        "url": "https://www.geoapify.com/",
                        "attribution": "Powered by Geoapify; data © OpenStreetMap contributors",
                        "checked_at": datetime.now(UTC).isoformat(),
                    }
                    item["reported_schedule"] = Fact(
                        value=sorted(set(schedules)),
                        evidence="conflicting" if len(set(schedules)) > 1 else "provider_reported",
                        citations=[citation],
                        checked_at=datetime.now(UTC),
                    ).model_dump(mode="json")
            items.append(item)
        return Envelope(
            status="partial",
            mode="live" if available else "unsupported",
            provider="geoapify" if available else None,
            data={"places": items},
            warnings=[
                "Date-specific/holiday hours, admissions and closures remain unknown. "
                "Raw schedules are not verified opening windows."
            ],
        )

    def restaurants(self, request: Restaurants, guard: Guard) -> Envelope:
        if not guard.live:
            raise ProviderFault("UNSUPPORTED")
        payload = self.http.call(
            guard,
            "geoapify",
            "geoapify",
            params={
                # Diet-tagged places are mostly cafes/takeaways; the broad catering class
                # found 10 halal places where catering.restaurant found none (checked live).
                "categories": "catering" if request.diet else "catering.restaurant",
                "filter": f"circle:{request.longitude},{request.latitude},{int(request.km * 1000)}",
                "bias": f"proximity:{request.longitude},{request.latitude}",
                # A cuisine is filtered here (Geoapify has no cuisine condition), so
                # more nearby places are read to find a few that carry the tag.
                "limit": 40 if request.cuisine else 10,
                **(
                    {
                        "conditions": ",".join(
                            [*request.diet, *(["wheelchair.yes"] * request.wheelchair)]
                        )
                    }
                    if request.diet or request.wheelchair
                    else {}
                ),
            },
        )
        suggestions: list[dict[str, Any]] = []
        wanted = CUISINE_TAGS.get(
            (request.cuisine or "").casefold(), {(request.cuisine or "").casefold()}
        )
        for feature in payload.get("features", [])[:40]:
            p = feature.get("properties", {})
            coords = feature.get("geometry", {}).get("coordinates", [])
            if not p.get("name") or not p.get("place_id") or len(coords) != 2:
                continue
            lat, lon = float(coords[1]), float(coords[0])
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                continue
            if distance((request.latitude, request.longitude), (lat, lon)) > request.km * 1000:
                continue
            cuisine = str(p.get("catering", {}).get("cuisine", ""))[:80]
            # Conditions Geoapify reports for this place (from OpenStreetMap tags).
            reported = [str(c) for c in p.get("categories", []) if isinstance(c, str)]
            tags = sorted(
                {
                    c
                    for c in reported
                    if c in {"vegetarian", "vegan", "halal", "kosher", "gluten_free"}
                }
                | ({"wheelchair"} if any(c.startswith("wheelchair") for c in reported) else set())
            )
            # OpenStreetMap lists cuisines as "chinese;dim_sum"; match whole values.
            if request.cuisine and not wanted & {c.strip() for c in cuisine.casefold().split(";")}:
                continue
            if any(row["provider_id"] == p["place_id"] for row in suggestions):
                continue
            suggestions.append(
                {
                    "provider_id": str(p["place_id"])[:200],
                    "name": str(p["name"])[:200],
                    "latitude": lat,
                    "longitude": lon,
                    "cuisine": cuisine or None,
                    "tags": tags,
                    "hours": unknown(),
                    "price_level": unknown(),
                    "dietary_suitability": unknown(),
                    "citations": [
                        {
                            "provider": "geoapify",
                            "url": "https://www.geoapify.com/",
                            "attribution": "Powered by Geoapify; © OpenStreetMap contributors",
                        }
                    ],
                }
            )
            if len(suggestions) >= request.limit:
                break
        return Envelope(
            status="ok" if suggestions else "partial",
            mode="live",
            provider="geoapify",
            data={"suggestions": suggestions},
            warnings=["Hours, dietary suitability and price are unverified."],
        )

    @staticmethod
    def journey_segments(journey: dict[str, Any]) -> list[JourneySegment]:
        def stamp(value: object) -> str | None:
            if not isinstance(value, str):
                return None
            try:
                parsed = datetime.fromisoformat(value)
            except ValueError:
                return None
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=ZoneInfo("Europe/London"))
            return parsed.isoformat()

        segments = journey.get("legs")
        if not isinstance(segments, list) or len(segments) > 24:
            return []
        result = []
        for segment in segments:
            if not isinstance(segment, dict):
                return []
            modes = segment.get("mode")
            mode = modes.get("id") if isinstance(modes, dict) else None
            distance = segment.get("distance")
            result.append(
                JourneySegment.model_validate(
                    {
                        "mode": mode[:32] if isinstance(mode, str) and mode else "unknown",
                        "distance_m": math.ceil(distance)
                        if isinstance(distance, (int, float))
                        and not isinstance(distance, bool)
                        and 0 <= distance <= 1000000
                        else None,
                        "departure_at": stamp(segment.get("departureTime")),
                        "arrival_at": stamp(segment.get("arrivalTime")),
                    }
                )
            )
        return result

    def transit(self, request: Routes, guard: Guard) -> Envelope:
        """London public transport legs from the TfL Journey Planner (one per pair)."""
        if request.request != "legs" or not self.http.settings.available("tfl"):
            return Envelope(
                status="unsupported",
                mode="unsupported",
                code="UNSUPPORTED",
                warnings=["Transit needs a configured TfL policy and point-to-point legs."],
            )
        citation = {
            "provider": "tfl",
            "url": "https://tfl.gov.uk/",
            # Required by TfL's transport data licence (OGL 2.0 with TfL amendments).
            "attribution": "Powered by TfL Open Data. Contains OS data © Crown copyright and "
            "database rights 2016 and Geomni UK Map data © and database rights [2019]",
        }
        params: dict[str, Any] = {"journeyPreference": "LeastWalking"}
        if request.step_free:
            params["accessibilityPreference"] = "StepFreeToVehicle"
        cap = request.walking_cap_m
        total_cap = request.walking_total_cap_m

        def rank(option: tuple[int, list[JourneySegment]]) -> tuple[int, int]:
            duration, segments = option
            if cap is None and total_cap is None:
                return 0, duration
            walks = segment_walks(segments)
            if walks is None:
                return 1, duration
            exceeds = (cap is not None and max(walks, default=0) > cap) or (
                total_cap is not None and sum(walks) > total_cap
            )
            return (2 if exceeds else 0), duration

        legs: list[dict[str, Any]] = []
        until = getattr(guard, "until", None)
        for i in range(len(request.points) - 1):
            if isinstance(until, float) and until - time.monotonic() < ROUTE_RESERVE_S:
                # Leave time for regeneration, food and narration; the remaining
                # legs keep their labelled estimates (TfL calls can take 10+ s each).
                break
            a, b = request.points[i], request.points[i + 1]
            departure = request.leg_departures[i] if request.leg_departures else request.depart_at
            leg_params = params.copy()
            if departure:
                local = departure.astimezone(ZoneInfo("Europe/London"))
                leg_params.update(
                    date=local.strftime("%Y%m%d"),
                    time=local.strftime("%H%M"),
                    timeIs="Departing",
                    timeIsOneDirection="true",
                )
            try:
                payload = self.http.call(
                    guard,
                    "tfl",
                    "tfl",
                    params=leg_params,
                    path=(a.latitude, a.longitude, b.latitude, b.longitude),
                )
                journeys = [
                    j
                    for j in payload.get("journeys", [])
                    if isinstance(j, dict)
                    and type(j.get("duration")) is int
                    and 0 <= j["duration"] <= 600
                ]
            except ProviderFault as exc:
                # One slow or failed leg is skipped (the planner keeps its estimate); only
                # run-wide stops propagate. The run deadline is checked by the guard below.
                if exc.code in {"BUDGET_DENIED", "LIVE_DISABLED", "EXTERNAL_LIMIT", "CANCELLED"}:
                    raise
                guard.check()
                journeys = []
            if not journeys:
                continue  # Missing is not unreachable: the planner keeps its estimate.
            options = [
                (journey["duration"], self.journey_segments(journey)) for journey in journeys
            ]
            minutes, segments = min(options, key=rank)
            legs.append(
                {
                    "from": i,
                    "to": i + 1,
                    "duration_s": Fact(
                        value=minutes * 60,
                        evidence="provider_reported",
                        citations=[citation],
                        checked_at=datetime.now(UTC),
                    ).model_dump(mode="json"),
                    "distance_m": unknown(),
                    "segments": [segment.model_dump(mode="json") for segment in segments],
                    "requested_at": departure.isoformat() if departure else None,
                    "step_free_requested": request.step_free,
                }
            )
        return Envelope(
            status="ok" if len(legs) == len(request.points) - 1 else "partial",
            mode="live",
            provider="tfl",
            data={
                "legs": legs,
                "profile": "transit",
                "points": [p.model_dump() for p in request.points],
            },
            warnings=["Journey times are TfL plans for the given time; fares are not included."],
        )

    def routes(self, request: Routes, guard: Guard) -> Envelope:
        if not guard.live:
            raise ProviderFault("UNSUPPORTED")
        if request.mode == "transit":
            return self.transit(request, guard)
        if request.depart_at:
            return Envelope(
                status="unsupported",
                mode="unsupported",
                code="UNSUPPORTED",
                warnings=["Departure-specific traffic is not configured."],
            )
        coordinates = [[p.longitude, p.latitude] for p in request.points]
        endpoint = "ors_" + request.mode + "_" + request.request
        body = (
            {"locations": coordinates, "metrics": ["duration", "distance"]}
            if request.request == "matrix"
            # ORS omits per-leg segments unless instructions are on (verified against the
            # live API); step texts are discarded below, only segment totals are used.
            else {"coordinates": coordinates, "instructions": True, "geometry": False}
        )
        payload = self.http.call(guard, "ors", endpoint, body=body)
        citation = {
            "provider": "openrouteservice",
            "url": "https://openrouteservice.org/",
            "attribution": "© openrouteservice / HeiGIT; © OpenStreetMap contributors",
        }

        def fact(value: Any) -> dict[str, Any]:
            if value is None:
                return unknown()
            if type(value) not in {float, int} or not math.isfinite(value) or value < 0:
                raise ValueError("Invalid route value")
            return Fact(
                value=value,
                evidence="provider_reported",
                citations=[citation],
                checked_at=datetime.now(UTC),
            ).model_dump(mode="json")

        legs: list[dict[str, Any]] = []
        if request.request == "matrix":
            durations, distances = payload["durations"], payload["distances"]
            if len(durations) != len(coordinates) or len(distances) != len(coordinates):
                raise ValueError("Matrix shape")
            for i in range(len(coordinates)):
                if len(durations[i]) != len(coordinates) or len(distances[i]) != len(coordinates):
                    raise ValueError("Matrix shape")
                for j in range(len(coordinates)):
                    legs.append(
                        {
                            "from": i,
                            "to": j,
                            "duration_s": fact(durations[i][j]),
                            "distance_m": fact(distances[i][j]),
                        }
                    )
        else:
            if not payload.get("routes"):
                raise ProviderFault("UNREACHABLE")
            segments = payload["routes"][0]["segments"]
            if len(segments) != len(coordinates) - 1:
                raise ValueError("Route shape")
            for i, segment in enumerate(segments):
                legs.append(
                    {
                        "from": i,
                        "to": i + 1,
                        "duration_s": fact(segment.get("duration")),
                        "distance_m": fact(segment.get("distance")),
                    }
                )
        return Envelope(
            status="partial"
            if any(row["duration_s"]["evidence"] == "unknown" for row in legs)
            else "ok",
            mode="live",
            provider="ors",
            data={
                "legs": legs,
                "profile": request.mode,
                "points": [p.model_dump() for p in request.points],
            },
            warnings=[
                "Provider route estimates; no fabricated geometry or verified future arrival time."
            ],
        )
