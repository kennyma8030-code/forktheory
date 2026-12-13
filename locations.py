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
L'Industrie in Williamsburg. The map pins that one.

Only names the board holds for that subreddit are written, read from
entity_leaderboard on a read-only connection; without that the files would
carry twenty thousand places nobody has mentioned. --all skips the database
and writes every name.

    python locations.py                         # needs DATABASE_URL; writes nothing to it
    python locations.py --all                   # no database
    python locations.py --subreddit chicagofood
"""

import argparse
import collections
import csv
import http.client
import io
import json
import os
import re
import time
import urllib.parse
import urllib.request
import uuid

import extract          # for normalize_entity, so keys match mentions.entity_key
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
    first. Rows outside `box` (south, north, west, east) are dropped."""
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
    return {k: v[:MAX_LOCATIONS] for k, v in groups.items()}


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


# subreddit -> its fetcher: rows of {id, dba, boro, street, lat, lng}, with
# pin_street where the coordinates were measured at another address than street
# (or, in Toronto, where the map shows the street without its unit)
FETCHERS = {
    subreddits.HOME: fetch_all,
    "FoodLosAngeles": _city("los_angeles", geometry=True),
    "FoodSanDiego": _geocoded(_city("san_diego"), "CA"),
    "austinfood": _city("austin"),
    "chicagofood": _city("chicago"),
    "FoodToronto": _city("toronto"),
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


def board_keys(subreddit):
    """Every key on a subreddit's board. The session is read-only, so nothing
    this script does can write to the database it reads."""
    import db
    conn = db.connect()
    conn.set_session(readonly=True, autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("select entity_key from entity_leaderboard where subreddit = %s",
                        (subreddit,))
            return {r[0] for r in cur.fetchall()}
    finally:
        conn.close()


def write(subreddit, every):
    """Fetch one city, keep the board's names unless `every`, and write its file."""
    print(f"fetching r/{subreddit}")
    groups = group_by_name(FETCHERS[subreddit](), BOXES[subreddit])
    print(f"{len(groups):,} names with coordinates")
    if len(groups) < MIN_NAMES[subreddit]:
        raise TooFew(f"r/{subreddit}: its source gave {len(groups):,} names with coordinates and a real "
                     f"list has at least {MIN_NAMES[subreddit]:,}; the file was not written")
    if not every:
        keys = board_keys(subreddit)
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
