"""Write the neighborhoods of Toronto, Denver and San Diego into place_labels.json.

Chicago, Los Angeles and Austin got theirs by finding the published
neighborhood each place's first pin falls in, and these three get them the
same way: the city's own boundaries, the first pin of app/data/*_locations.json,
and no neighborhood for a place without a pin or whose pin is in none. The
boundaries are read from the city each run and not kept here, since San
Diego's alone are 45 MB; what is kept is the answer, in place_labels.json.

    Toronto     the City of Toronto's 158 Neighbourhoods
                https://open.toronto.ca/dataset/neighbourhoods/
                Open Government Licence - Toronto, which asks for the line
                frontend/public/terms.html carries. Read 2026-12-31, the
                city's file of 2026-12-17.
    Denver      the City and County of Denver's Statistical Neighborhoods
                https://opendata-geospatialdenver.hub.arcgis.com, item
                3e57d472afbf4326867c1a4c9d4e7c91. Its terms are a disclaimer
                of warranty and name no licence; the item asks to be credited
                to the City and County of Denver. Read 2026-12-31, last
                changed 2026-04-14.
    San Diego   the City of San Diego's Police Beats, whose names are the
                neighborhoods people say (Hillcrest, Gaslamp, Barrio Logan)
                where its planning areas put all of those under Uptown and
                Downtown. They cover the whole county, so La Mesa and Chula
                Vista come from here too.
                https://data.sandiego.gov/datasets/police-beats/
                Public Domain Dedication and License (ODC-PDDL). Read
                2026-12-31, the city's file of 2026-12-29.

SHOWN is where a published name is not the one the site shows. It never moves
a line: a name in it is a published area, or several whole ones together. Two
names with " / " between them say that the area holds both, the one diners
use first (RiNo is a part of Five Points), and app/hoods.py takes either from
a commenter for the whole. A name not in SHOWN is shown as published.

A name that a reviewed merge folds into another (migrations/city_merges_*.sql)
is labeled as the place it is merged into, so that the busy short names have a
neighborhood before the merge is run and the kept name has it after. Only
another way to write the place is: a name merged because it is one shop of
several ("City Tacos Ocean Beach") is where it says and not where the first
pin of the rest is, so it is left to its comments (same_place).

    python pin_neighborhoods.py                     # rewrites place_labels.json; no database
    python pin_neighborhoods.py --folder DIR        # boundaries already downloaded, as <subreddit>.geojson
    python pin_neighborhoods.py --subreddit denverfood
    python pin_neighborhoods.py --merges DIR        # the merge files of another branch

Then place_labels.py loads the file. Run this again after locations.py has
moved a pin.
"""

import argparse
import collections
import json
import os
import urllib.request

import locations
import place_labels
from app import geo, hoods

UA = {"User-Agent": "open-data-client/0.1"}

# subreddit -> (GeoJSON in latitude and longitude, the property that names an
# area, the fewest areas an honest answer has: half a file would leave half
# the city without a neighborhood and say nothing).
SOURCES = {
    "FoodToronto": ("https://ckan0.cf.opendata.inter.prod-toronto.ca/dataset/fc443770-ef0a-4025-9c2c-2cb558bfab00/"
                    "resource/0719053b-28b7-48ea-b863-068823a93aaa/download/neighbourhoods-4326.geojson",
                    "AREA_NAME", 158),
    "denverfood": ("https://services1.arcgis.com/zdB7qR0BtYrg0Xpl/arcgis/rest/services/ODC_ADMN_NEIGHBORHOOD_A/"
                   "FeatureServer/13/query?where=1%3D1&outFields=NBHD_NAME&outSR=4326&f=geojson",
                   "NBHD_NAME", 78),
    "FoodSanDiego": ("https://seshat.datasd.org/gis_police_beats/pd_beats_datasd.geojson", "name", 600),
}

# In SHOWN, for an area that is no neighborhood: the town of the pin's own
# address, as the places outside the city of Los Angeles have.
TOWN = object()


