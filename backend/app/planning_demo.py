"""Generate static planning/edit examples from the permitted catalogue, with no provider calls."""

from datetime import date
from typing import Any

from sqlalchemy import select, text

from app.models import Destination
from app.planning import generate, revise
from app.planning_contracts import EditRequest, TripConstraints
from app.planning_service import PlanningService
from app.search import SearchService, eligible_sql
from app.search_contracts import PlaceSearch, Radius


def scenarios(search: SearchService) -> list[dict[str, Any]]:
    with search.sessions() as db:
        city = db.scalar(
            select(Destination).where(Destination.slug == "q84", Destination.status == "active")
        )
        if not city:
            return []
        city_id = city.id
    service = PlanningService(search)
    # Automatic geographic sample from permitted catalogue evidence, never a manual POI list.
    # A compact central cluster makes the saved estimated connectors useful to inspect.
    sql, params = eligible_sql(
        PlaceSearch(
            query="cultural history",
            destination_id=city_id,
            radius=Radius(latitude=51.5074, longitude=-0.1278, km=1.2),
        )
    )
    with search.sessions() as db:
        ids = list(
            db.scalars(
                text(
                    sql + "SELECT entity_id FROM eligible GROUP BY entity_id "
                    "ORDER BY min(distance_km),entity_id LIMIT 8"
                ),
                params,
            )
        )
    candidates = service.candidates(city_id, ids) if ids else []
    plan = generate(
        TripConstraints(
            destination_id=city_id,
            date_from=date(2027, 5, 3),
            days=2,
            allow_estimated_walking=True,
        ),
        candidates,
    )
    if plan.report.status != "provisional":
        return []
    target = next((i for i in plan.days[0].items if i.kind == "visit"), None)
    if not target or not any(i.kind == "visit" for i in plan.days[1].items):
        return []
    edit = EditRequest(
        base_revision=1,
        action="remove",
        day_id=plan.days[0].id,
        item_id=target.id,
        accept_provisional=True,
        reason="Remove one visit while preserving the remaining visits and day two exactly",
    )
    revised, diff = revise(plan, edit)
    return [
        {
            "slug": "london-provisional-plan",
            "title": "Two-day London provisional plan",
            "result": {"mode": "demo", "snapshot": plan.model_dump(mode="json")},
        },
        {
            "slug": "london-narrow-edit",
            "title": "Remove one visit; preserve day two exactly",
            "result": {
                "mode": "demo",
                "snapshot": revised.model_dump(mode="json"),
                "diff": diff.model_dump(mode="json"),
            },
        },
    ]
