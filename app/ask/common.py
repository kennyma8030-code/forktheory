"""What Ask's tools share: Ask's share of the connection pool (every tool that
reads through it, and the loop's own lookups), the call's deadline on every
statement, and the checks of the model's arguments.

The tools answer different questions but keep the same promises: a call stops
at its deadline, and what the model passed is checked before anything reaches
SQL. Kept here so the promises are written once. The sql tool runs on its own
connection as its own role and keeps its own version of these rules.
"""

import os
import re
import threading
import time
from contextlib import contextmanager
from datetime import date, timedelta

from psycopg2.errors import QueryCanceled

from .. import db as appdb

# Below this much time left a statement is not worth starting: the loop will
# have given up on the call before its answer arrives.
MIN_SECONDS = 0.3


class OutOfTime(Exception):
    """The call's deadline came before a statement could start."""


# What bounded() tells the model as its call having run out of time.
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
    """The connection a tool reads on, and hands to the site's own queries:
    everything as the pooled connection, except that its cursors keep to the
    deadline."""

    def __init__(self, conn, ctx):
        self._conn, self._ctx = conn, ctx

    def cursor(self, *args, **kwargs):
        return _Cursor(self._conn.cursor(*args, **kwargs), self._ctx)

    def __getattr__(self, name):
        return getattr(self._conn, name)


# Pooled connections Ask may hold at once in this process, every tool and
# the loop's own lookups together. The arithmetic, per process:
#   - the pool is 20 (app/db.py POOL_MAX) and serves the whole site;
#   - the loop runs at most 4 tool calls at once (loop.TOOL_SLOTS), within at
#     most 3 Ask requests (routers/ask.py ASK_CONCURRENCY);
#   - find, place and comments hold 1 connection a call; sql uses its own
#     connection as its own role, outside the pool;
#   - the loop takes 1 at a time, between rounds, for the daily total, the
#     citation lookup and the log row.
# Unbounded that is 4 + 2 = 6 today. Through this semaphore Ask holds at most
# 5 however those limits are turned up, and the site keeps the other 15.
# Nothing holds one of these while waiting for another, so a full semaphore
# means a wait, bounded by the call's deadline, never a deadlock.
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
