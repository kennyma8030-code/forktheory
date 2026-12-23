"""Load the restaurant list of every city but New York, from its health department's open data.

restaurants.py does this for r/FoodNYC, into `restaurants`, which every
score and page of the NYC board joins by name alone. Another city's names
cannot go in there: "Joe's Pizza" in Los Angeles would overwrite New York's
row and answer for it. So they go into `city_restaurants`, keyed by
(subreddit, name), which nothing reads yet. When places are identified by
subreddit and name everywhere, New York's list moves in beside them.

One row per NAME per city, as in `restaurants`: a place with three branches
is one row with three addresses, and a name with CHAIN_LOCATIONS or more is
a chain. The grouping is restaurants.group_by_name itself, so a key here is
built exactly as a mention's entity_key is.

Sources, each the fullest public list found for its city (2026-11):

  chicagofood     City of Chicago food inspections (Socrata 4ijn-s7e5), the
                  places inspected since ACTIVE_SINCE whose facility type
                  serves food. City limits only: the suburbs are other health
                  departments. The city's business licences were checked as
                  an alternative and hold the same places (11,378 retail food
                  licences against 11,320 inspected restaurants).
  austinfood      Austin Public Health inspection scores (Socrata ecmv-9xxi),
                  a rolling three years. Austin, Travis County and the small
                  cities that contract with it (Cedar Park, Lakeway, ...). No
                  facility type, so school and market kitchens are in it.
  FoodLosAngeles  LA County Public Health's restaurant and market inventory
                  (ArcGIS, republished every quarter), restaurants only. The
                  whole county except Pasadena, Long Beach and Vernon, which
                  have health departments of their own.
  FoodToronto     Toronto Public Health's DineSafe (CKAN). City of Toronto
                  only, every inspected food premises: it has no facility
                  type either, and no neighbourhood.
  denverfood      The City and County of Denver's active business licences
                  (ArcGIS table), its Retail Food, Combined (food with liquor
                  or tobacco) and commissary licences. Denver publishes no
                  inspections, and the licences are the places allowed to
                  sell food now. City and county limits only: Aurora,
                  Lakewood and Boulder are other health departments, and no
                  open list of their premises was found (Jefferson County's
                  is a map of its inspectors' rounds). With no facility
                  type, the shops that also hold a food licence
                  (supermarkets, convenience stores, pharmacies, liquor
                  stores) and institutional kitchens are left out by name,
                  as Chicago's facility types leave them out
                  (DENVER_NOT_FOOD), a shop's word that a restaurant can be
                  named for only where the address also holds a tobacco
                  licence (DENVER_SHOP_WORD). One restaurant often holds a
                  Combined and a Retail Food licence for the same door, and
                  is listed once (denver_doors); a commissary is listed by
                  name only.
  FoodSanDiego   San Diego County Environmental Health and Quality's food
                  facility permits (Socrata r2v4-ba3x, refreshed daily), the
                  types that serve the public. The county is the health
                  department for all of it, the City of San Diego and the
                  other seventeen cities included, so this is the whole metro
                  area. Its older copy (c5ez-ufrd) has latitude and longitude
                  columns that are empty, and the county publishes no
                  inspection results, so there is no date and no coordinates
                  (locations.py geocodes the addresses). The area is the
                  mailing city: La Jolla and Chula Vista, but North Park and
                  Convoy are "San Diego". Trucks, carts and caterers are listed
                  by name with no address and so no pin, since a truck's or
                  cart's address is its commissary's and a caterer's its
                  kitchen's; home kitchens are not listed at all.

    python city_restaurants.py --dry-run            fetch and report, write nothing
    python city_restaurants.py                      every city above
    python city_restaurants.py --subreddit chicagofood
"""

import argparse
import collections
import csv
import io
import json
import math
import re
import threading
import time
import urllib.parse
import urllib.request

import db
import extract          # for normalize_entity, as restaurants.group_by_name keys names
import restaurants
import streets
import subreddits

UA = {"User-Agent": "restaurant-list-loader/0.1"}
ACTIVE_SINCE = restaurants.ACTIVE_SINCE
CHAIN_LOCATIONS = restaurants.CHAIN_LOCATIONS
PAGE = 50000

# The table, here as well as in schema.sql (which creates it on boot), so a
# load can run against a database whose poller has not been redeployed yet.
# tests/test_city_restaurants.py checks the two are the same statement.
TABLE_SQL = """create table if not exists city_restaurants (
  subreddit      text not null,
  name           text not null,          -- display form, as the source lists it
  name_key       text not null,          -- normalized, matches mentions.entity_key
  category       text,                   -- the source's facility type, where it has one
  areas          text[],                 -- cities or districts its locations are in
  location_count int not null default 1,
  addresses      jsonb,
  is_chain       boolean not null default false,
  last_seen      date,                   -- most recent inspection on record
  source         text not null,
  loaded_at      timestamptz not null default now(),
  primary key (subreddit, name_key)
);
-- Subreddit and name in one index: a name is matched within its own city, and
-- with the name alone every probe read all four cities' candidates before
-- throwing three away -- 24 times slower on a list this size. btree_gin is
-- what lets a plain text column sit in a GIN index beside the trigrams. The
-- name-only index this replaces is dropped where it was built.
create extension if not exists btree_gin;
drop index if exists city_restaurants_trgm_idx;
create index if not exists city_restaurants_sub_trgm_idx
  on city_restaurants using gin (subreddit, name_key gin_trgm_ops);"""


def _get(url, attempts=4):
    """The body of a GET, with a few retries: these are one-off loads from
    public servers, where a dropped connection is the usual failure."""
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=180) as r:
                return r.read()
        except OSError as e:
            if attempt == attempts - 1:
                raise
            wait = 5 * 2 ** attempt
            print(f"    {type(e).__name__}: {e}, retrying in {wait}s")
            time.sleep(wait)


def _socrata(base, select, where, order, pause=0.5):
    """Every row of a Socrata query, paged."""
    offset = 0
    while True:
        params = {"$select": select, "$where": where, "$order": order, "$limit": PAGE, "$offset": offset}
        rows = json.loads(_get(f"{base}?{urllib.parse.urlencode(params)}"))
        yield from rows
        if len(rows) < PAGE:
            return
        offset += PAGE
        time.sleep(pause)


def _arcgis(layer, what, params, size=2000, pause=0.2):
    """Every feature of an ArcGIS layer or table query, paged. A server says
    there is more with exceededTransferLimit, and some say so on a page with
    nothing in it, so an empty page ends it too. An error answer is
    SystemExit, as a missing layer is (la_service)."""
    offset = 0
    while True:
        q = urllib.parse.urlencode(dict(params, f="json", resultOffset=offset, resultRecordCount=size))
        page = json.loads(_get(f"{layer}/query?{q}"))
        if page.get("error"):
            raise SystemExit(f"{what}: {page['error']}")
        feats = page.get("features", [])
        yield from feats
        if not feats or (len(feats) < size and not page.get("exceededTransferLimit")):
            return
        offset += len(feats)
        time.sleep(pause)


def _row(name, area, address, zipcode, category, date, ident=None, lat=None, lng=None):
    """One location in the shape restaurants.group_by_name reads. `ident`,
    `lat` and `lng` are for locations.py, which pins these places on the map;
    group_by_name ignores them, so they never reach the table. (Which rows a
    fetcher returns does reach it: toronto() leaving out records is a change
    to the table as much as to the map.) `pin_street` is the address of the
    row the coordinates came from, which is not always the row the rest came
    from (see _pin), and Toronto's is the street without its unit."""
    return {"dba": name, "boro": area, "building": "", "street": address, "zipcode": zipcode,
            "cuisine_description": category, "inspection_date": date,
            "id": ident, "lat": lat, "lng": lng, "pin_street": address}


def _merged(keys, groups):
    """`keys` in lists that are one thing each, given `groups` of keys known
    to be one: every key is in exactly one list, with every key a chain of
    groups ties it to. Toronto's records and Denver's licences are both
    gathered into places this way."""
    parent = {k: k for k in keys}

    def root(k):
        while parent[k] != k:
            parent[k] = k = parent[parent[k]]
        return k

    for group in groups:
        group = list(group)
        for k in group[1:]:
            parent[root(k)] = root(group[0])
    out = collections.defaultdict(list)
    for k in parent:
        out[root(k)].append(k)
    return list(out.values())


