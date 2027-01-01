"""Write app/data/*_locations.json: where each place on a board is, for the map.

The map needs coordinates and the database has none: the loaders
(restaurants.py, city_restaurants.py) read each health department's list
without latitude and longitude, and their tables have nowhere to keep them.
Until the loaders and the schema carry them, this reads the same public
sources again and writes a static lookup per city that the API serves from
(app/geo.py):

    {"katzs delicatessen": [[40.72223, -73.98743, "205 EAST HOUSTON STREET", "Manhattan"]], ...}

The last field is the part of the city the source names: a borough in New
York, otherwise the city or town (Cedar Park, Pasadena). Toronto's source
names none, so every place there is "Toronto", as its table rows are.

Keys are extract.normalize_entity of the licence name, exactly as the
loaders key their tables, so they meet the board's entity_key the same way
the official record does. The other cities' rows come from
city_restaurants.py's own fetchers, so what counts as a place there (Chicago's
facility types, LA's restaurants only) is decided once.

San Diego's list has no coordinates at all (city_restaurants.san_diego says
why), so its addresses are sent to the US Census Bureau's free batch
geocoder here, and only here: the loader and its table stay as the county
publishes them. Only a match at the address sent pins a place (exact, or
the same number, street and zip spelled another way), and a truck's, cart's
or caterer's permit has no address to send: the loader drops its
commissary's or kitchen's, so it is never pinned.
Matches are cached in .cache/census_geocode.json, so a rerun asks only for
addresses it has not placed before.

A name with several licences keeps them all, oldest licence first. Licence
ids are handed out in order, so the first is the longest-standing location,
which for most small groups is the original: Joe's Pizza on Carmine Street,
L'Industrie in Williamsburg. The map pins that one, unless pin_review.py
names another with a reason.

Licences are filed under many spellings of one place, and the board merges
them (alias_overrides), so a spelling's pins are carried to the key it is
merged into: "phils bbq of point loma" is a pin of "phils bbq". The spelling
keeps its own as well. The merges come from the migrations that write them as
well as from the database, so a file written before a merge is applied serves
the board before it and after it.

Toronto's list puts some addresses kilometres off, mostly at the same number
on the other side of Yonge Street (1117 Queen St W on Queen St E). Its points
are checked against the city's own register of addresses (check_points).

Only names the board holds for that subreddit, or will hold once the merges
are in, are written, read from entity_leaderboard on a read-only connection;
without that the files would carry twenty thousand places nobody has
mentioned. --all skips the database and writes every name.

    python locations.py                         # needs DATABASE_URL; writes nothing to it
    python locations.py --all                   # no database
    python locations.py --subreddit chicagofood
"""

import argparse
import collections
import csv
import glob
import http.client
import io
import json
import math
import os
import re
import time
import urllib.parse
import urllib.request
import uuid

import extract          # for normalize_entity, so keys match mentions.entity_key
import pin_review
import streets
import subreddits
from app import geo

SOCRATA = "https://data.cityofnewyork.us/resource/43nn-pn8j.json"
PAGE = 50000
ACTIVE_SINCE = "2024-01-01"     # as restaurants.py: places inspected since
MAX_LOCATIONS = 20              # as restaurants.py caps addresses: a few chains have hundreds

# A box around each city's health department area (south, north, west, east),
# to throw out the rows a source geocoded to 0, 0 or to another state. Each
# is a little looser than the metro area the subreddit covers on purpose.
BOXES = {
    subreddits.HOME: (40, 41.5, -75, -73),
    "FoodLosAngeles": (33.2, 34.95, -118.95, -117.6),   # the county, Catalina and Lancaster included
    "FoodSanDiego": (32.5, 33.55, -117.65, -116.05),    # the county, the Mexican border to Riverside County
    "austinfood": (29.9, 30.8, -98.3, -97.2),           # Travis County and its neighbours
    "chicagofood": (41.6, 42.1, -88.0, -87.5),          # the city limits and the edge of its suburbs
    "FoodToronto": (43.5, 43.95, -79.75, -79.0),        # the city limits, from Etobicoke to Scarborough
    "denverfood": (39.5, 40.0, -105.3, -104.55),        # the city and county, the airport included
}


