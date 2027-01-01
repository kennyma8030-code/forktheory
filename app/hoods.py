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

from . import jsonfile, lexicon, queries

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

# What commenters call a part of Toronto, Denver or San Diego that the city
# publishes no neighborhood by: the towns around it, where few places have a
# pin, and the streets and wider parts people give as where a place is (Queen
# West, the Highlands, North County); each with other ways it is written. Where
# the name is a neighborhood's, or half of one, the line only adds ways to
# write that. A name belongs here if it means one place in that city, and a way
# to write it only if it means nothing else: not York Mills, which is a road
# too, nor "cv", which is Chula Vista or Carmel Valley.
_SAID = {
    "FoodToronto": """
Ajax | Aurora | Brampton | Burlington | East York | Etobicoke, mimico | Hamilton | Markham, first markham place, pacific mall
Milton | Mississauga, sauga | Newmarket | Niagara-on-the-Lake | North York, york u, york university | Oakville | Oshawa | Pickering
Port Credit | Clarkson | Malton | Stouffville | Richmond Hill | Scarborough, scarb | Thornhill, thorn hill | Unionville | Vaughan | Whitby
Woodbridge | Rexdale | South Etobicoke | Ancaster | Beamsville | Bolton | Bradford | Caledon | Cobourg | Concord | Georgetown | Jordan
Keswick | Kleinburg | Niagara Falls | Orangeville | Port Hope | Stoney Creek | Uxbridge | Churchill Meadows | Lorne Park | Streetsville
Downtown, downtown toronto, dt | Midtown, mid town | East End | West End | The GTA
Queen West, queen street west, queen st west, queen st w, queen w | West Queen West | Queen East, queen street east, queen st e, queen e
King West, king street west, king st w, king w | King East, king street east, king st e | Dundas West, dundas street west, dundas st w, dundas w
Bloor West, bloor street west, bloor st w, bloor w | Bloordale | Bloorcourt | Koreatown, korea town | Queensway | Agincourt | Riverside
College Street, college, college st, on college | Spadina, on spadina, spadina ave | Dupont, dupont st | Ossington, ossington ave, on ossington
Gerrard, gerrard east, gerrard st e, gerrard street east | Lansdowne | Pape | Broadview | Danforth, on the danforth, danforth ave
St. Clair, st clair ave | St. Clair West, st clair w, st clair ave w | Eglinton West, little jamaica | Mount Pleasant, mt pleasant
Summerhill | Forest Hill | Leaside-Bennington, leaside | Rosedale | Cedarvale | Christie Pits | Earlscourt | Grange Park, grange
Church-Wellesley, church and wellesley, church wellesley village | Yonge and Eglinton, yonge and eg, yonge eglinton
Yonge and Sheppard | Yonge and Finch | Yonge and Lawrence | Yonge and Steeles | Jane and Finch | Yorkdale | Stockyards
Baldwin Village, baldwin, baldwin st, baldwin street | East Chinatown | Distillery District, distillery | Union Station, union | Eaton Centre
St. Lawrence, st lawrence market, st lawrence market basement | The Well, at the well | CNE | Dundas Square | Canary District | Toronto Islands, toronto island
Kensington Market, kensington | Harbord Village, harbord, uoft | Roncesvalles, roncy, roncey, on roncey, roncevalles, roncesvales | The Beaches, beach
Trinity Bellwoods, bellwoods | Parkdale, park dale | Little Tibet | Mirvish Village | Junction Triangle | Humber Bay | Upper Beaches, upper beach
Bangla Town | Port Union | Highland Creek | Mount Dennis, mt dennis | Thorncliffe Park, thorncliffe, thorncliff
""",
    "denverfood": """
Arvada | Aurora, mango house, anschutz | Boulder | Brighton | Broomfield | Castle Rock | Centennial, centenniel | Cherry Hills Village, cherry hills
Commerce City | Edgewater, edgewater public market, edgewater marketplace, edgewater market | Englewood, downtown englewood | Erie | Evergreen
Federal Heights | Glendale | Golden | Greenwood Village | Highlands Ranch | Idaho Springs | Lafayette | Lakewood, belmar | Littleton
Downtown Littleton | Lone Tree, lonetree, park meadows, park meadows mall | Longmont | Louisville | Morrison | Niwot | Northglenn, north glenn, northglen, north glen
Parker | Superior | Thornton | Westminster | Wheat Ridge, wheatridge
Allenspark | Bailey | Bergen Park | Black Hawk, blackhawk | Breckenridge | Buena Vista | Colorado Springs | Conifer | Dacono | Dillon | Dumont | Empire
Estes Park | Fairplay | Fort Collins | Fort Lupton, ft lupton | Franktown | Fraser | Frederick | Genesee | Georgetown | Grand Junction | Grand Lake
Greeley | Gunnison | Indian Hills | Jamestown | Johnstown | Kittredge | La Veta | Lyons | Manitou Springs | Montrose | Nederland | Pagosa Springs, pagosa
Poncha Springs, poncha | Rollinsville | Roxborough | Salida | Sedalia | Silver Plume | Tabernash | Vail | Winter Park
Downtown, downtown denver | Highlands | South Denver | Southeast Denver, se denver | North Denver | Northeast Denver
South Broadway, s broadway, sobo | Broadway, on broadway | Colfax, on colfax, colfax ave, colfax avenue | East Colfax, e colfax | West Colfax, w colfax
Federal, on federal, federal blvd, federal boulevard, south federal, s federal | Larimer Square | Larimer | 16th Street, 16th st, 16th street mall
Park Hill | Northfield | Ballpark | Curtis Park | South Pearl, south pearl street, old south pearl | South Gaylord | Bonnie Brae | Observatory Park | Ken Caryl
Olde Town Arvada, old town arvada, olde town | Stanley Marketplace, stanley, stanley market | Cherry Creek, cherry creek mall | Cherry Creek North
Tennyson, on tennyson, off tennyson, tennyson street, tennyson st | LoDo, lower downtown, dairy block | LoHi, lower highlands, denver lohi
DTC, dtc area, tech center, denver tech center | RiNo / Five Points, 5 points, river north | Lincoln Park, santa fe art district, art district on santa fe, la alma
Capitol Hill, cap hill, caphill | Washington Park, wash park | Central Park, stapleton | Jefferson Park, jeff park | Cheesman Park, cheeseman park
West Highland, west highlands | Green Valley Ranch, gvr | Platt Park, platte park | Berkeley, berkley | Elyria-Swansea, elyria
Governor's Park, govs park, governors park | Applewood | Green Mountain | Eastbridge, east bridge | Four Square Mile | Inverness | Crestmoor | Chaffee Park
""",
    "FoodSanDiego": """
North County | East County | South Bay, southbay | Downtown, downtown san diego
Seaport Village, seaport | Embarcadero | Cardiff, cardiff by the sea | Leucadia | Bird Rock | La Jolla Shores | Crown Point | Shelter Island
Harbor Island | Balboa Park | Sunset Cliffs | Cortez Hill | Middletown | Encanto | Mission Gorge | Adams Avenue, adams ave, on adams
El Cajon Boulevard, el cajon blvd, ecb | Miramar, miramar rd, miramar road, miramar area | Eastlake | Otay Ranch | Rancho San Diego | Del Sur
Carmel Mountain Ranch | Bressi Ranch | Olivenhain | Lake San Marcos | Fletcher Hills | Flinn Springs, flynn springs | Casa de Oro | Camp Pendleton
Pauma Valley | Santa Ysabel | Wynola | Jacumba, jacumba hot springs | Ocotillo | El Centro | San Juan Capistrano | Rosarito | Tijuana, tj, tijuana mexico
4S Ranch, 4s | Rancho Penasquitos, pq | Rancho Bernardo, rb | Clairemont, clairemont mesa, claremont, claremont mesa, clairmont, clairmont mesa
Point Loma, pl, pt loma | Ocean Beach, ob, o b | Pacific Beach, pb | Imperial Beach, ib | Solana Beach, solano beach | San Ysidro, ysidro
North Park, np, northpark | South Park, southpark | University Heights, uni heights, univ heights | Tierrasanta, tierra santa, tierasanta
Gaslamp, gaslamp quarter, gas lamp | UTC, utc mall | College Area, sdsu | Barrio Logan, barrio | East Village, petco park
Convoy, convoy street, convoy st, convoy district, kearney mesa | Escondido, esco | Carlsbad, carlsbad village | Vista, vista village | La Mesa, la mesa village
""",
}