def _together(groups):
    return {area: name for name, areas in groups.items() for area in areas}


SHOWN = {
    "FoodToronto": {
        "Annex": "The Annex / Yorkville",
        "Trinity-Bellwoods": "Ossington / Trinity Bellwoods",
        "Wellington Place": "King West / Entertainment District",
        "Yonge-Bay Corridor": "Financial District / Yonge-Bay",
        "St Lawrence-East Bayfront-The Islands": "St. Lawrence / Distillery District / The Islands",
        "Kensington-Chinatown": "Kensington Market / Chinatown",
        "Palmerston-Little Italy": "Little Italy / Palmerston",
        "Harbourfront-CityPlace": "Harbourfront / CityPlace",
        "Corso Italia-Davenport": "Corso Italia / Davenport",
        "High Park-Swansea": "High Park / Swansea",
        "Moss Park": "Corktown / Moss Park",
        "University": "Harbord Village / U of T",
        "South Riverdale": "Leslieville / South Riverdale",
        "Greenwood-Coxwell": "Little India / Greenwood-Coxwell",
        "Junction Area": "The Junction",
        "Junction-Wallace Emerson": "Geary / Wallace Emerson",
        "Wychwood": "St. Clair West / Wychwood",
        "South Parkdale": "Parkdale / Liberty Village",      # it reaches east to Atlantic Ave
        "Fort York-Liberty Village": "Liberty Village / Fort York",
        "Runnymede-Bloor West Village": "Bloor West Village",
        "Kingsway South": "The Kingsway",
        "Cabbagetown-South St.James Town": "Cabbagetown",
        "North St.James Town": "St. James Town",
        "Banbury-Don Mills": "Don Mills",
        "South Eglinton-Davisville": "Davisville / South Eglinton",
        "Yonge-St.Clair": "Yonge and St. Clair",
        "St.Andrew-Windfields": "St. Andrew-Windfields",
        "Wexford/Maryvale": "Wexford / Maryvale",
        # Streets that are the line between two areas: the Danforth, and
        # Yonge at Eglinton and in North York. One side of each is no place.
        **_together({
            "Greektown / Riverdale": ("Playter Estates-Danforth", "North Riverdale"),
            "Yonge and Eglinton": ("Yonge-Eglinton", "North Toronto"),
            "North York Centre / Willowdale": ("Yonge-Doris", "Willowdale West", "East Willowdale"),
        }),
    },
    "denverfood": {
        "CBD": "Downtown",
        "Union Station": "LoDo / Union Station",
        "Five Points": "RiNo / Five Points",
        "Highland": "LoHi / Highland",
        "Berkeley": "Tennyson / Berkeley",
        "North Capitol Hill": "Uptown / North Capitol Hill",
        "Civic Center": "Golden Triangle / Civic Center",
        "Lincoln Park": "Santa Fe / Lincoln Park",
        "University": "DU / University",
        "Hampden South": "DTC / Hampden South",
        "DIA": "Denver Airport",
        "Lowry Field": "Lowry",
        "Sloan Lake": "Sloan's Lake",
        "Cory - Merrill": "Cory-Merrill",
        "Elyria Swansea": "Elyria-Swansea",
        "Gateway - Green Valley Ranch": "Green Valley Ranch / Gateway",
        "College View - South Platte": "College View / South Platte",
    },
    "FoodSanDiego": {
        "KEARNY MESA": "Convoy / Kearny Mesa",
        "UNIVERSITY CITY": "UTC / University City",
        "PARK WEST": "Bankers Hill",
        "MIDWAY DISTRICT": "Midway / Liberty Station",
        "MT HOPE": "Mount Hope",
        "RIDGEVIEW/WEBSTER": "Ridgeview / Webster",
        "NORTH CITY": TOWN, "CUYAMACA COLLEGE": TOWN, "GROSSMONT COLLEGE": TOWN,
        # Names for the police to divide a neighborhood or a town by, put
        # together under the one people know. City Heights' are those its
        # community plan lists.
        **_together({
            "Downtown": ("CORE-COLUMBIA", "CORTEZ", "HORTON PLAZA", "MARINA", "COUNTY ADMINISTRATION CENTER"),
            "East Village": ("PETCO PARK",),
            "Little Italy": ("HARBORVIEW",),
            "Point Loma": ("POINT LOMA HEIGHTS", "ROSEVILLE / FLEET RIDGE", "LA PLAYA", "LOMA PORTAL", "SUNSET CLIFFS",
                           "WOODED AREA"),
            "City Heights": ("AZALEA/HOLLYWOOD PARK", "CASTLE", "CHEROKEE POINT", "CHOLLAS CREEK", "COLINA DEL SOL",
                             "CORRIDOR", "FAIRMOUNT PARK", "FAIRMOUNT VILLAGE", "FOX CANYON", "ISLENAIR", "SWAN CANYON",
                             "TERALTA EAST", "TERALTA WEST"),
            "Normal Heights": ("ADAMS NORTH",),
            "Mission Valley": ("MISSION VALLEY EAST", "MISSION VALLEY WEST", "QUALCOMM"),
            "Clairemont": ("CLAIREMONT MESA EAST", "CLAIREMONT MESA WEST", "NORTH CLAIREMONT"),
            "College Area": ("COLLEGE EAST", "COLLEGE WEST"),
            "Scripps Ranch": ("MIRAMAR RANCH NORTH",),
            "Torrey Pines": ("TORREY PRESERVE",),
            "Escondido": ("EAST ESCONDIDO", "NORTH ESCONDIDO", "SOUTH ESCONDIDO", "SOUTH ESCONIDIDO", "WEST ESCONDIDO"),
            "Oceanside": ("AIRPORT", "EASTSIDE/CAPISTRANO", "FIRE MOUNTAIN", "GUAJOME", "IVEY RAN/RAN DEL ORO", "LAKE",
                          "MIRA COSTA", "MISSN MESA/LOMA ALTA", "MORRO HILLS", "NORTH VALLEY", "OCEAN HILLS", "OCEANA",
                          "SAN LUIS REY", "SOUTH OCEANSIDE", "TOWNSITE", "TRI CITY"),
        }),
    },
}
# Published, and the name of no one area: the harbour, the bay and what the
# file leaves unnamed. A pin there has no neighborhood.
NOWHERE = {None, "", "SAN DIEGO"}


