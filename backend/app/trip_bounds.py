"""Where a trip may go: the traveller's base, areas to keep to and areas to avoid.

The model only reads the user's words into names ("Walthamstow", "West London", "City of
London"); the server resolves them against Wikidata areas (`areas` table) or compass
regions and filters candidates deterministically. Travel time from a base is estimated
from straight-line distance (see `reach_metres`); real journeys between stops still come
from TfL.
"""

import math
import re
from dataclasses import dataclass, field
from typing import Any

# Charing Cross, the conventional centre of London.
CENTRE = (51.5074, -0.1278)
CENTRAL_M = 3000
# Compass regions by longitude/latitude around the centre.
WEST_OF = -0.165
EAST_OF = -0.075
NORTH_OF = 51.525
# The Thames, west to east, as (longitude, latitude); coarse but enough to tell the
# banks apart (Isle of Dogs loop included, Barnes loop not).
THAMES = (
    (-0.51, 51.43),
    (-0.35, 51.45),
    (-0.30, 51.47),
    (-0.26, 51.48),
    (-0.23, 51.488),
    (-0.214, 51.466),
    (-0.19, 51.465),
    (-0.17, 51.48),
    (-0.15, 51.485),
    (-0.127, 51.488),
    (-0.122, 51.501),
    (-0.117, 51.508),
    (-0.104, 51.509),
    (-0.088, 51.508),
    (-0.075, 51.505),
    (-0.05, 51.505),
    (-0.035, 51.507),
    (-0.01, 51.485),
    (0.005, 51.508),
    (0.03, 51.505),
    (0.07, 51.50),
    (0.12, 51.49),
    (0.20, 51.48),
    (0.34, 51.46),
)
REGIONS = {
    "central": "central",
    "centre": "central",
    "center": "central",
    "city centre": "central",
    "west": "west",
    "western": "west",
    "east": "east",
    "eastern": "east",
    "north": "north",
    "northern": "north",
    "south": "south",
    "southern": "south",
    "south of the river": "south",
    "south of the thames": "south",
    "north of the river": "north",
    "north of the thames": "north",
}
# Where to look for places in a compass region, with a radius.
REGION_CENTRES = {
    "central": (CENTRE, CENTRAL_M),
    "west": ((51.495, -0.24), 6000),
    "east": ((51.525, -0.01), 6000),
    "north": ((51.56, -0.13), 5000),
    "south": ((51.46, -0.11), 6000),
}
PREFIXES = re.compile(r"^(the |london borough of |royal borough of )+")
SUFFIXES = re.compile(r"( area| district| neighbourhood| neighborhood|,? london)+$")
# A keep-area edge is fuzzy: places just outside a district still count.
KEEP_SLACK_M = 300
# Door-to-door public transport in London: about 12 minutes to reach and wait for a
# service, then about 3.6 minutes per straight-line kilometre. Radial journeys are
# faster (Walthamstow-Westminster, 11.6 km, about 45 min) and orbital ones slower
# (Croydon-Richmond Park, 14.4 km, over an hour), so the estimate leans cautious.
ACCESS_MINUTES = 12
MINUTES_PER_KM = 3.6
MIN_REACH_M = 1500


