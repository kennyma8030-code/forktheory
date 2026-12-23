"""Write app/data/nyc_neighborhoods.json: the neighborhood each New York place is in.

The board filters by neighborhood and New York's official record has none, only
a borough, and only for the places whose name matched a licence. The other
cities' neighborhoods were worked out from their pins (place_labels.py); here
the commenters say it themselves, often enough that most places on the board
have one. Reading that per request would mean a scan of the city's mentions,
so this does it once and writes a static lookup the API serves from
(app/hoods.py):

    {"katzs delicatessen": "Lower East Side", ...}

A place gets the neighborhood its commenters name most, as
queries.top_neighborhoods has it, with two differences. The spellings of one
neighborhood are added up before they are compared ("LES", "lower east side"
and "the Lower East Side" are one vote each for the same thing), and anything
that is not a neighborhood is thrown out first: a borough, the city, a street
address, a landmark, another state. What counts is the list below
(NEIGHBORHOODS), so an unknown name is dropped rather than shown as a filter
value nobody would recognise. A name with branches gets the one nearest its
pin, by borough (choose). --dropped prints what was thrown out, most
common first, which is how the list grows.

Only places on a rating board are written: those with a stated opinion, not a
chain and not closed. It is a snapshot: a place that joins the board later has
no entry until this runs again, and its row falls back to
queries.top_neighborhoods.

The database is only read, on read-only sessions, a few places at a time. All
of New York's mentions in one statement takes minutes on the production
database; a chunk that runs past the statement timeout is split and asked again.

    python neighborhoods.py             # needs DATABASE_URL; writes nothing to it
    python neighborhoods.py --dropped   # also print the hints that were not used
"""

import argparse
import collections
import json
import os
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor

import subreddits
from app import geo, hoods, queries

CHUNK = 100
WORKERS = 3                     # connections open at once; the live site shares the database
STATEMENT_TIMEOUT_MS = 10000    # as the API's (app/db.py)
NEAR_PIN = 0.25                 # TUNE see choose()
MIN_PLACES = 3000               # about half of what a full read gives; fewer is a failed one