def fetch_all(pause=0.5):
    """One row per New York licence inspected since ACTIVE_SINCE that has
    coordinates, in the shape city_restaurants._row gives the other cities."""
    seen, out, offset = set(), [], 0
    while True:
        params = {
            "$select": "camis,dba,boro,building,street,latitude,longitude,"
                       "max(inspection_date) as last",
            "$where": f"inspection_date > '{ACTIVE_SINCE}' and latitude is not null",
            "$group": "camis,dba,boro,building,street,latitude,longitude",
            "$order": "camis",
            "$limit": PAGE,
            "$offset": offset,
        }
        url = f"{SOCRATA}?{urllib.parse.urlencode(params)}"
        with urllib.request.urlopen(url, timeout=120) as r:
            rows = json.load(r)
        if not rows:
            break
        for row in rows:
            key = row.get("camis")
            if key and key not in seen:
                seen.add(key)
                address = " ".join(x for x in (row.get("building"), row.get("street")) if x)
                boro = (row.get("boro") or "").title()
                out.append({"id": key, "dba": row.get("dba"), "boro": "" if boro == "0" else boro,
                            "street": address, "lat": row.get("latitude"), "lng": row.get("longitude")})
        print(f"  fetched {offset + len(rows):,} rows, {len(out):,} licences")
        if len(rows) < PAGE:
            break
        offset += PAGE
        time.sleep(pause)
    return out


def group_by_name(rows, box):
    """Licences -> {name key: [[lat, lng, address, area], ...]}, oldest licence
    first, every one of them: which twenty are kept is decided once the
    reviewed order is known (place). Rows outside `box` (south, north, west,
    east) are dropped."""
    south, north, west, east = box
    groups = collections.defaultdict(list)
    # Ids are numbers in New York and Chicago and "FA0012345" in LA; by length
    # and then text they order the same as by value. Toronto's are built by
    # city_restaurants.toronto to sort this way in the order it wants.
    for r in sorted(rows, key=lambda r: (len(str(r.get("id") or "")), str(r.get("id") or ""))):
        key = extract.normalize_entity((r.get("dba") or "").strip())
        try:
            lat, lng = float(r["lat"]), float(r["lng"])
        except (KeyError, TypeError, ValueError):
            continue
        # The sources write an ungeocoded address as 0, 0, or leave it out.
        if not key or not (south < lat < north and west < lng < east):
            continue
        # The address the coordinates were measured at, and the area in title
        # case whatever the source writes (LA's is upper case).
        street = r.get("pin_street") if r.get("pin_street") is not None else r.get("street")
        groups[key].append([round(lat, 5), round(lng, 5), " ".join((street or "").split()),
                            (r.get("boro") or "").strip().title()])
    return dict(groups)


# ---------------------------------------------------------------- merged spellings

MIGRATIONS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "migrations")
# One alias_overrides row as the city merge migrations write it. Their
# excluded_entities rows have three fields, so they do not match.
_ALIAS_ROW = re.compile(r"^\s*\('((?:[^']|'')*)', '((?:[^']|'')*)', '((?:[^']|'')*)', '((?:[^']|'')*)'\)", re.M)


def written_merges(subreddit, folder=MIGRATIONS):
    """{spelling: key it is merged into} from migrations/city_merges_*.sql,
    run or not. New York's decisions are not in such a file; its come from
    the database (board_merges)."""
    return {key: target for key, (target, _) in _merge_rows(subreddit, folder).items()}


def merge_notes(subreddit, folder=MIGRATIONS):
    """{spelling: why it is merged} of written_merges: "a location of Adrak"
    is another shop of the place, where "spelling" is the place itself."""
    return {key: note for key, (_, note) in _merge_rows(subreddit, folder).items()}


def _merge_rows(subreddit, folder):
    out = {}
    for path in sorted(glob.glob(os.path.join(folder, "city_merges_*.sql"))):
        with open(path, encoding="utf-8") as f:
            for sub, *row in _ALIAS_ROW.findall(f.read()):
                if sub == subreddit:
                    key, target, note = (x.replace("''", "'") for x in row)
                    out[key] = target, note
    return out


