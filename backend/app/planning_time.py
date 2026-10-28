"""Timezone arithmetic independent of the host clock. Dated closures override spillover."""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.planning_contracts import Hours, LocalWindow


class TimeClarification(ValueError):
    pass


def instant(day: date, value: object, zone: str = "Europe/London") -> datetime:
    from datetime import time

    if not isinstance(value, time):
        raise ValueError("Local time required")
    naive = datetime.combine(day, value)
    tz = ZoneInfo(zone)
    choices = set()
    for fold in (0, 1):
        aware = naive.replace(tzinfo=tz, fold=fold)
        utc = aware.astimezone(UTC)
        if utc.astimezone(tz).replace(tzinfo=None) == naive:
            choices.add(utc)
    if len(choices) != 1:
        raise TimeClarification(
            "Ambiguous or nonexistent local time; choose an explicit appointment"
        )
    return choices.pop()


def interval(day: date, window: LocalWindow, zone: str) -> tuple[datetime, datetime, datetime]:
    end_day = day + timedelta(days=window.end < window.start)
    start, end = instant(day, window.start, zone), instant(end_day, window.end, zone)
    last = end
    if window.last_entry:
        last_day = day + timedelta(days=window.last_entry < window.start)
        last = instant(last_day, window.last_entry, zone)
        if not start <= last <= end:
            raise ValueError("Last entry outside opening interval")
    return start, end, last


def opening_intervals(
    day: date, hours: Hours, zone: str
) -> tuple[list[tuple[datetime, datetime, datetime]], bool]:
    if hours.closed:
        return [], True
    if day in hours.dated:
        return [interval(day, w, zone) for w in hours.dated[day]], True
    windows = [interval(day, w, zone) for w in hours.weekly.get(day.weekday(), [])]
    previous = day - timedelta(days=1)
    for w in hours.dated.get(previous, hours.weekly.get(previous.weekday(), [])):
        if w.end < w.start:
            windows.append(interval(previous, w, zone))
    # Weekly hours cannot verify holiday/date-specific access, even on an ordinary date.
    return sorted(windows), False