# Every neighborhood a place can be put in, under the name the site shows, with
# the other ways commenters write it. A smaller name that everyone would look
# for under the bigger one goes to the bigger (Yorkville, Alphabet City), and
# so does a landmark that lies wholly inside one neighborhood (New World Mall
# is Flushing). A landmark or street that borders several is left out, because
# Columbus Circle does not say which side of it the place is on. Written
# without punctuation, as _plain leaves a hint. The names themselves and the
# borough each is in are app/hoods.py's, which groups the filter by them.
NEIGHBORHOODS = {
    # Manhattan
    "Battery Park City": ("battery park city", "brookfield place", "brookfield"),
    "Chelsea": ("chelsea", "chelsea market", "hotel chelsea"),
    "Chinatown": ("chinatown", "manhattan chinatown", "chinatown manhattan", "ctown", "bayard street",
                  "bayard st", "pell street", "pell st", "doyers street", "doyers st"),
    "Curry Hill": ("curry hill",),
    "East Harlem": ("east harlem", "spanish harlem", "el barrio"),
    "East Village": ("east village", "e village", "ev", "alphabet city", "avenue a", "ave a", "avenue b", "ave b", "avenue c", "ave c",
                     "st marks", "st marks place",
                     "saint marks", "saint marks place", "tompkins square", "tompkins square park"),
    "Financial District": ("financial district", "fidi", "stone street", "stone st", "wall street", "world trade center",
                           "wtc", "zuccotti park", "beekman hotel"),
    "Flatiron": ("flatiron", "flatiron district"),
    "Gramercy": ("gramercy", "gramercy park"),
    "Greenwich Village": ("greenwich village", "g village", "macdougal street", "macdougal st", "macdougal", "central village"),
    "Hamilton Heights": ("hamilton heights", "sugar hill"),
    "Harlem": ("harlem", "central harlem", "south harlem", "west harlem"),
    "Hell's Kitchen": ("hells kitchen", "hell kitchen", "restaurant row", "clinton hells kitchen"),
    "Hudson Square": ("hudson square",),
    "Hudson Yards": ("hudson yards", "manhattan west"),
    "Inwood": ("inwood",),
    "Kips Bay": ("kips bay", "kipps bay"),
    "Koreatown": ("koreatown", "ktown", "k town", "korea town", "manhattan koreatown", "koreatown manhattan"),
    "Little Italy": ("little italy",),
    "Lower East Side": ("lower east side", "les", "dimes square", "essex market", "essex hall",
                        "orchard street", "orchard st", "rivington street", "rivington st", "rivington",
                        "clinton street", "clinton st"),
    "Meatpacking District": ("meatpacking district", "meatpacking", "mpd"),
    "Midtown": ("midtown", "midtown manhattan", "rockefeller center", "rock center", "rockefeller plaza", "bryant park",
                "herald square", "herald sq", "moma", "urban hawker"),
    "Midtown East": ("midtown east", "east midtown", "turtle bay", "sutton place", "grand central", "grand central terminal",
                     "grand central station", "the hugh"),
    "Midtown West": ("midtown west", "west midtown"),
    "Morningside Heights": ("morningside heights", "morningside"),
    "Murray Hill": ("murray hill",),
    "NoHo": ("noho",),
    "Nolita": ("nolita",),
    "NoMad": ("nomad",),
    "Roosevelt Island": ("roosevelt island",),
    "Seaport": ("seaport", "south street seaport", "the seaport", "seaport district"),
    "SoHo": ("soho",),
    "Times Square": ("times square", "times sq", "theater district", "theatre district"),
    "Tribeca": ("tribeca",),
    "Two Bridges": ("two bridges",),
    "Union Square": ("union square", "union sq", "usq"),
    "Upper East Side": ("upper east side", "ues", "yorkville", "lenox hill", "carnegie hill"),
    "Upper West Side": ("upper west side", "uws", "lincoln square", "lincoln center"),
    "Washington Heights": ("washington heights", "wash heights", "hudson heights"),
    "West Village": ("west village", "w village", "wv"),
    # Brooklyn
    "Bath Beach": ("bath beach",),
    "Bay Ridge": ("bay ridge",),
    "Bed-Stuy": ("bed stuy", "bedstuy", "bedford stuyvesant", "bedford stuy", "stuyvesant heights", "bed sty"),
    "Bensonhurst": ("bensonhurst",),
    "Boerum Hill": ("boerum hill",),
    "Borough Park": ("borough park", "boro park"),
    "Brighton Beach": ("brighton beach",),
    "Brooklyn Heights": ("brooklyn heights", "bk heights"),
    "Bushwick": ("bushwick",),
    "Canarsie": ("canarsie",),
    "Carroll Gardens": ("carroll gardens", "carrol gardens", "caroll gardens"),
    "Clinton Hill": ("clinton hill",),
    "Cobble Hill": ("cobble hill",),
    "Coney Island": ("coney island",),
    "Crown Heights": ("crown heights",),
    "Ditmas Park": ("ditmas park",),
    "Downtown Brooklyn": ("downtown brooklyn", "downtown bk", "dekalb market", "dekalb market hall",
                          "city point", "metrotech"),
    "Dumbo": ("dumbo", "vinegar hill"),
    "Dyker Heights": ("dyker heights",),
    "East Flatbush": ("east flatbush",),
    "East New York": ("east new york",),
    "East Williamsburg": ("east williamsburg",),
    "Flatbush": ("flatbush",),
    "Flatlands": ("flatlands",),
    "Fort Greene": ("fort greene", "ft greene"),
    "Fort Hamilton": ("fort hamilton",),
    "Gowanus": ("gowanus",),
    "Gravesend": ("gravesend",),
    "Greenpoint": ("greenpoint",),
    "Greenwood Heights": ("greenwood heights", "greenwood"),
    "Kensington": ("kensington",),
    "Marine Park": ("marine park",),
    "Midwood": ("midwood",),
    "Mill Basin": ("mill basin",),
    "Park Slope": ("park slope", "north slope", "center slope"),
    "Prospect Heights": ("prospect heights",),
    "Prospect Lefferts Gardens": ("prospect lefferts gardens", "prospect lefferts", "plg", "lefferts gardens"),
    "Red Hook": ("red hook",),
    "Sheepshead Bay": ("sheepshead bay", "sheepshead"),
    "South Slope": ("south slope", "south park slope"),
    "Sunset Park": ("sunset park", "industry city", "japan village", "brooklyn chinatown", "chinatown brooklyn",
                    "8th ave brooklyn", "8th avenue brooklyn"),
    "Williamsburg": ("williamsburg", "williamsburgh", "wburg", "billyburg", "south williamsburg",
                     "north williamsburg", "south side williamsburg", "north side williamsburg"),
    "Windsor Terrace": ("windsor terrace",),
    # Queens
    "Astoria": ("astoria", "ditmars"),
    "Bayside": ("bayside",),
    "College Point": ("college point",),
    "Corona": ("corona",),
    "Douglaston": ("douglaston",),
    "East Elmhurst": ("east elmhurst",),
    "Elmhurst": ("elmhurst", "queens center mall"),
    "Flushing": ("flushing", "downtown flushing", "new world mall", "tangram mall", "tangram",
                 "flushing chinatown", "chinatown flushing", "chinatown queens", "queens chinatown"),
    "Forest Hills": ("forest hills",),
    "Fresh Meadows": ("fresh meadows",),
    "Glendale": ("glendale",),
    "Howard Beach": ("howard beach",),
    "Jackson Heights": ("jackson heights",),
    "Jamaica": ("jamaica",),
    "Kew Gardens": ("kew gardens",),
    "Kew Gardens Hills": ("kew gardens hills",),
    "Little Neck": ("little neck",),
    "Long Island City": ("long island city", "lic", "hunters point"),
    "Maspeth": ("maspeth", "knockdown center"),
    "Middle Village": ("middle village",),
    "Murray Hill, Queens": ("murray hill queens", "queens murray hill", "murray hill flushing"),
    "Ozone Park": ("ozone park", "south ozone park"),
    "Rego Park": ("rego park",),
    "Richmond Hill": ("richmond hill", "south richmond hill"),
    "Ridgewood": ("ridgewood",),
    "Rockaway": ("rockaway", "the rockaways", "rockaways", "rockaway beach", "far rockaway"),
    "Sunnyside": ("sunnyside",),
    "Whitestone": ("whitestone",),
    "Woodhaven": ("woodhaven",),
    "Woodside": ("woodside",),
    # The Bronx
    "Arthur Avenue": ("arthur avenue", "arthur ave", "bronx little italy", "little italy bronx",
                      "little italy in the bronx", "little italy of the bronx", "real little italy"),
    "City Island": ("city island",),
    "Fordham": ("fordham",),
    "Kingsbridge": ("kingsbridge",),
    "Morris Park": ("morris park",),
    "Mott Haven": ("mott haven",),
    "Parkchester": ("parkchester",),
    "Pelham Bay": ("pelham bay",),
    "Riverdale": ("riverdale",),
    "South Bronx": ("south bronx",),
    "Throgs Neck": ("throgs neck", "throggs neck"),
    # Staten Island
    "St. George": ("st george", "saint george"),
    "Stapleton": ("stapleton",),
    "Tompkinsville": ("tompkinsville",),
}
assert set(NEIGHBORHOODS) == set(hoods.BOROUGH), "NEIGHBORHOODS out of step with app/hoods.py"
_NAMES = {alias: name for name, aliases in NEIGHBORHOODS.items() for alias in aliases}
# Words that name a neighborhood only when they are the whole hint: "the
# village" is Greenwich Village, and Queens Village is not.
_ALONE = {"the village": "Greenwich Village", "village": "Greenwich Village", "in the village": "Greenwich Village",
          "upper east": "Upper East Side", "upper west": "Upper West Side", "brighton": "Brighton Beach"}
