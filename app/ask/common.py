"""What Ask mode's tools share: Ask's share of the connection pool (every
tool and the loop's own lookups), and for the place and read tools the
call's deadline on every statement, reply sizes, argument checks, and how
one mention is read.

Place and read answer different questions but keep the same promises: a
call stops at its deadline, a reply stays under its size with a note of
what was cut, and the model's arguments are checked before anything reaches
SQL. Kept here so the promises are written once. The search and sql tools
keep their own versions of the size and argument rules, written to their
own reply shapes.
"""

import json
import os
import re
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal

from psycopg2.errors import QueryCanceled

from .. import db as appdb
from .. import queries

DEFAULT_MAX_CHARS = 6000
HARD_MAX_CHARS = 30000
# Below this much time left a statement is not worth starting: the loop will
# have given up on the call before its answer arrives.
MIN_SECONDS = 0.3


class OutOfTime(Exception):
    """The call's deadline came before a statement could start."""


# What a section catches to skip itself and say so, rather than fail the call.
TIMEOUTS = (QueryCanceled, OutOfTime)


def remaining(ctx):
    return ctx.deadline - time.monotonic()


class _Cursor:
    """A cursor that sets each statement's timeout to the time the call has
    left, in the same round trip as the statement: one SET per call would let
    a late statement run the whole time that was left at the start."""

    def __init__(self, cur, ctx):
        self._cur, self._ctx = cur, ctx

    def execute(self, sql, params=None):
        left = remaining(self._ctx)
        if left < MIN_SECONDS:
            raise OutOfTime()
        ms = int(min(left, appdb.STATEMENT_TIMEOUT_MS / 1000) * 1000)
        # A literal integer, so it cannot clash with the statement's own
        # parameter markers; psycopg2 returns the last statement's rows.
        self._cur.execute(f"set statement_timeout = {ms}; " + sql, params)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._cur.close()

    def __getattr__(self, name):
        return getattr(self._cur, name)


class _Bounded:
    """The connection handed to queries.py's functions: everything as the
    pooled connection, except that its cursors keep to the deadline."""

    def __init__(self, conn, ctx):
        self._conn, self._ctx = conn, ctx

    def cursor(self, *args, **kwargs):
        return _Cursor(self._conn.cursor(*args, **kwargs), self._ctx)

    def __getattr__(self, name):
        return getattr(self._conn, name)


# Pooled connections Ask may hold at once in this process, every tool and
# the loop's own lookups together. The arithmetic, per process:
#   - the pool is 10 (app/db.py POOL_MAX) and serves the whole site;
#   - the loop runs at most 4 tool calls at once (loop.TOOL_SLOTS), within at
#     most 3 Ask requests (routers/ask.py ASK_CONCURRENCY);
#   - place and read hold 1 connection a call; search up to 2 at once
#     (search.CONCURRENCY), and for a moment 3 when a query it stopped waiting
#     for is still ending while it starts the next statement; sql uses its own
#     connection as its own role, outside the pool;
#   - the loop takes 1 at a time, between rounds, for the daily total, the
#     citation lookup and the log row.
# Unbounded that is 4 x 3 + 2 = 14, more than the pool. Through this
# semaphore Ask holds at most 5, and the site keeps at least 5. Nothing
# holds one of these while waiting for another (a search's call thread holds
# none while its queries run), so a full semaphore means a wait, bounded by
# the call's deadline, never a deadlock.
DB_SLOTS = int(os.environ.get("ASK_DB_CONNECTIONS", "5"))
_db_slots = threading.BoundedSemaphore(DB_SLOTS)


@contextmanager
def pooled(wait=None):
    """A pooled connection (app/db.py connection()) within Ask's share,
    waiting at most `wait` seconds for both (the pool's own POOL_TIMEOUT
    when not given). PoolTimeout when none came."""
    wait = appdb.POOL_TIMEOUT if wait is None else wait
    start = time.monotonic()
    if not _db_slots.acquire(timeout=max(0.0, wait)):
        raise appdb.PoolTimeout("Ask's share of the database connections is in use")
    try:
        with appdb.connection(timeout=wait - (time.monotonic() - start)) as conn:
            yield conn
    finally:
        _db_slots.release()


