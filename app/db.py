"""Connection pooling and row helpers for the API.

The standard-library server this app replaced opened a fresh Postgres
connection on every request and closed it again -- a TCP handshake, a TLS
negotiation and a backend fork per leaderboard load, which over a network
link is most of the response time.

Pools are PER PROCESS. `uvicorn --workers N` forks N separate processes, each
with its own pool, so the real connection count against Postgres is
N * POOL_MAX. Size that against the database's max_connections with room left
for poller.py and an extract.py run, both of which want connections too.

Endpoints are sync `def`, not `async def`. Starlette runs those in its anyio
threadpool (app/main.py THREADS), and psycopg2 releases the GIL while it waits
inside libpq -- so the threads genuinely overlap instead of queueing. An
`async def` holding a blocking psycopg2 call would stall the whole event loop
and every other request sharing the process.

More threads than connections means a burst can have more requests than
connections. So checkout goes through a semaphore sized to the pool,
and a request waits up to POOL_TIMEOUT for a free connection before it is
told 503 (PoolTimeout), which a client can retry.

A database that hangs says nothing at all, not even that a statement took too
long, and whoever waits inside libpq waits until it is back. Three things keep
that from taking the site with it, most of which is answered from memory: a
connection must be made in CONNECT_TIMEOUT, one whose statement has had
PATIENCE has its socket shut from this side (_Watch), and no more than ROOM
requests are at the database or waiting for it, so that there are always
threads for the rest (room).
"""

import logging
import os
import socket
import threading
import time
from contextlib import contextmanager

import psycopg2
import psycopg2.extensions
from psycopg2.extras import RealDictCursor

import db as pipeline_db          # DATABASE_URL + the .env loader already live there

log = logging.getLogger("uvicorn.error")

POOL_MAX = int(os.environ.get("DB_POOL_MAX", "20"))
# The pool keeps at most POOL_MIN connections idle and CLOSES every other one
# as it comes back, so a minimum of 1 meant nearly every concurrent
# request paid a fresh TCP + TLS + backend fork -- the cost this module exists
# to avoid. Defaulting it to the maximum keeps them all warm. The price is
# opening POOL_MAX connections per worker at boot (20 of the database's
# 100, for the one worker there is), which the sizing above already budgets for.
POOL_MIN = min(int(os.environ.get("DB_POOL_MIN", str(POOL_MAX))), POOL_MAX)
# How long a request waits for a connection before answering 503.
POOL_TIMEOUT = float(os.environ.get("DB_POOL_TIMEOUT", "5"))
# Every read endpoint is one statement over materialized views; one that runs
# for ten seconds is a bug or a pathological filter, and letting it run on
# holds a connection the next request needs.
STATEMENT_TIMEOUT_MS = int(os.environ.get("DB_STATEMENT_TIMEOUT_MS", "10000"))
# A connection idle in the pool longer than this is pinged before it is
# handed out. After a database restart every idle one is dead, and without
# the ping each would fail one real request on its way out of the pool.
PING_AFTER = float(os.environ.get("DB_PING_AFTER", "10"))

# How long one may take to be made. A database that hangs still takes the call:
# it is the first word that never comes.
CONNECT_TIMEOUT = int(os.environ.get("DB_CONNECT_TIMEOUT", "4"))
# How long a statement may go without an answer before its connection is given
# up: longer than the server's own limit, which ends it better. And the ping.
PATIENCE = STATEMENT_TIMEOUT_MS / 1000 + 2
PING_PATIENCE = 2.0
# How many requests may be at the database or waiting for it at once: every
# connection and as many again. The next is told at once that the site is
# busy. With the searches (app/routers/search.py AT_ONCE) this has to leave
# some of the threads (app/main.py THREADS) to answers that need neither.
ROOM = int(os.environ.get("DB_ROOM", str(max(48, 2 * POOL_MAX))))

_room = threading.BoundedSemaphore(ROOM)
_inside = threading.local()

_pool = None
_slots = None
_lock = threading.Lock()


class PoolTimeout(Exception):
    """No connection came free within POOL_TIMEOUT, or the one there was had
    no answer. main.py answers 503."""