def carry(groups, merges):
    """`groups` with each merged spelling's pins added to the key it is merged
    into, after that key's own and oldest licence first among themselves. The
    spelling keeps its pins: until the merge is run it is still the board's
    key. An address the key already has is not listed twice."""
    out = {k: list(v) for k, v in groups.items()}
    for key, rows in groups.items():        # in the order of each name's oldest licence
        target = merges.get(key, key)
        if target == key:
            continue
        have = out.setdefault(target, [])
        for row in rows:
            if not any(row[:2] == h[:2] or (row[2] and _same_street(row, h)) for h in have):
                have.append(row)
    return out


def _same_street(a, b):
    return (a[2].upper(), a[3]) == (b[2].upper(), b[3])


def without_wrong_places(subreddit, groups, review=pin_review.NOT_THE_PLACE):
    """`groups` less the pins a person found to be of somewhere else, mostly
    another business of the name (pin_review). Before carry, so they are not
    carried either."""
    out = dict(groups)
    for sub, key, addresses, _reason in review:
        if sub != subreddit or key not in out:
            continue
        kept = [r for r in out[key] if addresses is not None and r[2].upper() not in addresses]
        if len(kept) == len(out[key]):
            print(f"  pin_review: {key}: none of {', '.join(addresses)} is on the list any more")
        if kept:
            out[key] = kept
        else:
            del out[key]
    return out


def reviewed_first(subreddit, groups, review=pin_review.FIRST):
    """`groups` with the branch a person chose (pin_review) at the front."""
    out = dict(groups)
    for sub, key, address, _reason in review:
        if sub != subreddit or key not in out:
            continue
        chosen = [r for r in out[key] if r[2].upper() == address]
        if not chosen:
            print(f"  pin_review: {key}: {address} is not on the list any more")
        out[key] = chosen + [r for r in out[key] if r[2].upper() != address]
    return out


def place(subreddit, groups, merges):
    """The pins of every key, from the licences by name: the wrong ones
    taken out, merged spellings' carried over, the reviewed branch first, and
    no more than MAX_LOCATIONS each."""
    right = without_wrong_places(subreddit, groups)
    out = reviewed_first(subreddit, carry(right, merges))
    # A spelling whose own licence was another business's is still the board's
    # key until its merge is run, so it shows the place it will be merged into.
    for key in groups.keys() - right.keys():
        if merges.get(key) in out:
            out[key] = out[merges[key]]
    return {k: v[:MAX_LOCATIONS] for k, v in out.items()}


def _city(fetcher, **kw):
    """A city_restaurants fetcher, imported when it runs: that module imports
    db (psycopg2), which the New York fetch, --all and the tests do not need."""
    def fetch():
        import city_restaurants
        return getattr(city_restaurants, fetcher)(**kw)
    return fetch


# ---------------------------------------------------------------- geocoding

CENSUS = "https://geocoding.geo.census.gov/geocoder/locations/addressbatch"
# The service takes up to 10,000 addresses a file; a thousand answers in a
# few seconds, and a failed one costs only itself on the retry.
CENSUS_BATCH = 1000
# A thousand addresses come back in under ten seconds when the service is
# well. One that has not answered in two minutes has stalled, and is better
# retried than waited on: four attempts at this cost minutes, not the better
# part of an hour.
CENSUS_TIMEOUT = 120
# What a request to the service fails with: a refused or dropped connection
# or a timeout (OSError), or a reply that ends before its length (HTTPException).
CENSUS_ERRORS = (OSError, http.client.HTTPException)
GEOCODE_CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".cache", "census_geocode.json")
# San Diego writes "03RD AVE" and "05TH AVE", which the geocoder does not
# match; "3RD AVE" it does.
_PADDED_ORDINAL = re.compile(r"\b0+(\d+(?:ST|ND|RD|TH))\b", re.I)


def census_address(row, state):
    """The address of a fetcher's row as one line of the geocoder's file
    (street, city, state, zip), which is also its key in the cache. A row
    can give a `geocode_street` to send instead of its street: San Diego's
    is the street without its suite, which the geocoder matches exactly
    (the suite it left off is the row's `geocode_unit`, for accepted)."""
    street = row.get("geocode_street")
    street = street if street is not None else row.get("street")
    street = _PADDED_ORDINAL.sub(r"\1", " ".join((street or "").split()))
    return (street.upper(), (row.get("boro") or "").strip().upper(), state, (row.get("zipcode") or "")[:5])