@contextmanager
def bounded(ctx):
    """One pooled connection for one tool call, every statement on it held to
    the call's deadline. The loop runs several calls at once, so a call takes
    exactly one connection and keeps it until it returns.

    Each statement sets the session's statement_timeout, so it is put back
    before the connection returns to the pool; if that fails the connection
    is closed instead, and a shortened timeout never reaches another request.
    Running out of time or connections becomes a ValueError the model can act
    on."""
    if remaining(ctx) < MIN_SECONDS:
        raise ValueError("this call had no time left to read the database; ask for less, "
                         "or ask again in a new call")
    try:
        with pooled(min(appdb.POOL_TIMEOUT, remaining(ctx) - MIN_SECONDS)) as conn:
            try:
                yield _Bounded(conn, ctx)
            finally:
                try:
                    with conn.cursor() as cur:
                        cur.execute("reset statement_timeout")
                except Exception:
                    conn.close()
    except appdb.PoolTimeout:
        raise ValueError("the database is busy right now; try the same call again") from None
    except TIMEOUTS:
        raise ValueError("the database took longer than this call's time allows; ask for "
                         "less (fewer places or sections, or narrower filters)") from None


# --- values and sizes ------------------------------------------------------------

def jsonable(v):
    """Database values as JSON can carry them: dates as ISO text, Decimals as
    floats, floats to four places (more digits are noise to a reader)."""
    if isinstance(v, dict):
        return {k: jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [jsonable(x) for x in v]
    if isinstance(v, datetime):
        return v.isoformat(timespec="seconds")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, Decimal):
        return round(float(v), 4)
    if isinstance(v, float):
        return round(v, 4)
    return v


def size(obj):
    """Characters of the reply as the loop will send it."""
    return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str))


def day(v):
    return v.date().isoformat() if isinstance(v, datetime) else v


def clip(text, n):
    """(text cut to n characters, whether it was cut). Cut at a word boundary
    when one is near, so a snippet does not end mid-word."""
    text = text or ""
    if len(text) <= n:
        return text, False
    cut = text[:n]
    space = cut.rfind(" ")
    if space > n * 0.8:
        cut = cut[:space]
    return cut.rstrip() + "…", True


# Room first kept for the notes that say what was cut, which are part of the
# reply too; shrink() takes more if they turn out longer.
NOTE_ROOM = 500


def shrink(reply, budget, key, ident, ops, repeat, gone, how):
    """Shrink `reply` in place until it, with its notes, is within `budget`
    characters, and say in reply["omitted"] what was cut, from which units
    and how to get it back.

    reply[key] is the list of units (places, items), ident(unit) names one.
    Each op cuts something from one unit and returns a note, or None when it
    has nothing left to cut there. Each runs once over the units, last first,
    so the first one asked about keeps the most; the ops in `repeat` run
    again until they fit or run dry. Last of all, whole units go from the
    end, under the `gone` note. The notes cannot be measured before the cuts
    they describe, so when they overflow, the cutting runs again with less
    room.
    """
    if size(reply) <= budget:
        return
    before = list(reply.get("omitted", []))
    cut = {}                     # note -> the units it applies to
    room = budget - NOTE_ROOM

    def note(what, unit):
        names = cut.setdefault(what, [])
        if ident(unit) not in names:
            names.append(ident(unit))

    while True:
        changed = False
        for op in ops:
            progressed = True
            while progressed and size(reply) > room:
                progressed = False
                for unit in reversed(reply[key]):
                    did = op(unit)
                    if did:
                        progressed = changed = True
                        note(did, unit)
                        if size(reply) <= room:
                            break
                if op not in repeat:
                    break
            if size(reply) <= room:
                break
        while size(reply) > room and len(reply[key]) > 1:
            note(gone, reply[key].pop())
            changed = True
        if not cut:
            return               # nothing could be cut; the reply is as small as it gets
        cut_size = size(reply)
        reply["omitted"] = before + [f"{what}: {', '.join(reversed(names))}"
                                     for what, names in cut.items()] + [how]
        over = size(reply) - budget
        if over <= 0 or not changed:
            return
        reply["omitted"] = before
        # What the notes take is now known: cut the rest down to what they leave.
        room = cut_size - over


# --- arguments -------------------------------------------------------------------
#
# The model's arguments are parsed JSON, not validated. Each check treats an
# explicit null as "not given", like an absent key, so a null never reaches
# SQL as a value nobody chose.

def arg_int(args, name, default, lo, hi):
    v = args.get(name)
    if v is None:
        return default
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != int(v):
        raise ValueError(f"{name} must be a whole number from {lo} to {hi}")
    v = int(v)
    if not lo <= v <= hi:
        raise ValueError(f"{name} must be from {lo} to {hi}, not {v}")
    return v