# The longest name first, so "east williamsburg" is never read as
# Williamsburg, and never as part of a street: Flushing Avenue is in Brooklyn.
_KNOWN = re.compile(r"\b(" + "|".join(sorted(map(re.escape, _NAMES), key=len, reverse=True)) + r")\b"
                    r"(?! (?:st|street|ave|av|avenue|rd|road|blvd|boulevard|pkwy|parkway)\b)")
# Words that put a place beside what they name and not in it. What comes
# before one still counts: "Williamsburg, near the Lorimer stop".
_BESIDE = re.compile(r"\b(near|nearby|close|closer|by|beside|outside|out of|not|walk|walking|minutes?|mins?|blocks?"
                     r"|from|toward|towards|past|below|above|across|around|(?:north|south|east|west) of)\b")
# Other cities have a Chinatown, a Chelsea and a Glendale of their own, and
# the Waldorf is not in Astoria.
_ELSEWHERE = re.compile(r"\b(nj|jersey|ct|connecticut|westchester|long island(?! city)|philadelphia|philly|boston|dc"
                        r"|chicago|los angeles|san francisco|sf|toronto|montreal|london|paris|tokyo|hong kong|waldorf)\b")


def _plain(hint):
    """Lower case, no accents, apostrophes and full stops gone ("Hell's",
    "L.E.S."), every other mark a space, so one way of writing a name is left."""
    text = unicodedata.normalize("NFKD", hint).encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", re.sub(r"[.'`]", "", text)).split())


def named(hint):
    """The neighborhoods a commenter's hint puts a place in, in the order it
    names them: usually one, two for "LES/East Village", none for an address,
    a borough, or somewhere the place is only near."""
    text = _plain(hint)
    if text in _ALONE:
        return [_ALONE[text]]
    if _ELSEWHERE.search(text):
        return []
    beside = _BESIDE.search(text)
    if beside:
        text = text[:beside.start()]
    return list(dict.fromkeys(_NAMES[m] for m in _KNOWN.findall(text)))


def choose(hints, borough=None):
    """The neighborhood named most in {hint: n}, or None. A hint naming two
    is half a vote for each. A tie goes to the one named first in the hint
    said most, so the answer does not depend on the order rows came in.

    `borough` is the one the map pins the place in, where it has a pin. A
    name with branches is talked about at all of them, and the row, its pin
    and its neighborhood should be one place: Katz's is pinned on Houston
    Street, however often its Brooklyn counter comes up. So the leader of that
    borough wins while it has NEAR_PIN of the overall leader's votes; with
    less, it is the pin that is doubtful: a common name can be pinned at a
    licence nobody is talking about (Joe's Pizza has one in the Bronx)."""
    votes, first = collections.Counter(), {}
    for at, (hint, n) in enumerate(sorted(hints.items(), key=lambda h: (-h[1], h[0]))):
        found = named(hint)
        for i, name in enumerate(found):
            votes[name] += n / len(found)
            first.setdefault(name, (at, i))

    def leader(names):
        return min(names, key=lambda name: (-votes[name], first[name]), default=None)
    top = leader(votes)
    here = leader([name for name in votes if hoods.BOROUGH[name] == borough])
    return here if here and votes[here] >= NEAR_PIN * votes[top] else top


def _connect():
    """A connection that cannot write, with the API's statement timeout."""
    import db
    conn = db.connect()
    conn.set_session(readonly=True, autocommit=True)
    with conn.cursor() as cur:
        cur.execute("select set_config('statement_timeout', %s, false)", (str(STATEMENT_TIMEOUT_MS),))
    return conn


def _query(conn, sql, params):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def rated_keys(conn, subreddit):
    """The places on the city's Highest rated board, which is every place a
    rating board can show."""
    base, _, params = queries.board_source(subreddit, "top", None, None)
    return sorted(r[0] for r in _query(conn, f"select l.entity_key {base}", params))


def read_hints(conn, subreddit, keys):
    """(entity_key, hint, n) for each neighborhood commenters put `keys` in.
    A chunk that times out is read again in halves: how long one takes
    depends on how much of it the database holds in memory."""
    from psycopg2.errors import QueryCanceled
    try:
        return _query(conn, """
            select w.entity_key, m.neighborhood_hint, count(*)
            from mention_weights w
            join mentions m on m.id = w.mention_id
            where w.subreddit = %s and w.entity_key = any(%s) and m.neighborhood_hint is not null
            group by 1, 2
        """, (subreddit, keys))
    except QueryCanceled:
        if len(keys) == 1:
            raise
        half = len(keys) // 2
        return read_hints(conn, subreddit, keys[:half]) + read_hints(conn, subreddit, keys[half:])


def read(subreddit):
    """{entity_key: {hint: n}} for every place on the city's board, over
    WORKERS connections, each reading a chunk at a time."""
    conns = [_connect() for _ in range(WORKERS)]
    try:
        keys = rated_keys(conns[0], subreddit)
        print(f"r/{subreddit}: {len(keys):,} places on the board")
        chunks = [keys[i:i + CHUNK] for i in range(0, len(keys), CHUNK)]

        def work(n):
            return [r for chunk in chunks[n::WORKERS] for r in read_hints(conns[n], subreddit, chunk)]
        with ThreadPoolExecutor(WORKERS) as pool:
            parts = list(pool.map(work, range(WORKERS)))
    finally:
        for conn in conns:
            conn.close()
    hints = collections.defaultdict(dict)
    for key, hint, n in (r for part in parts for r in part):
        hints[key][hint] = n
    return hints


def write(subreddit, dropped=False):
    """Read one city's hints and write its file; refuses a thin answer."""
    hints = read(subreddit)
    print(f"{len(hints):,} of them have a neighborhood in some comment")
    out = {}
    for key in sorted(hints):
        pins = geo.locations(subreddit, key)
        name = choose(hints[key], pins[0]["borough"] if pins else None)
        if name:
            out[key] = name
    print(f"{len(out):,} have one this list knows, {len(set(out.values()))} different ones")
    if dropped:
        unused = collections.Counter(_plain(h) for of in hints.values() for h in of if not named(h))
        for hint, n in unused.most_common(300):
            print(f"  {n:5}  {hint}")
    if len(out) < MIN_PLACES:
        raise SystemExit(f"REFUSED: a full read gives at least {MIN_PLACES:,} places; the file was not written")
    path = hoods.FILES[subreddit]
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, indent=0, ensure_ascii=False)
        f.write("\n")
    print(f"wrote {path} ({os.path.getsize(path) / 1024:,.0f} KB)")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dropped", action="store_true", help="also print the hints that were not used")
    write(subreddits.HOME, ap.parse_args().dropped)


if __name__ == "__main__":
    main()
