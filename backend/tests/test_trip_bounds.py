"""Reading a traveller's base and areas into geometry (synthetic area rows only)."""

import pytest

from app.trip_bounds import Bounds, Zone, area_key, reach_metres, region_of, resolve

AREAS = [
    {
        "name": "Westminster",
        "aliases": [],
        "kind": "area",
        "latitude": 51.4995,
        "longitude": -0.1333,
        "radius_m": 1200,
    },
    {
        "name": "City of Westminster",
        "aliases": [],
        "kind": "borough",
        "latitude": 51.5126,
        "longitude": -0.1574,
        "radius_m": 3700,
    },
    {
        "name": "London Borough of Camden",
        "aliases": ["Camden"],
        "kind": "borough",
        "latitude": 51.55,
        "longitude": -0.16,
        "radius_m": 2800,
    },
    {
        "name": "Camden Town",
        "aliases": [],
        "kind": "area",
        "latitude": 51.539,
        "longitude": -0.1426,
        "radius_m": 1200,
    },
    {
        "name": "City of London",
        "aliases": ["the City", "Square Mile"],
        "kind": "city",
        "latitude": 51.5155,
        "longitude": -0.0922,
        "radius_m": 960,
    },
    {
        "name": "Croydon",
        "aliases": [],
        "kind": "area",
        "latitude": 51.3727,
        "longitude": -0.1099,
        "radius_m": 1200,
    },
]
BIG_BEN = (51.5007, -0.1246)
ST_PAULS = (51.5138, -0.0984)
KEW = (51.4787, -0.2956)
GREENWICH = (51.4826, -0.0077)
TATE_MODERN = (51.5076, -0.0994)


def test_names_are_compared_without_borough_prefixes_and_suffixes():
    assert area_key("The London Borough of Camden") == "camden"
    assert area_key("Shoreditch area, London") == "shoreditch"
    assert region_of("West London") == "west"
    assert region_of("south of the river") == "south"
    assert region_of("the centre") == "central"
    assert region_of("Westminster") is None


def test_districts_win_over_boroughs_and_a_borough_name_means_its_town():
    assert resolve("Westminster", AREAS).label == "Westminster"
    assert resolve("Camden", AREAS).label == "Camden Town"
    assert resolve("the City", AREAS).label == "City of London"
    assert resolve("Atlantis", AREAS) is None
    west = resolve("West London", AREAS)
    assert west.region == "west" and west.contains(*KEW) and not west.contains(*ST_PAULS)


def test_the_river_divides_north_and_south():
    south = resolve("south of the river", AREAS)
    assert south.contains(*TATE_MODERN) and south.contains(*GREENWICH)
    assert not south.contains(*ST_PAULS) and not south.contains(*BIG_BEN)
    north = resolve("North London", AREAS)
    assert north.contains(51.5560, -0.1780)  # Hampstead
    assert not north.contains(*TATE_MODERN)


def test_bounds_keep_avoid_and_limit_travel_from_a_base():
    city = resolve("City of London", AREAS)
    westminster = resolve("Westminster", AREAS)
    avoid = Bounds(avoid=[city, westminster])
    assert avoid.active and not avoid.narrowing
    assert not avoid.allows(*ST_PAULS) and not avoid.allows(*BIG_BEN)
    assert avoid.allows(*KEW) and avoid.allows(None, None)
    keep = Bounds(keep=[resolve("Camden", AREAS)])
    assert keep.allows(51.5414, -0.1460)  # Camden Market
    assert not keep.allows(*BIG_BEN) and not keep.allows(None, None)
    croydon = resolve("Croydon", AREAS)
    hour = Bounds(base=croydon, reach_m=reach_metres(60))
    assert hour.allows(51.4452, -0.0863)  # Dulwich, 8 km
    assert not hour.allows(*KEW)  # 18 km: about 70 minutes
    assert hour.search_centres() == [((51.3727, -0.1099), reach_metres(60))]


@pytest.mark.parametrize(("minutes", "km"), [(30, 5.0), (45, 9.17), (60, 13.33)])
def test_travel_minutes_become_a_straight_line_reach(minutes, km):
    assert reach_metres(minutes) == pytest.approx(km * 1000, rel=0.01)
    assert reach_metres(10) == 1500  # never smaller than a short walk


def test_a_region_kept_to_is_searched_around_its_centre():
    bounds = Bounds(keep=[Zone(said="West London", label="west London", region="west")])
    ((centre, radius),) = bounds.search_centres()
    assert centre[1] < -0.165 and radius >= 5000