def census_batch(addresses, attempts=4):
    """{index: (lat, lng, exact, matched address)} for every address
    (census_address tuples) the Census geocoder matched, Exact or not; a tie
    between two places and no match at all are left out. Whether a Non_Exact
    match is good enough is decided where it is used (accepted), so the
    cache keeps the answer and a change of rule does not have to ask again.

    The reply is not trusted: a body cut short in transit (IncompleteRead,
    which is not an OSError) is retried like a dropped connection, and a line
    whose id is not one that was sent is left out rather than pinned on
    whichever address it happens to index."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    for i, address in enumerate(addresses):
        writer.writerow((i,) + tuple(address))
    boundary = uuid.uuid4().hex
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"benchmark\"\r\n\r\nPublic_AR_Current\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"addressFile\"; filename=\"addresses.csv\"\r\n"
            f"Content-Type: text/csv\r\n\r\n{buf.getvalue()}\r\n--{boundary}--\r\n").encode("utf-8")
    request = urllib.request.Request(CENSUS, data=body, headers={
        "Content-Type": f"multipart/form-data; boundary={boundary}", "User-Agent": "restaurant-map-geocoder/0.1"})
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(request, timeout=CENSUS_TIMEOUT) as r:
                text = r.read().decode("utf-8", "replace")
            break
        except CENSUS_ERRORS as e:
            if attempt == attempts - 1:
                raise
            wait = 5 * 2 ** attempt
            print(f"    census geocoder: {type(e).__name__}: {e}, retrying in {wait}s")
            time.sleep(wait)
    found = {}
    # id, the address sent, Match/No_Match/Tie, Exact/Non_Exact, the address
    # matched, "lng,lat", the TIGER line and its side.
    for line in csv.reader(io.StringIO(text)):
        if len(line) < 6 or line[2] != "Match":
            continue
        try:
            i = int(line[0])
            lng, lat = (float(x) for x in line[5].split(","))
        except ValueError:
            continue
        if 0 <= i < len(addresses):
            found[i] = (lat, lng, line[3] == "Exact", line[4])
    return found


# The spellings of a street's type and direction, each folded to one: the
# table city_restaurants.san_diego_address splits the same streets with.
_STREET_TYPES, _DIRECTIONS = streets.TYPES, streets.DIRECTIONS
# Words the Census shortens in San Diego's street names ("CAM DEL RIO N",
# "CLL BARCELONA", "PSO DEL NORTE", "BUS PARK DR").
_NAME_WORDS = {"CAM": "CAMINO", "CLL": "CALLE", "PSO": "PASEO", "BUS": "BUSINESS"}


def street_parts(street):
    """(house number, name words, types, directions) of a street, the type
    and direction folded to one spelling and taken out of the name wherever
    they stand: "2469 E BROADWAY" is ("2469", ("BROADWAY",), (), ("E",)),
    "635 S HOTEL CIRCLE" and "635 HOTEL CIR S" are both ("635", ("HOTEL",),
    ("CIR",), ("S",)). A direction that is the whole name (E Street in
    Chula Vista) stays the name."""
    words = _PADDED_ORDINAL.sub(r"\1", (street or "").upper()).replace(",", " ").split()
    if not words:
        return None, (), (), ()
    rest = [_NAME_WORDS.get(w, w) for w in words[1:]]
    if len(rest) > 1 and all(w in _STREET_TYPES or w in _DIRECTIONS for w in rest):
        # A name that is itself a type word, as in Plaza Dr: only the last is the type.
        types = (_STREET_TYPES.get(rest[-1], rest[-1]),)
        name = tuple(w for w in rest[:-1] if w not in _DIRECTIONS)
        if not name:
            return words[0], tuple(rest[:-1]), types, ()
        return words[0], name, types, tuple(sorted({_DIRECTIONS[w] for w in rest[:-1] if w in _DIRECTIONS}))
    types = tuple(sorted({_STREET_TYPES[w] for w in rest if w in _STREET_TYPES}))
    named = [w for w in rest if w not in _STREET_TYPES]
    name = [w for w in named if w not in _DIRECTIONS]
    if not name:
        return words[0], tuple(named), types, ()
    return words[0], tuple(name), types, tuple(sorted({_DIRECTIONS[w] for w in named if w in _DIRECTIONS}))


def same_address(sent, matched):
    """Whether a Non_Exact match is the address sent, only spelled another
    way: the same house number and street name, the same zip or the same
    city, and no type or direction that contradicts the one sent. The zip
    may differ -- the Census's zip areas do not follow the post office's,
    and it puts 2591 University Ave in 92104 where the permit says 92103 --
    but then only within the city the permit names: another city and
    another zip is another place. (The same zip under another name is the
    mailing city's: the county writes San Diego for La Jolla's 92037.) A type or a direction one side leaves out is allowed -- the county
    writes "2469 E BROADWAY" for the Census's "2469 BROADWAY", and "1461 N
    SANTA FE" for its "N SANTA FE AVE" -- but S Coast Hwy is not N Coast Hwy,
    and Felicita Ave is not Felicita Pl."""
    street, city, _state, zipcode = sent
    parts = [p.strip() for p in (matched or "").split(",")]
    if len(parts) < 4:
        return False
    number, name, types, directions = street_parts(street)
    m_number, m_name, m_types, m_directions = street_parts(parts[0])
    if not number or not name or (number, name) != (m_number, m_name):
        return False
    if types and m_types and types != m_types:
        return False
    if directions and m_directions and directions != m_directions:
        return False
    if zipcode and parts[-1][:5] == zipcode[:5]:
        return True
    return parts[-3].upper() == " ".join((city or "").upper().split())


def directed_streets(cache):
    """{(street name, zip)} of every street the Census has answered with a
    direction on it, Exact or not: the streets that come in more than one
    direction in its own map."""
    out = set()
    for key, hit in cache.items():
        if len(hit) != 4:
            continue
        sent = key.split("|")
        street, zipcode = (sent[0], sent[-1]) if hit[2] else (hit[3].split(",")[0], hit[3].split(",")[-1].strip())
        _, name, _, directions = street_parts(street)
        if directions:
            out.add((name, zipcode[:5]))
    return out


def accepted(address, hit, directed=frozenset(), unit=""):
    """The (lat, lng) of a cached answer to pin `address` at, or None: an
    Exact match, or a Non_Exact one that is the same address (same_address).

    Two more Non_Exact matches are refused. In the first the county wrote a
    direction, the Census dropped it, and the Census knows a directed street
    of that name in that zip (`directed`, from directed_streets). There the
    direction is what tells two places apart -- "937 S COAST HWY 101"
    answered as "937 COAST HWY 101" is three kilometres up the coast in
    Leucadia, and "616 W MARKET ST" answered as "616 MARKET ST" is a
    kilometre east of Kettner -- so the answer is a guess. Where the Census
    has no directed street of the name ("2469 E BROADWAY" in Golden Hill),
    the county's direction is only a spelling.

    In the second the street was sent with no direction, the Census put one
    on it, and the `unit` the loader split off begins with another: "635
    HOTEL CIR" with unit "S", answered as "635 HOTEL CIR N". The unit was
    the street's direction after all (city_restaurants.san_diego_address
    keeps it on the streets it knows to have one, and this is for the ones
    it does not), and the answer is on the other street."""
    if not hit or len(hit) != 4:
        return None
    lat, lng, exact, matched = hit
    if exact:
        return lat, lng
    if not same_address(address, matched):
        return None
    _, name, _, directions = street_parts(address[0])
    m_directions = street_parts(matched.split(",")[0])[3]
    zips = {address[3][:5], matched.split(",")[-1].strip()[:5]}
    if directions and not m_directions and any((name, z) in directed for z in zips):
        return None
    wrote = _DIRECTIONS.get((unit or "").upper().split(" ")[0])
    if not directions and m_directions and wrote and (wrote,) != m_directions:
        return None
    return lat, lng


def _read_cache(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _write_cache(path, cache):
    """Written whole and swapped in, so a run stopped halfway leaves the old cache, not half of one."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(cache, f, separators=(",", ":"), sort_keys=True)
    os.replace(path + ".tmp", path)


