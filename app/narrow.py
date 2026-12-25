"""What keeps a list to some of a city's places besides its neighborhood and
the map's area: a price, being open now, and what people go there for.

Each is a set of entity keys, cut from the whole city's ranking as a
neighborhood's is (queries.ledger_page, `within`), so a place keeps the order
it has in the city's list and the rankings know nothing of any of them.

Price and hours were looked up for some places only (restaurant_details), and
a place nobody looked up is left out by either: a list that says "open now"
cannot hold places it knows nothing about.
"""

from psycopg2.errors import QueryCanceled

import subreddits

from . import queries
from .rankcache import RankCache

# Each city's clock. Postgres reads it (city_clock), because a slim image has
# no time zones of its own. frontend/src/lib/details.ts holds the same list.
ZONES = {
    "FoodNYC": "America/New_York",
    "FoodLosAngeles": "America/Los_Angeles",
    "FoodSanDiego": "America/Los_Angeles",
    "austinfood": "America/Chicago",
    "chicagofood": "America/Chicago",
    "denverfood": "America/Denver",
    "FoodToronto": "America/Toronto",
}
assert set(ZONES) == set(subreddits.SUBREDDITS), "every city needs its clock"

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

# Hours change when someone loads a file of them, so ten minutes is soon
# enough. What people go for changes with a refresh, which its key names; it
# reads every mention of the city, two seconds of it, so it is kept for as
# long as that.
_WEEKS = RankCache(600.0, len(ZONES), 4.0)
_GOODS = RankCache(6 * 3600.0, 2 * len(ZONES), 8.0,
                   timeout_error=lambda: QueryCanceled("waited too long for what places are good for"))


def forget():
    """Drop everything read from the database."""
    _WEEKS.clear()
    _GOODS.clear()


def open_at(week, day, at):
    """Whether a place with these hours is open on `day` (0 is Monday) at
    `at`, "HH:MM". Text order is time order for HH:MM. A stretch that ends
    before it starts runs past midnight, into the day after its own."""
    for r in week.get(DAYS[day], ()):
        start, end = r.split("-")
        if start <= at and (at < end or end < start):
            return True
    for r in week.get(DAYS[day - 1], ()):
        start, end = r.split("-")
        if end < start and at < end:
            return True
    return False


def _open_now(conn, sub, fetch_all, fetch_one, fetch_value):
    def read():
        return queries.opening_weeks(conn, sub, fetch_all, fetch_value)
    weeks = _WEEKS.get(sub, read, on_timeout=read)
    clock = queries.city_clock(conn, ZONES[sub], fetch_one)
    return frozenset(k for k, week in weeks.items() if open_at(week, clock["day"], clock["at"]))


def _good_for(conn, sub, fetch_all, fetch_value):
    def read():
        return queries.good_for(conn, sub, fetch_all)
    return _GOODS.get((queries.facets_version(conn, fetch_value), sub), read)


def inside(conn, sub, price, open_now, goods, fetch_all, fetch_one, fetch_value):
    """The keys of the places that are all that was asked, or None where
    nothing was. Raises one of queries.RATING_MISSING for `goods` where the
    rating is not built."""
    kept = []
    if price:
        kept.append(queries.priced(conn, sub, price, fetch_all, fetch_value))
    if open_now:
        kept.append(_open_now(conn, sub, fetch_all, fetch_one, fetch_value))
    if goods:
        found = _good_for(conn, sub, fetch_all, fetch_value)
        kept += [found[g] for g in goods]
    return frozenset.intersection(*kept) if kept else None
