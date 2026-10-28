"""Synthetic planning facts only. Never used to populate the production catalogue."""

import uuid
from datetime import date, time, timedelta

from app.planning_contracts import Candidate, Hours, LocalWindow, RouteFact, TripConstraints

DAY = date(2027, 5, 3)  # Holiday-like fixture: dated hours must override weekly assumptions.
DESTINATION = uuid.UUID(int=84)
SOURCE = "https://example.test/synthetic-hours-and-price"


def constraints(**overrides):
    return TripConstraints(
        destination_id=DESTINATION,
        date_from=DAY,
        meal_window=None,
        allow_estimated_walking=True,
        **overrides,
    )


def candidate(number=1, **overrides):
    values = dict(
        id=uuid.UUID(int=number),
        name=f"SYNTHETIC venue {number}",
        category="museum",
        latitude=51.5,
        longitude=-0.1 + number * 0.001,
        citations=[SOURCE],
        duration_minutes=60,
        duration_evidence="official_checked",
        price_pence=1000,
        price_evidence="official_checked",
        hours=Hours(
            dated={
                DAY + timedelta(days=d): [LocalWindow(start=time(9), end=time(18))]
                for d in range(5)
            },
            evidence="official_checked",
            citations=[SOURCE],
        ),
    )
    values.update(overrides)
    return Candidate(**values)


def matrix(values):
    return {
        (str(a.id), str(b.id)): RouteFact(
            duration_s=300, distance_m=200, evidence="provider_reported", citations=[SOURCE]
        )
        for a in values
        for b in values
        if a.id != b.id
    }