class NotGeocoded(Exception):
    """The geocoder failed on part of a city's addresses, so its pins are incomplete."""


def geocode(rows, state, cache_path=None, ask=census_batch, pause=1.0):
    """`rows` with lat and lng filled in from the Census geocoder where they
    were missing and it placed the address (accepted). Every match is
    cached as the Census gave it, so a stricter or looser rule is applied
    without asking again; a miss is asked again next time, in case the
    Census has since learned the street, and so is an entry cached in an
    older shape. Batches go one at a time with a pause between, as a
    courtesy to a free public service.

    A batch the service fails on after its retries (CENSUS_ERRORS) is
    skipped and said so, and the batches after it are still sent and
    cached, so the next run asks only for what this one could not. Then the
    run of this city ends in NotGeocoded: rows with some addresses unasked
    would be a map with places missing that passes for the whole one, so
    the city's file is left as it was (main goes on to the other cities)."""
    cache_path = cache_path or GEOCODE_CACHE
    cache = _read_cache(cache_path)
    wanted = {census_address(r, state) for r in rows if r.get("lat") in (None, "")}
    todo = sorted(a for a in wanted if a[0] and len(cache.get("|".join(a)) or ()) != 4)
    print(f"  geocoding {len(todo):,} addresses the cache does not have")
    skipped = 0
    for start in range(0, len(todo), CENSUS_BATCH):
        if start:
            time.sleep(pause)
        chunk = todo[start:start + CENSUS_BATCH]
        try:
            found = ask(chunk)
        except CENSUS_ERRORS as e:
            skipped += len(chunk)
            print(f"    BATCH SKIPPED ({type(e).__name__}: {e}): {len(chunk):,} addresses left for the next run")
            continue
        for i, (lat, lng, exact, matched) in found.items():
            if 0 <= i < len(chunk):         # `ask` is replaceable, so its ids are checked here too
                cache["|".join(chunk[i])] = [round(lat, 6), round(lng, 6), exact, matched]
        _write_cache(cache_path, cache)
        print(f"    {min(start + CENSUS_BATCH, len(todo)):,} of {len(todo):,} sent")
    if skipped:
        raise NotGeocoded(f"{skipped:,} of {len(todo):,} addresses were in batches the Census geocoder failed "
                          f"on; the file was not written, run again to place them")
    directed = directed_streets(cache)
    out = []
    for r in rows:
        address = census_address(r, state)
        hit = None
        if r.get("lat") in (None, ""):
            hit = accepted(address, cache.get("|".join(address)), directed, r.get("geocode_unit"))
        out.append(dict(r, lat=hit[0], lng=hit[1]) if hit else r)
    return out


