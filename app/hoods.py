"""Which neighborhood a place is in, for the filter and for the rows.

A lookup by resolved entity key within a subreddit, like geo.py's, from two
sources because the cities are known in two ways:

  * New York: app/data/nyc_neighborhoods.json, the neighborhood commenters
    name most, written by neighborhoods.py. Asking the comments per request
    would scan the city's mentions, which takes longer than a request may.
  * Every other city: the place_labels table (place_labels.py), worked out
    from where the place is pinned. A few thousand rows a city, read whole
    and kept in memory a while. A city with no labels has no filter.

The filter is a set of keys met with the map's (geo.inside), so a list kept
to a neighborhood is cut from the city's ranking exactly as one kept to a map
area is: same order, same numbers. A row shows the neighborhood from here
first, and only a place that has none here falls back to what its comments
say (names), so a row in a list filtered to a neighborhood names that one.
"""

import collections
import os
import threading
import time

import subreddits

from . import jsonfile, queries

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
FILES = {subreddits.HOME: os.path.join(DATA, "nyc_neighborhoods.json")}

# New York's neighborhoods as the site names them, by the borough each is in.
# A fact about the city, so the filter groups by it and does not have to infer
# it from licences, which match a commenter's name to the wrong place often
# enough to put two of Kew Gardens' places in Manhattan. neighborhoods.py
# holds the other ways each is written.
IN_BOROUGH = {
    "Manhattan": (
        "Battery Park City", "Chelsea", "Chinatown", "Curry Hill", "East Harlem", "East Village",
        "Financial District", "Flatiron", "Gramercy", "Greenwich Village", "Hamilton Heights", "Harlem",
        "Hell's Kitchen", "Hudson Square", "Hudson Yards", "Inwood", "Kips Bay", "Koreatown", "Little Italy",
        "Lower East Side", "Meatpacking District", "Midtown", "Midtown East", "Midtown West",
        "Morningside Heights", "Murray Hill", "NoHo", "Nolita", "NoMad", "Roosevelt Island", "Seaport", "SoHo",
        "Times Square", "Tribeca", "Two Bridges", "Union Square", "Upper East Side", "Upper West Side",
        "Washington Heights", "West Village"),
    "Brooklyn": (
        "Bath Beach", "Bay Ridge", "Bed-Stuy", "Bensonhurst", "Boerum Hill", "Borough Park", "Brighton Beach",
        "Brooklyn Heights", "Bushwick", "Canarsie", "Carroll Gardens", "Clinton Hill", "Cobble Hill",
        "Coney Island", "Crown Heights", "Ditmas Park", "Downtown Brooklyn", "Dumbo", "Dyker Heights",
        "East Flatbush", "East New York", "East Williamsburg", "Flatbush", "Flatlands", "Fort Greene",
        "Fort Hamilton", "Gowanus", "Gravesend", "Greenpoint", "Greenwood Heights", "Kensington", "Marine Park",
        "Midwood", "Mill Basin", "Park Slope", "Prospect Heights", "Prospect Lefferts Gardens", "Red Hook",
        "Sheepshead Bay", "South Slope", "Sunset Park", "Williamsburg", "Windsor Terrace"),
    "Queens": (
        "Astoria", "Bayside", "College Point", "Corona", "Douglaston", "East Elmhurst", "Elmhurst", "Flushing",
        "Forest Hills", "Fresh Meadows", "Glendale", "Howard Beach", "Jackson Heights", "Jamaica",
        "Kew Gardens", "Kew Gardens Hills", "Little Neck", "Long Island City", "Maspeth", "Middle Village",
        "Murray Hill, Queens", "Ozone Park", "Rego Park", "Richmond Hill", "Ridgewood", "Rockaway", "Sunnyside",
        "Whitestone", "Woodhaven", "Woodside"),
    "Bronx": (
        "Arthur Avenue", "City Island", "Fordham", "Kingsbridge", "Morris Park", "Mott Haven", "Parkchester",
        "Pelham Bay", "Riverdale", "South Bronx", "Throgs Neck"),
    "Staten Island": (
        "St. George", "Stapleton", "Tompkinsville"),
}
BOROUGH = {name: borough for borough, names in IN_BOROUGH.items() for name in names}

# {subreddit: {entity_key: neighborhood}} for the cities that have a file.
# Missing or broken, it is an empty lookup and the lists work without it.
_FROM_FILE = {sub: jsonfile.load(path, "neighborhoods") for sub, path in FILES.items()}

# The other cities' labels, by subreddit, as (read at, {key: neighborhood}).
# They change only when someone loads place_labels.json again, so ten minutes
# is soon enough to see it; an empty answer (no table yet, or no labels for
# the city) is asked again sooner, so a first load shows up almost at once.
LABELS_TTL = {True: 600.0, False: 30.0}
_labels = {}
_labels_lock = threading.Lock()