def _pin(row, lat, lng, street):
    """Give a place the coordinates of an older inspection that has them, with
    that inspection's street: a coordinate must not be paired with an address
    it was not measured at. The row's own street, which the table load stores,
    stays the newest one."""
    if row["lat"] in (None, "") and lat not in (None, ""):
        row.update(lat=lat, lng=lng, pin_street=street)


# ---------------------------------------------------------------- Chicago

CHICAGO = "https://data.cityofchicago.org/resource/4ijn-s7e5.json"
# Facility types that serve food to the public. The dataset also inspects
# schools, daycares, hospitals, groceries and wholesalers, and its type is
# free text ("Restaurant", "TAVERN", "Mobile Food Preparer", "ROOFTOPS").
CHICAGO_SERVES = ("restaurant", "bakery", "mobile", "tavern", "bar", "rooftop", "kiosk", "pop-up", "coffee",
                  "cafe", "ice cream", "deli", "brewery", "paleteria", "donut")
CHICAGO_NOT = ("school", "daycare", "grocery", "shared kitchen", "barber", "herbal")


def chicago():
    seen, out, kept = set(), [], {}
    # Newest inspection first, so the row kept for a licence is its latest:
    # that one says whether the place has since gone out of business.
    for r in _socrata(CHICAGO, "license_,dba_name,aka_name,facility_type,address,zip,inspection_date,results,latitude,longitude",
                      f"inspection_date > '{ACTIVE_SINCE}'", "inspection_date DESC, inspection_id"):
        lic = r.get("license_")
        if not lic:
            continue
        if lic in seen:
            # An older inspection of a kept licence, for the coordinates its
            # newest one lacks. A licence dropped below stays dropped.
            if kept.get(lic) is not None:
                _pin(kept[lic], r.get("latitude"), r.get("longitude"), (r.get("address") or "").strip())
            continue
        seen.add(lic)
        kept[lic] = None
        kind = (r.get("facility_type") or "").strip()
        low = kind.lower()
        if not any(w in low for w in CHICAGO_SERVES) or any(w in low for w in CHICAGO_NOT):
            continue
        if (r.get("results") or "").lower() == "out of business":
            continue
        # aka_name is the name on the door ("SURF'S UP"); dba_name is often the
        # company behind it ("TJM FULFILLMENT - SURF'S UP SOUTH SHORE").
        name = (r.get("aka_name") or r.get("dba_name") or "").strip()
        kept[lic] = _row(name, "Chicago", (r.get("address") or "").strip(), r.get("zip"), kind.title(),
                         r.get("inspection_date"), lic, r.get("latitude"), r.get("longitude"))
        out.append(kept[lic])
    return out


# ---------------------------------------------------------------- Austin

AUSTIN = "https://data.austintexas.gov/resource/ecmv-9xxi.json"
# The address is one string with no break between street and city:
# "11200 Lakeline Mall Dr Cedar Park, TX 78613-1500". These are the cities
# of more than one word in the health department's area; any other city is
# the last word before the comma.
AUSTIN_CITIES = ("Cedar Park", "Round Rock", "Bee Cave", "Bee Caves", "Del Valle", "West Lake Hills",
                 "Sunset Valley", "Lago Vista", "Dripping Springs", "Point Venture", "Mustang Ridge",
                 "San Leanna", "The Hills", "Village Of The Hills", "Jonestown", "Liberty Hill")
_AUSTIN_ADDR = re.compile(r"^(.*?),\s*TX\s+(\d{5})", re.S)


def austin_address(raw):
    """(street, city, zip) from Austin's one-string address; city and zip None when it does not parse."""
    text = " ".join((raw or "").split())
    m = _AUSTIN_ADDR.match(text)
    if not m:
        return text, None, None
    head = m.group(1)
    for city in sorted(AUSTIN_CITIES, key=len, reverse=True):
        if head.lower().endswith(" " + city.lower()):
            return head[:-len(city)].strip(), city.title(), m.group(2)
    street, _, city = head.rpartition(" ")
    return street.strip(), city.title(), m.group(2)


def austin():
    # Newest inspection first, so a place's row is its latest. That row can
    # lack lat and lng (the dataset geocodes some inspections and not
    # others), so the coordinates, and the street they were measured at, come
    # from the newest row that has them.
    places = {}
    for r in _socrata(AUSTIN, "facility_id,restaurant_name,address,inspection_date,lat,lng",
                      "facility_id is not null", "inspection_date DESC, facility_id"):
        fid = r.get("facility_id")
        if fid in places:
            _pin(places[fid], r.get("lat"), r.get("lng"), austin_address(r.get("address"))[0])
            continue
        street, city, zipcode = austin_address(r.get("address"))
        places[fid] = _row((r.get("restaurant_name") or "").strip(), city, street, zipcode, None,
                           r.get("inspection_date"), fid, r.get("lat"), r.get("lng"))
    return list(places.values())


# ---------------------------------------------------------------- Los Angeles

ARCGIS_SEARCH = "https://www.arcgis.com/sharing/rest/search"
LA_TITLE = "Environmental Health Restaurant and Market Inventory"
LA_OWNER = "ph.lacounty.gov"


def la_service():
    """The feature layer of the county's newest inventory. It is republished
    every quarter under a new title and address ("... Inventory 09/30/26"),
    so it is looked up by title and publisher, newest first."""
    q = urllib.parse.urlencode({"f": "json", "num": 20, "sortField": "modified", "sortOrder": "desc",
                                "q": f'title:"{LA_TITLE}" type:"Feature Service"'})
    for item in json.loads(_get(f"{ARCGIS_SEARCH}?{q}")).get("results", []):
        if item.get("title", "").startswith(LA_TITLE) and LA_OWNER in item.get("owner", "") and item.get("url"):
            print(f"  LA County inventory: {item['title']}")
            return item["url"].rstrip("/") + "/0"
    raise SystemExit(f"no '{LA_TITLE}' published by {LA_OWNER} was found on ArcGIS")


def los_angeles(geometry=False):
    """`geometry` asks for each place's coordinates too: only locations.py
    wants them, and the boot load (ensure_loaded) would throw them away."""
    out = []
    for f in _arcgis(la_service(), "LA County inventory", {
            "where": "PE_DESCRIPTION LIKE 'RESTAURANT%'", "returnGeometry": str(geometry).lower(), "outSR": 4326,
            "outFields": "FACILITY_ID,FACILITY_NAME,FACILITY_ADDRESS,FACILITY_CITY,FACILITY_ZIP",
            "orderByFields": "ObjectId"}):
        a, g = f["attributes"], f.get("geometry") or {}
        # The inventory is the places permitted now; it carries no inspection date.
        out.append(_row((a.get("FACILITY_NAME") or "").strip(), (a.get("FACILITY_CITY") or "").strip(),
                        (a.get("FACILITY_ADDRESS") or "").strip(), (a.get("FACILITY_ZIP") or "")[:5] or None,
                        "Restaurant", None, a.get("FACILITY_ID"), g.get("y"), g.get("x")))
    return out


# ---------------------------------------------------------------- Toronto

TORONTO = ("https://ckan0.cf.opendata.inter.prod-toronto.ca/datastore/dump/"
           "75dbb3ff-8281-4f03-9de2-bd1214761302")
_TORONTO_ADDR = re.compile(r"^(.*?)\s+([A-Z]\d[A-Z]\s?\d[A-Z]\d)$")


def toronto_address(raw):
    """(street, postal code) from DineSafe's "1871 O'Connor Dr None M4A 1X1";
    "None" stands where a unit number would be, and where the postal code
    would be when it is missing too ("19C Finch Ave W None None"). A postal
    code cut short ("361 SPADINA AVE None M5T 23") is dropped with it, so
    neither is read as a unit."""
    text = " ".join((raw or "").split())
    m = _TORONTO_ADDR.match(text)
    street, postal = (m.group(1), m.group(2)) if m else (text, None)
    return re.sub(r"(\s+None)*(\s+M\d[A-Z](\s?[0-9A-Z]{1,3})?)?(\s+None)*$", "", street), postal


