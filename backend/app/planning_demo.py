"""Generate static planning/edit examples from the permitted catalogue, with no provider calls."""

from datetime import date
from typing import Any

from sqlalchemy import select, text

from app.models import Destination
from app.planning import generate, revise
from app.planning_contracts import Candidate, EditRequest, TripConstraints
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
    # Sample two compact areas from the permitted catalogue for clear day-by-day playback.
    candidates: list[Candidate] = []
    for day, (latitude, longitude) in enumerate(((51.5074, -0.1278), (51.5202, -0.1291))):
        sql, params = eligible_sql(
            PlaceSearch(
                query="cultural history",
                destination_id=city_id,
                radius=Radius(latitude=latitude, longitude=longitude, km=0.65),
            )
        )
        with search.sessions() as db:
            ids = list(
                db.scalars(
                    text(
                        sql + "SELECT entity_id FROM eligible GROUP BY entity_id "
                        "ORDER BY min(distance_km),entity_id LIMIT 4"
                    ),
                    params,
                )
            )
        if ids:
            candidates.extend(
                c.model_copy(update={"day": day}) for c in service.candidates(city_id, ids)
            )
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
    blocked = generate(
        plan.constraints.model_copy(
            update={
                "days": 1,
                "must_see_ids": [c.id for c in candidates[:2]],
                "max_walk_m_day": 0,
                "max_walk_m_leg": 0,
            }
        ),
        candidates[:2],
    )
    if blocked.report.status != "infeasible":
        return []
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
        {
            "slug": "london-infeasible-walk",
            "title": "Two required stops with a zero-metre walking limit",
            "result": {"mode": "demo", "snapshot": blocked.model_dump(mode="json")},
        },
    ]