# What commenters say of the places in no lookup, as (read at, name or None)
# by (subreddit, key). It is read from every mention of each place, which was
# two of the seconds a Los Angeles page took on the production database, and
# is the same answer for hours. Emptied whole when full: a page's worth is
# soon asked for again.
_said = {}
SAID_ENTRIES = 20_000


def forget():
    """Drop everything read from the database."""
    with _labels_lock:
        _labels.clear()
        _said.clear()


def lookup(conn, sub, fetch_all):
    """{entity_key: neighborhood} for every place of the city that has one."""
    if sub in _FROM_FILE:
        return _FROM_FILE[sub]
    with _labels_lock:
        at, found = _labels.get(sub, (None, {}))
    if at is not None and time.monotonic() - at < LABELS_TTL[bool(found)]:
        return found
    # Read outside the lock, so a slow read holds up no other city. Two
    # requests may both read it, which costs a few thousand rows once.
    found = queries.place_neighborhoods(conn, sub, fetch_all)
    with _labels_lock:
        _labels[sub] = (time.monotonic(), found)
    return found


def read(conn, sub, fetch_all):
    """lookup()'s answer read afresh, for a caller that keeps it itself (app/lists.py)."""
    return _FROM_FILE[sub] if sub in _FROM_FILE else queries.place_neighborhoods(conn, sub, fetch_all)


def inside(conn, sub, hood, fetch_all):
    """The keys of the city's places in the neighborhood `hood`, case aside.
    One nobody is in is an empty set, and so an empty list, as a cuisine
    nobody serves is."""
    want = hood.casefold()
    return frozenset(k for k, name in lookup(conn, sub, fetch_all).items() if name.casefold() == want)


def names(conn, sub, keys, fetch_all):
    """{entity_key: neighborhood} for the places of one page: from the lookup
    the filter uses, and for a place with none there, what its commenters say
    most (queries.top_neighborhoods), asked for those places alone and kept
    as long as the labels are.

    What they say is taken only where it is one of the city's neighborhoods,
    spelled as the filter spells it: the field holds whatever placed the
    restaurant for whoever wrote, "at the bar" and "near work" included. A
    city with no neighborhoods to check against shows it as it is."""
    known = lookup(conn, sub, fetch_all)
    out = {k: known[k] for k in keys if k in known}
    now, rest = time.monotonic(), []
    with _labels_lock:
        for k in keys:
            if k in out:
                continue
            at, name = _said.get((sub, k), (None, None))
            if at is None or now - at >= LABELS_TTL[True]:
                rest.append(k)
            elif name:
                out[k] = name
    if rest:
        real = {n.casefold(): n for n in (*known.values(), *(BOROUGH if sub == subreddits.HOME else ()))}
        found = {r["entity_key"]: real.get(r["name"].casefold()) if real else r["name"]
                 for r in queries.top_neighborhoods(conn, sub, rest, fetch_all)}
        found = {k: name for k, name in found.items() if name}
        out.update(found)
        with _labels_lock:
            if len(_said) + len(rest) > SAID_ENTRIES:
                _said.clear()
            _said.update(((sub, k), (now, found.get(k))) for k in rest)
    return out


# A neighborhood with fewer places than this is not worth a line in the
# filter, and the filter holds no more lines than a person will scroll.
MIN_PLACES = 3
MAX_HOODS = 150


def grouped(sub, places, known):
    """The filter's values: [{"area", "hoods": [{"name", "n"}]}], areas and
    their neighborhoods by how many of `places` they hold. `places` are the
    board's, as (entity_key, area), and `known` is lookup()'s answer.

    A neighborhood is listed once, under the area most of its places are in,
    with all of them counted: `n` is then the length of the board filtered to
    it. New York's areas are its boroughs (IN_BOROUGH). Los Angeles County's
    are eighty towns, most of them also the only neighborhood in themselves
    (Pasadena, Pasadena); where most areas hold one neighborhood the areas say
    nothing, and it is all one group with no name.
    """
    count, areas = collections.Counter(), collections.defaultdict(collections.Counter)
    for key, area in places:
        name = known.get(key)
        if name:
            count[name] += 1
            if area:
                areas[name][area] += 1
    kept = sorted((h for h in count.items() if h[1] >= MIN_PLACES), key=lambda h: (-h[1], h[0]))[:MAX_HOODS]
    groups = collections.defaultdict(list)
    for name, n in kept:
        area = BOROUGH.get(name) if sub == subreddits.HOME else None
        if area is None and areas[name]:
            area = min(areas[name], key=lambda a: (-areas[name][a], a))
        groups[area or ""].append({"name": name, "n": n})
    if len(groups) > 1 and 2 * sum(len(g) == 1 for g in groups.values()) > len(groups):
        groups = {"": [{"name": name, "n": n} for name, n in kept]}
    return [{"area": area, "hoods": hoods} for area, hoods in
            sorted(groups.items(), key=lambda g: (-sum(h["n"] for h in g[1]), g[0]))]
