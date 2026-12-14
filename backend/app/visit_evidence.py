"""Conservative visit classifications and date facts from catalogue evidence."""

import re
from datetime import date
from typing import Any, Literal

VisitKind = Literal["exterior", "general", "event_venue", "unknown", "unavailable"]
EXTERIOR = frozenset({"bridge", "square", "monument", "neighborhood", "tower", "street"})
GENERAL = frozenset({"museum", "garden", "park", "market", "church", "palace", "castle"})
NON_VISITOR = re.compile(
    r"\b(?:office building|office tower|corporate headquarters|private residence|"
    r"private members.? club|stock exchange|embassy|government office)\b",
    re.IGNORECASE,
)
PERFORMANCE = re.compile(r"\b(?:theatre|theater|opera house|concert hall|music venue)\b", re.I)
MUSEUM = re.compile(r"\bmuseum\b", re.I)
OPERATING_THEATRE = re.compile(r"\boperating theat(?:re|er)\b", re.I)


def classify_visit(category: str, labels: list[str], name: str = "") -> VisitKind:
    if (
        category in GENERAL
        or any(MUSEUM.search(label) for label in labels)
        or (OPERATING_THEATRE.search(name) and MUSEUM.search(name))
    ):
        return "general"
    if any(NON_VISITOR.search(label) for label in labels):
        return "unavailable"
    if category == "theatre" or any(
        PERFORMANCE.search(label) and not OPERATING_THEATRE.search(label) for label in labels
    ):
        return "event_venue"
    return "exterior" if category in EXTERIOR else "unknown"


def exact_wikidata_date(value: Any) -> date | None:
    """A day-precision Gregorian value, excluding historical or approximate dates."""
    if not isinstance(value, dict) or type(value.get("precision")) is not int:
        return None
    if value["precision"] < 11:
        return None
    if not str(value.get("calendarmodel", "")).endswith("/Q1985727"):
        return None
    match = re.fullmatch(r"\+(\d{4}-\d{2}-\d{2})T00:00:00Z", str(value.get("time", "")))
    if not match:
        return None
    try:
        return date.fromisoformat(match[1])
    except ValueError:
        return None


def closure_window(closing: Any, opening: Any) -> tuple[date | None, date | None]:
    if not isinstance(closing, list):
        return None, None
    closures = {day for value in closing if (day := exact_wikidata_date(value))}
    if len(closures) != 1:
        return None, None
    closed = closures.pop()
    later = (
        {day for value in opening if (day := exact_wikidata_date(value)) and day > closed}
        if isinstance(opening, list)
        else set()
    )
    return closed, min(later) if len(later) == 1 else None