class _Conn(psycopg2.extensions.connection):
    """A connection that remembers when it was last known to work: when it
    was opened, then each time it went back to the pool. And when what it is
    doing was begun, and how long that may take: fetch_all and its like open
    a cursor for each statement."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.returned_at = self.begun = time.monotonic()
        self.patience = PATIENCE
        self.cut = False

    def cursor(self, *args, **kwargs):
        self.begun = time.monotonic()
        return super().cursor(*args, **kwargs)

    def commit(self):
        self.begun = time.monotonic()
        return super().commit()

    def rollback(self):
        self.begun = time.monotonic()
        return super().rollback()


def _cut(conn):
    """Shut the connection's socket, if what it is doing has had its time.
    Whoever waits for it then hears that it was lost. True if it was cut."""
    try:
        if (conn.cut or conn.info.transaction_status != psycopg2.extensions.TRANSACTION_STATUS_ACTIVE
                or time.monotonic() - conn.begun <= conn.patience):
            return False
        line = socket.socket(fileno=conn.fileno())
    except (psycopg2.Error, OSError):
        return False                # over already
    try:
        line.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    finally:
        line.detach()               # libpq's to close
    conn.cut = True
    return True


class _Watch:
    """Looks after the pool's connections that are out: one thread for them
    all, which is there while any is."""

    EVERY = 0.5

    def __init__(self):
        self._lock = threading.Lock()
        self._out = set()
        self._thread = None

    @contextmanager
    def __call__(self, conn):
        with self._lock:
            self._out.add(conn)
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="database watch", daemon=True)
                self._thread.start()
        try:
            yield
        finally:
            # Under the lock it is cut under, so that it is never cut once
            # it is the next request's.
            with self._lock:
                self._out.discard(conn)

    def _run(self):
        idle = 0
        beat = threading.Event()        # never set: a sleep that is nobody else's
        while True:
            beat.wait(self.EVERY)
            with self._lock:
                for conn in self._out:
                    if _cut(conn):
                        log.warning("a database connection was given up: no answer for %.0fs", conn.patience)
                idle = 0 if self._out else idle + 1
                if idle > 60:
                    self._thread = None
                    return


WATCH = _Watch()


class _Pool:
    """The connections there are. psycopg2's own pool makes a new one while it
    holds its lock, so on a database that hangs every request waited for the
    attempts of all before it, one after the other: over a minute. Here each
    waits for its own. How many there may be is for the slots to say
    (connection)."""

    def __init__(self, minconn, dsn, **kwargs):
        self.minconn, self._dsn, self._kwargs = minconn, dsn, kwargs
        self._lock = threading.Lock()
        self._pool, self._used, self._closed = [], set(), False
        for _ in range(minconn):
            self._pool.append(self._new())

    def _new(self):
        return psycopg2.connect(self._dsn, **self._kwargs)

    def getconn(self):
        with self._lock:
            conn = self._pool.pop() if self._pool else None
            if conn is not None:
                self._used.add(conn)
        if conn is None:
            conn = self._new()
            with self._lock:
                self._used.add(conn)
        return conn

    def putconn(self, conn, close=False):
        """Back among the idle ones, up to `minconn` of them. One in the
        middle of a transaction is taken out of it first."""
        if not (close or conn.closed):
            status = conn.info.transaction_status
            if status == psycopg2.extensions.TRANSACTION_STATUS_UNKNOWN:
                close = True
            elif status != psycopg2.extensions.TRANSACTION_STATUS_IDLE:
                conn.rollback()
        with self._lock:
            self._used.discard(conn)
            keep = not (close or conn.closed or self._closed) and len(self._pool) < self.minconn
            if keep:
                self._pool.append(conn)
        if not keep:
            conn.close()

    def closeall(self):
        with self._lock:
            self._closed = True
            every, self._pool, self._used = [*self._pool, *self._used], [], set()
        for conn in every:
            try:
                conn.close()
            except psycopg2.Error:
                pass


@contextmanager
def _place():
    """A place among those who may wait for the database, or PoolTimeout at
    once. Nothing where this thread has one already (room)."""
    if getattr(_inside, "yes", False):
        yield
        return
    if not _room.acquire(blocking=False):
        raise PoolTimeout("too many requests are waiting for the database")
    try:
        yield
    finally:
        _room.release()


@contextmanager
def room():
    """The same for what waits as long as the database does without having a
    connection: for another request's answer (app/pagecache.py). It covers
    the connections taken inside it, on this thread; so not for get_conn,
    which begins and ends on two of them."""
    with _place():
        was, _inside.yes = getattr(_inside, "yes", False), True
        try:
            yield
        finally:
            _inside.yes = was


def _options():
    """libpq `options` for every pooled connection: the statement timeout,
    on top of whatever options were already asked for.

    Passing `options` replaces PGOPTIONS rather than adding to it, and the
    local read-only run (CLAUDE.md) is PGOPTIONS='-c
    default_transaction_read_only=on'. Dropping that silently would let a
    local server write to production, so it is carried over.
    """
    dsn_opts = psycopg2.extensions.parse_dsn(pipeline_db.DATABASE_URL).get("options")
    existing = dsn_opts if dsn_opts is not None else os.environ.get("PGOPTIONS", "")
    return f"{existing} -c statement_timeout={STATEMENT_TIMEOUT_MS}".strip()


def open_pool():
    """Called once from the app lifespan. Idempotent."""
    global _pool, _slots
    with _lock:
        if _pool is None:
            if not pipeline_db.DATABASE_URL:
                raise RuntimeError(
                    "DATABASE_URL is not set (add it to .env, or set it in Railway)")
            # Keepalives as in pipeline db.connect: a proxy in front of
            # Railway's Postgres can drop an idle connection silently.
            _pool = _Pool(
                POOL_MIN, pipeline_db.DATABASE_URL,
                connection_factory=_Conn, options=_options(),
                keepalives=1, keepalives_idle=30, keepalives_interval=10,
                keepalives_count=3, connect_timeout=CONNECT_TIMEOUT)
            _slots = threading.BoundedSemaphore(POOL_MAX)
    return _pool


def close_pool():
    global _pool, _slots
    KEEPER.close()
    SILENCE.heard()
    with _lock:
        if _pool is not None:
            _pool.closeall()
            _pool = None
            _slots = None


def _usable(conn):
    """Whether a pooled connection can still run a query.

    The local checks are free and catch a connection libpq already knows is
    broken. The ping costs a round trip, so it only runs on one that has sat
    idle long enough for the server to have gone away under it.

    Any failure means "not usable", not just the connection-loss errors: an
    exception escaping from here would leave the connection checked out of
    the pool for good, one slot lost each time.
    """
    try:
        if conn.closed or conn.info.transaction_status == psycopg2.extensions.TRANSACTION_STATUS_UNKNOWN:
            return False
        if time.monotonic() - conn.returned_at < PING_AFTER:
            return True
        conn.patience = PING_PATIENCE
        with WATCH(conn):
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute("select 1")
        conn.patience = PATIENCE
        return True
    except Exception:
        return False


def _checkout(pool):
    """A live connection from the pool, discarding dead ones on the way.

    Bounded by the pool size: every discard opens a replacement, and a pool
    of nothing but dead connections still ends after POOL_MAX tries. One that
    did not even say it was dead ends it at once: the others would not either,
    and each would take as long to find out.
    """
    for _ in range(POOL_MAX + 1):
        conn = pool.getconn()
        began = time.monotonic()
        if _usable(conn):
            return conn
        pool.putconn(conn, close=True)
        if time.monotonic() - began >= PING_PATIENCE:
            raise PoolTimeout("the database does not answer")
    return pool.getconn()


class _Silence:
    """Whether the database has just been found not to answer. The next
    requests are then told at once instead of each finding out for itself,
    seconds later: all but one every AGAIN seconds, which finds out for all."""

    AGAIN = 2.0

    def __init__(self):
        self._lock = threading.Lock()
        self._next = None

    def heard(self):
        self._next = None

    def noted(self):
        self._next = time.monotonic() + self.AGAIN

    def check(self):
        if self._next is None:
            return
        with self._lock:
            if self._next is not None:
                if time.monotonic() < self._next:
                    raise PoolTimeout("the database does not answer")
                self.noted()


SILENCE = _Silence()


@contextmanager
def connection(timeout=None, patience=None):
    """Check a connection out of the pool and always put it back.

    autocommit is on: every read endpoint is a single statement, and leaving
    an implicit transaction open would park the connection 'idle in
    transaction' until the next request reused it -- which pins a snapshot and
    makes REFRESH MATERIALIZED VIEW CONCURRENTLY wait behind it.

    `timeout` is how long to wait for a free connection, POOL_TIMEOUT when
    not given. Ask's tools pass the time their call has left, which can be
    shorter. `patience` is how long one statement may go unanswered, for a
    caller that can do without.
    """
    with _place(), _connection(POOL_TIMEOUT if timeout is None else max(0.0, timeout),
                              PATIENCE if patience is None else patience) as conn:
        yield conn


@contextmanager
def _connection(wait, patience):
    SILENCE.check()
    pool = open_pool()
    slots = _slots
    if not slots.acquire(timeout=wait):
        raise PoolTimeout(f"no database connection free within {wait:g}s")
    try:
        began = time.monotonic()
        conn = _checkout(pool)
    except Exception as e:
        slots.release()
        if isinstance(e, PoolTimeout) or time.monotonic() - began >= CONNECT_TIMEOUT - 0.5:
            SILENCE.noted()
        raise
    try:
        conn.patience = patience
        with WATCH(conn):
            conn.autocommit = True
            yield conn
        SILENCE.heard()
    except Exception as e:
        if conn.cut and isinstance(e, psycopg2.Error):
            if conn.patience >= PATIENCE:       # a hurried caller's word is not enough
                SILENCE.noted()
            # One name for it, whatever libpq makes of a socket shut under it.
            raise PoolTimeout("the database does not answer") from e
        # Under autocommit a failed statement leaves the session usable, but
        # roll back anyway so a half-open explicit transaction cannot leak
        # back into the pool for the next request to inherit.
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.returned_at = time.monotonic()
        try:
            # A connection that died mid-request is closed rather than pooled.
            pool.putconn(conn, close=bool(conn.closed or conn.cut))
        finally:
            slots.release()


class OwnConnection:
    """One connection kept apart from the pool, for a thread that must not be
    held up for good by a database that has stopped answering.

    The statement timeout is the server's to keep, and a server that hangs
    keeps nothing: the caller would wait inside libpq until it came back, and
    with it whatever the thread was there to notice. So a statement that has
    had `patience` seconds has its socket shut from this side, and fails like
    any lost connection. The pool's are looked after by WATCH, with less
    patience."""

    def __init__(self, patience=STATEMENT_TIMEOUT_MS / 1000 + 5):
        self.patience = patience
        self._conn = None

    @contextmanager
    def __call__(self):
        conn = self._conn
        if conn is None or conn.closed:
            conn = self._conn = psycopg2.connect(
                pipeline_db.DATABASE_URL, connection_factory=_Conn, options=_options(),
                connect_timeout=max(2, int(self.patience)))
            conn.patience = self.patience
            conn.autocommit = True
        done = threading.Event()
        watch = threading.Thread(target=self._watch, args=(conn, done), name="own connection", daemon=True)
        watch.start()
        try:
            yield conn
        except Exception:
            # Whatever state it was left in, the next look starts afresh.
            self._conn = None
            done.set()
            watch.join()
            conn.close()
            raise
        finally:
            done.set()
            watch.join()        # or it could shut a socket that is someone else's by then

    def _watch(self, conn, done):
        while not done.wait(min(1.0, self.patience / 4)):
            if _cut(conn):
                return

    def close(self):
        conn, self._conn = self._conn, None
        if conn is not None:
            conn.close()


# What the lists' keeper reads through (app/lists.py).
KEEPER = OwnConnection()


def get_conn():
    """FastAPI dependency. Yields a pooled connection for one request."""
    with connection() as conn:
        yield conn


@contextmanager
def transaction(conn):
    """One explicit transaction on a pooled connection, for the rare read that
    needs a SET LOCAL to cover it (search's index setting). Autocommit comes
    back on whatever happens, so the connection never returns to the pool
    idle in a transaction (connection() says why that matters)."""
    conn.autocommit = False
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.autocommit = True


def fetch_all(conn, sql, params=()):
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(sql, params)
        return [dict(r) for r in cur.fetchall()]


def fetch_one(conn, sql, params=()):
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
        return dict(row) if row else None


def fetch_value(conn, sql, params=(), default=None):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
        return row[0] if row else default