def _geocoded(fetch, state):
    """A fetcher whose rows are geocoded before they are grouped."""
    return lambda: geocode(fetch(), state)


# ---------------------------------------------------------------- Toronto's points

# Toronto's register of addresses, a point for each (Open Government Licence -
# Toronto).
ADDRESS_POINTS = ("https://ckan0.cf.opendata.inter.prod-toronto.ca/dataset/abedd8bc-e3dd-4d45-8e69-79165a76e4fa/"
                  "resource/64d4e54b-738f-4cd9-a9e7-8050fac8a52f/download/address-points-4326.csv")
# It held 524,862 in 2026-12. A file cut short would pass for one where the
# missing addresses do not exist, so most of it has to be there.
MIN_ADDRESS_POINTS = 400000
# How far a point may be from its address's before it is somewhere else. A
# mall, a hospital or the Exhibition grounds is one address with its counters
# up to about this far from the point the register gives.
OFF_METRES = 500
# Within this of the same number on the other side of Yonge, and not of its
# own address, a point is that other address's.
OTHER_SIDE_METRES = 150
# The register lacks some addresses, and may have only the one in another of
# the old municipalities: 79 Portland St downtown is missing and Etobicoke's
# is there. A point with numbers this close to the address's on a street of
# its name, this near, is on the right street and stays.
NEIGHBOUR_NUMBERS = 40
NEIGHBOUR_METRES = 300


def _metres(a, b):
    """Between two (lat, lng) points in one city, on a flat map."""
    return math.hypot((a[0] - b[0]) * 111200, (a[1] - b[1]) * 111200 * math.cos(math.radians(a[0])))


