"""Write app/data/*_locations.json: where each place on a board is, for the map.

The map needs coordinates and the database has none: the loaders
(restaurants.py, city_restaurants.py) read each health department's list
without latitude and longitude, and their tables have nowhere to keep them.
Until the loaders and the schema carry them, this reads the same public
sources again and writes a static lookup per city that the API serves from
(app/geo.py):

    {"katzs delicatessen": [[40.72223, -73.98743, "205 EAST HOUSTON STREET", "Manhattan"]], ...}

The last field is the part of the city the source names: a borough in New
York, otherwise the city or town (Cedar Park, Pasadena).

Keys are extract.normalize_entity of the licence name, exactly as the
loaders key their tables, so they meet the board's entity_key the same way
the official record does. The other cities' rows come from
city_restaurants.py's own fetchers, so what counts as a place there (Chicago's
facility types, LA's restaurants only) is decided once.

San Diego's list has no coordinates at all (city_restaurants.san_diego says
why), so its addresses are sent to the US Census Bureau's free batch
geocoder here, and only here: the loader and its table stay as the county
publishes them. Only exact matches pin a place, and a truck's or cart's
permit has no address to send (its commissary's is dropped by the loader).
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
import io
import json
import os
import re
import time
import urllib.parse
import urllib.request
import uuid

import extract          # for normalize_entity, so keys match mentions.entity_key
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
    # and then text they order the same as by value.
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
GEOCODE_CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".cache", "census_geocode.json")
# San Diego writes "03RD AVE" and "05TH AVE", which the geocoder does not
# match; "3RD AVE" it does.
_PADDED_ORDINAL = re.compile(r"\b0+(\d+(?:ST|ND|RD|TH))\b", re.I)


def census_address(row, state):
    """The address of a fetcher's row as one line of the geocoder's file
    (street, city, state, zip), which is also its key in the cache. A row
    can give a `geocode_street` to send instead of its street: San Diego's
    is the street without its suite, which the geocoder matches exactly."""
    street = row.get("geocode_street")
    street = street if street is not None else row.get("street")
    street = _PADDED_ORDINAL.sub(r"\1", " ".join((street or "").split()))
    return (street.upper(), (row.get("boro") or "").strip().upper(), state, (row.get("zipcode") or "")[:5])


def census_batch(addresses, attempts=4):
    """{index: (lat, lng)} for the addresses (census_address tuples) the
    Census geocoder matches exactly. A Non_Exact match (a house number put
    on a street it found under another spelling or in another zip), a tie
    between two places and no match at all are left out: a pin on a guess
    is worse than none."""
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
        except OSError as e:
            if attempt == attempts - 1:
                raise
            wait = 5 * 2 ** attempt
            print(f"    census geocoder: {type(e).__name__}: {e}, retrying in {wait}s")
            time.sleep(wait)
    found = {}
    # id, the address sent, Match/No_Match/Tie, Exact/Non_Exact, the address
    # matched, "lng,lat", the TIGER line and its side.
    for line in csv.reader(io.StringIO(text)):
        if len(line) >= 6 and line[2] == "Match" and line[3] == "Exact":
            try:
                lng, lat = (float(x) for x in line[5].split(","))
                found[int(line[0])] = (lat, lng)
            except ValueError:
                continue
    return found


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


def geocode(rows, state, cache_path=None, ask=census_batch, pause=1.0):
    """`rows` with lat and lng filled in from the Census geocoder where they
    were missing and it found the address. Only matches are cached: a miss
    is asked again next time, in case the Census has since learned the
    street. Batches go one at a time with a pause between, as a courtesy to
    a free public service."""
    cache_path = cache_path or GEOCODE_CACHE
    cache = _read_cache(cache_path)
    wanted = {census_address(r, state) for r in rows if r.get("lat") in (None, "")}
    todo = sorted(a for a in wanted if a[0] and "|".join(a) not in cache)
    print(f"  geocoding {len(todo):,} addresses the cache does not have")
    for start in range(0, len(todo), CENSUS_BATCH):
        if start:
            time.sleep(pause)
        chunk = todo[start:start + CENSUS_BATCH]
        for i, (lat, lng) in ask(chunk).items():
            cache["|".join(chunk[i])] = [round(lat, 6), round(lng, 6)]
        _write_cache(cache_path, cache)
        print(f"    {min(start + CENSUS_BATCH, len(todo)):,} of {len(todo):,} sent")
    out = []
    for r in rows:
        hit = cache.get("|".join(census_address(r, state))) if r.get("lat") in (None, "") else None
        out.append(dict(r, lat=hit[0], lng=hit[1]) if hit else r)
    return out


def _geocoded(fetch, state):
    """A fetcher whose rows are geocoded before they are grouped."""
    return lambda: geocode(fetch(), state)


# subreddit -> its fetcher: rows of {id, dba, boro, street, lat, lng}, with
# pin_street where the coordinates were measured at another address than street
FETCHERS = {
    subreddits.HOME: fetch_all,
    "FoodLosAngeles": _city("los_angeles", geometry=True),
    "FoodSanDiego": _geocoded(_city("san_diego"), "CA"),
    "austinfood": _city("austin"),
    "chicagofood": _city("chicago"),
}

# The fewest names with coordinates a city's source can honestly give (about
# half of what each returned in 2026-11), as city_restaurants.MIN_NAMES does
# for the loaders: an outage that answers 200 with a few rows must not
# overwrite the committed file with a map that has no pins.
# San Diego's (9,168 in 2026-12) counts the names the Census geocoder placed
# exactly: too few is a permit list cut short or a geocoder that matched nothing.
MIN_NAMES = {subreddits.HOME: 10000, "FoodLosAngeles": 10000, "FoodSanDiego": 4500, "austinfood": 2500,
             "chicagofood": 3000}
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
        except TooFew as e:
            print(f"REFUSED: {e}")
            failed.append(sub)
    if failed:
        raise SystemExit(f"not written: {', '.join(failed)}")


if __name__ == "__main__":
    main()