def arg_bool(args, name, default):
    v = args.get(name)
    if v is None:
        return default
    if not isinstance(v, bool):
        raise ValueError(f"{name} must be true or false")
    return v


def arg_choice(args, name, choices, default=None):
    v = args.get(name)
    if v is None:
        return default
    if v not in choices:
        raise ValueError(f"{name} must be one of {', '.join(map(str, choices))}; got {v!r}")
    return v


def arg_str(args, name, max_len=200):
    v = args.get(name)
    if v is None:
        return None
    if not isinstance(v, str) or not v.strip():
        raise ValueError(f"{name} must be a non-empty string")
    if len(v) > max_len:
        raise ValueError(f"{name} is limited to {max_len} characters")
    return v.strip()


def arg_date(args, name, end=False):
    """YYYY, YYYY-MM or YYYY-MM-DD as the first instant of that period, or the
    first instant after it when `end`, so `until` takes in the whole day,
    month or year it names."""
    v = arg_str(args, name, 10)
    if v is None:
        return None
    m = re.fullmatch(r"(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?", v)
    try:
        if not m:
            raise ValueError
        y, mo, d = int(m[1]), int(m[2] or 1), int(m[3] or 1)
        start = date(y, mo, d)
        if not end:
            return start
        if m[3]:
            return start + timedelta(days=1)
        if m[2]:
            return date(y + (mo == 12), mo % 12 + 1, 1)
        return date(y + 1, 1, 1)
    except ValueError:
        raise ValueError(f"{name} must be a date as YYYY, YYYY-MM or YYYY-MM-DD; got {v!r}") from None


# --- one mention, read ---------------------------------------------------------------

# Words, not identifiers, wherever a reply hands the model a label it may
# repeat to a reader: a model quotes what it was given, and "overhyped_mixed"
# or "neg" in an answer is the site's plumbing showing.
PRICE_NAMES = {-2: "very cheap", -1: "cheap", 0: "moderate", 1: "expensive", 2: "very expensive"}
LEVELS = ("overall", "taste", "value", "service", "atmosphere", "wait")

# The rating's badge as the site prints it (frontend/src/lib/rating.ts
# BADGE_LABEL; tests/test_ask_place_read.py holds the two together).
BADGE_WORDING = {"consensus": "Consensus pick", "hidden_gem": "Hidden gem",
                 "overhyped_mixed": "Overhyped / mixed"}
# A voice list's verdict per person (place_voices.voice, place_recommenders).
VOICE_WORDING = {"pos": "positive", "neg": "negative", "neutral": "neutral",
                 "endorse": "recommended"}


def badge_wording(badge):
    return None if badge is None else BADGE_WORDING.get(badge, badge.replace("_", " "))

# How a single mention reads overall, by the rating's tests (queries.SAID).
SAID, SAID_SQL = queries.SAID, queries.SAID_SQL
# Each deleted account's comments are their own person, as in the rating
# (rating_mentions.person) and the search tool's sets.
PERSON = "coalesce(nullif(c.author, '[deleted]'), c.id)"
# The v6 columns reading() turns into a compact reading; `m` in scope.
READING_SQL = """, m.opinion, m.experience, m.avoid, m.overall_level, m.taste_level,
       m.value_level, m.service_level, m.atmosphere_level, m.wait_level, m.price_level,
       m.timeframe, m.trend, m.status, m.dish_opinions, m.notes, m.tags"""


def reading(r):
    """What the extractor recorded for one mention, with the empty fields
    left out: the shape a model can read at a glance."""
    out = {}
    for k in ("opinion", "experience", "timeframe", "trend", "status"):
        if r.get(k) and r[k] != "none":
            out[k] = r[k]
    levels = {a: r[f"{a}_level"] for a in LEVELS if r.get(f"{a}_level") is not None}
    if levels:
        out["levels"] = levels
    if r.get("avoid"):
        out["avoid"] = True
    if r.get("price_level") in PRICE_NAMES:
        out["price"] = PRICE_NAMES[r["price_level"]]
    dishes = [d for d in (r.get("dish_opinions") or []) if isinstance(d, dict) and d.get("dish")]
    if dishes:
        out["dishes"] = [{k: d[k] for k in ("dish", "level", "avoid")
                          if d.get(k) not in (None, False)} for d in dishes]
    notes = [n.get("text") if isinstance(n, dict) else n for n in (r.get("notes") or [])]
    if any(notes):
        out["notes"] = [n for n in notes if n]
    if r.get("tags"):
        out["tags"] = r["tags"]
    return out