# The words that end a street's name ("Ave", "Blvd", "The Queensway"), after
# which come the compass letter and then the unit. From the table every
# city's streets are read with, Toronto takes the short spellings DineSafe
# writes a street with, and not the rest: it spells no type out but Lane, so
# "Place" after a street is a building ("161 Bay St BCE Place"), and so are
# the short words it never ends a street with ("220 Yonge St Eaton Ctr",
# "Royal Bank Plz"), which read as types would carry the building into the
# street and keep a record that names it from meeting one that does not.
# Beside them are the ones only DineSafe writes (Canada Post's "Cres" and
# "Gdns", and the names that are their own type, "The Queensway", "Bayview
# Wood"). Read from the dump in 2026-12: with these and the -way names ("The
# Westway", "Leeward Glenway") all but a few dozen of its addresses have one.
_NOT_TORONTO_TYPES = frozenset("CT CTR PT PLZ PASS RUN LOOP CV GLN RDG ALY XING HWY RTE".split())
TORONTO_STREET_TYPES = (frozenset(streets.TYPES.values()) - _NOT_TORONTO_TYPES) | frozenset(
    "LANE CRES CRT CRCT CRCL CIRCT GDNS HTS GATE GT GRN GRV PARK PK LINE PATH QUAY QUEENSWAY KINGSWAY BOARDWALK "
    "CROSS MEWS WHARF WOOD HILL".split())
_UNIT = re.compile(r"^(UNIT|SUITE|STE|FLR|FLOOR|BLDG|BSMT|RM|LVL)\b|^#")


def toronto_street_unit(street):
    """(street, unit) from a DineSafe street: the street upper case, as the
    other cities' sources write theirs, and the unit as a key to compare, or
    None. The old system wrote "21 DALHOUSIE ST, Flr-MAIN" and the new one
    "21 Dalhousie St Flr-MAIN": both are 21 DALHOUSIE ST, unit FLRMAIN.

    The street ends at its last type word ("Ave", "Dr"), with the compass
    letter after it; the rest is the unit, marked ("Unit-FC12", "Bldg-1") or
    not ("1-6", "B18", "PH"). A type or a marker straight after the house
    number starts the name instead: "St Clair Ave W", "5 Ste Anne Dr",
    "Highway 27". An address with no type word keeps everything up to a
    marker or the trailing numbers."""
    head, _, rest = (street or "").partition(",")
    words = head.upper().split()
    end = None
    for i in range(1, len(words)):
        w = words[i]
        if i == 1 and w in ("HWY", "HIGHWAY") and len(words) > 2:
            end = 3
        elif i >= 2 and end is not None and _UNIT.match(w):
            break
        elif i >= 2 and (w in TORONTO_STREET_TYPES or (w.endswith("WAY") and len(w) > 4)):
            end = i + 1
    if end is not None and end < len(words) and words[end] in ("N", "E", "S", "W"):
        end += 1
    if end is None:
        end = next((i for i in range(2, len(words)) if _UNIT.match(words[i])), len(words))
        while end > 2 and any(c.isdigit() for c in words[end - 1]):
            end -= 1
    unit = [w for w in words[end:] + rest.upper().split() if w != "NONE"]
    unit = re.sub(r"[^A-Z0-9]", "", re.sub(r"^(UNIT|SUITE|STE)\b|^#", "", " ".join(unit)))
    # "Bldg-0" and "Bldg--" stand where there is no unit.
    return " ".join(words[:end]), (None if re.fullmatch(r"(BLDG|FLR)?0*", unit) else unit)


def toronto_id(row):
    """Which place a DineSafe record is. estId is a record id from the system
    DineSafe moved to in November 2025; oldEstId is the number the city
    handed out, in order, before that. A record the move carried over keeps
    that number beside its new estId, and so does the stale copy it left
    behind under the number itself, so the two are one place. Places opened
    since the move have none ("None") and are their estId."""
    old = (row.get("oldEstId") or "").strip()
    return old if old.isdigit() else row.get("estId")


def _carried(row):
    """Whether a record is the new system's: the records the move left behind
    are still under their old number as their estId, and stop on 2025-11-07."""
    return not (row.get("estId") or "").isdigit()


def _same_doors(records):
    """Records of one name at one street, in groups that are one place each:
    a different unit on both sides keeps two records apart (two Tim Hortons
    counters in the Eaton Centre), and a record with no unit is the place
    the others are at when they agree on one. Where they do not, it cannot
    be told which it belongs to, and it stays a place of its own."""
    by_unit = collections.defaultdict(list)
    for rec in records:
        by_unit[rec["unit"]].append(rec)
    plain = by_unit.pop(None, [])
    if len(by_unit) == 1:
        (only,) = by_unit.values()
        return [only + plain]
    return list(by_unit.values()) + ([plain] if plain else [])


def toronto():
    # One row per infraction or inspection. A record is its estId: the date
    # of its latest inspection, and that row's name, address and coordinates
    # (every row of a record carries the same latitude and longitude,
    # measured at its address). It was closed then if any inspection of that
    # date closed it: a closure order and a pass on one day is a place closed
    # that day, and the pass must not outweigh the order.
    records = {}
    for r in csv.DictReader(io.StringIO(_get(TORONTO).decode("utf-8-sig"))):
        eid = r.get("estId")
        if not eid:
            continue
        date = r.get("inspectionDate") or ""
        closed = (r.get("inspectionStatus") or "").lower() == "closed"
        rec = records.get(eid)
        if rec is None or date > rec["date"]:
            records[eid] = {"date": date, "closed": closed, "row": r, "eid": eid}
        elif date == rec["date"]:
            rec["closed"] = rec["closed"] or closed
    for rec in records.values():
        r = rec["row"]
        street, postal = toronto_address(r.get("address"))
        base, unit = toronto_street_unit(street)
        rec.update(pid=toronto_id(r), carried=_carried(r), name=(r.get("estName") or "").strip(),
                   street=street, postal=postal, base=base, unit=unit,
                   has_pin=all(r.get(k) not in (None, "", "None") for k in ("latitude", "longitude")))

    # Records that are one place: the two copies of a place the move carried
    # over (one toronto_id), and a place registered again at its door (a new
    # licence, a new owner who kept the name), which is another record with
    # the same name at the same house number and street. A record with no
    # street is never matched by it.
    by_pid, by_street = collections.defaultdict(list), collections.defaultdict(list)
    for eid, rec in records.items():
        by_pid[rec["pid"]].append(eid)
        if rec["base"]:
            by_street[(extract.normalize_entity(rec["name"]), rec["base"])].append(rec)
    same = list(by_pid.values()) + [[rec["eid"] for rec in door]
                                    for recs in by_street.values() for door in _same_doors(recs)]
    places = [[records[eid] for eid in place] for place in _merged(records, same)]

    out, doors = [], collections.Counter()
    for recs in places:
        # Whether the place is still open is its latest inspection, whichever
        # record it is on: a stale copy or an old registration closed by
        # order must not hide the record inspected since, nor stand in for it.
        # A record closed on that date closes the place, whatever another
        # record of it says of the same day.
        date = max(rec["date"] for rec in recs)
        if date < ACTIVE_SINCE or any(rec["closed"] for rec in recs if rec["date"] == date):
            continue
        # What the place is called and where it is pinned come from the
        # record the city keeps now: the new system's, its latest.
        rec = max(recs, key=lambda rec: (rec["carried"], rec["date"]))
        # Pinned where that record was measured, or, when it has no
        # coordinates, where the next record that has them was, with that
        # record's street (as _pin does for the other cities).
        at = rec if rec["has_pin"] else max(recs, key=lambda r: (r["has_pin"], r["carried"], r["date"]))
        # The id orders a name's branches for locations.py, which pins the
        # first by length and then text. The places the move carried over or
        # opened since come first ("0"), then the 1,900 it never carried over
        # ("1"): some have closed, but about half have nothing at their
        # address in the new system, among them places plainly open (Bar
        # Pompette, Buca on Scollard), so they stay on the list, but their
        # low numbers must not pin a name ahead of the branches the city
        # inspects now. Within each, oldest first: an old number padded to
        # eighteen digits sorts before every eighteen-character new-system id.
        oldest = min(r["pid"].zfill(18) for r in recs)
        row = _row(rec["name"], "Toronto", rec["street"], rec["postal"], None, date,
                   f"{0 if rec['carried'] else 1}{oldest}", at["row"].get("latitude"), at["row"].get("longitude"))
        row["pin_street"] = at["base"]
        out.append((row, at))
        doors[(extract.normalize_entity(row["dba"]), at["base"])] += 1
    # Places of one name kept apart by their units (two counters in one mall)
    # would list the same street twice; those show their unit as well.
    for row, at in out:
        if at["base"] and doors[(extract.normalize_entity(row["dba"]), at["base"])] > 1:
            row["pin_street"] = " ".join(w for w in at["street"].upper().replace(",", " ").split() if w != "NONE")
    return [row for row, _ in out]