def boundaries(collection, field):
    """[(name, box, rings)] of a GeoJSON collection, one per polygon. `rings`
    are the outline and the holes in it."""
    out = []
    for f in collection["features"]:
        shape = f.get("geometry")
        if not shape:
            continue
        for rings in [shape["coordinates"]] if shape["type"] == "Polygon" else shape["coordinates"]:
            lngs, lats = [p[0] for p in rings[0]], [p[1] for p in rings[0]]
            out.append((f["properties"].get(field), (min(lats), max(lats), min(lngs), max(lngs)), rings))
    return out


def _crossings(lat, lng, ring):
    """How many of a ring's sides a line drawn east from the point crosses."""
    return sum((a[1] > lat) != (b[1] > lat) and lng < (b[0] - a[0]) * (lat - a[1]) / (b[1] - a[1]) + a[0]
               for a, b in zip(ring, ring[1:] + ring[:1]))


def area_at(areas, lat, lng):
    """The published name of the area a point is in, or None. In an odd number
    of crossings over the outline and its holes it is inside and in no hole."""
    for name, (south, north, west, east), rings in areas:
        if south <= lat <= north and west <= lng <= east and sum(_crossings(lat, lng, r) for r in rings) % 2:
            return name
    return None


def shown(sub, area, town):
    """The name the site shows for a published area. San Diego's come in
    capitals, a town's with "(CITY)" behind it and the county land around one
    with "UNINCORPORATED"; there the address's town says more."""
    if area in NOWHERE:
        return None
    name = SHOWN[sub].get(area, area)
    if name is TOWN or sub == "FoodSanDiego" and area.endswith(" UNINCORPORATED"):
        return town or None
    if sub == "FoodSanDiego" and name == area:
        name = area.removesuffix(" (CITY)").title().replace("'F", "'f").replace("'f", "'F")
    return name


