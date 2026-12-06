"""Timezone arithmetic independent of the host clock. Dated closures override spillover."""

import math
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


def sunset(day: date, latitude: float, longitude: float) -> datetime:
    """Sunset in UTC (NOAA's simplified solar equations; within a few minutes).

    Parks without published hours close "at dusk"; this bounds visits to them by
    daylight rather than by the indoor-venue cutoff.
    """
    gamma = 2 * math.pi / 365 * (day.timetuple().tm_yday - 1)
    eqtime = 229.18 * (
        0.000075
        + 0.001868 * math.cos(gamma)
        - 0.032077 * math.sin(gamma)
        - 0.014615 * math.cos(2 * gamma)
        - 0.040849 * math.sin(2 * gamma)
    )
    decl = (
        0.006918
        - 0.399912 * math.cos(gamma)
        + 0.070257 * math.sin(gamma)
        - 0.006758 * math.cos(2 * gamma)
        + 0.000907 * math.sin(2 * gamma)
        - 0.002697 * math.cos(3 * gamma)
        + 0.00148 * math.sin(3 * gamma)
    )
    lat = math.radians(latitude)
    cos_hour = math.cos(math.radians(90.833)) / (math.cos(lat) * math.cos(decl)) - math.tan(
        lat
    ) * math.tan(decl)
    hour = math.degrees(math.acos(max(-1.0, min(1.0, cos_hour))))
    minutes = 720 - 4 * (longitude - hour) - eqtime
    return datetime.combine(day, datetime.min.time(), tzinfo=UTC) + timedelta(minutes=minutes)