# ---------------------------------------------------------------- Denver

DENVER = ("https://services1.arcgis.com/zdB7qR0BtYrg0Xpl/arcgis/rest/services/"
          "ODC_active_business_licenses/FeatureServer/42")
# A Combined License bundles a place's food licence with its liquor or
# tobacco one, so most restaurants with a bar hold one, often beside a newer
# Retail Food licence for the same door. A commissary licence is a kitchen
# that supplies trucks, carts, caterers and counters inside other shops.
DENVER_TYPES = ("Retail Food", "Combined License", "Retail Food - Commissary")
DENVER_COMMISSARY = "Retail Food - Commissary"
# Not a food licence, and no place is listed for one: it is fetched beside
# them because it is the one thing the table says about what a food licence's
# address is. Filling stations, liquor stores, pharmacies and convenience
# stores hold it; see DENVER_SHOP_WORD.
DENVER_TOBACCO = "Retail Tobacco Store"

# The table gives each licence's point in the city's own grid, Colorado
# Central state plane (EPSG:2877, US survey feet), not in degrees, and as a
# table rather than a layer it cannot be asked to reproject. The inverse
# Lambert conformal conic below turns it into latitude and longitude; it
# agrees with the city's own reprojection of its liquor licences to well
# under a millimetre.
_FT = 1200 / 3937
_A, _F = 6378137.0, 1 / 298.257222101           # GRS 80, NAD83's ellipsoid
_E = (2 * _F - _F * _F) ** 0.5
_LAT1, _LAT2, _LAT0, _LNG0 = (math.radians(d) for d in (39.75, 38.45, 37 + 50 / 60, -105.5))
_X0, _Y0 = 3000000 * _FT, 1000000 * _FT


def _lcc_m(lat):
    return math.cos(lat) / math.sqrt(1 - (_E * math.sin(lat)) ** 2)


def _lcc_t(lat):
    es = _E * math.sin(lat)
    return math.tan(math.pi / 4 - lat / 2) / ((1 - es) / (1 + es)) ** (_E / 2)


_N = (math.log(_lcc_m(_LAT1)) - math.log(_lcc_m(_LAT2))) / (math.log(_lcc_t(_LAT1)) - math.log(_lcc_t(_LAT2)))
_AF = _A * _lcc_m(_LAT1) / (_N * _lcc_t(_LAT1) ** _N)
_RHO0 = _AF * _lcc_t(_LAT0) ** _N


def colorado_central(x, y):
    """(lat, lng) of a Colorado Central state plane point in US survey feet,
    or (None, None) for a missing or zero one."""
    if not x or not y:
        return None, None
    dx, dy = x * _FT - _X0, _RHO0 - (y * _FT - _Y0)
    t = (math.hypot(dx, dy) / _AF) ** (1 / _N)
    lat = math.pi / 2 - 2 * math.atan(t)
    for _ in range(6):                      # converges to a micron in three
        es = _E * math.sin(lat)
        lat = math.pi / 2 - 2 * math.atan(t * ((1 - es) / (1 + es)) ** (_E / 2))
    return math.degrees(lat), math.degrees(math.atan2(dx, dy) / _N + _LNG0)


# Two licences of one name are one door when their points are this close.
# Every licence has a point, and the two licences of one restaurant spell
# its address every which way ("5075 LEETSDALE DR UNIT C" and "... C",
# "1745 -61 WAZEE ST" and "1745 WAZEE ST", 3160 S and 3160 N Tejon at one
# point), so the point decides, not the string. Measured on the live list
# (2026-12): of 855 pairs of same-name licences within 150 m, 847 are within
# 100 m, 836 of them with the same house number; every one inspected was one
# building, the 11 with different house numbers included (a hotel on a
# corner, 7577 and 7581 E Academy). The pairs are spread thinly from 30 m to
# 100 m (one restaurant's two licences put at either end of a big
# building), and the nearest genuinely separate branches are 150 m and more
# apart (two Starbucks at 189 m). Airport counters closer than that carry
# units, which keep them apart.
DENVER_DOOR_METRES = 100

_UNIT_LABEL = re.compile(r"#|\b(?:UNIT|STE|SUITE|APT|SPACE|SP|NO)\b\.?")


def denver_unit(address, no_unit):
    """A licence's unit as a set of tokens, or None when it gives none. The
    table gives the address with and without its unit, so the unit is what
    the first adds. Labels go ("UNIT C" is C, "# BM-4B" is BM-4B), and letters
    and digits are tokens of their own, so "B100" and "100B" are one unit,
    and "F&G" holds F."""
    full = " ".join((address or "").upper().split())
    base = " ".join((no_unit or full).upper().split())
    text = full[len(base):] if full.startswith(base) else ""
    tokens = frozenset(re.findall(r"[A-Z]+|\d+", _UNIT_LABEL.sub(" ", text)))
    return tokens or None


def units_agree(a, b):
    """Whether two units can be one door: the same tokens, or one licence's
    unit inside the other's ("800" and "800-119", "1" and "1 & 2"). It does
    not carry over: "1" and "2" both agree with "1 & 2" and not with each
    other, and "800-119" and "800-120" both agree with "800"; denver_doors
    tells the two cases apart."""
    return a <= b or b <= a


def _bfn_order(bfn):
    """(year, number) of a business file number, "2002-BFN-100000" after
    "2002-BFN-43790"; one that does not parse goes last."""
    m = re.match(r"(\d{4})-BFN-(\d+)$", (bfn or "").strip())
    return (int(m.group(1)), int(m.group(2))) if m else (9999, 0)


def _bfn_id(bfn):
    """The business file number as an id whose string order is its age, the
    order locations.group_by_name pins by (length, then text)."""
    year, number = _bfn_order(bfn)
    return f"{year:04d}-BFN-{number:010d}"


def _denver_site(no_unit, unit):
    """An address as (house number, direction, first street word, unit), so
    "700 WATER ST" and "700 WATER ST " are one and 1085 N and 1085 S
    Broadway are not."""
    words = " ".join((no_unit or "").upper().split()).split()
    direction = words[1] if len(words) > 2 and words[1] in ("N", "S", "E", "W") else None
    rest = words[2:] if direction else words[1:]
    return (words[0] if words else "", direction, rest[0] if rest else "", unit)


def denver_doors(licences):
    """The doors of one name's licences, as lists of licences, each list
    oldest first. Decided by point and unit, never by licence order:

    two licences within DENVER_DOOR_METRES that give the same unit are one
    door, and so are two within it that give no unit. A unit with another
    door's unit inside it ("800-119" beside "800") is that door, said more
    exactly, and joins it: so "800", "800-119" and "800-120" are one door,
    the plain "800" being the suite all three are in. It joins only when
    there is one such door to join. "1 & 2" beside the counters at "1" and
    at "2" has two, cannot be both, and stays a door of its own without
    making one of them; and with no plain "800", "800-119" and "800-120" are
    two doors, as BC-43 and BC-45 are. (The doors a unit can join are the
    ones in reach that have no smaller unit of their own in reach.) Then a
    door of licences with no unit joins a door with units only when exactly
    one such door is in reach, since a licence that says nothing of its unit
    cannot choose between the airport club at BC-43 and the one at BC-45.

    Two licences that give the very same address and unit are in reach
    however far apart their points: the city sometimes places the two
    licences of one large site ("700 WATER ST", the aquarium) 180 m apart."""
    pts = [(a.get("X_COORD"), a.get("Y_COORD")) for a in licences]
    units = [denver_unit(a.get("ADDRESS"), a.get("AddressNoUnit")) for a in licences]
    sites = [_denver_site(a.get("AddressNoUnit") or a.get("ADDRESS"), u) for a, u in zip(licences, units)]

    def near(i, j):
        (xi, yi), (xj, yj) = pts[i], pts[j]
        if sites[i][0] and sites[i] == sites[j]:
            return True
        return bool(xi and yi and xj and yj) and math.hypot(xi - xj, yi - yj) * _FT <= DENVER_DOOR_METRES

    def reach(g, h):
        return any(near(i, j) for i in g for j in h)

    pairs = [(i, j) for i in range(len(licences)) for j in range(i + 1, len(licences))]
    same = _merged(range(len(licences)), [(i, j) for i, j in pairs if units[i] == units[j] and near(i, j)])
    bare = [g for g in same if units[g[0]] is None]
    marked = [g for g in same if units[g[0]] is not None]
    unit_of = [units[g[0]] for g in marked]
    inside = [[b for b in range(len(marked)) if unit_of[b] < unit_of[a] and reach(marked[a], marked[b])]
              for a in range(len(marked))]
    joins = []
    for a in range(len(marked)):
        plain = [b for b in inside[a] if not inside[b]]
        if len(plain) == 1:
            joins.append((a, plain[0]))
    with_unit = [[i for a in door for i in marked[a]] for door in _merged(range(len(marked)), joins)]
    for g in bare:
        in_reach = [h for h in with_unit if reach(g, h)]
        if len(in_reach) == 1:
            in_reach[0].extend(g)
            g.clear()
    doors = [sorted((licences[i] for i in g), key=lambda a: _bfn_order(a.get("BFN")))
             for g in with_unit + bare if g]
    return sorted(doors, key=lambda d: _bfn_order(d[0].get("BFN")))