def metres(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat = math.radians((a[0] + b[0]) / 2)
    dy = (a[0] - b[0]) * 111_320
    dx = (a[1] - b[1]) * 111_320 * math.cos(lat)
    return math.hypot(dx, dy)


def area_key(name: str) -> str:
    text = re.sub(r"[^\w\s]", " ", name.casefold().replace("&", " and "))
    text = " ".join(text.split())
    text = PREFIXES.sub("", text)
    return SUFFIXES.sub("", text).strip()


def region_of(name: str) -> str | None:
    text = " ".join(re.sub(r"[^\w\s]", " ", name.casefold()).split())
    text = re.sub(r"^the ", "", text)
    if text in REGIONS:
        return REGIONS[text]
    match = re.fullmatch(r"(\w+) london", text)
    return REGIONS.get(match[1]) if match else None


def river_latitude(longitude: float) -> float:
    points = THAMES
    if longitude <= points[0][0]:
        return points[0][1]
    for (x1, y1), (x2, y2) in zip(points, points[1:], strict=False):
        if x1 <= longitude <= x2:
            return y1 + (y2 - y1) * (longitude - x1) / (x2 - x1)
    return points[-1][1]


def in_region(region: str, latitude: float, longitude: float) -> bool:
    if region == "central":
        return metres(CENTRE, (latitude, longitude)) <= CENTRAL_M
    if region == "west":
        return longitude < WEST_OF
    if region == "east":
        return longitude > EAST_OF
    south = latitude < river_latitude(longitude)
    if region == "south":
        return south
    return not south and latitude > NORTH_OF if region == "north" else False


@dataclass(frozen=True)
class Zone:
    """A named part of London: a circle around an area's centre, or a compass region."""

    said: str
    label: str
    latitude: float | None = None
    longitude: float | None = None
    radius_m: float = 0.0
    region: str | None = None

    def contains(self, latitude: float, longitude: float, slack: float = 0.0) -> bool:
        if self.region:
            return in_region(self.region, latitude, longitude)
        assert self.latitude is not None and self.longitude is not None
        return metres((self.latitude, self.longitude), (latitude, longitude)) <= (
            self.radius_m + slack
        )

    @property
    def centre(self) -> tuple[float, float] | None:
        if self.latitude is None or self.longitude is None:
            return None
        return self.latitude, self.longitude


def reach_metres(minutes: int) -> float:
    """Straight-line distance reachable in about `minutes` by London public transport."""
    return max(MIN_REACH_M, (minutes - ACCESS_MINUTES) / MINUTES_PER_KM * 1000)


def resolve(name: str, areas: list[dict[str, Any]]) -> Zone | None:
    """A name as a Zone: a compass region, then a Wikidata area by name or alias.

    Exact districts win over boroughs ("Westminster" is the district, not the City of
    Westminster); a borough name with a "Town" district goes to that district ("Camden"
    -> Camden Town, which is what visitors mean).
    """
    region = region_of(name)
    if region:
        return Zone(said=name, label=f"{region} London", region=region)
    key = area_key(name)
    if not key:
        return None

    def named(target: str) -> list[dict[str, Any]]:
        return [
            a
            for a in areas
            if area_key(a["name"]) == target or any(area_key(x) == target for x in a["aliases"])
        ]

    exact = named(key)
    rank = {"area": 0, "city": 1, "borough": 3}
    options = [(rank[a["kind"]], a) for a in exact]
    options += [(2, a) for a in named(f"{key} town") if a["kind"] == "area"]
    if not options:
        return None
    best = min(options, key=lambda o: (o[0], o[1]["name"]))[1]
    return Zone(
        said=name,
        label=best["name"],
        latitude=float(best["latitude"]),
        longitude=float(best["longitude"]),
        radius_m=float(best["radius_m"]),
    )


@dataclass
class Bounds:
    """The resolved geographic wishes of one trip; `allows` is the deterministic test."""

    keep: list[Zone] = field(default_factory=list)
    avoid: list[Zone] = field(default_factory=list)
    base: Zone | None = None
    reach_m: float | None = None
    unknown: list[str] = field(default_factory=list)

    @property
    def active(self) -> bool:
        return bool(self.keep or self.avoid or (self.base and self.reach_m))

    @property
    def narrowing(self) -> bool:
        """Whether the trip is confined to some part of London (not only avoiding one)."""
        return bool(self.keep or (self.base and self.reach_m))

    def allows(self, latitude: float | None, longitude: float | None) -> bool:
        if latitude is None or longitude is None:
            return not self.narrowing
        if self.keep and not any(z.contains(latitude, longitude, KEEP_SLACK_M) for z in self.keep):
            return False
        if any(z.contains(latitude, longitude) for z in self.avoid):
            return False
        centre = self.base.centre if self.base else None
        if centre and self.reach_m and metres(centre, (latitude, longitude)) > self.reach_m:
            return False
        return True

    def allows_entry(self, entry: dict[str, Any]) -> bool:
        return self.allows(entry.get("latitude"), entry.get("longitude"))

    def search_centres(self) -> list[tuple[tuple[float, float], float]]:
        """Centres and radii to look for places in when the trip is confined."""
        found: list[tuple[tuple[float, float], float]] = []
        for zone in self.keep:
            if zone.region:
                found.append(REGION_CENTRES[zone.region])
            elif zone.centre:
                found.append((zone.centre, zone.radius_m + KEEP_SLACK_M))
        if self.base and self.base.centre and self.reach_m:
            found.append((self.base.centre, self.reach_m))
        return found
