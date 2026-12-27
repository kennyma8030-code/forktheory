"""Where a place is, for the map.

The database holds no coordinates: the loaders (restaurants.py,
city_restaurants.py) do not read the inspection datasets' latitude and
longitude, and their tables have no column for them. Until both do,
locations.py writes them to a file per city beside this module and they are
served from memory. It is a lookup by entity key, the same join the official
record makes (queries.official_record), made within the subreddit: "Joe's
Pizza" in Chicago is not the one on Carmine Street. A city whose file is
missing comes back without a location and the map shows it with no pins.

A name with several locations is pinned at the first, which locations.py
orders oldest licence first: the longest-standing branch, usually the
original. All of them are on the detail response.
"""

import math
import os

import subreddits

from . import jsonfile

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
# subreddit -> its file. New York's keeps the name it had before there were
# other cities.
FILES = {
    subreddits.HOME: os.path.join(DATA, "nyc_locations.json"),
    "FoodLosAngeles": os.path.join(DATA, "la_locations.json"),
    "FoodSanDiego": os.path.join(DATA, "sandiego_locations.json"),
    "austinfood": os.path.join(DATA, "austin_locations.json"),
    "chicagofood": os.path.join(DATA, "chicago_locations.json"),
    "FoodToronto": os.path.join(DATA, "toronto_locations.json"),
    "denverfood": os.path.join(DATA, "denver_locations.json"),
}


def _load(path):
    """One file as {key: [[lat, lng, address, borough], ...]}. Missing or
    broken, it is an empty lookup: the lists work without pins."""
    return jsonfile.load(path, "coordinates")


# {subreddit: {key: rows}}, kept apart so one city's name never answers for another's.
_LOCATIONS = {sub: _load(path) for sub, path in FILES.items()}


def locations(sub, entity_key):
    """Every known location of a place in a subreddit, the one the map pins first."""
    return [{"lat": lat, "lng": lng, "address": address or None, "borough": borough or None}
            for lat, lng, address, borough in _LOCATIONS.get(sub, {}).get(entity_key, ())]


def pins(sub):
    """{entity key: its locations as rows, [lat, lng, ...], the pinned one
    first} for a whole city: for a caller that wants thousands of them."""
    return _LOCATIONS.get(sub, {})


def parse_box(text):
    """`west,south,east,north` in degrees, as the map's visible area is sent
    (?bbox=), checked and returned as four floats; ValueError says what is
    wrong with it. Checked here rather than trusted because it decides which
    rows a list holds: a NaN compares false with everything and would quietly
    empty the list instead of refusing it.

    A box that crosses the antimeridian (west east of east) is refused rather
    than split in two: no city with a board is near it, and the map stays on
    one copy of the world for every city it shows.
    """
    parts = text.split(",")
    if len(parts) != 4:
        raise ValueError("bbox is west,south,east,north: four numbers")
    try:
        west, south, east, north = (float(p) for p in parts)
    except ValueError:
        raise ValueError("bbox must be four numbers") from None
    if not all(math.isfinite(v) for v in (west, south, east, north)):
        raise ValueError("bbox must be four finite numbers")
    if not (-180 <= west <= 180 and -180 <= east <= 180):
        raise ValueError("bbox longitudes run from -180 to 180")
    if not (-90 <= south <= 90 and -90 <= north <= 90):
        raise ValueError("bbox latitudes run from -90 to 90")
    if south >= north:
        raise ValueError("bbox south must be below north")
    if west >= east:
        raise ValueError("bbox west must be west of east; a box across the antimeridian is not supported")
    return west, south, east, north


def inside(sub, box):
    """The keys of a subreddit's places whose pin lies in `box` (parse_box's
    four floats), edges included.

    Only the pin counts, not a place's other branches: the list and the map
    have to agree, and a row kept for a branch the map does not draw would
    sit in the list with its pin outside the area it was kept for. A place
    with no coordinates is never inside. A scan of a few thousand keys, so
    it is done per request rather than indexed.
    """
    west, south, east, north = box
    return frozenset(key for key, rows in _LOCATIONS.get(sub, {}).items()
                     if rows and south <= rows[0][0] <= north and west <= rows[0][1] <= east)


def pins(sub):
    """{entity_key: [(lat, lng), ...]} for a whole city, the pinned one first."""
    return {key: [(row[0], row[1]) for row in rows] for key, rows in _LOCATIONS.get(sub, {}).items() if rows}