# The kinds of licence holder that are not somewhere to eat, matched on the
# name listed. Retail Food licenses every shop that sells food, and Denver's
# table says nothing more about what a licence is for (its sub-type is "NA"
# on every food licence). Chicago's list drops groceries and LA's takes
# restaurants only, so these go here too: supermarkets, convenience stores
# and filling stations, pharmacies, dollar stores, liquor stores, delivery
# depots, and the kitchens of hospitals, cooking schools, apartment buildings
# and their associations. Brands and phrases, which no restaurant is named
# by; the single words one can be named for are DENVER_SHOP_WORD's. A counter
# inside a supermarket under its own name (Snowfox, a Starbucks in a Safeway)
# stays. Hotels stay too: a hotel's licence covers its restaurant and bar,
# which people name by the hotel (the Brown Palace, the Crawford). An
# apartment building is one whose name ends in the word, as all 19 of them
# do (2026-12), not a bar with it in its name.
DENVER_NOT_FOOD = re.compile("|".join((
    # supermarkets
    r"\b(?:safeway|king soopers|sprouts farmers market|whole foods market|natural grocers|vitamin cottage"
    r"|trader joes|walmart|wal mart|costco|sams club|albertsons|leevers|save a lot|supermarket)\b",
    r"^target(?:$| store\b| corporation\b| t ?\d+\b)", r"\bgrocery(?: store)?$", r"\bgroceries$",
    # convenience stores and fuel
    r"\b(?:7 eleven|circle k|quiktrip|conoco|exxon|sinclair|phillips 66|valero|maverik|loaf n jug|kum go"
    r"|stinker stores|lone star markets|food mart|mini mart|convenience store)\b",
    # pharmacies and dollar stores
    r"\b(?:walgreens|cvs|rite aid|dollar tree|family dollar|dollar general)\b",
    # liquor stores and delivery depots
    r"\bliquor store\b", r"\bliquor mart\b", r"\b(?:gopuff|prime now)\b",
    # institutional kitchens
    r"\b(?:hospital|medical center|medical ctr|behavioral health|recovery center|assisted living|senior living"
    r"|daycare|cooking school|culinary arts|public school|homeowners|condominium)\b", r"\bapartments$",
)))
# A shop's word that a restaurant or a bar is named for as well: Federal
# Shell is a filling station and Crab Shell a seafood house, Capitol Heights
# Pharmacy fills prescriptions and a bar called The Pharmacy pours drinks.
# The name cannot tell them apart, so the record has to: the licence is left
# out only when the same premises also hold a Retail Tobacco Store licence
# (_sells_tobacco), which the stations, liquor stores, pharmacies and corner
# shops do and a restaurant all but never does. Measured on the live table
# (2026-12): of the 98 food licences these words match, 85 have a tobacco
# licence at their premises. The 13 without (ten liquor stores and the three
# Russell's Convenience) are listed, the cheaper mistake: a shop on the list
# is a row nobody mentions, and a restaurant left off it is a place with no
# official record and no pin. A tobacco licence alone decides nothing, since
# bars and hotels hold one too (El Tamarindo, the Brown Palace).
DENVER_SHOP_WORD = re.compile("|".join((r"\bshell$", r"\bconvenience$", r"\bpharmacy\b", r"\bliquors?$")))


def denver_not_food(name, tobacco=False):
    """Whether a name is a shop's or an institution's, not somewhere to eat.
    `tobacco` says the licence's premises also hold a tobacco licence, without
    which a word of DENVER_SHOP_WORD leaves nothing out."""
    key = extract.normalize_entity(name)
    return bool(DENVER_NOT_FOOD.search(key) or (tobacco and DENVER_SHOP_WORD.search(key)))


def _denver_address(licence):
    return " ".join((licence.get("AddressNoUnit") or licence.get("ADDRESS") or "").upper().split())


def _denver_trade_keys(licence):
    return {extract.normalize_entity(licence.get(f) or "") for f in ("TRADE_NAME", "ENTITY_NAME")} - {""}


def denver_tobacco_sites(licences):
    """The city's tobacco licences by where they are, to ask of a food
    licence (_sells_tobacco): under the city's address id, which two
    licences of one building share however each spells it, and under the
    address without its unit, for the licences with no id (350 rows of the
    table have none, 2026-12; none has a zero or a blank one, and neither
    is ever a key here)."""
    sites = collections.defaultdict(list)
    for a in licences:
        if a.get("LICENSE_TYPE") == DENVER_TOBACCO:
            for key in (("id", a.get("DADID") or None), ("at", _denver_address(a) or None)):
                if key[1] is not None:
                    sites[key].append(a)
    return dict(sites)


def _sells_tobacco(licence, sites):
    """Whether a food licence's own premises hold a tobacco licence too. The
    address is not enough where the food licence names a unit: one cigar shop
    in a mall, a food hall or the airport's 8500 Pena Blvd would make a shop
    of every counter in the building. There the tobacco licence must be for
    the same unit: one that agrees with it (units_agree) or shares a number
    with it ("2100&2300" and "2-2100"; a letter is not enough, B-12 and B-40
    being two ends of a concourse) or, when it gives no unit, one under the
    same name (Tom's Gateway Liquor, at "102" on one licence and nowhere on
    the other). A food licence with no unit has only its address to go by."""
    unit = denver_unit(licence.get("ADDRESS"), licence.get("AddressNoUnit"))
    names = _denver_trade_keys(licence)
    there = (sites.get(("id", licence.get("DADID") or None), [])
             + sites.get(("at", _denver_address(licence) or None), []))
    for t in there:
        t_unit = denver_unit(t.get("ADDRESS"), t.get("AddressNoUnit"))
        if unit is None:
            return True
        if t_unit is None:
            same = names & _denver_trade_keys(t)
        else:
            same = units_agree(unit, t_unit) or any(token.isdigit() for token in unit & t_unit)
        if same:
            return True
    return False


# Words that mark a company rather than a restaurant, which no door carries.
_DENVER_COMPANY = r"llc|l\.l\.c\.?|pllc|llp|lp|inc|incorporated|corp|corporation|ltd"
# A company word ending a name, stripped as many times as they are stacked
# ("Foo Inc LLC.").
_DENVER_COMPANY_SUFFIX = r"[\s,]+(?:" + _DENVER_COMPANY + r"|limited liability company|limited"
# The words a company's name ends in beside its company word ("Wendy's
# Properties, LLC"). They are ordinary words too, and a bar can trade as
# "Bar Management", so they come off only a name that is a company's: one
# that had a company word after them, or the licence's company field.
_DENVER_SUFFIX = re.compile(_DENVER_COMPANY_SUFFIX + r"|holdings|properties|enterprises?|investments|management"
                            r"|operations|operating|ventures?|franchising)[.,]*$", re.I)