def address_points(text):
    """{address in upper case: [(lat, lng), ...]} from the register's CSV. An
    address has several points where the old municipalities each have a street
    of the name, or a site has more than one entrance."""
    out, count = collections.defaultdict(list), 0
    for r in csv.DictReader(io.StringIO(text)):
        try:
            lng, lat = json.loads(r["geometry"])["coordinates"][0]
            out[" ".join(r["ADDRESS_FULL"].upper().split())].append((float(lat), float(lng)))
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            continue
        count += 1
    if count < MIN_ADDRESS_POINTS:
        raise NotGeocoded(f"Toronto's register of addresses gave {count:,} points and has over "
                          f"{MIN_ADDRESS_POINTS:,}; the file was not written")
    return out


def _other_side(address):
    """ "1117 QUEEN ST W" -> "1117 QUEEN ST E", or None for a street with no E or W."""
    return address[:-1] + ("W" if address[-1] == "E" else "E") if address[-2:] in (" E", " W") else None


def _number(address):
    """ "79A PORTLAND ST" -> (79, "PORTLAND ST"), or None without a number."""
    m = re.match(r"(\d+)\S*\s+(\S.*)", address)
    return (int(m[1]), m[2]) if m else None


def by_street(points):
    """The register as {street: [(number, point), ...]}, for the neighbours of an address."""
    out = collections.defaultdict(list)
    for address, known in points.items():
        n = _number(address)
        if n:
            out[n[1]].extend((n[0], p) for p in known)
    return out


def _among_neighbours(address, at, streets):
    n = _number(address)
    return bool(n) and any(abs(m - n[0]) <= NEIGHBOUR_NUMBERS and _metres(at, p) <= NEIGHBOUR_METRES
                           for m, p in streets.get(n[1], ()))


def right_point(address, at, points, streets=None):
    """Where to pin `address`, which the restaurant list puts at `at`: there
    if the register agrees or cannot say, the register's own point if the
    list's is somewhere else, and None if it is wrong and the register does
    not settle where the address is. Never a point neither of them gives.
    `streets` is by_street(points), which a caller with many rows makes once."""
    known = points.get(address, ())
    off = min((_metres(at, p) for p in known), default=None)
    if off is not None and off <= OTHER_SIDE_METRES:
        return at
    other = _other_side(address)
    crossed = any(_metres(at, p) <= OTHER_SIDE_METRES for p in points.get(other, ()))
    if not crossed and (off is None or off <= OFF_METRES):
        return at
    if not crossed and _among_neighbours(address, at, by_street(points) if streets is None else streets):
        return at
    # One address in two of the old municipalities: the register cannot say which this is.
    if not known or any(_metres(known[0], p) > OFF_METRES for p in known):
        return None
    return known[0]


def check_points(rows, points, base):
    """Toronto's rows with the points that are somewhere else corrected, or
    taken off where they cannot be. `base` gives a street without its unit."""
    out, moved, dropped, streets = [], 0, 0, by_street(points)
    for r in rows:
        try:
            at = float(r["lat"]), float(r["lng"])
        except (KeyError, TypeError, ValueError):
            out.append(r)
            continue
        street = r.get("pin_street") or r.get("street")
        address = base(street)[0] if street else None
        to = right_point(address, at, points, streets) if address else at
        if to is None:
            dropped += 1
            r = dict(r, lat=None, lng=None)
        elif to != at:
            moved += 1
            r = dict(r, lat=to[0], lng=to[1])
        out.append(r)
    print(f"  {moved:,} points moved to where the register has the address, {dropped:,} taken off")
    return out


def toronto():
    """city_restaurants.toronto with its points checked. If the register
    cannot be read the city's file is left as it was, since the pins would
    go back to the wrong side of the city."""
    import city_restaurants
    rows = city_restaurants.toronto()
    try:
        text = city_restaurants._get(ADDRESS_POINTS).decode("utf-8-sig")
    except CENSUS_ERRORS as e:
        raise NotGeocoded(f"Toronto's register of addresses could not be read ({type(e).__name__}: {e}); "
                          f"the file was not written") from e
    return check_points(rows, address_points(text), city_restaurants.toronto_street_unit)