def _table(text):
    out = {}
    for entry in text.strip().replace("\n", " | ").split(" | "):
        name, *ways = entry.split(", ")
        out[name] = ways
    return out


# {subreddit: {name: [other ways to write it, folded]}}
SAID = {sub: _table(text) for sub, text in _SAID.items()}

# Halves of a double name that are also a long road, or a river, through other
# neighborhoods: "University" alone has named the road.
_ROADS = {"denverfood": ("university", "santa fe", "south platte"), "FoodToronto": ("davenport",)}

# The city itself and what it is in, which beside a neighborhood say no more
# than the board does.
_ITSELF = {"FoodToronto": ("toronto", "ontario", "on", "canada"), "denverfood": ("denver", "colorado", "co"),
           "FoodSanDiego": ("san diego", "california", "ca")}


def _plain(text):
    from .search import fold       # search reads the vocabulary, which reads this module
    return fold(text).removeprefix("the ")


def spellings(sub, names):
    """{what a commenter may write: the name a row shows} for spoken(), in a
    city whose neighborhoods are `names`; empty for a city that has none.

    Each is written as it is, case aside. In the cities of SAID also without
    its marks and "the", by either half where it holds two ("RiNo" for "RiNo /
    Five Points", as pin_neighborhoods.py writes them), and in the ways SAID
    lists. A half that two of them hold says which of the two no better than
    it did, and is shown as it is."""
    if sub not in SAID:
        return {n.casefold(): n for n in (*names, *(BOROUGH if sub == subreddits.HOME else ()))}
    if not names:
        return {}
    held = collections.defaultdict(set)
    for name in names:
        for half in name.split(" / "):
            held[half].add(name)
    out = {_plain(n): n for n in names}
    for half, of in held.items():
        if _plain(half) not in _ROADS.get(sub, ()):
            out.setdefault(_plain(half), half if len(of) > 1 else next(iter(of)))
    for name in SAID[sub]:
        out.setdefault(_plain(name), name)
    for name, ways in SAID[sub].items():
        for way in ways:
            out.setdefault(way, out[_plain(name)])
    return out


def spoken(sub, said, known):
    """The name in `known` (spellings()) that a commenter's words are, or None.

    In the cities of SAID also where the words go on after a comma to say only
    what that neighborhood is in ("Hillcrest, San Diego", "Yorkville,
    downtown") or to name it again ("Mango House, Aurora"). Anything else
    there may move the place ("Downtown, Littleton")
    or be one of several, and a row that says nothing is better than one that
    says the wrong one."""
    if sub not in SAID:
        return known.get(said.casefold())
    if "/" in said:                    # a corner or two places, and _plain() drops the mark
        return None
    if name := known.get(_plain(said)):
        return name
    first, *rest = said.split(",")
    if name := known.get(_plain(first)):
        its, parts = {_plain(first), *map(_plain, name.split(" / "))}, lexicon.AREA_PARTS[sub]
        if all(_plain(r) in (*its, *_ITSELF[sub]) or its.intersection(parts.get(_plain(r), ())) for r in rest):
            return name
    return None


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
        real = spellings(sub, known.values())
        found = {r["entity_key"]: spoken(sub, r["name"], real) if real else r["name"]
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