_DENVER_COMPANY_SUFFIX = re.compile(_DENVER_COMPANY_SUFFIX + r")[.,]*$", re.I)
# A company word inside a name, where it ends one: followed by a separator
# or the end, so "Prime Now LLC- ZDV1" is cut and "Sushi Limited Express"
# and "LP's Tavern" are not.
_DENVER_INNER_COMPANY = re.compile(r"\b(?:" + _DENVER_COMPANY + r")\b(?!['’])\.?(?=\s*(?:[-,&/;]|$))", re.I)
_DENVER_HAS_COMPANY = re.compile(r"\b(?:" + _DENVER_COMPANY + r")\b(?!['’])", re.I)
_DENVER_DBA = re.compile(r"\s(?:dba|d/b/a)\s+(.+)$", re.I)


def denver_name(raw, company=False):
    """The name a licence trades under, without the company around it, or
    "" when there is none to be had. `company` says `raw` is the licence's
    company field, not its trade name.

    A licence with no trade name is listed under its company ("Sadboy
    Creamery LLC"), and some trade names are the company ("Jordans Deli
    LLC", "Wendy's Properties, LLC", "O&B, LLC d/b/a Koco Street Food").
    No door says LLC, so the company words at the end come off, and the name
    after a "dba" is the name. A franchise is held as "SIDHU, INC &
    7-ELEVEN, INC.": the brand comes after the franchisee. A company word
    still inside a name where it ends one ("Prime Now LLC- ZDV1") cuts it
    there, but only with a name before it: "Inc-redible Pizza" is a name
    that starts with one, and is kept whole."""
    name = " ".join((raw or "").split())
    m = _DENVER_DBA.search(name)
    if m:
        # What follows is a trade name wherever it was written: "Good Food
        # LLC dba Smooth Operations" trades as Smooth Operations.
        name, company = m.group(1), False
    parts = [p for p in name.split("&") if p.strip()]
    if len(parts) > 1 and all(_DENVER_HAS_COMPANY.search(p) for p in parts):
        name = parts[-1]
    while True:
        name = name.strip(" ,-")
        cut = (_DENVER_SUFFIX if company else _DENVER_COMPANY_SUFFIX).sub("", name)
        if cut == name:
            break
        name, company = cut, True
    for m in _DENVER_INNER_COMPANY.finditer(name):
        if name[:m.start()].strip(" ,-&"):
            name = name[:m.start()]
            break
        if not name[m.end():].strip(" .,-&"):
            return ""                       # "LLC": a company word and nothing else
    return name.strip(" ,-&")


# A piece of a licence name that shows its slash is not between restaurants,
# which keeps the name whole. Only what the city's own shared licences need,
# checked against all 58 of them (2026-12): a company ("DRI/MAPLE 20TH STREET
# STATION LLC"), a caterer that runs the kitchen ("Sodexo/Liberty Global"),
# or a hotel's "Suites", which pairs it with the name of a business park
# ("HAMPTON INN & SUITES DENVER AIRPORT/GATEWAY PARK"). Shops and hospitals
# among the pieces are left out with the licence (DENVER_NOT_FOOD) before
# this is asked.
DENVER_NOT_A_CONCEPT = re.compile(r"\b(?:llc|pllc|llp|lp|inc|incorporated|corp|corporation|ltd|dba"
                                  r"|sodexo|aramark|levy|delaware north|suites)\b")
# A piece that is only the city or one of its neighbourhoods says which
# branch the licence is for ("MUSEUM OF CONTEMPORARY ART/DENVER", "VIB BY
# BEST WESTERN DENVER/RINO", "Bodega Denver/Highlands"), and as a name of its
# own would answer for every mention of the place, so it is dropped and the
# other pieces are the names. "Denver Biscuit Co." is a restaurant: only a
# piece that is nothing but the place is one of these. Union Station is left
# off, being a building full of restaurants that a licence does name
# ("DENVER UNION STATION/CRAWFORD HOTEL").
DENVER_PLACES = frozenset((
    "denver", "colorado", "den", "dia", "airport", "downtown", "uptown", "rino", "river north", "lodo", "lohi",
    "highland", "highlands", "west highland", "capitol hill", "cap hill", "cherry creek", "five points",
    "wash park", "washington park", "baker", "berkeley", "tennyson", "sloans lake", "sunnyside", "stapleton",
    "central park", "lowry", "park hill", "city park", "congress park", "platt park", "south broadway", "sobo",
    "ballpark", "golden triangle", "larimer square", "dtc", "tech center", "glendale", "aurora", "lakewood",
    "englewood", "littleton", "arvada", "boulder", "golden"))
# Words for what any place serves or is, which name no one place and are
# dropped the same way: "The Kitchen/Upstairs" lists Upstairs, and "The Bar
# at Plaza 38" is not a place called The Bar.
DENVER_GENERIC = frozenset((
    "bar", "cafe", "coffee", "restaurant", "kitchen", "grill", "lounge", "pub", "tavern", "bakery", "deli",
    "market", "catering", "eatery", "bistro", "cantina", "taproom", "brewery", "food", "foods", "drinks",
    "breakfast", "brunch", "lunch", "dinner", "patio", "rooftop", "to", "go", "takeout"))


def _denver_piece(piece):
    """What a piece of a split licence name is: "name", a restaurant's own;
    "filler", only a place or only generic words; or "whole", a sign the
    name is not several restaurants at all (a company, or too short to be
    anything: "N/A")."""
    key = extract.normalize_entity(piece)
    words = key.split()
    if key in DENVER_PLACES or (words and all(w in DENVER_GENERIC for w in words)):
        return "filler"
    return "whole" if len(key) < 3 or DENVER_NOT_A_CONCEPT.search(key) else "name"


def _denver_is_concept(piece):
    return _denver_piece(piece) == "name"


def denver_names(name):
    """The names one licence covers. A building with several concepts holds
    one licence for all of them, written "Beckon/Major Tom" or "DENCHU/DEN
    BAR; KIZAKI AT DENCHU", and each is a restaurant people name on its own.
    A piece that is only a place or a generic word is not one and is left
    out: "Bodega Denver/Highlands" is Bodega Denver, "Baker/Beckon" is
    Beckon. The name stays whole when no piece is a name by itself
    ("Breakfast/Lunch Cafe") or one shows the slash means something else
    ("N/A", "d/b/a", "Sodexo/Liberty Global"; _denver_piece). Asked of the
    licence's name as it stands, before denver_name takes its company off,
    so a company after the slash is still there to be seen. A piece that is
    one concept inside another piece ("Kizaki at Denchu", "SIDEBAR/REVISION
    COFFEE AT SIDEBAR") is the concept's own name."""
    name = " ".join((name or "").split())
    pieces = [" ".join(p.split()) for p in re.split(r"[/;]", name)]
    kinds = [_denver_piece(p) for p in pieces]
    if len(pieces) < 2 or "whole" in kinds or "name" not in kinds:
        return [name]
    pieces = [p for p, kind in zip(pieces, kinds) if kind == "name"]
    keys = {extract.normalize_entity(p) for p in pieces}
    out = []
    for p in pieces:
        m = re.match(r"(.+?)\s+at\s+(.+)$", p, re.I)
        if m and extract.normalize_entity(m.group(2)) in keys and _denver_is_concept(m.group(1)):
            p = m.group(1)
        out.append(p)
    return out


# What a clerk writes where a licence has no trade name, keyed as names are.
_DENVER_NO_NAME = frozenset(("n a", "na", "none", "null", "not applicable", "same", "same as above"))


def _denver_listing(licence):
    """(the name as the licence gives it, the names it is listed under): its
    trade name, or its company when the trade name leaves nothing, split
    into its concepts and each without its company; (None, []) when neither
    holds a name."""
    for field in ("TRADE_NAME", "ENTITY_NAME"):
        company = field == "ENTITY_NAME"
        names = [n for n in (denver_name(p, company) for p in denver_names(licence.get(field))) if n]
        keys = [extract.normalize_entity(n) for n in names]
        # "99 INCORPORATED" leaves a number, which is no one's name for it,
        # and "N/A" or "NONE" is a blank: listed, every such licence in the
        # city would be one chain called N/A, and its company never read.
        names = [n for n, key in zip(names, keys) if re.search(r"[a-z]", key) and key not in _DENVER_NO_NAME]
        if names:
            return licence.get(field), names
    return None, []


def denver_listed(licence):
    """The names a licence is listed under; [] when it has none."""
    return _denver_listing(licence)[1]