def named(key, known, beside=""):
    """The neighborhoods a place's own name says, in the words it has and
    `beside` has not: "city tacos ocean beach" beside "city tacos" says Ocean
    Beach. `known` is hoods.spellings()."""
    words = key.split()
    fresh = [w not in beside.split() for w in words]
    return {known[run] for i in range(len(words)) for j in range(i + 1, len(words) + 1)
            if any(fresh[i:j]) and (run := " ".join(words[i:j])) in known}


def same_place(key, target, name, note, known):
    """Whether a name merged into `target`, which is in the neighborhood
    `name`, is there too. What it says itself settles it; else it is, unless
    it was merged as one location of several."""
    says = named(key, known, target)
    return name in says if says else "a location of" not in note


def labels(sub, areas, pins, merges, notes=None):
    """{entity_key: neighborhood} for one city: each pinned name by its first
    pin, and each other way to write one of them, about to be merged into it,
    as that one. `notes` says why each is merged (locations.merge_notes)."""
    out = {}
    for key, rows in pins.items():
        lat, lng, _, town = rows[0]
        name = shown(sub, area_at(areas, lat, lng), town)
        if name:
            out[key] = name
    known = hoods.spellings(sub, out.values())
    for key, target in merges.items():
        if key not in pins and target in pins and target in out \
                and same_place(key, target, out[target], (notes or {}).get(key, ""), known):
            out[key] = out[target]
    return out


def relabel(rows, sub, found):
    """place_labels.json's rows with one city's neighborhoods replaced by
    `found`. A cuisine is left as it is; a place that has only a neighborhood
    gets a row, and loses it when it has none any more."""
    cuisines = {key: cuisine for s, key, cuisine, _ in rows if s == sub and cuisine}
    new = [(sub, key, cuisines.get(key), found.get(key)) for key in sorted(cuisines.keys() | found.keys())]
    order = list(dict.fromkeys(r[0] for r in rows))
    by_city = collections.defaultdict(list)
    for r in rows:
        by_city[r[0]].append(r)
    by_city[sub] = new
    return [r for s in (order if sub in order else order + [sub]) for r in by_city[s]]


def write(rows, path=place_labels.FILE):
    """One row a line, as the file has always been, so that a change to one label is a line of a diff."""
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("[\n" + ",\n".join(json.dumps(list(r), ensure_ascii=False) for r in rows) + "\n]\n")


def fetch(sub, folder=None):
    url, field, fewest = SOURCES[sub]
    if folder:
        with open(os.path.join(folder, f"{sub}.geojson"), encoding="utf-8") as f:
            data = json.load(f)
    else:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=180) as r:
            data = json.load(r)
    areas = boundaries(data, field)
    if len(areas) < fewest:
        raise SystemExit(f"r/{sub}: {len(areas)} areas and there are at least {fewest}; nothing was written")
    return areas


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--subreddit", action="append", choices=sorted(SOURCES), help="only this city (repeatable)")
    ap.add_argument("--folder", help="read <subreddit>.geojson from here and download nothing")
    ap.add_argument("--merges", default=locations.MIGRATIONS, help="the folder of the city_merges_*.sql to read")
    args = ap.parse_args()
    rows = place_labels.read()
    for sub in args.subreddit or SOURCES:
        with open(geo.FILES[sub], encoding="utf-8") as f:
            pins = json.load(f)
        found = labels(sub, fetch(sub, args.folder), pins, locations.written_merges(sub, args.merges),
                       locations.merge_notes(sub, args.merges))
        rows = relabel(rows, sub, found)
        print(f"r/{sub}: {sum(k in found for k in pins):,} of {len(pins):,} pinned names in "
              f"{len(set(found.values())):,} neighborhoods, and {len(found.keys() - pins.keys()):,} names to be merged")
    write(rows)


if __name__ == "__main__":
    main()