# subreddit -> its fetcher: rows of {id, dba, boro, street, lat, lng}, with
# pin_street where the coordinates were measured at another address than street
# (or, in Toronto, where the map shows the street without its unit)
FETCHERS = {
    subreddits.HOME: fetch_all,
    "FoodLosAngeles": _city("los_angeles", geometry=True),
    "FoodSanDiego": _geocoded(_city("san_diego"), "CA"),
    "austinfood": _city("austin"),
    "chicagofood": _city("chicago"),
    "FoodToronto": toronto,
    "denverfood": _city("denver"),
}

# The fewest names with coordinates a city's source can honestly give (about
# half of what each returned in 2026-11, or Toronto's 14,545 in 2026-12), as
# city_restaurants.MIN_NAMES does for the loaders: an outage that answers 200
# with a few rows must not overwrite the committed file with a map that has
# no pins.
# San Diego's (9,579 in 2026-12) counts the names the Census geocoder placed
# at their address: too few is a permit list cut short or a geocoder that matched nothing.
MIN_NAMES = {subreddits.HOME: 10000, "FoodLosAngeles": 10000, "FoodSanDiego": 4500, "austinfood": 2500,
             "chicagofood": 3000, "FoodToronto": 7000, "denverfood": 1500}
MIN_ON_BOARD = 100


class TooFew(Exception):
    """A source or the board answered with too little to replace a city's file."""
assert set(FETCHERS) == set(BOXES) == set(MIN_NAMES) == set(geo.FILES)


def _read(sql, args):
    """Rows of a query. The session is read-only, so nothing this script does
    can write to the database it reads."""
    import db
    conn = db.connect()
    conn.set_session(readonly=True, autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.fetchall()
    finally:
        conn.close()


def board_keys(subreddit):
    """Every key on a subreddit's board."""
    return {r[0] for r in _read("select entity_key from entity_leaderboard where subreddit = %s", (subreddit,))}


def board_merges(subreddit):
    """The merges the database holds, a key pinned to itself included: that is
    a decision too, and undoes a merge of it written in a migration."""
    return dict(_read("select entity_key, resolved_key from alias_overrides where subreddit = %s", (subreddit,)))


def write(subreddit, every):
    """Fetch one city, keep the board's names unless `every`, and write its file."""
    print(f"fetching r/{subreddit}")
    groups = group_by_name(FETCHERS[subreddit](), BOXES[subreddit])
    print(f"{len(groups):,} names with coordinates")
    if len(groups) < MIN_NAMES[subreddit]:
        raise TooFew(f"r/{subreddit}: its source gave {len(groups):,} names with coordinates and a real "
                     f"list has at least {MIN_NAMES[subreddit]:,}; the file was not written")
    merges = written_merges(subreddit)
    if not every:
        merges.update(board_merges(subreddit))
    groups = place(subreddit, groups, merges)
    if not every:
        keys = board_keys(subreddit)
        # A merge not run yet will put its target on the board in place of its spellings.
        keys |= {merges[k] for k in keys if k in merges}
        groups = {k: v for k, v in groups.items() if k in keys}
        print(f"{len(groups):,} of them are among the board's {len(keys):,} places")
        if len(groups) < MIN_ON_BOARD:
            raise TooFew(f"r/{subreddit}: only {len(groups):,} of the board's places matched, "
                         f"fewer than {MIN_ON_BOARD}; the file was not written")
    out = geo.FILES[subreddit]
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(dict(sorted(groups.items())), f, separators=(",", ":"), ensure_ascii=False)
    print(f"wrote {out} ({os.path.getsize(out) / 1024:,.0f} KB)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true",
                    help="write every name in the dataset, without reading the board")
    ap.add_argument("--subreddit", action="append", choices=sorted(FETCHERS),
                    help="only this city (repeatable); default every city with a source")
    args = ap.parse_args()
    failed = []
    for sub in args.subreddit or FETCHERS:
        try:
            write(sub, args.all)
        except (TooFew, NotGeocoded) as e:
            # This city's file stays as it was; the others are still written.
            print(f"REFUSED: r/{sub}: {e}" if isinstance(e, NotGeocoded) else f"REFUSED: {e}")
            failed.append(sub)
    if failed:
        raise SystemExit(f"not written: {', '.join(failed)}")


if __name__ == "__main__":
    main()