def _denver_licences():
    """Every food licence in the table, and the tobacco licences that say
    which of their addresses are shops, as ArcGIS attribute dicts."""
    kinds = ",".join(f"'{t}'" for t in DENVER_TYPES + (DENVER_TOBACCO,))
    return [f["attributes"] for f in _arcgis(DENVER, "Denver business licences", {
        "where": f"LICENSE_TYPE IN ({kinds})", "orderByFields": "OBJECTID",
        "outFields": "BFN,LICENSE_TYPE,ENTITY_NAME,TRADE_NAME,ADDRESS,AddressNoUnit,ZIP,X_COORD,Y_COORD,DADID"})]


def denver_rows(licences, log=None, dropped=None):
    """denver()'s rows from the table's licences: one for each door of each
    name on a food licence. `log`, if given, is told how many licences were
    left out and why; `dropped`, a list, gets each (name, licence) left out
    as not somewhere to eat."""
    tobacco_sites = denver_tobacco_sites(licences)
    by_name = collections.defaultdict(list)
    counts = collections.Counter()
    for a in licences:
        if a.get("LICENSE_TYPE") not in DENVER_TYPES:
            continue
        raw, names = _denver_listing(a)
        if not names:
            counts["no name but a company's"] += 1
            continue
        tobacco = _sells_tobacco(a, tobacco_sites)
        # The whole name as well as each concept: "PRESBYTERIAN/ST. LUKE'S
        # MEDICAL CENTER" is one hospital, not a restaurant called Presbyterian.
        whole = denver_not_food(denver_name(raw), tobacco)
        kept = [] if whole else [n for n in names if not denver_not_food(n, tobacco)]
        for n in names:
            if n not in kept and dropped is not None:
                dropped.append((n, a))
        if not kept:
            counts["not somewhere to eat"] += 1
        # Each licence once per key, under its own spelling of the name.
        for key, n in {extract.normalize_entity(n): n for n in reversed(kept)}.items():
            by_name[key].append((n, a))
    out = []
    for key in sorted(by_name):
        named = by_name[key]
        spelling = {id(a): n for n, a in named}
        own = [a for _, a in named if a.get("LICENSE_TYPE") != DENVER_COMMISSARY]
        if not own:
            # Only a commissary: its address is where the food is made, not
            # where it is bought, so a taco truck would be pinned and counted
            # as a location at a shared kitchen on Federal Boulevard. The
            # name is listed, and the kitchen is not.
            a = min((a for _, a in named), key=lambda a: _bfn_order(a.get("BFN")))
            out.append(_row(spelling[id(a)], "Denver", "", None, a.get("LICENSE_TYPE"), None,
                            _bfn_id(a.get("BFN"))))
            continue
        for door in denver_doors(own):
            # The door's oldest licence, its coordinates with its own address.
            a = door[0]
            lat, lng = colorado_central(a.get("X_COORD"), a.get("Y_COORD"))
            # Active licences carry no inspection date, like LA's inventory.
            out.append(_row(spelling[id(a)], "Denver", " ".join((a.get("ADDRESS") or "").split()),
                            (a.get("ZIP") or "")[:5] or None, a.get("LICENSE_TYPE"), None,
                            _bfn_id(a.get("BFN")), lat, lng))
    if log:
        for why, n in counts.most_common():
            log(f"  left out {n:,} licences: {why}")
    return out


def denver():
    return denver_rows(_denver_licences(), log=print)


# ---------------------------------------------------------------- San Diego

SAN_DIEGO = "https://data.sandiegocounty.gov/resource/r2v4-ba3x.json"
# The county's permit types that sell food to the public, named exactly: an
# allow-list, so a type the county adds later (another kind of school or
# hospital kitchen) stays out until someone looks at it. Bakeries and
# tortillerias are "Retail Food Processing", coffee and boba shops "Low Risk",
# delis and markets with a counter "Retail Market with Deli". Left out:
# schools, hospitals, wholesalers, commissaries, vending, stores and carts
# that sell only packaged food, and every permit held at a home -- cottage
# food and Microenterprise Home Kitchens -- because a private address must
# never reach the site.
SAN_DIEGO_SERVES = frozenset((
    "Restaurant Food Facility", "Low Risk Food Facility", "Retail Market with Deli", "Retail Food Processing",
    "Mobile Food Facility Prep Unit", "Limited Food Prep Cart", "Limited Food Prep Truck", "Single Operating Site",
    "Satellite Food Service Operation", "Miscellaneous Food Facility", "Caterer", "Caterer - Direct Sales",
    "Host Facility", "Multiple Kitchen Complex Operation", "Restricted Food Service Facility",
    "Minimal Food Preparation"))
# Permits with no counter of their own. A truck or cart is recorded at the
# commissary it parks at overnight (135 trucks at 4637 Market St), a caterer
# at its kitchen, so the address is not where anyone eats. These keep their
# name, which is still the official one, and lose the address and the city:
# no pin, and no second "branch" at a commissary.
SAN_DIEGO_NO_COUNTER = frozenset((
    "Mobile Food Facility Prep Unit", "Limited Food Prep Cart", "Limited Food Prep Truck",
    "Caterer", "Caterer - Direct Sales"))

# The word a street name ends in is its type (streets.TYPES, the table
# locations.py judges the geocoder's answer with). What follows it is a unit
# ("RD 401", "DR A", "ST STE 100"), except after a highway, whose number is
# its name, and on the streets below.
_SD_UNIT_WORDS = frozenset(("STE", "SUITE", "UNIT", "SPC", "SP", "APT", "BLDG", "RM", "#"))
# The county's streets that carry a direction after their type: Hotel Circle
# North and Hotel Circle South are two streets on either side of a freeway.
# On every other street a lone N, S, E or W after the type is a suite
# ("6061 EL CAJON BLVD E", "10450 FRIARS RD S"), and sending it as a
# direction moves the pin: the Census answers "426 W 2ND AVE E" with 426 E
# 2nd Ave. The list cannot tell the two apart by itself, so these are named:
# every street in the permits where a direction letter follows the type
# (70 of them) was sent to the Census both ways in 2026-12, and these are
# the ones it answers on a directed street. A street it comes to have that
# is not here is split as before, and locations.accepted refuses a Census
# answer in another direction than its "unit".
SAN_DIEGO_DIRECTION_AFTER = frozenset((
    "HOTEL CIR", "LA JOLLA SCENIC DR", "HARBOR DR", "WOODSIDE AVE", "EVENING CREEK DR", "COAST HWY"))


def san_diego_address(raw):
    """(house number and street, unit) from the county's one-string address:
    "5664 MISSION CENTER RD 401" is ("5664 MISSION CENTER RD", "401"), and
    "635 HOTEL CIR S" keeps its direction (SAN_DIEGO_DIRECTION_AFTER). A
    street with no type (BROADWAY, EL CAMINO REAL) ends before a last word
    that has a digit in it or is a lone letter other than a direction:
    "609 BROADWAY B", "6965 EL CAMINO REAL 104", but "CAMINO DEL RIO N"."""
    words = " ".join((raw or "").upper().split()).split()
    cut = None
    for i in range(len(words) - 1, 0, -1):
        kind = streets.TYPES.get(words[i])
        if kind:
            cut = i + 1
            if kind in streets.HIGHWAYS and cut < len(words) and words[cut].isdigit():
                cut += 1
            # After the highway's number too: "937 COAST HWY 101 S".
            if (cut < len(words) and words[cut] in streets.DIRECTIONS
                    and " ".join(words[1:i] + [kind]) in SAN_DIEGO_DIRECTION_AFTER):
                cut += 1
            break
    if cut is None:
        last = words[-1] if len(words) > 2 else ""
        if any(c.isdigit() for c in last) or (len(last) == 1 and last not in "NSEW"):
            cut = len(words) - 1
            while cut > 2 and words[cut - 1] in _SD_UNIT_WORDS:
                cut -= 1
        else:
            return " ".join(words), ""
    unit = [w.lstrip("#") for w in words[cut:] if w not in _SD_UNIT_WORDS]
    return " ".join(words[:cut]), " ".join(w for w in unit if w)


