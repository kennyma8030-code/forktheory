"""The pages about places a worker answered lately, kept as they were sent,
and those of the live feed: every page that holds comments.

People open the same places: the ones at the top of a list, the one in a
link someone shared. A page about a place changes only when the scores are
rebuilt or a comment is found deleted, so the second reader can be given
the first one's bytes, already compressed, without a connection from the pool
or a query. It is a cache of answers, never a store of them: each entry is
under the version of the data it was read from, and a new version makes every
older one unreachable at once. The version is two numbers: the city's in
data_version, which moves when its scores have been rebuilt (serving.sql), and
place_version, which moves when a comment is marked deleted, by whoever does it
(serving_places.sql).

They are a few small rows, read again at most every VERSION_TTL seconds
by whichever request finds it old, while the others go on with the one they
have. So a permalink outlives the discovery that its comment was deleted by
no more than those seconds. What the version does not cover (a summary, a
phone number looked up, how long ago "30 days" was) is at most TTL old.

They are kept finished, as the lists' answers are (ready.Answer).

Without those tables nothing is kept and every request is answered
from the database, as before there was a cache.
"""

import threading
import time

import psycopg2

from .db import PoolTimeout, connection, fetch_all, fetch_value
from .rankcache import RankCache
from .ready import Answer

VERSION_TTL = 3.0
# How long an old version may be used when the database cannot say what the
# new one is: a restart or a crowded pool should not empty every page.
VERSION_GRACE = 60.0
TTL = 300.0
# About 5 KB an entry compressed, so 10 MB a worker when full.
ENTRIES = 2000
# A page of comments larger than this, compressed, is a debugging view and not
# a reader's. It is also what bounds the whole: 32 MB if every entry were as big.
MAX_BYTES = 16 * 1024

PAGES = RankCache(ttl=TTL, max_entries=ENTRIES, wait=10.0)

_version = {"at": None, "value": None}
_reading = threading.Lock()
# The requests that find no version to go on with share one reading of it, and
# its failure too: in a line of their own each would wait the pool's whole
# timeout after the one before. Nothing is kept here (ttl=0), _version is.
_FIRST = RankCache(ttl=0, max_entries=1, wait=10.0)


def forget():
    _version.update(at=None, value=None)
    PAGES.clear()


def _read_version():
    """{city: version, '': version}, or None without the tables, or with
    either of them empty."""
    try:
        with connection() as conn:
            found = {r["subreddit"]: (r["version"], r["deleted"]) for r in fetch_all(conn, """
                select d.subreddit, d.version, p.version as deleted from data_version d cross join place_version p
            """, ())}
            return found or None
    except psycopg2.errors.UndefinedTable:
        return None


def deletions(conn):
    """How often comments were found deleted, for the keeper of the feeds'
    first pages (app/lists.py). None without the table."""
    if not fetch_value(conn, "select to_regclass('place_version') is not null", default=False):
        return None
    return fetch_value(conn, "select version from place_version")


def version(sub):
    """The version of the data the city's pages are read from, or None when it
    is not known, and then nothing may be kept."""
    every = _versions()
    return every and every.get(sub, every.get(""))


def _look():
    began = time.monotonic()        # its age counts from before a wait for a connection
    value = _read_version()
    _version.update(at=began, value=value)
    return value


def _versions():
    now = time.monotonic()
    at, value = _version["at"], _version["value"]
    if at is not None and now - at < VERSION_TTL:
        return value
    if at is None or now - at >= VERSION_GRACE:
        # Kept nothing rather than waited longer, if the reading takes that long.
        return _FIRST.get("version", _look, on_timeout=lambda: None)
    # Someone is reading it already: go on with the last one.
    if not _reading.acquire(blocking=False):
        return value
    try:
        return _look()
    except (PoolTimeout, psycopg2.OperationalError):
        return value                        # `at` stays, so the grace runs out
    finally:
        _reading.release()


def serve(request, key, make, keep=True):
    """The answer to `request` as a Response: the kept one for `key`, or
    make(conn), a pydantic model or JSON bytes, kept from now on. `key` is the
    route's name, the city, and everything else the answer depends on. make's exceptions
    are the route's own and are never kept."""
    def fresh():
        with connection() as conn:
            made = make(conn)
        return Answer(made if isinstance(made, bytes) else made.model_dump_json().encode("utf-8"))

    now = version(key[1]) if keep else None
    if now is None:
        page = fresh()
    else:
        key = (now, *key)
        page = PAGES.get(key, fresh, on_timeout=fresh)
        if len(page.packed) > MAX_BYTES:
            PAGES.discard(key)
    return page.response(request.headers)