def san_diego():
    # Only the permits in force. Until 2026-12-10 the dataset held nothing
    # else, and a facility that closed left it; since then it is every permit
    # issued from 2002 on, 44,000 of its 61,000 closed ("Completed"), with a
    # flag for the ones in force. Without the flag in the query the list is
    # three times the county's restaurants and pins places long gone.
    # "Expired" is in force and kept: it is a renewal not yet paid, and in
    # 2026-12 it covered places as busy as Las Cuatro Milpas.
    units, out = {}, []
    for r in _socrata(SAN_DIEGO, "record_id,record_name,business_type,address,city,zip",
                      "record_id is not null and active_permit = true", "record_id"):
        kind = (r.get("business_type") or "").strip()
        name = (r.get("record_name") or "").strip()
        if kind not in SAN_DIEGO_SERVES or not name:
            continue
        if kind in SAN_DIEGO_NO_COUNTER:
            street, base, unit, city, zipcode = "", "", "", None, None
        else:
            street = " ".join((r.get("address") or "").split())
            base, unit = san_diego_address(street)
            city, zipcode = (r.get("city") or "").strip().title() or None, (r.get("zip") or "")[:5] or None
        # One place can hold two permits (a restaurant and its bar, a market
        # and its deli), and the county writes the suite on one and not the
        # other. The same number and street in the same city is one place,
        # unless both permits name a unit and the units differ: two shops in
        # one plaza. Counted twice it would look like a second branch. A
        # direction that is the street's is in `base`, not the unit, so
        # Harbor Dr N and Harbor Dr are two places, not one and its suite.
        here = units.setdefault((" ".join(name.upper().split()), (city or "").upper(), base), set())
        if here and (not unit or "" in here or unit in here):
            continue
        here.add(unit)
        row = _row(name, city, street, zipcode, kind, None, r.get("record_id"))
        # What locations.py sends the Census geocoder: without the unit, the
        # building matches exactly where "RD 401" would only match roughly.
        # The unit goes along for accepted(), which reads a direction in it.
        row["geocode_street"], row["geocode_unit"] = base, unit
        out.append(row)
    return out


# subreddit -> (what the source is called in the `source` column, its fetcher)
SOURCES = {
    "chicagofood": ("City of Chicago food inspections", chicago),
    "austinfood": ("Austin Public Health inspection scores", austin),
    "FoodLosAngeles": ("LA County Public Health restaurant inventory", los_angeles),
    "FoodToronto": ("Toronto Public Health DineSafe", toronto),
    "denverfood": ("City and County of Denver food licences", denver),
    "FoodSanDiego": ("San Diego County food facility permits", san_diego),
}
assert set(SOURCES) <= set(subreddits.SUBREDDITS) - {subreddits.HOME}


def rows_for(subreddit, source, groups):
    out = []
    for key, g in groups.items():
        n = len(g["addresses"]) or 1
        out.append((subreddit, g["display"], key,
                    g["cuisines"].most_common(1)[0][0] if g["cuisines"] else None,
                    sorted(g["boroughs"]) or None, n,
                    json.dumps(g["addresses"][:20]),     # cap: a few chains have hundreds
                    n >= CHAIN_LOCATIONS, g["last"] or None, source))
    return out


def load(conn, subreddit, source, groups):
    """Replace one city's list with `groups`, in one transaction: a refresh
    drops the places that have closed, and a failed one leaves the old list."""
    from psycopg2.extras import execute_values
    rows = rows_for(subreddit, source, groups)
    with conn.cursor() as cur:
        cur.execute("delete from city_restaurants where subreddit = %s", (subreddit,))
        execute_values(cur, """
            insert into city_restaurants
              (subreddit, name, name_key, category, areas, location_count, addresses, is_chain, last_seen, source)
            values %s""", rows, template="(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", page_size=2000)
    conn.commit()
    return len(rows)


# The fewest distinct names a city's list can honestly have. Each source
# above lists several thousand (Chicago's about 11,000 places), so a fetch
# that comes back with less than this is an outage or a changed dataset that
# answered 200 with nothing in it, not a city with no restaurants. Loading it
# would mark the city as loaded with a list that matches nothing.
MIN_NAMES = 1000


class TooFew(Exception):
    """A source answered with too few names to be the city's list."""


def checked(groups):
    """`groups` if it can be a city's list, else TooFew."""
    if len(groups) < MIN_NAMES:
        raise TooFew(f"its source returned {len(groups):,} distinct names, and a real list has "
                     f"at least {MIN_NAMES:,}; nothing was loaded")
    return groups


def missing(conn, names):
    """The subreddits of `names` that have a source and no rows yet."""
    with conn.cursor() as cur:
        cur.execute("select distinct subreddit from city_restaurants")
        have = {r[0] for r in cur.fetchall()}
    conn.commit()
    return [sub for sub in names if sub in SOURCES and sub not in have]


def _close(conn):
    try:
        if conn is not None:
            conn.close()
    except Exception:
        pass


def ensure_loaded(names, connect=None, log=print):
    """Load the list of each subreddit in `names` that has a source and no
    rows yet, as restaurants.ensure_loaded does for New York: once, on the
    first boot that collects the city, and never again by itself (run this
    file by hand to refresh one). Returns {subreddit: rows loaded}.

    Never raises, and never touches the caller's connection. It opens its
    own, one for the look at what is missing and one for each city's load,
    and holds none while a source is being downloaded: a download can take
    many minutes, long enough for the proxy to drop an idle connection, and
    a dead connection handed back to the poller is what this must not do.

    A source that cannot be reached, or that answers with too few names to
    be the city's list (MIN_NAMES), is logged and left for the next boot,
    which tries once more. A city without its list is still collected and
    scored, its names just unmatched. The sources raise SystemExit as well
    as Exception (los_angeles), so both are caught.
    """
    connect = connect or db.connect
    loaded = {}
    conn = None
    try:
        conn = connect()
        todo = missing(conn, names)
    except Exception as e:
        log(f"city_restaurants: could not see which lists are missing ({type(e).__name__}: {e}); "
            f"the next boot tries again")
        return loaded
    finally:
        _close(conn)
    for sub in todo:
        source, fetch = SOURCES[sub]
        log(f"city_restaurants has no rows for r/{sub}, loading {source}")
        conn = None
        try:
            groups = checked(restaurants.group_by_name(fetch()))
            conn = connect()
            loaded[sub] = load(conn, sub, source, groups)
            log(f"loaded {loaded[sub]:,} restaurants for r/{sub}")
        except (Exception, SystemExit) as e:
            log(f"  r/{sub}: LIST NOT LOADED ({type(e).__name__}: {e}); the next boot tries again")
        finally:
            _close(conn)
    return loaded


def start_background(names, log=print):
    """ensure_loaded beside the poller rather than before it, like the
    backfill and the RSS fallback: a full download per city from public servers,
    each allowed minutes of retries, must not hold the first poll back.
    Daemon: it dies with its host, and a list that did not load is tried
    again on the next boot."""
    thread = threading.Thread(target=ensure_loaded, args=(tuple(names),), kwargs={"log": log},
                              name="city-restaurants", daemon=True)
    thread.start()
    return thread


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--subreddit", action="append", choices=sorted(SOURCES),
                    help="load only this city (repeatable; default: every city with a source)")
    ap.add_argument("--dry-run", action="store_true", help="fetch and report, do not write")
    args = ap.parse_args()

    conn = None
    if not args.dry_run:
        conn = db.connect()
        with conn.cursor() as cur:
            cur.execute(TABLE_SQL)
        conn.commit()
    for sub in args.subreddit or [s for s in subreddits.SUBREDDITS if s in SOURCES]:
        source, fetch = SOURCES[sub]
        print(f"r/{sub}: fetching {source}")
        places = fetch()
        groups = restaurants.group_by_name(places)
        chains = sorted((g for g in groups.values() if len(g["addresses"]) >= CHAIN_LOCATIONS),
                        key=lambda g: -len(g["addresses"]))
        print(f"  {len(places):,} places -> {len(groups):,} distinct names "
              f"({len(chains)} chains at {CHAIN_LOCATIONS}+ locations)")
        for g in chains[:5]:
            print(f"   {len(g['addresses']):>5}  {g['display']}")
        if conn is not None:
            try:
                checked(groups)
            except TooFew as e:
                # The old list is better than a truncated one: load() replaces it whole.
                print(f"  NOT LOADED: {e}")
                continue
            print(f"  loaded {load(conn, sub, source, groups):,} rows into city_restaurants")


if __name__ == "__main__":
    main()
