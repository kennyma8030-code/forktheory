"""v6 extraction: r/FoodNYC's comments and posts through Claude Haiku 5.5, as benchmarked.

    python extract_v6.py --dry-run                         render and price the backlog; no API, no writes
    python extract_v6.py --batch --max-usd 70              the backlog through Message Batches at half price
    python extract_v6.py --batch --max-usd 5 --since 2026-09-01 --limit 3000 --scope comments
    python extract_v6.py --max-usd 1 --ids t1_abc,t3_def   direct calls, a few items
    python extract_v6.py --status                          cursor, errors, batches in flight, spend
    python extract_v6.py --read v6                         make the board count v6 rows (and refresh)
    python extract_v6.py --reset-hash 979dcd6b9267 --yes   redo what that prompt extracted (after a fix)
    python extract_v6.py --mode thread --dry-run --newest-first --limit 500   chunk and price threads
    python extract_v6.py --mode thread --batch --max-usd 20 --newest-first    a post and its comments per chunk
    python extract_v6.py --mode thread --batch --max-usd 20 --ceiling-usd 26 --redo-cut-before 2026-10-27T12:00
                                                           redo the cut comments, then the backlog, under a ceiling
    python extract_v6.py --mode thread --batch --newest-first --max-usd 1 --ceiling-usd 40 \\
        --subreddit FoodNYC --since FoodNYC=2025-06-01 --min-post-age 48h      the daily run (extract_runner.py)
    python extract_v6.py --restore-unkeyed --yes           store mentions dropped for a non-Latin name

Thread mode (--mode thread) sends a thread's post and up to about 25 of its
comments as one request (thread_chunks.py says what goes together), with the
thread prompt (its own hash), effort medium unless --effort low, and 32k
max_tokens. Each item still gets its own extraction_state row, so the two
modes share one cursor and never extract an item twice. See the thread mode
section below and docs/handoffs/extraction-v6-thread.md.

Which threads a thread-mode run takes is decided by state, not by a time
window: every thread of --subreddit (r/FoodNYC unless given) with anything
not yet extracted, posted on or after its --since floor and, with
--min-post-age, at least that long ago. A new thread goes out whole, the
post as item [0]; late comments on a thread done before go out with only
themselves numbered, under the post, their ancestors quoted as context.
Nothing bounds the age from above, so whatever a missed day, a cap or a
failure left is the next run's. A comment longer than 3,000 characters is
a chunk of its own (thread_chunks.LONE_CHARS).

`extract.py --v6 ...` runs this too. Like every pipeline script it reads
DATABASE_URL and writes to production, so it is run on purpose, one run at a
time. Only --dry-run and --status are read-only.

What runs is exactly the benchmarked setup: prompt_v6 (round 4, comment mode
979dcd6b9267, post mode 436d834d7edd) and anthropic_v6 (model, effort medium,
strict schema, cached system prompt, max_tokens 16k). What differs from the old
extractor (extract.py), on purpose:
  * every r/FoodNYC comment that is not [deleted]/[removed]/empty is a
    candidate, however short: "keens" and "+1" are real evidence. The old
    `length(body) > 15` cut is gone;
  * chain mentions are kept, with is_chain set, instead of deleted at write;
  * each r/FoodNYC post (title + body) is extracted too, in post mode, and its
    mentions name the thread instead of a comment;
  * mentions of excluded kinds (grocery, brand, venue, company, other) are
    stored with their kind, and live_mentions leaves them out;
  * the cursor is extraction_state, not comments.extracted_at, so the two
    extractors run side by side without either skipping the other's work.

Old mentions are never touched. v6 rows go in beside them with
schema_version 6, and the board keeps reading the old ones until
`--read v6` flips extraction_settings (see docs/handoffs/extraction-v6.md).

Spend: --max-usd is a hard cap for this invocation. Each request's worst case
(all input billed as a cache write, all 16k tokens out) is held before it is
sent; a batch holds the sum of its requests, and is sized to what remains.
Holds become actual cost as results come back, so the cap is on real spend
plus what is in flight. An attempt that may have been billed without an
answer (a timeout) is charged its worst case, and its retry must reserve
again or is not sent. Batches re-attached from an earlier run count against
this run's cap until collected.

That cap starts from nothing in every process, so three more checks stand
beside it, for runs nobody watches (extract_runner.py, on Railway):
  * --ceiling-usd / EXTRACT_CEILING_USD (the stricter wins) caps all v6
    spend ever: before every batch submission and every direct call, spend
    recorded in the database, plus the worst case of every batch still in
    flight there, plus this request's worst case, must fit under it. It is
    read from the database each time, so a restarted process sees what the
    last one left in flight. When nothing more fits, the run stops and
    exits 0, so a restart policy does not loop on it;
  * a tripwire after every collection: a batch (or, under a ceiling, a
    direct call) that cost more than was held for it, or recorded spend over
    the ceiling, stops all submission at once and exits TRIPPED (5);
  * a paid run refuses to start when the model has no price list, or any
    price in it is missing or zero (anthropic_v6.check_prices).

--redo-cut-before T (thread mode) first extracts again the comments thread
mode read with the old 1,500-character cut before T, replacing their
mentions, then goes on with the backlog under the same cap and ceiling.

One v6 run at a time: every run that writes takes a Postgres advisory lock
(try_lock), and the poller's pass skips while a manual run holds it.

A batch submission that times out or gets a 5xx may still have been
accepted, so it is never resubmitted: its 'pending-' row stays, the run
stops, and the next run adopts the one batch in the API's list that matches
it. If none matches once the row is over half an hour old and the list has
been read back past it, it made none, and its items are due again; anything
else stops for --resolve-pending. A batch the API answers 404 for is marked
lost, its items held back until --drop-batch.

An item that gets no usable answer (stop_reason max_tokens or refusal,
invalid JSON, a batch request that errored or expired) is retried once, then
parked with a coded extract_error until --retry-errors. A 4xx other than 429
stops the run without marking anything; so do rate limits or outages that
outlast the backoff.
"""

import argparse
import concurrent.futures
import contextlib
import datetime as dt
import os
import sys
import threading
import time
import uuid

import psycopg2
import psycopg2.extensions
from psycopg2.extras import Json, execute_values

import anthropic_v6 as AV
import db
import extract
import prompt_v6
import subreddits
import thread_chunks as T

VERSION = "v6"
KINDS = ("comment", "post")
BATCH_SIZE = 2000        # requests per sub-batch; ~60MB of request at ~29KB each
MAX_INFLIGHT = 4         # sub-batches in flight at once (also bounded by the cap)
POLL_SECONDS = 60
WORKERS = 8
# An item gets one retry: the first failure queues it again, the second parks it.
MAX_ATTEMPTS = 2
# Items stored per transaction when a batch is collected: few enough that a
# refused row costs one chunk's retry item by item, many enough that a
# 2,000-item batch is stored in ten transactions of a few statements each.
WRITE_CHUNK = 200
GONE = ("", "[deleted]", "[removed]")


class SchemaMissing(SystemExit):
    pass


def schema_ready(conn):
    """True when extract_v6_schema.sql has been applied (schema.sql applies it on boot),
    thread mode's extract_chunks included: every batch collection and
    pending-batch settlement looks there, whichever mode submitted it. Its
    `alone` column is checked too, since a table made before it lacks it
    until the file's guarded ALTER has run, and so are the comparison columns
    on mentions, which every insert names."""
    with conn.cursor() as cur:
        cur.execute("""select to_regclass('extraction_state') is not null
                          and to_regclass('extract_batches') is not null
                          and to_regclass('extract_chunks') is not null
                          and exists (select 1 from information_schema.columns
                                      where table_name = 'mentions' and column_name = 'schema_version'
                                        and table_schema = current_schema())
                          and exists (select 1 from information_schema.columns
                                      where table_name = 'mentions' and column_name = 'worse_than'
                                        and table_schema = current_schema())
                          and exists (select 1 from information_schema.columns
                                      where table_name = 'extract_chunks' and column_name = 'alone'
                                        and table_schema = current_schema())""")
        ok = cur.fetchone()[0]
    conn.commit()
    return ok


# One v6 run at a time, across processes: the poller's pass and a manual
# backfill would otherwise both pick the same due items and pay for them
# twice. A session-level advisory lock, so it survives the commits a run
# makes and goes away by itself if the process or its connection dies.
LOCK_KEY = 0x6E796336_7636            # "nyc6" "v6"


def try_lock(conn):
    with conn.cursor() as cur:
        cur.execute("select pg_try_advisory_lock(%s)", (LOCK_KEY,))
        ok = cur.fetchone()[0]
    conn.commit()
    return ok


def unlock(conn):
    # A dropped connection has already let go of the lock (it is session-level),
    # and rollback() on it would raise InterfaceError over whatever stopped the run.
    if conn.closed:
        return
    conn.rollback()           # a failed statement may have left the transaction aborted
    with conn.cursor() as cur:
        cur.execute("select pg_advisory_unlock(%s)", (LOCK_KEY,))
    conn.commit()


# Railway's TCP proxy drops a connection that has carried no queries for
# about seven minutes. TCP keepalives (db.connect) do not stop it, evidently
# because the proxy answers the probes itself. A run waits on the API for as
# long as a batch takes, and its connection holds the lock above, so it sends
# a query at least this often while it waits.
KEEPALIVE_SECONDS = 60

# One ping at a time. A ping reads the transaction's status, queries, and
# rolls back if it began the transaction, and those three must not be mixed
# with another thread's (_kept_alive pings from a second one).
_PING = threading.Lock()


def keep_alive(conn):
    """Send `select 1` so a connection waiting on the API is not idle.

    It runs in a transaction of its own, ended at once, so nothing is held
    open across the wait (an open transaction holds back vacuum). Inside a
    caller's transaction it joins it and leaves it to the caller; in a failed
    one it does nothing, as the query would only fail. No reconnect when the
    connection is dead: a new one would not hold the lock, so the error ends
    the run, and the next run picks up where it stopped."""
    with _PING:
        status = conn.get_transaction_status()
        if status == psycopg2.extensions.TRANSACTION_STATUS_INERROR:
            return
        with conn.cursor() as cur:
            cur.execute("select 1")
        if status == psycopg2.extensions.TRANSACTION_STATUS_IDLE:
            conn.rollback()


class Pulse:
    """beat() pings conn once KEEPALIVE_SECONDS have passed since the last
    ping, however the time went by. A direct run calls it every time its
    wait for answers returns. Pinging only when a whole wait returned no
    answer was not enough: answers that write nothing (a request the cap or
    a stop left unsent, one that failed) can keep arriving inside each wait
    for longer than the proxy allows, and no query went out.

    It counts from its own last ping, not from the connection's last query,
    which it cannot see: at worst that is one `select 1` a minute beside a
    run that is also writing."""

    def __init__(self, conn):
        self.conn = conn
        self.at = time.monotonic()

    def beat(self):
        if time.monotonic() - self.at >= KEEPALIVE_SECONDS:
            keep_alive(self.conn)
            self.at = time.monotonic()


@contextlib.contextmanager
def _kept_alive(conn):
    """Ping conn every KEEPALIVE_SECONDS from a second thread while this one
    is inside a single long API call: a batch's upload, or the download of
    its results, either of which can outlast the proxy's patience and has no
    wait in it to hang a ping on.

    A second thread is safe only because of what the calling thread does
    meanwhile, which is nothing on the connection but pings of its own (the
    backoff sleeps of a retried read), and keep_alive takes them one at a
    time. psycopg2 lets threads share a connection but not a transaction, so
    a ping here beside a statement of the caller's could roll that
    statement's transaction back: nothing that writes may go inside the
    block. The thread is joined on the way out, so no ping is in flight when
    the caller's next statement runs.

    A ping that fails ends the thread quietly. The connection is gone, and
    the caller's next statement says so on the caller's thread, where the
    error ends the run as it always did."""
    done = threading.Event()

    def beat():
        while not done.wait(KEEPALIVE_SECONDS):
            try:
                keep_alive(conn)
            except Exception:
                return
    thread = threading.Thread(target=beat, name="extract-keepalive", daemon=True)
    thread.start()
    try:
        yield
    finally:
        done.set()
        thread.join()


def _keeping_alive(conn, sleep):
    """`sleep`, with keep_alive(conn) before it and every KEEPALIVE_SECONDS of it.
    A batch run hands this to every wait: the poll between status checks, and
    the backoffs while a batch read is retried."""
    def wait(seconds):
        keep_alive(conn)
        while seconds > KEEPALIVE_SECONDS:
            sleep(KEEPALIVE_SECONDS)
            keep_alive(conn)
            seconds -= KEEPALIVE_SECONDS
        sleep(seconds)
    return wait


def require_schema(conn):
    if not schema_ready(conn):
        raise SchemaMissing("v6 tables are missing: apply extract_v6_schema.sql first (thread mode added "
                            "extract_chunks, so a database migrated before it needs the file once more)")


# ---------------------------------------------------------------- spend
class Tripped(Exception):
    """A spend tripwire fired: a batch or a call cost more than was held for
    it, or recorded spend passed the ceiling. The run stops submitting at
    once; main() exits TRIPPED, which the Railway runner does not restart."""


# main()'s exit status when a tripwire fired. extract_runner.py exits 0 on it,
# so a restart-on-failure policy does not start the run again.
TRIPPED = 5
# Rounding slack when an actual cost is compared with what was held for it:
# hold_usd is stored to six decimal places.
TRIP_EPS = 1e-6


class Budget:
    """A hard cap on one run's spend, and the gate every submission passes. Thread-safe.

    reserve() holds a direct request's worst case before it is sent; settle()
    swaps it for the real cost. hold() does the same for a whole batch, keyed
    by its id, so a re-attached batch is counted until it is collected;
    admit() is what a new batch asks first.

    With a Ceiling, every reserve(), admit() and remaining() also asks it
    for the room left under the cumulative ceiling, which counts what is
    recorded in the database and every batch still in flight there, so a
    restarted process cannot spend past it. refused_by is which limit,
    "cap" or "ceiling", last refused a request (None while none has); room
    comes back as batches in flight are collected, so whether the ceiling is
    what ended a run is asked afresh at the end (ceiling_binds). trip()
    stops everything: nothing is reserved, held or admitted after it.
    """

    def __init__(self, max_usd, ceiling=None):
        self.max = float(max_usd)
        self.spent = 0.0
        self.reserved = 0.0
        self.held = {}
        self.ceiling = ceiling
        self.refused_by = None
        self.tripped = None
        self._lock = threading.Lock()

    def _room(self):
        """(room left, the ceiling's room or None); the caller holds the lock."""
        room = self.max - self.spent - self.reserved - sum(self.held.values())
        if self.ceiling is None:
            return room, None
        top = self.ceiling.room(self.spent + sum(self.held.values()), self.reserved)
        return min(room, top), top

    def _fits(self, amount):
        """Whether amount fits under the cap and the ceiling; the caller holds the lock."""
        if self.tripped:
            return False
        room, top = self._room()
        if amount <= room:
            return True
        self.refused_by = "ceiling" if top is not None and amount > top else "cap"
        return False

    def remaining(self):
        with self._lock:
            return 0.0 if self.tripped else self._room()[0]

    def nothing_fitted(self):
        """The batch loop had work and none of it fitted what remaining()
        offered: note which limit set that room, as _fits does for a request."""
        with self._lock:
            room, top = self._room()
            self.refused_by = "ceiling" if top is not None and top <= room else "cap"

    def ceiling_binds(self):
        """Whether, now, the ceiling leaves less room than this run's cap: then
        it is the ceiling that stops more work, and a restart could do no more."""
        with self._lock:
            room, top = self._room()
            return top is not None and top <= room

    def reserve(self, amount):
        with self._lock:
            if not self._fits(amount):
                return False
            self.reserved += amount
            return True

    def admit(self, amount):
        """Whether a new batch whose worst case is amount may be submitted now."""
        with self._lock:
            return self._fits(amount)

    def settle(self, reserved, actual):
        with self._lock:
            self.reserved -= reserved
            self.spent += actual

    def charge(self, amount):
        """Spend with no reservation behind it: an attempt that may have been billed unseen."""
        with self._lock:
            self.spent += amount

    def trip(self, why):
        with self._lock:
            self.tripped = self.tripped or why

    def hold(self, key, amount, force=False):
        with self._lock:
            if not force and not self._fits(amount):
                return False
            self.held[key] = self.held.get(key, 0.0) + amount
            return True

    def rename(self, old, new):
        with self._lock:
            self.held[new] = self.held.pop(old)

    def release(self, key, actual):
        with self._lock:
            self.held.pop(key, None)
            self.spent += actual


CEILING_ENV = "EXTRACT_CEILING_USD"


def spend_on_record(cur):
    """(v6 spend recorded in the database, worst case of the v6 batches still in flight).

    Recorded, leaning high where the ledger cannot tell:
      * every item's cost_usd in extraction_state, every prompt hash;
      * the cost of thread-mode chunks that failed, which is kept on the
        chunk only (its items' rows are not touched);
      * the whole hold of every lost batch: the API no longer knows it
        (expired past retention, say), so it may have run and billed with
        nothing stored. It stays counted after --drop-batch, when its items
        are bought again, so a lost batch can be counted twice;
      * what a collected thread-mode batch cost beyond the chunks it stored
        (answers for chunks no longer attached to it), from extract_batches.
    In flight is the hold of every batch not yet collected: submitted, or
    pending with an unknown outcome. Not seen: an attempt that timed out and
    may have been billed (the run's own Budget charges those), and answers a
    comment-mode batch returned for items no longer attached to it (nothing
    ties a comment-mode item's cost to its batch)."""
    cur.execute("""select to_regclass('extraction_spend') is not null""")
    kept = cur.fetchone()[0]
    if kept:
        cur.execute("select sum(usd) from extraction_spend where version = %s having bool_or(whole)", (VERSION,))
        kept = cur.fetchone()
    items = (kept[0] if kept else None)
    if items is None:         # not counted yet (keep_spend): the slow way
        cur.execute("select coalesce(sum(cost_usd), 0) from extraction_state where version = %s", (VERSION,))
        items = cur.fetchone()[0]
    cur.execute("""select %(items)s::numeric
                        + (select coalesce(sum(cost_usd), 0) from extract_chunks
                           where version = %(v)s and status = 'failed')
                        + (select coalesce(sum(hold_usd), 0) from extract_batches
                           where version = %(v)s and status = 'lost')
                        + (select coalesce(sum(greatest(b.cost_usd - coalesce(
                                    (select sum(k.cost_usd) from extract_chunks k
                                     where k.batch_id = b.id and k.status in ('done', 'failed')), 0), 0)), 0)
                           from extract_batches b
                           where b.version = %(v)s and b.status = 'collected' and b.cost_usd is not null
                             and exists (select 1 from extract_chunks k where k.batch_id = b.id)),
                          (select coalesce(sum(hold_usd), 0) from extract_batches
                           where version = %(v)s and status in ('pending', 'submitted'))""", {"v": VERSION, "items": items})
    recorded, inflight = cur.fetchone()
    return float(recorded), float(inflight)


def keep_spend(conn):
    """Make the running total of extraction_spend whole, or fold its rows into
    one. The first time adds up extraction_state once, without a lock: one
    statement sees one moment, in which the sum of all items less what the
    triggers have noted is exactly what came before them."""
    with conn.cursor() as cur:
        cur.execute("select to_regclass('extraction_spend') is not null")
        if cur.fetchone()[0]:
            # Against another process doing the same; readers and writers go on.
            cur.execute("lock table extraction_spend in share update exclusive mode")
            cur.execute("select count(*), coalesce(bool_or(whole), false) from extraction_spend where version = %s",
                        (VERSION,))
            rows, whole = cur.fetchone()
            if not whole:
                cur.execute("""insert into extraction_spend (version, usd, whole)
                               select %(v)s, (select coalesce(sum(cost_usd), 0) from extraction_state where version = %(v)s)
                                           - (select coalesce(sum(usd), 0) from extraction_spend where version = %(v)s), true""",
                            {"v": VERSION})
            elif rows > 100:
                cur.execute("""with gone as (delete from extraction_spend where version = %(v)s returning usd)
                               insert into extraction_spend (version, usd, whole)
                               select %(v)s, sum(usd), true from gone""", {"v": VERSION})
    conn.commit()


class Ceiling:
    """A cap on all v6 spend ever, which survives restarts: --ceiling-usd or
    EXTRACT_CEILING_USD (the stricter when both are set).

    The per-run Budget starts from nothing in every process, and Railway
    restarts a failed one, so on its own it caps a run, not a deploy. This
    reads the database on its own read-only connection each time it is
    asked (so a worker thread can ask, and the run's own transactions are
    never touched), and counts what a restarted process inherits: every cost
    recorded and every batch an earlier process left in flight.

    room() takes the larger of two views of what is used, plus this run's
    direct requests on the wire: the database's (recorded now, plus holds in
    flight), and this run's (recorded when it began, plus what its Budget
    has spent or holds). The second covers what the database cannot see yet:
    an answer settled on a worker thread but not stored, or a timeout charged
    its worst case.

    --reset-hash deletes items' cost with their rows, so it loosens the
    ceiling by what they cost; lower the ceiling to match after a reset.

    allowance() is what recorded spend may reach before the tripwire fires:
    the ceiling, or, when a run starts with recorded spend plus batches in
    flight already past it (a restart that only collects), that sum, since
    collecting those batches can record up to their holds and no more.

    spend is the ledger it reads, spend_on_record unless given: summarize.py
    caps the summaries' own spend with this same class and its own ledger."""

    def __init__(self, limit, connect, spend=None):
        self.limit = float(limit)
        self._connect = connect
        self._spend = spend or spend_on_record
        self._conn = None
        self._lock = threading.Lock()
        self.start, self.start_inflight = self.read()

    def read(self):
        """(recorded, in flight), from the database now."""
        with self._lock:
            if self._conn is None or self._conn.closed:
                self._conn = self._connect()
                self._conn.set_session(readonly=True, autocommit=True)
            with self._conn.cursor() as cur:
                return self._spend(cur)

    def room(self, run_spent_held=0.0, run_reserved=0.0):
        recorded, inflight = self.read()
        return self.limit - max(recorded + inflight, self.start + run_spent_held) - run_reserved

    def allowance(self):
        return max(self.limit, self.start + self.start_inflight)

    def close(self):
        if self._conn is not None and not self._conn.closed:
            self._conn.close()


def ceiling_limit(flag, env=None):
    """The ceiling in force: --ceiling-usd, EXTRACT_CEILING_USD, or the
    stricter of the two when both are set; None when neither is. A value
    that is not a positive number refuses the run rather than being ignored."""
    env = os.environ.get(CEILING_ENV) if env is None else env
    vals = []
    for name, v in (("--ceiling-usd", flag), (CEILING_ENV, env)):
        if v is None or (isinstance(v, str) and not v.strip()):
            continue
        try:
            x = float(v)
        except ValueError:
            raise SystemExit(f"{name} must be a number of dollars, not {v!r}")
        if not x > 0 or x != x or x == float("inf"):
            raise SystemExit(f"{name} must be above zero, not {v!r}")
        vals.append(x)
    return min(vals) if vals else None


def _trip(budget, why, log):
    budget.trip(why)
    log(f"\n!!!!!!!! SPEND TRIPWIRE: {why}. Nothing more is submitted; this run stops and must not be "
        "restarted until a person has looked. !!!!!!!!\n")
    raise Tripped(why)


def _check_ceiling(budget, log, what="v6"):
    """The tripwire's second half: recorded spend past what the ceiling
    allows (Ceiling.allowance) means something spent that the gates did not
    count, so the run stops. A run that began over the ceiling with batches
    to collect is not that: collecting them records what was already held,
    and the run ends as the ceiling reached, not tripped. what names the
    ledger in the message (summarize.py passes "summary")."""
    if budget.ceiling is None:
        return
    recorded, _ = budget.ceiling.read()
    allowed = budget.ceiling.allowance()
    if recorded > allowed + TRIP_EPS:
        _trip(budget, f"recorded {what} spend ${recorded:.4f} is over the ${allowed:.2f} the ceiling "
                      f"${budget.ceiling.limit:.2f} allows", log)


class Stats:
    def __init__(self):
        self.done = self.mentions = self.failed = self.parked = self.refused = 0
        # Thread mode: chunks answered, chunks that failed (split or sent on
        # alone), mentions dropped for an id naming no item, threads not reached.
        self.chunks = self.chunk_failures = self.bad_ids = self.threads_left = 0
        self.threads_open = set()      # threads with chunks built in this run and not sent
        # Comments of queued chunks that number the post, held back by
        # --scope comments: owed, but only a run that takes posts can send
        # them, so they are not "not sent (cap)" and get their own advice.
        self.held_scope, self.held_scope_threads = 0, set()
        self.tokens = {"input_tokens": 0, "cache_creation_input_tokens": 0,
                       "cache_read_input_tokens": 0, "output_tokens": 0}
        self.cost = 0.0

    def add_usage(self, usage, cost):
        for k in self.tokens:
            self.tokens[k] += (usage or {}).get(k) or 0
        self.cost += cost

    def line(self):
        t = self.tokens
        per = f", ${self.cost / self.done * 1000:.2f} per 1,000 items" if self.done else ""
        chunks = (f"{self.chunks:,} chunk(s) answered, {self.chunk_failures:,} failed and retried smaller, "
                  f"{self.bad_ids:,} mention(s) dropped for a bad id | ") if self.chunks or self.chunk_failures else ""
        held = f", {self.held_scope:,} held for a run that takes posts" if self.held_scope else ""
        return (f"{chunks}{self.done:,} extracted, {self.mentions:,} mentions, {self.failed:,} failed "
                f"({self.parked:,} parked), {self.refused:,} not sent (cap){held} | tokens in {t['input_tokens']:,} "
                f"+ cache write {t['cache_creation_input_tokens']:,} + cache read "
                f"{t['cache_read_input_tokens']:,}, out {t['output_tokens']:,} | ${self.cost:.4f}{per}")


# ---------------------------------------------------------------- candidates
def queued(alias):
    """The SQL test that an item's cursor row (joined as `alias`, possibly
    absent) leaves it due: no row, or a row not done, not parked and not in a
    batch."""
    a = alias
    return (f"({a}.item_id is null or ({a}.extracted_at is null and {a}.extract_error is null "
            f"and {a}.batch_id is null))")


QUEUED = queued("s")


def candidate_ids(conn, kind, limit=None, since=None, ids=None, max_chars=None, seen_since=None,
                  subs=None):
    """Item ids still due under v6, in processing order.

    Items of `subs` (r/FoodNYC, subreddits.HOME, unless given): each is
    sent its own subreddit's prompt (render_items), and only r/FoodNYC's is
    the benchmarked one. A comment is due unless it is [deleted]/[removed]/blank, however short.
    Comments come thread by thread, so an interrupted run
    leaves whole threads finished; posts oldest first.

    `since` is on created_utc (when it was written), `seen_since` on
    first_seen_at (when this database got it). The poller uses the second:
    a comment can arrive days after it was written (a backfill, a thread
    re-read, ~280 a week), and a window on created_utc never sees it.
    """
    p = {"subs": list(subs) if subs else [subreddits.HOME], "v": VERSION, "since": since,
         "ids": list(ids) if ids else None, "max_chars": max_chars, "limit": limit, "seen": seen_since}
    if kind == "comment":
        sql = f"""
            select c.id from comments c
            left join extraction_state s on s.item_id = c.id and s.version = %(v)s
            where c.subreddit = any(%(subs)s)
              and btrim(c.body) not in ('', '[deleted]', '[removed]')
              and {QUEUED}
              and (%(since)s::timestamptz is null or c.created_utc >= %(since)s::timestamptz)
              -- first_seen_at is NOT NULL (default now() on insert), so it needs no
              -- coalesce with created_utc, and comments_first_seen_idx can serve it.
              and (%(seen)s::timestamptz is null or c.first_seen_at >= %(seen)s::timestamptz)
              and (%(ids)s::text[] is null or c.id = any(%(ids)s::text[]))
              and (%(max_chars)s::int is null or length(btrim(c.body)) <= %(max_chars)s::int)
            order by c.thread_id, c.created_utc, c.id
            limit %(limit)s"""
    else:
        sql = f"""
            select t.id from threads t
            left join extraction_state s on s.item_id = t.id and s.version = %(v)s
            where t.subreddit = any(%(subs)s)
              and {QUEUED}
              and (%(since)s::timestamptz is null or t.created_utc >= %(since)s::timestamptz)
              and (%(seen)s::timestamptz is null or t.first_seen_at >= %(seen)s::timestamptz)
              and (%(ids)s::text[] is null or t.id = any(%(ids)s::text[]))
            order by t.created_utc, t.id
            limit %(limit)s"""
    with conn.cursor() as cur:
        cur.execute(sql, p)
        out = [r[0] for r in cur.fetchall()]
    conn.commit()
    return out


def late_backlog(conn, seen_since, written_before, subs=None):
    """How many due items of `subs` (r/FoodNYC unless given) reached the database since seen_since but
    were written before written_before: the late arrivals the poller leaves
    for a batch catch-up rather than buy at the direct price."""
    with conn.cursor() as cur:
        cur.execute(f"""
            select (select count(*) from comments c
                    left join extraction_state s on s.item_id = c.id and s.version = %(v)s
                    where c.subreddit = any(%(subs)s) and btrim(c.body) not in ('', '[deleted]', '[removed]')
                      and {QUEUED} and c.first_seen_at >= %(seen)s and c.created_utc < %(before)s)
                 + (select count(*) from threads t
                    left join extraction_state s on s.item_id = t.id and s.version = %(v)s
                    where t.subreddit = any(%(subs)s)
                      and {QUEUED} and t.first_seen_at >= %(seen)s and t.created_utc < %(before)s)""",
                    {"v": VERSION, "subs": list(subs) if subs else [subreddits.HOME], "seen": seen_since,
                     "before": written_before})
        n = cur.fetchone()[0]
    conn.commit()
    return n


class Item:
    """One comment- or post-mode request. Thread mode's ChunkJob has the same
    shape (id, worst, params, stream, state_rows), so the direct and batch
    machinery below sends either."""
    __slots__ = ("kind", "id", "system", "user", "prompt_hash", "attempts", "thread_id")
    stream = False            # a 16k answer fits in a plain request's timeout

    def __init__(self, kind, item_id, system, user, prompt_hash, thread_id=None):
        self.kind, self.id, self.system, self.user, self.prompt_hash = kind, item_id, system, user, prompt_hash
        self.attempts = 0
        self.thread_id = thread_id      # from the rows render_items read; thread mode counts by it

    def worst(self, batch):
        return AV.worst_case(self.system, self.user, batch)

    def params(self):
        return AV.params(self.system, self.user)

    def state_rows(self):
        """(item id, kind, prompt hash) of every extraction_state row a batch carrying this request holds."""
        return [(self.id, self.kind, self.prompt_hash)]


def render_items(conn, kind, ids):
    """Items for these ids, in the given order, drawn exactly as benchmarked,
    each under the prompt of its own subreddit's city."""
    rows = (prompt_v6.fetch_comment_rows if kind == "comment" else prompt_v6.fetch_post_rows)(conn, ids)
    subs = prompt_v6.subreddits_of(conn, kind, rows)
    conn.commit()
    out = []
    for i in ids:
        if i in rows:
            system, user, ph = prompt_v6.render(kind, rows[i], subs.get(i) or subreddits.HOME)
            out.append(Item(kind, i, system, user, ph, rows[i]["thread_id"] if kind == "comment" else i))
    return out


def render_pairs(conn, pairs):
    """Items for [(kind, id)] of either kind, in the given order; ids no longer in the database are left out."""
    items = []
    for kind in KINDS:
        ids_k = [i for k, i in pairs if k == kind]
        items += render_items(conn, kind, ids_k) if ids_k else []
    order = {i: n for n, (_, i) in enumerate(pairs)}
    items.sort(key=lambda it: order[it.id])
    return items


def _fit(requests, room):
    """The longest head of `requests` whose worst cases, at batch prices, fit in `room`."""
    out, held = [], 0.0
    for r in requests:
        w = r.worst(batch=True)
        if held + w > room:
            break
        out.append(r)
        held += w
    return out


# ---------------------------------------------------------------- writer
LEVELS = prompt_v6.LEVEL_INT


def _level(v):
    return LEVELS.get(v) if isinstance(v, str) else None


def _names(m, field):
    """A comparison list as stored: the names, blanks dropped. None (SQL null)
    when the prompt never asked, as comment and post mode do not, so "not
    asked" is never read as "compared with nothing"."""
    v = m.get(field)
    return Json([x.strip() for x in v if isinstance(x, str) and x.strip()]) if isinstance(v, list) else None


def mention_row(item, m):
    """One v6 mention as a mentions row: v6 columns, plus the legacy columns
    filled by the benchmark's adapter so scoring.sql reads it unchanged.
    None when it names nothing a key can be made of."""
    name = (m.get("name") or "").strip() if isinstance(m.get("name"), str) else ""
    key = extract.normalize_entity(name)
    if not name or not key:
        return None
    legacy = prompt_v6.adapter.to_legacy(m)
    asp = m.get("aspects") if isinstance(m.get("aspects"), dict) else {}
    dishes = [d for d in (m.get("dishes") or []) if isinstance(d, dict) and d.get("dish")]
    return {
        "comment_id": item.id if item.kind == "comment" else None,
        "thread_id": item.id if item.kind == "post" else None,
        "restaurant_raw": name,
        "entity_key": key,
        "neighborhood_hint": legacy["neighborhood_hint"],
        "dishes": Json(legacy["dishes"]),
        "descriptors": Json(legacy["descriptors"]),
        # Pinned to the five legacy keys and clamped, like db.insert_mentions.
        "aspects": Json({k: db._score(legacy["aspects"].get(k)) for k in db.ASPECTS}),
        "expensiveness": db._score(legacy["expensiveness"]),
        "is_firsthand": legacy["is_firsthand"],
        "is_negated": legacy["is_negated"],
        "model_version": prompt_v6.MODEL,
        "prompt_hash": item.prompt_hash,
        "schema_version": prompt_v6.SCHEMA_VERSION,
        "raw": Json(m),
        "kind": m.get("kind"),
        "named_in": m.get("named_in"),
        "experience": m.get("experience"),
        "opinion": m.get("opinion"),
        "overall_level": _level(m.get("overall")),
        "taste_level": _level(asp.get("taste")),
        "value_level": _level(asp.get("value")),
        "service_level": _level(asp.get("service")),
        "atmosphere_level": _level(asp.get("atmosphere")),
        "wait_level": _level(asp.get("wait")),
        "avoid": bool(m.get("avoid")),
        "dish_opinions": Json([{"dish": d["dish"], "level": _level(d.get("level")),
                                "avoid": bool(d.get("avoid"))} for d in dishes]),
        "notes": Json([n for n in (m.get("notes") or []) if isinstance(n, dict)]),
        "tags": Json([str(t) for t in (m.get("tags") or [])]),
        "better_than": _names(m, "better_than"),
        "worse_than": _names(m, "worse_than"),
        "price_level": prompt_v6.PRICE_INT.get(m.get("price")),
        "timeframe": m.get("timeframe"),
        "trend": m.get("trend"),
        "status": m.get("status"),
        "is_chain": extract.is_chain(key),
    }


COLUMNS = ("comment_id", "thread_id", "restaurant_raw", "entity_key", "neighborhood_hint", "dishes",
           "descriptors", "aspects", "expensiveness", "is_firsthand", "is_negated", "model_version",
           "prompt_hash", "schema_version", "raw", "kind", "named_in", "experience", "opinion",
           "overall_level", "taste_level", "value_level", "service_level", "atmosphere_level",
           "wait_level", "avoid", "dish_opinions", "notes", "tags", "price_level", "timeframe",
           "trend", "status", "is_chain", "better_than", "worse_than")
_INSERT = (f"insert into mentions ({', '.join(COLUMNS)}) values %s "
           # Must match mentions_unique_idx / mentions_post_unique_idx exactly.
           "on conflict {target} do nothing returning id")
_TARGET = {"comment": "(comment_id, entity_key, prompt_hash)",
           "post": "(thread_id, entity_key, prompt_hash) where comment_id is null"}

# The state rows of many items in one statement. Every column is set from the
# values, so a row reads the same whether it was inserted or updated; the
# previous attempts and cost are read first and added to in Python, as before.
_STATE_DONE = """
    insert into extraction_state (item_id, version, kind, prompt_hash, model, batch_id, attempts,
                                  extracted_at, extract_error, output, usage, cost_usd)
    values %s
    on conflict (item_id, version) do update set
      prompt_hash = excluded.prompt_hash, model = excluded.model, batch_id = null,
      attempts = excluded.attempts, extracted_at = excluded.extracted_at, extract_error = null,
      output = excluded.output, usage = excluded.usage, cost_usd = excluded.cost_usd, updated_at = now()"""
# A failure leaves `output` as it was.
_STATE_FAILED = """
    insert into extraction_state (item_id, version, kind, prompt_hash, model, batch_id, attempts,
                                  extracted_at, extract_error, usage, cost_usd)
    values %s
    on conflict (item_id, version) do update set
      prompt_hash = excluded.prompt_hash, model = excluded.model, batch_id = null,
      attempts = excluded.attempts, extracted_at = null, extract_error = excluded.extract_error,
      usage = excluded.usage, cost_usd = excluded.cost_usd, updated_at = now()"""


class Done:
    """An answer to store: the item, the parsed output, what it cost. replace
    is set for an item extracted again (a redo): its earlier mention rows of
    that prompt, under any hash the prompt has had
    (prompt_v6.same_prompt_hashes), are deleted as the new ones go in."""
    __slots__ = ("item", "output", "usage", "cost", "replace")

    def __init__(self, item, output, usage, cost, replace=False):
        self.item, self.output, self.usage, self.cost, self.replace = item, output, usage, cost, replace


class Failed:
    """An item that got no usable answer, and why."""
    __slots__ = ("item", "code", "usage", "cost")

    def __init__(self, item, code, usage=None, cost=0.0):
        self.item, self.code, self.usage, self.cost = item, code, usage, cost


def write(conn, entries, before=None):
    """Store many items' outcomes in one transaction, in a handful of
    statements whatever their number: one select for the previous attempts,
    one insert of mention rows per kind, one upsert of state rows per outcome.

    From a laptop each statement is a ~325 ms round trip to production, so a
    statement per item or per mention made a 2,000-item batch take close to
    an hour to store; in chunks of WRITE_CHUNK this takes about twenty
    seconds. Returns (mention rows written, ids of the items that are now
    parked). Raises if the database refuses any row, and then nothing of the
    call is kept (the caller rolls back).

    Two mentions of one place in an item (the model spelling it two ways)
    share an entity_key and are one row, as in the old writer; the second is
    still in extraction_state.output with everything else the model said.

    before(cur), when given, runs first in the same transaction: thread mode
    records its chunks' answers there, so a chunk and its items commit
    together.
    """
    if not entries and before is None:
        return 0, set()
    now = dt.datetime.now(dt.timezone.utc)
    by_kind = {}
    for e in entries:
        if isinstance(e, Done):
            # Unique on the conflict target within one statement: Postgres
            # refuses an INSERT ... ON CONFLICT that would touch a row twice.
            rows = by_kind.setdefault(e.item.kind, {})
            for r in (mention_row(e.item, m) for m in e.output["mentions"]):
                if r:
                    rows.setdefault((r["comment_id"] or r["thread_id"], r["entity_key"]), r)
    n, parked = 0, set()
    redone = [e.item for e in entries if isinstance(e, Done) and e.replace]
    with conn.cursor() as cur:
        if before is not None:
            before(cur)
        # A redo replaces the item's rows of its prompt: the places the new
        # answer names again are inserted afresh below, and the ones it no
        # longer names are gone, in the same transaction as its new state row.
        # The rows it replaces can be under the prompt's earlier hash, so the
        # delete names every hash the prompt has had, and no other prompt's.
        for ph in sorted({it.prompt_hash for it in redone}):
            cids = [it.id for it in redone if it.prompt_hash == ph and it.kind == "comment"]
            tids = [it.id for it in redone if it.prompt_hash == ph and it.kind == "post"]
            hashes = prompt_v6.same_prompt_hashes(ph)
            if cids:
                cur.execute("delete from mentions where schema_version = %s and prompt_hash = any(%s) "
                            "and comment_id = any(%s)", (prompt_v6.SCHEMA_VERSION, hashes, cids))
            if tids:
                cur.execute("delete from mentions where schema_version = %s and prompt_hash = any(%s) "
                            "and comment_id is null and thread_id = any(%s)",
                            (prompt_v6.SCHEMA_VERSION, hashes, tids))
        cur.execute("select item_id, attempts, coalesce(cost_usd, 0) from extraction_state "
                    "where version = %s and item_id = any(%s)", (VERSION, [e.item.id for e in entries]))
        prev = {r[0]: (r[1], float(r[2])) for r in cur.fetchall()}
        for kind, rows in by_kind.items():
            if rows:
                got = execute_values(cur, _INSERT.format(target=_TARGET[kind]),
                                     [[r[c] for c in COLUMNS] for r in rows.values()],
                                     page_size=len(rows), fetch=True)
                n += len(got)
        done, failed = [], []
        for e in entries:
            it = e.item
            attempts, cost = prev.get(it.id, (0, 0.0))
            attempts += 1
            if isinstance(e, Done):
                done.append((it.id, VERSION, it.kind, it.prompt_hash, prompt_v6.MODEL, None, attempts, now,
                             None, Json(e.output), Json(e.usage), cost + e.cost))
            else:
                park = attempts >= MAX_ATTEMPTS
                if park:
                    parked.add(it.id)
                failed.append((it.id, VERSION, it.kind, it.prompt_hash, prompt_v6.MODEL, None, attempts, None,
                               str(e.code)[:500] if park else None, Json(e.usage) if e.usage else None,
                               cost + e.cost))
        for sql, vals in ((_STATE_DONE, done), (_STATE_FAILED, failed)):
            if vals:
                execute_values(cur, sql, vals, page_size=len(vals))
    conn.commit()
    return n, parked


def store(conn, item, output, usage, cost, batch_id=None):
    """Write one item's mentions and mark it done, in one transaction.
    Returns the number of mention rows written."""
    return write(conn, [Done(item, output, usage, cost)])[0]


def record_failure(conn, item, code, usage=None, cost=0.0, batch_id=None):
    """The item got no usable answer. The first time it is queued again; the
    second it is parked with extract_error until --retry-errors. Returns True
    when parked."""
    return item.id in write(conn, [Failed(item, code, usage, cost)])[1]


def _outcome(item, message, cost, stats):
    """One answer as a Done or a Failed (an ItemError: cut off, refused, not JSON)."""
    usage = AV.usage_of(message)
    stats.add_usage(usage, cost)
    try:
        return Done(item, AV.parse(message), usage, cost)
    except AV.ItemError as e:
        return Failed(item, str(e), usage, cost)


def _write_counted(conn, entries, stats, log=print):
    """write() the entries and count them. Returns the ids now parked.

    If the database refuses a row (a check constraint, say), the whole chunk
    rolls back and is written again one item at a time, so the refusal parks
    that item with the reason, and the run carries on."""
    try:
        n, parked = write(conn, entries)
    except Exception:
        conn.rollback()
        if len(entries) == 1:
            raise
        parked = set()
        for e in entries:
            parked |= (_write_counted(conn, [e], stats, log) if isinstance(e, Failed)
                       else _store_one(conn, e, stats, log))
        return parked
    _counted(stats, entries, n, parked)
    return parked


def _counted(stats, entries, n, parked):
    """Count stored entries: mention rows written, items done or failed, parked."""
    stats.mentions += n
    for e in entries:
        if isinstance(e, Done):
            stats.done += 1
        else:
            stats.failed += 1
    stats.parked += len(parked)


def _store_one(conn, e, stats, log):
    try:
        return _write_counted(conn, [e], stats, log)
    except Exception as err:
        conn.rollback()
        log(f"  {e.item.id}: store failed ({type(err).__name__}: {err})")
        if isinstance(e, Done) and e.replace:
            # A redo of a done item: its earlier extraction and mentions stay
            # exactly as they were, but for leaving the batch that carried the
            # redo. The failure is kept as a failed redo chunk of its own,
            # holding the item's share of the cost: the ceiling counts it
            # there, once, and redo_candidates counts it as a failed try.
            with conn.cursor() as cur:
                cur.execute("update extraction_state set batch_id = null where version = %s and item_id = %s",
                            (VERSION, e.item.id))
                cur.execute("""insert into extract_chunks (id, version, thread_id, prompt_hash, effort, members,
                                 status, error, cost_usd, finished_at)
                               select %(id)s, %(v)s, c.thread_id, %(ph)s,
                                      coalesce((select effort from extract_chunks where id = %(chunk)s), %(effort)s),
                                      array[c.id], 'failed', %(err)s, %(cost)s, now()
                               from comments c where c.id = %(item)s""",
                            {"id": new_chunk_id(redo=True), "v": VERSION, "ph": e.item.prompt_hash,
                             "chunk": (e.output or {}).get("chunk_id"), "effort": prompt_v6.THREAD_EFFORT,
                             "err": f"store_error: {type(err).__name__}: {err}"[:500], "cost": e.cost,
                             "item": e.item.id})
            conn.commit()
            stats.failed += 1
            log(f"  {e.item.id}: a redo, so its earlier extraction is kept")
            return set()
        return _write_counted(conn, [Failed(e.item, f"store_error: {type(err).__name__}: {err}",
                                            e.usage, e.cost)], stats, log)


def _handle(conn, item, message, cost, stats, batch_id=None, log=print):
    """Parse and store one answer, or record why it is not one."""
    e = _outcome(item, message, cost, stats)
    if isinstance(e, Failed):
        _write_counted(conn, [e], stats, log)
    else:
        _store_one(conn, e, stats, log)


# ---------------------------------------------------------------- direct
def run_direct(conn, cl, budget, kinds=KINDS, limit=None, since=None, ids=None, max_chars=None,
               workers=WORKERS, log=print, stats=None, seen_since=None, subs=None):
    """Extract due items with direct calls, `workers` at a time. Returns Stats.

    The network half runs on threads and touches no database; every write is
    on this thread, because psycopg2 connections are not thread-safe. A
    FatalAPIError or TransientAPIError stops the pass after the answers
    already received are stored; items not sent stay due. When the cap stops
    it, stats.refused counts every due item that was not sent.
    """
    stats = stats or Stats()
    stop, capped = threading.Event(), threading.Event()
    lists, left = [], limit
    for kind in kinds:
        if left is not None and left <= 0:
            break
        todo = candidate_ids(conn, kind, left, since, ids, max_chars if kind == "comment" else None,
                             seen_since, subs)
        lists.append((kind, todo))
        if left is not None:
            left -= len(todo)
    for n, (kind, todo) in enumerate(lists):
        for start in range(0, len(todo), PAGE):
            if stop.is_set():
                if capped.is_set():
                    stats.refused += len(todo) - start + sum(len(t) for _, t in lists[n + 1:])
                return stats
            items = render_items(conn, kind, todo[start:start + PAGE])
            _direct_page(conn, cl, budget, items, workers, stats, stop, capped, log)
    return stats


PAGE = 200


def _send_direct(cl, budget, requests, workers, stop, capped, log, answered, unsent, beat):
    """Send requests (items or chunks) `workers` at a time under the cap.

    The network half runs on threads and touches no database; answered(req,
    message, cost) and unsent(req, why) are called on this thread, in the
    order answers arrive, so every write stays on the caller's connection.
    why is "skipped" (the cap, or a stop) or the FatalAPIError or
    TransientAPIError that stopped the pass, which is raised once every
    answer already received has been handed over. beat() is called on this
    thread every time the wait for answers returns, with one or without, at
    least every KEEPALIVE_SECONDS, so the caller can keep its connection
    open while long streamed chunks or retries are out (Pulse.beat)."""
    def work(req):
        if stop.is_set():
            return req, "skipped", 0.0
        w = req.worst(batch=False)
        if not budget.reserve(w):
            capped.set()
            stop.set()
            return req, "skipped", 0.0
        held = [True]

        def again():
            # The attempt that just timed out may have been billed: charge it
            # its worst case, and hold a fresh worst case for the retry.
            budget.settle(w, w)
            held[0] = budget.reserve(w)
            return held[0]
        try:
            msg = AV.call(cl, req.params(), log=log, retry_ok=again, stream=req.stream)
        except AV.CapReached:
            capped.set()
            stop.set()
            return req, "skipped", 0.0
        except (AV.FatalAPIError, AV.TransientAPIError) as e:
            if held[0]:
                budget.settle(w, w if getattr(e, "maybe_billed", False) else 0.0)
            stop.set()
            return req, e, 0.0
        c = AV.cost(AV.usage_of(msg), batch=False)
        budget.settle(w, c)
        if c > w + TRIP_EPS:
            # The worst case is meant to be an upper bound; an answer past it
            # means the bound (or the price table) is wrong. Under a ceiling
            # (an unattended run) nothing more goes; without one (the poller,
            # a run someone watches) it is said loudly and the run goes on,
            # its cost already counted against the cap.
            why = f"{req.id} cost ${c:.6f}, over the ${w:.6f} held for it"
            if budget.ceiling is not None:
                budget.trip(why)
                stop.set()
            else:
                log(f"  !!!!!!!! WORST CASE EXCEEDED: {why}")
        return req, msg, c

    halt = None
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
    try:
        waiting = [pool.submit(work, r) for r in requests]
        while waiting:
            done, waiting = concurrent.futures.wait(waiting, timeout=KEEPALIVE_SECONDS,
                                                    return_when=concurrent.futures.FIRST_COMPLETED)
            beat()
            for fut in done:
                req, res, c = fut.result()
                if isinstance(res, (str, Exception)):
                    if isinstance(res, Exception):
                        halt = halt or res
                    unsent(req, res)
                else:
                    answered(req, res, c)
    except BaseException:
        # Ctrl-C, or a bug while storing: nothing queued may go out after this.
        # Requests already on the wire finish (their spend is counted); the
        # rest are cancelled, and the work() of any that start sees stop.
        stop.set()
        pool.shutdown(wait=True, cancel_futures=True)
        raise
    pool.shutdown(wait=True)
    if budget.tripped:
        _trip(budget, budget.tripped, log)
    _check_ceiling(budget, log)
    if halt is not None:
        raise halt


def _direct_page(conn, cl, budget, items, workers, stats, stop, capped, log):
    """Comment and post mode's direct page: each answer stored as it comes;
    an item the cap left unsent is counted in stats.refused."""
    def unsent(item, why):
        if isinstance(why, str):
            stats.refused += capped.is_set()
    _send_direct(cl, budget, items, workers, stop, capped, log,
                 lambda item, msg, c: _handle(conn, item, msg, c, stats, log=log), unsent,
                 Pulse(conn).beat)


# ---------------------------------------------------------------- batches
def _pending(conn):
    with conn.cursor() as cur:
        cur.execute("select id from extract_batches where version = %s and status = 'pending'", (VERSION,))
        out = [r[0] for r in cur.fetchall()]
    conn.commit()
    return out


def _inflight(conn):
    with conn.cursor() as cur:
        cur.execute("""select id, hold_usd from extract_batches
                       where version = %s and status = 'submitted' order by created_at""", (VERSION,))
        out = [(r[0], float(r[1])) for r in cur.fetchall()]
    conn.commit()
    return out


def _submit(conn, cl, budget, batch, log):
    """Persist the hold and the requests' membership, then submit, then record
    the id. A crash between the two writes leaves a 'pending-' row, which
    stops the next run rather than risk paying for the batch twice.

    A batch is all items (comment and post mode, custom_id the item id) or
    all chunks (thread mode, custom_id the chunk id). A chunk's members all
    get the batch id on their state rows, and its extract_chunks row is
    'batched'; its count of sends goes up only once the API has taken the
    batch, so a refused submission leaves it as it was.

    An item already done is in a batch only for a redo, and its row keeps the
    prompt hash its mentions are under until the new answer is stored: a
    mention counts only while the two agree (live_mentions), so taking the
    new hash here would drop the item's places from the board while the batch
    runs, and for good if the redo fails.

    Returns None, having written nothing, when the batch's worst case does
    not fit under the cap and the ceiling as they stand now (Budget.admit,
    which reads the database when there is a ceiling)."""
    held = sum(r.worst(batch=True) for r in batch)
    if not budget.admit(held):
        log(f"  a batch of {len(batch)} request(s), worst case ${held:.4f}, does not fit under the "
            + (budget.refused_by or "cap") + ": not submitted")
        return None
    pid = f"pending-{int(time.time() * 1000)}-{os.getpid()}"
    rows = [m for r in batch for m in r.state_rows()]
    chunks = [r for r in batch if isinstance(r, ChunkJob)]
    # One statement for the ledger row and every member's state row, and a
    # transaction that ends straight after it: a statement per item made this
    # 2,000 round trips (~10 minutes from a laptop) inside one open
    # transaction, holding row locks the whole time.
    with conn.cursor() as cur:
        cur.execute("""
            with b as (insert into extract_batches (id, version, requests, hold_usd)
                       values (%(pid)s, %(v)s, %(n)s, %(held)s))
            insert into extraction_state (item_id, version, kind, prompt_hash, model, batch_id)
            select u.item_id, %(v)s, u.kind, u.prompt_hash, %(model)s, %(pid)s
            from unnest(%(ids)s::text[], %(kinds)s::text[], %(hashes)s::text[]) as u(item_id, kind, prompt_hash)
            on conflict (item_id, version) do update set
              prompt_hash = case when extraction_state.extracted_at is null then excluded.prompt_hash
                                 else extraction_state.prompt_hash end,
              model = excluded.model, batch_id = excluded.batch_id, updated_at = now()""",
                    {"pid": pid, "v": VERSION, "n": len(batch), "held": held, "model": prompt_v6.MODEL,
                     "ids": [m[0] for m in rows], "kinds": [m[1] for m in rows], "hashes": [m[2] for m in rows]})
        if chunks:
            _upsert_chunks(cur, [_chunk_record(j, "batched", pid) for j in chunks])
    conn.commit()
    budget.hold(pid, held, force=True)
    try:
        # The upload of a full batch can take minutes, with the lock's
        # connection silent behind it.
        with _kept_alive(conn):
            bid = AV.submit(cl, [(r.id, r.params()) for r in batch])
    except (AV.TransientAPIError, AV.FatalAPIError):
        # A refusal (4xx, 429): the API created nothing, so undo the bookkeeping.
        with conn.cursor() as cur:
            cur.execute("""with b as (delete from extract_batches where id = %(pid)s)
                           update extraction_state set batch_id = null where batch_id = %(pid)s""",
                        {"pid": pid})
            if chunks:
                _chunks_requeue(cur, pid)
        conn.commit()
        budget.release(pid, 0.0)
        raise
    except AV.AmbiguousSubmit:
        # The batch may exist and be billing. The pending row and its hold
        # stay, and the run stops; the next one matches it against the API's
        # batch list before anything else is sent (resolve_pending_auto).
        log(f"  submission of {pid} has an unknown outcome; kept as pending, run stops")
        raise
    with conn.cursor() as cur:
        cur.execute("""with b as (update extract_batches set id = %(bid)s, status = 'submitted',
                                                          submitted_at = now()
                                  where id = %(pid)s)
                       update extraction_state set batch_id = %(bid)s where batch_id = %(pid)s""",
                    {"bid": bid, "pid": pid})
        if chunks:
            cur.execute("update extract_chunks set batch_id = %s, attempts = attempts + 1 where batch_id = %s",
                        (bid, pid))
    conn.commit()
    budget.rename(pid, bid)
    what = f"{len(batch)} chunk(s), {len(rows)} item(s)" if chunks else f"{len(batch)} requests"
    log(f"submitted batch {bid}: {what}, worst case ${held:.4f} held")
    return bid


def _batch_costs(res, bid, attached, what, log):
    """({custom_id: cost}, total) of a batch's answers. The batch's cost is
    every answer it returned, whether or not its item or chunk is still
    attached here: what was billed is what the cap must count."""
    costs = {cid: AV.cost(AV.usage_of(r[1]), batch=True) for cid, r in res.items() if r[0] == "succeeded"}
    stray = set(costs) - set(attached)
    if stray:
        log(f"  batch {bid}: {len(stray)} answer(s) for {what} no longer attached to it, counted, not stored")
    return costs, sum(costs.values())


def _unanswered(r):
    """Why a batch result is no answer, when the request is not to blame
    (expired, canceled, missing, an API error), as the code stored for it."""
    return f"batch_{r[0]}" + (f": {r[1]}: {r[2]}" if r[0] == "errored" else "")


def _batch_collected(conn, budget, bid, total, summary, invalid, log, before=None):
    """The end of collecting a batch, either shape: before(cur) detaches what
    an invalid_request_error left unanswered, the batch is marked collected
    in the same transaction, its hold becomes its cost, and FatalAPIError is
    raised if any request was rejected as invalid (the batch-shaped version
    of a direct 4xx: the run stops once everything else is stored). Tripped
    is raised first, once all of it is stored, if the batch cost more than
    its hold or recorded spend is over the ceiling."""
    with conn.cursor() as cur:
        if before is not None:
            before(cur)
        cur.execute("""update extract_batches set status = 'collected', cost_usd = %s, collected_at = now()
                       where id = %s returning hold_usd""", (total, bid))
        row = cur.fetchone()
    conn.commit()
    held = budget.held.get(bid)
    budget.release(bid, total)
    log(f"  batch {bid} collected: ${total:.4f}, {summary}" + (f", {len(invalid)} invalid" if invalid else ""))
    # The tripwire, after every collection: a batch that cost more than its
    # hold (as this run held it, or as the ledger recorded it) means the
    # worst case is not a bound, and recorded spend over the ceiling means
    # something was not counted. Either way nothing more is sent.
    for h in (held, float(row[0]) if row else None):
        if h is not None and total > h + TRIP_EPS:
            _trip(budget, f"batch {bid} cost ${total:.6f}, over the ${h:.6f} held for it", log)
    _check_ceiling(budget, log)
    if invalid:
        log("  invalid_request_error in batch " + bid + ":\n    " + "\n    ".join(invalid[:10]))
        raise AV.FatalAPIError(f"batch {bid}: {len(invalid)} request(s) rejected as invalid; first: {invalid[0]}")


def _collect(conn, cl, budget, bid, stats, log, sleep=None):
    """Store a finished batch's answers and settle its hold. Returns the
    items owed a retry (rendered again, so they go out as they would fresh).

    An invalid_request_error inside a batch is the batch-shaped version of a
    direct 4xx: those items are left due and unmarked, the rest is stored, and
    FatalAPIError is raised once the batch is settled."""
    with _kept_alive(conn):         # a large batch's results are a long download
        res = AV.results(cl, bid, sleep=sleep, log=log)
    with conn.cursor() as cur:
        cur.execute("select item_id, kind, prompt_hash from extraction_state where batch_id = %s", (bid,))
        members = cur.fetchall()
    conn.commit()
    costs, total = _batch_costs(res, bid, [m[0] for m in members], "items", log)
    # Everything is parsed first, then written WRITE_CHUNK items per
    # transaction (see write()). A crash part way leaves the chunks already
    # committed done and detached from the batch; the next run re-attaches,
    # stores the rest, and counts the stored ones' cost as stray answers.
    entries, rebatch, invalid, invalid_ids = [], set(), [], []
    for item_id, kind, ph in members:
        item = Item(kind, item_id, None, None, ph)
        r = res.get(item_id, ("missing",))
        if r[0] == "succeeded":
            entries.append(_outcome(item, r[1], costs[item_id], stats))
        elif r[0] == "errored" and r[1] == "invalid_request_error":
            invalid.append(f"{item_id}: {r[2]}")
            invalid_ids.append(item_id)
        else:
            # Only these are sent again in this run; an answer that could not
            # be used is queued for the next run, as on the direct path.
            entries.append(Failed(item, _unanswered(r)))
            rebatch.add(item_id)
    parked = set()
    for start in range(0, len(entries), WRITE_CHUNK):
        parked |= _write_counted(conn, entries[start:start + WRITE_CHUNK], stats, log)
    retry = [(e.item.kind, e.item.id) for e in entries if e.item.id in rebatch and e.item.id not in parked]

    def detach(cur):
        if invalid_ids:
            cur.execute("update extraction_state set batch_id = null where version = %s and item_id = any(%s)",
                        (VERSION, invalid_ids))
    _batch_collected(conn, budget, bid, total,
                     f"{len(members) - len(retry) - len(invalid)} settled, {len(retry)} to retry", invalid, log,
                     before=detach)
    return retry


def _settle_pending(conn, cl, log, sleep=None):
    """Step one of every batch run: a 'pending-' batch row is a submission
    whose outcome is unknown. It is matched against the API's batch list
    (resolve_pending_auto); exactly one match is adopted, and anything else
    stops the run for a person to decide with --resolve-pending, so nothing
    is sent twice."""
    for pid in _pending(conn):
        bid = resolve_pending_auto(conn, cl, pid, log, sleep=sleep)
        if bid is None:
            raise SystemExit(f"submission {pid} has an unknown outcome and no single batch in the API's "
                             "list matches it: check the Console, then run --resolve-pending "
                             f"{pid} <batch id | none>")


def _reattach(conn, budget, log):
    """Step two: the batches submitted earlier and not collected, of either
    shape. Their holds count against this run's cap until they are."""
    inflight = []
    for bid, hold in _inflight(conn):
        budget.hold(bid, hold, force=True)
        inflight.append(bid)
        log(f"re-attaching to batch {bid} (${hold:.4f} held)")
    return inflight


def _run_batches(conn, cl, budget, queue, inflight, max_inflight, poll_seconds, log, sleep, stats):
    """The batch loop both modes share: submit what `queue` hands out while it
    fits under the cap, up to max_inflight batches at once; wait for one to
    end; collect it, whichever shape it is, and hand what it returns to the
    queue, whose retries go first. One the API no longer knows (404) is
    marked lost, not fatal (see _lost).

    `queue` is an _ItemQueue or a _ChunkQueue: take(room) gives the next
    batch, [] when nothing fits in room (the cap), None when nothing is left;
    sent(batch) drops a submitted batch from it; returned(bid, shape, retry)
    takes back what a collected batch owes."""
    capped = False
    while True:
        while not capped and len(inflight) < max_inflight:
            batch = queue.take(budget.remaining())
            if batch is None:
                break
            if not batch:
                budget.nothing_fitted()
                capped = True
                break
            try:
                bid = _submit(conn, cl, budget, batch, log)
            except AV.AmbiguousSubmit:
                queue.sent(batch)        # pending now: the next run settles it, so it is not unsent
                raise
            if bid is None:
                capped = True            # admit() refused it; it stays in the queue, counted as not sent
                break
            queue.sent(batch)
            inflight.append(bid)
        if not inflight:
            break
        # Wait for one to end.
        ended, b, lost = None, None, None
        for bid in inflight:
            try:
                b = AV.retrieve(cl, bid, sleep=sleep, log=log)
            except AV.NotFound as e:
                lost = bid
                _lost(conn, budget, bid, e, log)
                break
            if b.processing_status == "ended":
                ended = bid
                break
        if lost is not None:
            inflight.remove(lost)
            capped = False
            continue
        if ended is None:
            c = getattr(b, "request_counts", None)
            if c is not None:
                log(f"  batch {bid}: {b.processing_status}, {c.processing} processing, "
                    f"{c.succeeded} succeeded, {c.errored} errored")
            sleep(poll_seconds)
            continue
        inflight.remove(ended)
        try:
            shape, retry = _collect_any(conn, cl, budget, ended, stats, log, sleep=sleep)
        except AV.NotFound as e:          # results past retention
            _lost(conn, budget, ended, e, log)
            capped = False
            continue
        # Retries go first: they finish work already paid for. The hold just
        # became the (much smaller) actual cost, so there may be room again.
        queue.returned(ended, shape, retry)
        capped = False


class _ItemQueue:
    """Comment and post mode's batch queue: (kind, id) pairs, retries first."""

    def __init__(self, conn, pairs, batch_size, log):
        self.conn, self.pairs, self.batch_size, self.log = conn, pairs, batch_size, log
        self._rest = None

    def take(self, room):
        while self.pairs:
            head = self.pairs[:self.batch_size]
            items = render_pairs(self.conn, head)
            if not items:
                # Every id in the head is gone from the database; nothing to send.
                self.pairs = self.pairs[len(head):]
                continue
            batch = _fit(items, room)
            if not batch:
                return []
            taken = {it.id for it in batch}
            # What was sent leaves the queue, and so do ids that no longer
            # exist (nothing rendered); the rest of the head goes back in front.
            self._rest = [(it.kind, it.id) for it in items if it.id not in taken] + self.pairs[len(head):]
            return batch
        return None

    def sent(self, batch):
        self.pairs = self._rest

    def returned(self, bid, shape, retry):
        if shape == "chunks":
            # A thread-mode batch re-attached here: its answers are stored,
            # and what failed waits in extract_chunks (or is due again) for
            # the next run, which sends it.
            tids, held = retry
            if tids or held:
                self.log(f"  batch {bid}: {len(tids)} thread(s) owe a retry"
                         + (f", {len(held)} chunk(s) wait for another run" if held else "")
                         + "; the next run sends them")
            return
        self.pairs = retry + self.pairs


def run_batch(conn, cl, budget, kinds=KINDS, limit=None, since=None, ids=None, max_chars=None,
              batch_size=BATCH_SIZE, max_inflight=MAX_INFLIGHT, poll_seconds=POLL_SECONDS,
              log=print, sleep=time.sleep, stats=None, subs=None):
    """Extract due items through Message Batches under the cap. Returns Stats.

    1. Pending submissions are matched or the run stops (_settle_pending).
    2. Re-attach to batches submitted earlier and not collected (_reattach).
    3. Submit sub-batches that fit what remains under the cap, up to
       max_inflight at once; collect each as it ends, and send the items it
       hands back for a retry first (_run_batches).
    """
    stats = stats or Stats()
    sleep = _keeping_alive(conn, sleep)        # every wait from here on keeps the lock's connection open
    _settle_pending(conn, cl, log, sleep)
    inflight = _reattach(conn, budget, log)
    pairs = []          # (kind, id), retries first
    for kind in kinds:
        n = None if limit is None else max(limit - len(pairs), 0)
        if n == 0:
            break
        pairs += [(kind, i) for i in candidate_ids(conn, kind, n, since, ids,
                                                   max_chars if kind == "comment" else None, subs=subs)]
    log(f"{len(pairs):,} item(s) due, {len(inflight)} batch(es) in flight, cap ${budget.max:.2f}")
    queue = _ItemQueue(conn, pairs, batch_size, log)
    _run_batches(conn, cl, budget, queue, inflight, max_inflight, poll_seconds, log, sleep, stats)
    stats.refused += len(queue.pairs)
    return stats


def _lost(conn, budget, bid, err, log):
    """The API answered 404 for a batch we hold: expired past retention, or
    made under another key. Mark it lost so it stops being re-attached (and
    stops failing every later run), release its hold, and leave its items
    attached so nothing is resubmitted until a person says so with
    --drop-batch, which returns them to the queue."""
    with conn.cursor() as cur:
        cur.execute("update extract_batches set status = 'lost', collected_at = now() where id = %s", (bid,))
    conn.commit()
    budget.release(bid, 0.0)
    log(f"  BATCH LOST: {bid} ({err}). Its items stay out of the queue; if the Console confirms it is "
        f"gone, `extract_v6.py --drop-batch {bid}` returns them")


def drop_batch(conn, bid):
    """Return a lost (or abandoned) batch's items to the queue. Only after a
    person has checked the Console: if the batch is in fact still running,
    this pays for those items twice."""
    with conn.cursor() as cur:
        cur.execute("update extract_batches set status = 'lost', collected_at = coalesce(collected_at, now()) "
                    "where id = %s and status in ('lost', 'submitted')", (bid,))
        if cur.rowcount != 1:
            conn.rollback()
            raise SystemExit(f"no lost or submitted batch {bid}")
        # Done items too: only a redo (--redo-cut-before) sends a done item in
        # a batch, and detached it is one the next redo selects again.
        cur.execute("""update extraction_state set batch_id = null, updated_at = now()
                       where batch_id = %s""", (bid,))
        n = cur.rowcount
        _chunks_requeue(cur, bid)
    conn.commit()
    return n


def _chunks_requeue(cur, batch_id):
    """A thread-mode batch that gave no answers (a refused submission, a
    pending submission settled as none, a lost batch dropped by hand): its
    chunks go back to the queue as they were, so a half of a failed chunk is
    still sent as a half. attempts is left alone: it counts the times the API
    took a chunk, which a refused or never-made batch did not add to, and a
    dropped batch did (the API accepted it, and it may have run)."""
    cur.execute("""update extract_chunks set status = 'queued', batch_id = null, updated_at = now()
                   where batch_id = %s and status = 'batched'""", (batch_id,))


# A pending row's batch, if the API made one, was created within this window
# of the row (database clock against API clock, and a slow submission).
MATCH_BEFORE = dt.timedelta(minutes=5)
MATCH_AFTER = dt.timedelta(minutes=30)


def pending_matches(conn, cl, pending_id, sleep=None):
    """Batches in the API's list that could be this pending submission: created
    near the row's time, with its number of requests, and not already ours.

    Returns (ids, settled). settled is True when an empty answer is final:
    the row is older than MATCH_AFTER (by the database's clock, which set
    created_at), so any batch it made has long been listed; the listing
    reached back past created - MATCH_BEFORE, so nothing was left unread;
    and no unowned batch of that size is in it at any time after that. The
    adoption window's upper bound does not apply to that last test: an
    upload slow enough to land after MATCH_AFTER is not a match to adopt
    blindly, but it is a reason to refuse "none" and leave it to a person."""
    with conn.cursor() as cur:
        cur.execute("""select created_at, requests, now() - created_at > %s from extract_batches
                       where id = %s and status = 'pending'""", (MATCH_AFTER, pending_id))
        row = cur.fetchone()
        cur.execute("select id from extract_batches")
        ours = {r[0] for r in cur.fetchall()}
    conn.commit()
    if row is None:
        raise SystemExit(f"no pending batch {pending_id}")
    created, n, old = row
    out, later = [], []
    listed, covered = AV.recent_batches(cl, until=created - MATCH_BEFORE, sleep=sleep)
    for b in listed:
        c = b.request_counts
        total = c.processing + c.succeeded + c.errored + c.canceled + c.expired
        if b.id not in ours and total == n and created - MATCH_BEFORE <= b.created_at:
            later.append(b.id)
            if b.created_at <= created + MATCH_AFTER:
                out.append(b.id)
    return out, bool(old and covered and not later)


def resolve_pending_auto(conn, cl, pending_id, log=print, sleep=None):
    """Adopt the one batch that matches a pending row. When none matches and
    that answer is final (see pending_matches), the submission made nothing:
    drop the row and return its items to the queue. Returns the batch id,
    "none", or None when a person has to decide."""
    found, settled = pending_matches(conn, cl, pending_id, sleep=sleep)
    if len(found) == 1:
        resolve_pending(conn, pending_id, found[0])
        log(f"pending submission {pending_id} matched batch {found[0]}: re-attaching to it")
        return found[0]
    if not found and settled:
        resolve_pending(conn, pending_id, "none")
        log(f"pending submission {pending_id}: no batch in the API's list was created near it, and it is "
            f"over {MATCH_AFTER.seconds // 60} minutes old, so it made none; its items are due again")
        return "none"
    log(f"pending submission {pending_id}: {len(found)} matching batch(es) in the API's list"
        + (f" ({', '.join(found)})" if found else "")
        + ("" if found else " (too soon, the list did not reach back far enough, or a batch of that size "
                             "was created later: not settled as none)"))
    return None


def resolve_pending(conn, pending_id, batch_id):
    """After an interrupted submission: adopt the batch the Console shows, or
    ('none') drop the pending row and return its items to the queue."""
    with conn.cursor() as cur:
        if batch_id == "none":
            cur.execute("update extraction_state set batch_id = null where batch_id = %s", (pending_id,))
            cur.execute("delete from extract_batches where id = %s and status = 'pending'", (pending_id,))
            _chunks_requeue(cur, pending_id)
        else:
            cur.execute("""update extract_batches set id = %s, status = 'submitted', submitted_at = now()
                           where id = %s and status = 'pending'""", (batch_id, pending_id))
            if cur.rowcount != 1:
                raise SystemExit(f"no pending batch {pending_id}")
            cur.execute("update extraction_state set batch_id = %s where batch_id = %s", (batch_id, pending_id))
            # The API did take it after all: that counts as a send of each chunk.
            cur.execute("update extract_chunks set batch_id = %s, attempts = attempts + 1 where batch_id = %s",
                        (batch_id, pending_id))
    conn.commit()


# ---------------------------------------------------------------- thread mode
# One request per chunk of a thread (the post and up to about 25 comments)
# instead of one per comment: the system prompt, the post and the shared
# context are paid once a chunk, so the backlog costs a fraction of comment
# mode. What goes in a chunk is thread_chunks.py's (shared with the offline
# eval); this section is the I/O around it.
#
# The cursor is the same extraction_state: every item a chunk numbers gets
# its own row, done even with no mentions, carrying the thread prompt's hash,
# its own mentions as its output, and its share of the chunk's cost. So the
# two modes can never both extract an item, --reset-hash on the thread hash
# undoes only thread-mode rows, and live_mentions' hash check works as
# before. extract_chunks keeps each chunk's whole answer, and is the queue
# for the retries below.
#
# A chunk whose answer is no use because of the chunk (max_tokens, refusal,
# invalid JSON, or an answer the database will not store) is split in half
# and both halves are queued; a half that fails too sends its items one at a
# time in comment and post mode, where an item is retried once more and then
# parked. A chunk a batch did not answer for other reasons (expired,
# canceled, an API error) is sent again as it was. No due item is ever
# dropped without a row that says why, and a queued chunk with nothing left
# due is retired.
THREAD_PAGE = 50              # threads read and chunked at a time
# A direct run sends a page's chunks, then the halves of any that failed, then
# the items of a half that failed too, then a margin: at most this many rounds
# a page. Whatever is still owed after them is counted as not sent.
THREAD_PASSES = 4
# Going alone is routed by extract_chunks, not by the items' cursor rows: a
# half that fails too is recorded failed with fallback set, and its `alone`
# lists the items it handed over. A thread-mode run sends an item alone, in
# comment or post mode, while it is still due and some failed chunk's `alone`
# lists it; so a refused or ambiguous send, --drop-batch, or a first failure
# alone (comment mode's own retry) sends it alone again, and so does
# --retry-errors on a parked one. Once it is settled it is not due, and the
# route has nothing to do; --reset-hash takes the items it resets off every
# `alone` list, so a reset item starts afresh in a chunk.
# A chunk a batch hands back for a reason that is not its size or content
# (expired, canceled, missing, an API error) is queued again as it was. It is
# sent again in the same run while it has gone out fewer than this many times
# in all; after that it waits, still queued, for the next run, which sends it
# once more. It is never split or sent alone for such a reason.
CHUNK_SENDS_PER_RUN = 2


class ThreadOpts:
    """Thread mode's settings: effort, chunk sizes, whether posts are items,
    and the length past which a comment is a chunk of its own."""

    def __init__(self, effort=prompt_v6.THREAD_EFFORT, soft_comments=T.SOFT_COMMENTS, soft_tokens=T.SOFT_TOKENS,
                 max_comments=T.MAX_COMMENTS, posts=True, lone_chars=T.LONE_CHARS, subs=None, min_age=None):
        if effort not in prompt_v6.THREAD_EFFORTS:
            raise ValueError(f"effort must be one of {prompt_v6.THREAD_EFFORTS}")
        self.effort, self.posts = effort, posts
        self.soft_comments, self.soft_tokens, self.max_comments = soft_comments, soft_tokens, max_comments
        self.lone_chars = lone_chars
        # Which threads a run takes (thread_candidates): the subreddits, and
        # how old a post must be before anything of its thread is sent.
        self.subs = list(subs) if subs else [subreddits.HOME]
        self.min_age = min_age


class ChunkJob:
    """One thread-mode request: a chunk, rendered, with the bracket map its answer is read against."""
    __slots__ = ("id", "chunk", "user", "ids", "context", "effort", "generation", "split_from", "system",
                 "prompt_hash", "attempts")
    # Streamed when sent direct: a chunk may write up to 32k tokens, longer
    # than a plain request may take (anthropic_v6.TIMEOUT).
    stream = True

    def __init__(self, cid, chunk, user, ids, context, effort, generation=0, split_from=None, attempts=0,
                 subreddit=subreddits.HOME):
        self.id, self.chunk, self.user, self.ids, self.context = cid, chunk, user, ids, context
        self.effort, self.generation, self.split_from, self.attempts = effort, generation, split_from, attempts
        # The thread's subreddit decides the prompt: its city's, under its own hash.
        self.system, self.prompt_hash = prompt_v6.thread_prompt(subreddit)

    @classmethod
    def from_row(cls, row):
        """A chunk as extract_chunks recorded it, for reading its answer: members
        are in bracket order, from [0] when the post was an item, else from [1]."""
        cid, tid, post_item, members, generation, split_from, effort, ph, attempts = row
        start = 0 if post_item else 1
        ids = {n: m for n, m in enumerate(members, start)}
        job = cls(cid, T.Chunk(tid, post_item, [m for m in members if m != tid]), None, ids, [], effort,
                  generation, split_from, attempts)
        job.prompt_hash = ph
        return job

    @property
    def members(self):
        return [self.ids[n] for n in sorted(self.ids)]

    @property
    def redo(self):
        """A chunk sent by --redo-cut-before to extract done items again. Told
        by its id, so a batch collected by a later process knows it too."""
        return self.id.startswith(REDO_PREFIX)

    def items(self):
        return [Item("post" if i == self.chunk.thread_id else "comment", i, None, None, self.prompt_hash)
                for i in self.members]

    def state_rows(self):
        """(item id, kind, prompt hash) of every member: a batch holds each one's cursor row."""
        return [(it.id, it.kind, it.prompt_hash) for it in self.items()]

    def worst(self, batch):
        return AV.worst_case(self.system, self.user, batch, prompt_v6.THREAD_MAX_TOKENS)

    def params(self):
        return AV.params(self.system, self.user, effort=self.effort, max_tokens=prompt_v6.THREAD_MAX_TOKENS,
                         schema=AV.OUTPUT_SCHEMA_THREAD)


REDO_PREFIX = "rd-"


def new_chunk_id(redo=False):
    # A batch custom_id must match ^[a-zA-Z0-9_-]{1,64}$.
    return (REDO_PREFIX if redo else "ch-") + uuid.uuid4().hex


def thread_candidates(conn, limit=None, since=None, ids=None, newest_first=False, posts=True, subs=None,
                      min_age=None):
    """Threads of these subreddits (default r/FoodNYC) with anything due, in processing order.

    Due means a comment due under v6 (the same QUEUED rule as comment mode),
    or, when posts are items, the post itself. Threads with a queued chunk
    this run can send (a retry owed) come first, then by the post's
    created_utc, oldest first unless newest_first, so a capped run can spend
    on recent months first. Under --scope comments a queued chunk that
    numbers a post still due is not one this run can send (build_thread_jobs
    holds it), so it does not move its thread ahead; otherwise such threads
    would fill the head of every --limit run and leave it nothing to do.

    `since` is a floor on the post's created_utc: one time for every
    subreddit, or {subreddit: time or None} for a floor each (a subreddit
    not in it has none). `min_age` (a timedelta) leaves out every thread
    whose post is younger, whole: the daily run waits until a thread has had
    its first two days of comments, so it is read in one go, and sends
    nothing of it before. There is no upper bound on age, so threads a
    missed day or a capped run left are taken by the next run, and a late
    comment on an old thread is due like any other."""
    subs = list(subs) if subs else [subreddits.HOME]
    floors = [since.get(s) if isinstance(since, dict) else since for s in subs]
    p = {"subs": subs, "floors": floors, "v": VERSION, "ids": list(ids) if ids else None,
         "limit": limit, "posts": posts, "min_age": min_age}
    order = "desc" if newest_first else "asc"
    sql = f"""
        select t.id from threads t
        join unnest(%(subs)s::text[], %(floors)s::timestamptz[]) as f(sub, since) on f.sub = t.subreddit
        left join extraction_state ps on ps.item_id = t.id and ps.version = %(v)s
        where (f.since is null or t.created_utc >= f.since)
          and (%(min_age)s::interval is null or t.created_utc <= now() - %(min_age)s::interval)
          and (%(ids)s::text[] is null or t.id = any(%(ids)s::text[]))
          and ((%(posts)s and {queued('ps')})
               or exists (select 1 from comments c
                          left join extraction_state s on s.item_id = c.id and s.version = %(v)s
                          where c.thread_id = t.id and c.subreddit = t.subreddit
                            and btrim(c.body) not in ('', '[deleted]', '[removed]') and {queued('s')}))
        order by exists (select 1 from extract_chunks k where k.thread_id = t.id and k.version = %(v)s
                           and k.status = 'queued'
                           and (%(posts)s or not k.post_item or not {queued('ps')})) desc,
                 t.created_utc {order}, t.id
        limit %(limit)s"""
    with conn.cursor() as cur:
        cur.execute(sql, p)
        out = [r[0] for r in cur.fetchall()]
    conn.commit()
    return out


def retire_chunks(conn, log=print):
    """Mark dropped every queued chunk with nothing left to do: none of its
    items is still due (extracted since, in comment mode or another chunk;
    deleted; or parked). A queued row is otherwise looked at only when its
    thread has something due, so without this one whose work is done would
    stay "a retry owed" for ever."""
    with conn.cursor() as cur:
        cur.execute(f"""
            update extract_chunks k set status = 'dropped', updated_at = now(), finished_at = now()
            where k.version = %(v)s and k.status = 'queued'
              and not exists (
                select 1 from unnest(k.members) as m(id)
                left join extraction_state s on s.item_id = m.id and s.version = %(v)s
                where {queued('s')}
                  and (m.id = k.thread_id or exists (
                        select 1 from comments c where c.id = m.id
                          and btrim(c.body) not in ('', '[deleted]', '[removed]'))))""", {"v": VERSION})
        n = cur.rowcount
    conn.commit()
    if n:
        log(f"  {n} queued chunk(s) had nothing left due, dropped")
    return n


def _due_in(conn, tids):
    """({thread_id: due comment ids}, due post ids, ids routed to go out alone
    (due or not), queued chunk rows) for these threads."""
    with conn.cursor() as cur:
        cur.execute("""select alone from extract_chunks
                       where version = %s and thread_id = any(%s) and status = 'failed' and fallback""",
                    (VERSION, list(tids)))
        alone = {m for (ms,) in cur.fetchall() for m in ms}
        # No subreddit test: thread_candidates chose these threads by their
        # subreddit, and a comment is always in its thread's.
        cur.execute(f"""select c.thread_id, c.id from comments c
                        left join extraction_state s on s.item_id = c.id and s.version = %(v)s
                        where c.thread_id = any(%(t)s)
                          and btrim(c.body) not in ('', '[deleted]', '[removed]') and {queued('s')}""",
                    {"v": VERSION, "t": list(tids)})
        comments = {}
        for tid, cid in cur.fetchall():
            comments.setdefault(tid, set()).add(cid)
        cur.execute(f"""select t.id from threads t
                        left join extraction_state ps on ps.item_id = t.id and ps.version = %(v)s
                        where t.id = any(%(t)s) and {queued('ps')}""",
                    {"v": VERSION, "t": list(tids)})
        posts = {r[0] for r in cur.fetchall()}
        cur.execute("""select id, thread_id, post_item, members, generation, split_from, attempts
                       from extract_chunks where version = %s and thread_id = any(%s) and status = 'queued'
                       order by created_at, id""", (VERSION, list(tids)))
        open_rows = cur.fetchall()
    conn.commit()
    return comments, posts, alone, open_rows


def _job(chunk, th, tree, effort, cid=None, generation=0, split_from=None, attempts=0):
    user, ids, ctx = T.render(chunk, th["title"], th["selftext"], th["comments"], tree)
    return ChunkJob(cid or new_chunk_id(), chunk, user, ids, ctx, effort, generation, split_from, attempts,
                    th.get("subreddit") or subreddits.HOME)


def build_thread_jobs(conn, tids, opts, exclude=(), hold=(), write=True, log=print, held_out=None,
                      thread_of=None):
    """(chunk jobs, [(kind, id)] to send alone) for these threads, in order.

    Retries come first. A due item a failed half handed over (a failed chunk's
    `alone`) goes out alone, in comment or post mode. A queued chunk is sent
    as recorded, minus any item no longer due; one whose items are all no
    longer due is marked dropped (unless write is False, as in a dry run),
    and one that numbers a post this run's scope leaves out stays queued.
    Everything else due is chunked afresh.

    `exclude` holds items already waiting in this run's memory, and `hold` the
    queued chunks this run will not send again: their items are claimed, so
    they are neither chunked a second time nor taken for done, and their rows
    stay queued.

    `held_out`, when given, is a dict the caller keeps for the whole run:
    each queued chunk left queued for being out of scope is recorded there
    as {chunk id: (thread id, comments it holds back)}, once however often
    its thread is built, so the run can count them apart. `thread_of`, when
    given, gets {item id: thread id} for every item to send alone, so a run
    can say which threads its unsent items alone belong to without a query."""
    rows = prompt_v6.fetch_thread_rows(conn, tids)
    due_c, due_p, due_alone, open_rows = _due_in(conn, tids)
    conn.commit()
    exclude, hold = set(exclude), set(hold)
    jobs, alone, dropped, out_of_scope = [], [], [], []
    by_thread = {}
    for r in open_rows:
        by_thread.setdefault(r[1], []).append(r)
    for tid in tids:
        th = rows.get(tid)
        if th is None:
            continue
        # `owed` is everything of the thread still due, whatever this run's
        # scope, as retire_chunks counts it; `due` is what this run may send.
        owed = set(due_c.get(tid, set())) | ({tid} if tid in due_p else set())
        due = owed if opts.posts else owed - {tid}
        claimed = due & exclude
        for i in sorted((due & due_alone) - claimed, key=lambda x: (x != tid, x)):
            alone.append(("post" if i == tid else "comment", i))
            claimed.add(i)
            if thread_of is not None:
                thread_of[i] = tid
        tree = None               # built once a thread, only when something of it is drawn
        for cid, _, post_item, members, generation, split_from, attempts in by_thread.get(tid, []):
            mine = [i for i in members if i in owed]
            if not mine:
                dropped.append(cid)
                continue
            send = [i for i in mine if i not in claimed]
            claimed |= set(mine)
            if cid in hold or not send:
                continue                  # its items wait in memory or for the next run; the row stays queued
            if not set(mine) <= due:
                # It numbers the post, which --scope comments leaves out: sent
                # without it, the half would lose the post, which would then
                # start over in a fresh chunk. It waits, queued, for a run
                # that takes posts; its comments wait with it, and the run
                # counts them as not sent (held_out).
                out_of_scope.append(cid)
                if held_out is not None:
                    held_out[cid] = (tid, len([i for i in send if i != tid]))
                continue
            tree = tree or T.Tree(th["comments"])
            jobs.append(_job(T.Chunk(tid, tid in send, [i for i in send if i != tid]), th, tree, opts.effort, cid,
                             generation, split_from, attempts))
        rest = due - claimed
        if rest:
            post = tid in rest
            tree = tree or T.Tree(th["comments"])
            ptoks = T.text_tokens(f"{th['title'] or ''} {th['selftext'] or ''}", R_POST_CHARS) if post else 0.0
            for ch in T.chunk_thread(tid, th["comments"], rest - {tid}, post, ptoks, opts.soft_comments,
                                     opts.soft_tokens, opts.max_comments, tree=tree, lone_chars=opts.lone_chars):
                jobs.append(_job(ch, th, tree, opts.effort))
    if dropped and write:
        with conn.cursor() as cur:
            cur.execute("""update extract_chunks set status = 'dropped', updated_at = now(), finished_at = now()
                           where id = any(%s) and status = 'queued'""", (dropped,))
        conn.commit()
        log(f"  {len(dropped)} queued chunk(s) had nothing left due (extracted since), dropped")
    if out_of_scope:
        log(f"  {len(out_of_scope)} queued chunk(s) number a post this run leaves out (--scope comments): "
            "left queued for a run that takes posts")
    return jobs, alone


R_POST_CHARS = prompt_v6.thread.POST_ITEM_CHARS


def _chunk_record(job, status, batch_id=None, output=None, usage=None, cost=None, error=None, bad=None,
                  fallback=False, attempts=0):
    """One extract_chunks row's values, in _CHUNK_COLUMNS order. attempts is
    what this write adds to the row's count of sends: 1 for a direct send's
    answer, 0 for anything else. A batch's send is counted apart, when the API
    accepts the batch (_submit, resolve_pending), so a submission that never
    happened is never counted. A fallback chunk's `alone` is its members: the
    items it hands over to go out one at a time."""
    return (job.id, VERSION, job.chunk.thread_id, job.prompt_hash, job.effort, job.chunk.post_item, job.members,
            job.context, job.generation, job.split_from, status, fallback, job.members if fallback else [],
            batch_id, error, bad, Json(output) if output is not None else None,
            Json(usage) if usage is not None else None, cost, attempts)


_CHUNK_COLUMNS = ("id", "version", "thread_id", "prompt_hash", "effort", "post_item", "members", "context_ids",
                  "generation", "split_from", "status", "fallback", "alone", "batch_id", "error", "bad_ids",
                  "output", "usage", "cost_usd", "attempts")
# Every column is taken from the values, except the record of what was sent
# (members, context), which a batch's own row already holds when its answer
# is collected without the rendering, and attempts, which is added to.
_CHUNK_UPSERT = f"""
    insert into extract_chunks ({', '.join(_CHUNK_COLUMNS)}) values %s
    on conflict (id) do update set
      prompt_hash = excluded.prompt_hash, effort = excluded.effort, post_item = excluded.post_item,
      members = excluded.members,
      context_ids = case when cardinality(excluded.context_ids) > 0 or excluded.status in ('queued', 'batched')
                         then excluded.context_ids else extract_chunks.context_ids end,
      status = excluded.status, fallback = excluded.fallback, alone = excluded.alone, batch_id = excluded.batch_id,
      error = excluded.error, bad_ids = excluded.bad_ids, output = excluded.output, usage = excluded.usage,
      cost_usd = excluded.cost_usd, attempts = extract_chunks.attempts + excluded.attempts,
      updated_at = now(), finished_at = case when excluded.status in ('done', 'failed') then now() end"""


def _upsert_chunks(cur, records):
    if records:
        execute_values(cur, _CHUNK_UPSERT, records, page_size=len(records))


def _read_chunk(job, message, cost, stats, log):
    """A chunk's answer as ("done", entries, record) or ("failed", code, usage).

    Each mention's id must be an integer that numbers an item in this chunk.
    An id out of range, pointing at the post when the post was context, at a
    quoted line (those have no number), or not an integer at all, is dropped
    and logged, never guessed. Every numbered item gets a Done entry, with no
    mentions if it got none, and an equal share of the cost."""
    usage = AV.usage_of(message)
    stats.add_usage(usage, cost)
    try:
        out = AV.parse(message, prompt_v6.THREAD_MAX_TOKENS)
    except AV.ItemError as e:
        return "failed", str(e), usage
    per = {i: [] for i in job.members}
    bad = []
    for m in out["mentions"]:
        n = m.get("id")
        if type(n) is int and n in job.ids:
            per[job.ids[n]].append(m)
        else:
            bad.append(n)
    if bad:
        stats.bad_ids += len(bad)
        log(f"  chunk {job.id} ({job.chunk.thread_id}): {len(bad)} mention(s) dropped, id(s) "
            f"{sorted({repr(b) for b in bad})[:5]} name no item of this chunk")
    share = cost / len(job.members)
    # member_chars records the cut the item was read with, so a later redo
    # of cut comments (redo_candidates) never takes it for an old one.
    entries = [Done(it, {"mentions": per[it.id], "chunk_id": job.id, "member_chars": prompt_v6.thread.MEMBER_CHARS},
                    {"chunk_id": job.id, "items": len(per)}, share, replace=job.redo) for it in job.items()]
    return "done", entries, (out, usage, len(bad))


def _store_chunk_answers(conn, answers, stats, log, batch_id=None, attempts=0):
    """Write answered chunks: their extract_chunks rows and every item's
    mentions and state row, in one transaction per WRITE_CHUNK items or so.
    If the database refuses any of it, each chunk of the group is written
    again on its own (_store_chunk_alone). Returns the thread ids that owe a
    retry because a chunk's answer could not be kept."""
    group, n, retry = [], 0, set()
    for a in answers + [None]:
        if a is not None:
            group.append(a)
            n += len(a[1])
        if group and (a is None or n >= WRITE_CHUNK):
            recs = [_chunk_record(job, "done", batch_id, out, usage, cost, bad=bad, attempts=attempts)
                    for job, _, (out, usage, bad), cost in group]
            entries = [e for _, es, _, _ in group for e in es]
            try:
                written, parked = write(conn, entries, before=lambda cur, recs=recs: _upsert_chunks(cur, recs))
            except Exception:
                conn.rollback()
                for one in group:
                    # A group of one chunk was that chunk's write together: not again.
                    retry |= _store_chunk_alone(conn, one, stats, log, batch_id, attempts,
                                                together=len(group) > 1)
            else:
                _counted(stats, entries, written, parked)
                stats.chunks += len(group)
            group, n = [], 0
    return retry


def _store_chunk_alone(conn, answer, stats, log, batch_id, attempts, together=True):
    """One chunk whose answer the database refused somewhere. Its record and
    its items are tried together once more; then the record alone, and each
    item alone, as comment mode does (an item the database refuses is owed a
    retry, then parked with store_error). If the record itself cannot be kept
    (its output holds something Postgres will not store), the chunk counts as
    failed with a store error and is split like an unusable answer: its items
    that did store are done, the rest go out in its halves."""
    job, entries, (out, usage, bad), cost = answer
    rec = _chunk_record(job, "done", batch_id, out, usage, cost, bad=bad, attempts=attempts)
    if together:
        try:
            written, parked = write(conn, entries, before=lambda cur: _upsert_chunks(cur, [rec]))
        except Exception:
            conn.rollback()
        else:
            _counted(stats, entries, written, parked)
            stats.chunks += 1
            return set()
    why = None
    try:
        with conn.cursor() as cur:
            _upsert_chunks(cur, [rec])
        conn.commit()
    except Exception as err:
        conn.rollback()
        why = err
    for e in entries:
        _store_one(conn, e, stats, log)
    if why is None:
        stats.chunks += 1
        return set()
    log(f"  chunk {job.id} ({job.chunk.thread_id}): its answer could not be stored "
        f"({type(why).__name__}: {str(why)[:120]})")
    stats.chunk_failures += 1
    # Its cost is on its items already (each stored, or failed, with its
    # share), so the failed record carries none: the ceiling counts it once.
    return {_chunk_failed(conn, job, f"store_error: {type(why).__name__}: {why}", usage, 0.0, log, batch_id,
                          attempts=attempts)}


def _chunk_failed(conn, job, code, usage, cost, log, batch_id=None, attempts=0):
    """Record a chunk that got no usable answer (cut off, refused, not JSON,
    or not storable), and queue what comes next: its two halves, or, for a
    half or a chunk of one item, its items alone. Going alone is recorded on
    the chunk's own row (fallback, and its members in `alone`), which is what
    routes the items while they are due; their cursor rows are not touched,
    so each keeps the hash of the prompt that last tried it. In a batch the
    items are detached from it, so they are due again. Returns the thread id."""
    # A redo chunk's items are done already: it is neither split nor sent on
    # alone (that would be comment mode, under another prompt), and they keep
    # the extraction they had. The redo itself tries them again: the comments
    # of a failed redo chunk of several go out one to a chunk, in the same run
    # (_redo_again) and in every later one (build_redo_jobs), and a comment
    # is given up once MAX_ATTEMPTS redo chunks of its own have failed
    # (redo_candidates counts only those).
    halves = T.split_half(job.chunk) if job.generation == 0 and len(job.chunk) > 1 and not job.redo else []
    rec = _chunk_record(job, "failed", batch_id, None, usage, cost, error=str(code)[:500],
                        fallback=not halves and not job.redo, attempts=attempts)
    with conn.cursor() as cur:
        _upsert_chunks(cur, [rec])
        for h in halves:
            half = ChunkJob(new_chunk_id(), h, None, {n: i for n, i in enumerate(h.items, 0 if h.post_item else 1)},
                            [], job.effort, generation=job.generation + 1, split_from=job.id)
            # A half is the same thread's, so the same city's prompt.
            half.system, half.prompt_hash = job.system, job.prompt_hash
            _upsert_chunks(cur, [_chunk_record(half, "queued")])
        if batch_id:
            cur.execute("""update extraction_state set batch_id = null, updated_at = now()
                           where version = %s and batch_id = %s and item_id = any(%s)""",
                        (VERSION, batch_id, job.members))
    conn.commit()
    log(f"  chunk {job.id} ({job.chunk.thread_id}, {len(job.chunk)} items) failed ({str(code)[:80]}): "
        + (f"split into {len(halves)} halves" if halves else
           "a redo: its items keep their earlier extraction" if job.redo else "its items go out one at a time"))
    return job.chunk.thread_id


def _chunk_again(conn, job, code, batch_id, log):
    """A batch handed the chunk back for a reason that is not its size or its
    content (expired, canceled, missing, an API error): it is queued again as
    it was, its items detached and due, with the reason kept. Not a failure:
    nothing is split and nothing goes out alone."""
    with conn.cursor() as cur:
        cur.execute("""update extract_chunks set status = 'queued', batch_id = null, error = %s, updated_at = now()
                       where id = %s""", (str(code)[:500], job.id))
        cur.execute("""update extraction_state set batch_id = null, updated_at = now()
                       where version = %s and batch_id = %s and item_id = any(%s)""",
                    (VERSION, batch_id, job.members))
    conn.commit()
    log(f"  chunk {job.id} ({job.chunk.thread_id}) came back {str(code)[:80]}: queued again as it was")


def run_direct_threads(conn, cl, budget, opts, limit=None, since=None, ids=None, newest_first=False,
                       workers=WORKERS, log=print, stats=None):
    """Thread mode with direct calls, a page of threads at a time. Returns Stats.

    Each page's chunks go out `workers` at a time; then the halves of any that
    failed, then their items alone if a half failed too, before the next page.
    Holds, Ctrl-C and stopping on a fatal or lasting transient error work as
    in comment mode (_send_direct). When it stops, stats counts what was not
    sent: the items of chunks built and not sent and of items alone not sent
    (refused, threads_open), the comments of queued chunks held back by the
    scope (_count_held), and the threads never reached (threads_left)."""
    stats = stats or Stats()
    held_out = {}
    try:
        return _run_direct_threads(conn, cl, budget, opts, limit, since, ids, newest_first, workers, log, stats,
                                   held_out)
    finally:
        _count_held(held_out, stats, log)


def _count_held(held_out, stats, log):
    """Count the comments of queued chunks this run's scope held back
    (build_thread_jobs' held_out) in stats.held_scope, apart from what the
    cap left: only a run that takes posts can send them, and main() says so
    and exits 3 instead of 0."""
    holding = [(t, k) for t, k in held_out.values() if k]
    n = sum(k for _, k in holding)
    if n:
        stats.held_scope += n
        stats.held_scope_threads |= {t for t, _ in holding}
        log(f"  {n} comment(s) in {len(holding)} queued chunk(s) wait for a run that takes posts "
            "(they number the post as item [0])")


def _direct_alone(conn, cl, budget, pairs, workers, stats, stop, capped, log):
    """Thread mode's items alone, sent as comment and post mode send them.
    Unlike comment mode's page, every item not sent (the cap, or a stop on
    an error) is counted in stats.refused and its thread in threads_open."""
    def unsent(item, why):
        stats.refused += 1
        stats.threads_open.add(item.thread_id)
    _send_direct(cl, budget, render_pairs(conn, pairs), workers, stop, capped, log,
                 lambda item, msg, c: _handle(conn, item, msg, c, stats, log=log), unsent,
                 Pulse(conn).beat)


def _run_direct_threads(conn, cl, budget, opts, limit, since, ids, newest_first, workers, log, stats, held_out):
    stop, capped = threading.Event(), threading.Event()
    retire_chunks(conn, log)
    tids = thread_candidates(conn, limit, since, ids, newest_first, opts.posts, opts.subs, opts.min_age)
    log(f"{len(tids):,} thread(s) with items due, cap ${budget.max:.2f}")
    for start in range(0, len(tids), THREAD_PAGE):
        todo = tids[start:start + THREAD_PAGE]
        after = len(tids) - start - len(todo)
        jobs = []                            # built and not yet handed to _direct_chunks
        try:
            for _ in range(THREAD_PASSES):
                jobs, alone = build_thread_jobs(conn, todo, opts, log=log, held_out=held_out)
                if alone:
                    # _direct_alone counts what it does not send, even when it raises.
                    _direct_alone(conn, cl, budget, alone, workers, stats, stop, capped, log)
                if stop.is_set():
                    stats.refused += sum(len(j.chunk) for j in jobs)
                    stats.threads_open |= {j.chunk.thread_id for j in jobs}
                    jobs, todo = [], []
                elif jobs:
                    # _direct_chunks counts what it does not send, even when it raises.
                    sent, jobs = jobs, []
                    todo = sorted(_direct_chunks(conn, cl, budget, sent, workers, stats, stop, capped, log))
                else:
                    todo = []
                if stop.is_set():
                    stats.threads_open |= set(todo)          # a retry built and never sent
                    stats.threads_left += after
                    return stats
                if not todo:
                    break
            else:
                # Out of passes with retries still owed: build them once more
                # to count them, so the run says what it left and exits 3.
                thread_of = {}
                jobs, alone = build_thread_jobs(conn, todo, opts, log=log, held_out=held_out, thread_of=thread_of)
                left = sum(len(j.chunk) for j in jobs) + len(alone)
                if left:
                    log(f"  {left} item(s) in {len(todo)} thread(s) still owe a retry after {THREAD_PASSES} "
                        "passes; the next run sends them")
                stats.refused += left
                stats.threads_open |= {j.chunk.thread_id for j in jobs}
                if alone:
                    stats.threads_open |= {thread_of[i] for _, i in alone}
                jobs = []
        except BaseException:
            stats.refused += sum(len(j.chunk) for j in jobs)
            stats.threads_open |= {j.chunk.thread_id for j in jobs}
            stats.threads_left += after
            raise
    return stats


def _direct_chunks(conn, cl, budget, jobs, workers, stats, stop, capped, log):
    """Send chunk jobs concurrently under the cap (_send_direct); store each
    answer on this thread. Returns the thread ids that owe a retry. A chunk
    not sent (the cap, or a stop) is counted in stats.refused and its thread
    in threads_open, also when the pass stops on an error."""
    retry = set()

    def answered(job, msg, cost):
        got = _read_chunk(job, msg, cost, stats, log)
        if got[0] == "done":
            retry.update(_store_chunk_answers(conn, [(job, got[1], got[2], cost)], stats, log, attempts=1))
        else:
            stats.chunk_failures += 1
            retry.add(_chunk_failed(conn, job, got[1], got[2], cost, log, attempts=1))

    def unsent(job, why):
        stats.refused += len(job.chunk)
        stats.threads_open.add(job.chunk.thread_id)
    _send_direct(cl, budget, jobs, workers, stop, capped, log, answered, unsent, Pulse(conn).beat)
    return retry


def _batch_chunks(conn, bid):
    """The chunk rows a batch carries, or [] when it is a comment- or post-mode batch."""
    with conn.cursor() as cur:
        cur.execute("""select id, thread_id, post_item, members, generation, split_from, effort, prompt_hash,
                              attempts
                       from extract_chunks where batch_id = %s and status = 'batched' order by id""", (bid,))
        rows = cur.fetchall()
    conn.commit()
    return rows


def _collect_any(conn, cl, budget, bid, stats, log, sleep=None):
    """Collect a batch of either shape. Returns ("items", [(kind, id)] owed a
    retry) for a comment- or post-mode batch, and ("chunks", ([thread ids]
    owing a retry, {chunk id not to send again in this run: (thread id,
    items)})) for a
    thread-mode one."""
    rows = _batch_chunks(conn, bid)
    if not rows:
        return "items", _collect(conn, cl, budget, bid, stats, log, sleep=sleep)
    return "chunks", _collect_chunks(conn, cl, budget, bid, rows, stats, log, sleep=sleep)


def _collect_chunks(conn, cl, budget, bid, rows, stats, log, sleep=None):
    """Store a finished thread-mode batch, settle its hold, mark it collected.

    Answers are read against the bracket order extract_chunks recorded at
    submit. An answer that is no use because of the chunk (cut off, refused,
    not JSON, not storable) splits it. A request the batch did not answer
    for another reason (expired, canceled, missing, an API error) is queued
    again as it was (_chunk_again), and goes out again in this run only while
    it has been sent fewer than CHUNK_SENDS_PER_RUN times in all. An
    invalid_request_error is fatal as in comment mode: that chunk is queued
    again unchanged, its items left due, and the run stops once the rest is
    stored and the batch is marked collected (_batch_collected)."""
    with _kept_alive(conn):         # a large batch's results are a long download
        res = AV.results(cl, bid, sleep=sleep, log=log)
    costs, total = _batch_costs(res, bid, [r[0] for r in rows], "chunks", log)
    answers, failures, again, invalid = [], [], [], []
    for row in rows:
        job = ChunkJob.from_row(row)
        r = res.get(job.id, ("missing",))
        if r[0] == "succeeded":
            got = _read_chunk(job, r[1], costs[job.id], stats, log)
            if got[0] == "done":
                answers.append((job, got[1], got[2], costs[job.id]))
            else:
                failures.append((job, got[1], got[2], costs[job.id]))
        elif r[0] == "errored" and r[1] == "invalid_request_error":
            invalid.append((job, f"{job.id}: {r[2]}"))
        else:
            again.append((job, _unanswered(r)))
    retry = _store_chunk_answers(conn, answers, stats, log, batch_id=bid)
    for job, code, usage, cost in failures:
        stats.chunk_failures += 1
        retry.add(_chunk_failed(conn, job, code, usage, cost, log, batch_id=bid))
    hold = {}                 # {chunk id: (thread id, items it holds, all due again)}
    for job, code in again:
        _chunk_again(conn, job, code, bid, log)
        if job.attempts < CHUNK_SENDS_PER_RUN:
            retry.add(job.chunk.thread_id)
        else:
            hold[job.id] = (job.chunk.thread_id, len(job.chunk))

    def detach(cur):
        for job, _ in invalid:
            cur.execute("update extract_chunks set status = 'queued', batch_id = null, updated_at = now() "
                        "where id = %s", (job.id,))
            cur.execute("update extraction_state set batch_id = null where version = %s and batch_id = %s "
                        "and item_id = any(%s)", (VERSION, bid, job.members))
    _batch_collected(conn, budget, bid, total,
                     f"{len(answers)} chunk(s) answered, {len(failures)} to retry smaller, "
                     f"{len(again)} to send again as they were", [m for _, m in invalid], log, before=detach)
    return sorted(retry), hold


class _ChunkQueue:
    """Thread mode's batch queue for _run_batches: chunk jobs, and items owed
    a retry alone, built a page of threads at a time as room is needed.
    Threads that owe a retry are built again first (their halves, or a chunk
    as it was), and items alone go out before chunks, in their own comment-
    or post-mode batches, through an _ItemQueue of their own (`alone`), so
    they are cut into batches exactly as comment mode cuts its items.

    `waiting` is every item id in the two queues, kept up to date as they
    change (rather than gathered again from every queued job on each page):
    build_thread_jobs takes those items as claimed, so none is built twice
    or taken for done. `held` is the queued chunks this run will not send
    again (CHUNK_SENDS_PER_RUN), counted as not sent when the run ends, and
    `held_out` those the scope leaves out (build_thread_jobs), counted apart.
    `thread_of` is each item alone's thread, recorded as it enters `alone`,
    so close() can name the threads of the unsent ones without a query."""

    def __init__(self, conn, opts, tids, batch_size, log):
        self.conn, self.opts, self.tids, self.batch_size, self.log = conn, opts, tids, batch_size, log
        self.pos, self.retry_tids, self.jobs = 0, [], []
        self.alone = _ItemQueue(conn, [], batch_size, log)
        self.waiting, self.held, self.held_out, self.thread_of = set(), {}, {}, {}

    def _build(self, tids, front=False):
        jobs, alone = build_thread_jobs(self.conn, tids, self.opts, exclude=self.waiting, hold=self.held,
                                        log=self.log, held_out=self.held_out, thread_of=self.thread_of)
        self.waiting |= {i for j in jobs for i in j.chunk.items} | {i for _, i in alone}
        if front:
            self.jobs, self.alone.pairs = jobs + self.jobs, alone + self.alone.pairs
        else:
            self.jobs, self.alone.pairs = self.jobs + jobs, self.alone.pairs + alone

    def _alone_changed(self, fn, *a):
        """Run an _ItemQueue step on `alone`, then drop from `waiting` the ids
        it no longer holds (sent, or gone from the database)."""
        before = {i for _, i in self.alone.pairs}
        out = fn(*a)
        self.waiting -= before - {i for _, i in self.alone.pairs}
        return out

    def take(self, room):
        while True:
            if self.retry_tids:
                tids, self.retry_tids = self.retry_tids, []
                self._build(tids, front=True)
            while not self.alone.pairs and len(self.jobs) < self.batch_size and self.pos < len(self.tids):
                page = self.tids[self.pos:self.pos + THREAD_PAGE]
                self.pos += len(page)
                self._build(page)
            if not self.alone.pairs:
                return _fit(self.jobs[:self.batch_size], room) if self.jobs else None
            batch = self._alone_changed(self.alone.take, room)
            if batch is not None:
                # Rendered rows name the thread too (an item handed back by
                # a batch an earlier run submitted entered without one).
                self.thread_of.update((it.id, it.thread_id) for it in batch)
                return batch
            # Every item alone was gone from the database: build more and look again.

    def sent(self, batch):
        if isinstance(batch[0], Item):
            self._alone_changed(self.alone.sent, batch)
        else:
            self.jobs = self.jobs[len(batch):]
            self.waiting -= {i for j in batch for i in j.chunk.items}

    def returned(self, bid, shape, retry):
        if shape == "items":
            self.alone.returned(bid, shape, retry)
            self.waiting |= {i for _, i in retry}
        else:
            again, held = retry
            self.held.update(held)
            self.retry_tids += [t for t in again if t not in self.retry_tids]

    def close(self, stats):
        """Count what was built and not sent, the chunks held for the next
        run, what the scope held back, and the threads never reached."""
        stats.refused += (sum(len(j.chunk) for j in self.jobs) + len(self.alone.pairs)
                          + sum(n for _, n in self.held.values()))
        stats.threads_open |= ({j.chunk.thread_id for j in self.jobs} | {t for t, _ in self.held.values()}
                               | {self.thread_of[i] for _, i in self.alone.pairs if i in self.thread_of})
        stats.threads_left += len(self.tids) - self.pos
        _count_held(self.held_out, stats, self.log)


def run_batch_threads(conn, cl, budget, opts, limit=None, since=None, ids=None, newest_first=False,
                      batch_size=BATCH_SIZE, max_inflight=MAX_INFLIGHT, poll_seconds=POLL_SECONDS,
                      log=print, sleep=time.sleep, stats=None):
    """Thread mode through Message Batches, in the loop run_batch uses:
    pending submissions matched first, batches in flight re-attached (of
    either shape), then sub-batches of up to batch_size chunks that fit what
    remains under the cap, max_inflight at once. Items owed a retry alone go
    out first, in their own comment- or post-mode batches; threads with a
    chunk to retry are chunked again (its halves, or the chunk as it was)
    before new threads (_ChunkQueue)."""
    stats = stats or Stats()
    sleep = _keeping_alive(conn, sleep)        # every wait from here on keeps the lock's connection open
    _settle_pending(conn, cl, log, sleep)
    inflight = _reattach(conn, budget, log)
    retire_chunks(conn, log)
    tids = thread_candidates(conn, limit, since, ids, newest_first, opts.posts, opts.subs, opts.min_age)
    log(f"{len(tids):,} thread(s) with items due, {len(inflight)} batch(es) in flight, cap ${budget.max:.2f}")
    queue = _ChunkQueue(conn, opts, tids, batch_size, log)
    # However the loop ends (done, the cap, a fatal or lasting transient error,
    # Ctrl-C), what was built and not sent, and the threads never reached, are
    # counted, so the closing line says what is left. A refused submission
    # stays in the queue, so it is counted; an ambiguous one is pending, and
    # the next run settles it.
    try:
        _run_batches(conn, cl, budget, queue, inflight, max_inflight, poll_seconds, log, sleep, stats)
    finally:
        queue.close(stats)
    return stats


# ---------------------------------------------------------------- redo of cut members
# Until MEMBER_CHARS, thread mode cut a chunk's own comments at 1,500
# characters, so a long list of places lost its tail. --redo-cut-before T
# extracts those comments again, with the thread prompt in use and under the
# same cap and ceiling, and replaces their mentions. They were read under
# either of the prompt's hashes (prompt_v6.thread_hashes_read): the one before
# better_than and worse_than is what most of them have.
OLD_MEMBER_CHARS = 1500


def redo_candidates(conn, before, tids=None, subs=None):
    """{thread_id: [comment ids]} of the thread-mode comments read with the old cut.

    Done under the thread prompt, by either of its hashes, before `before`, longer than OLD_MEMBER_CHARS
    as the renderer flattens them, with no record of a longer cut in their
    output, not in a batch now, and not already failed MAX_ATTEMPTS times in
    a redo chunk of their own. A redo stores a new extracted_at (after
    `before`) and member_chars in the output, so each of the last three keeps
    a finished, in-flight or hopeless redo from being bought again after a
    restart. A failed redo chunk of several comments does not count against
    them: dense lists together can run a chunk out of its 32k tokens (2- to
    5-comment redo chunks did), so each of its comments is tried alone next
    (build_redo_jobs). `tids`, when given, limits it to those threads, and
    `subs` to those subreddits (the run's, r/FoodNYC by default), so a run
    that does not take r/FoodNYC redoes none of it."""
    with conn.cursor() as cur:
        cur.execute("""
            select s.item_id, c.thread_id, c.body from extraction_state s
            join comments c on c.id = s.item_id
            where s.version = %(v)s and s.kind = 'comment' and s.prompt_hash = any(%(ph)s)
              and s.extracted_at is not null and s.extracted_at < %(before)s
              and s.batch_id is null
              and c.subreddit = any(%(subs)s)
              and (%(tids)s::text[] is null or c.thread_id = any(%(tids)s::text[]))
              and length(c.body) > %(old)s
              and coalesce((s.output->>'member_chars')::int, %(old)s) < %(new)s
              and (select count(*) from extract_chunks k
                   where k.version = %(v)s and k.status = 'failed' and k.id like %(prefix)s
                     and cardinality(k.members) = 1 and s.item_id = any(k.members)) < %(tries)s
            order by c.thread_id, c.created_utc, c.id""",
                    {"v": VERSION,
                     "ph": [h for s in (subs or [subreddits.HOME]) for h in prompt_v6.thread_hashes_read(s)],
                     "before": before, "subs": list(subs) if subs else [subreddits.HOME],
                     "tids": list(tids) if tids is not None else None,
                     "old": OLD_MEMBER_CHARS, "new": prompt_v6.thread.MEMBER_CHARS,
                     "prefix": REDO_PREFIX + "%", "tries": MAX_ATTEMPTS})
        rows = cur.fetchall()
    conn.commit()
    out = {}
    for cid, tid, body in rows:
        if len(prompt_v6.thread._flat(body)) > OLD_MEMBER_CHARS:
            out.setdefault(tid, []).append(cid)
    return out


def _redo_split(conn, ids):
    """Which of these comments were in a redo chunk of several that failed:
    they go out one to a chunk from then on."""
    with conn.cursor() as cur:
        cur.execute("""select distinct m from extract_chunks k, unnest(k.members) as m
                       where k.version = %s and k.status = 'failed' and k.id like %s
                         and cardinality(k.members) > 1 and m = any(%s)""",
                    (VERSION, REDO_PREFIX + "%", list(ids)))
        out = {r[0] for r in cur.fetchall()}
    conn.commit()
    return out


def build_redo_jobs(conn, todo, opts):
    """Chunk jobs for redo_candidates' comments: each thread's ones packed as
    any due comments are, everything else in the thread drawn as context
    (the post too), each chunk with a redo id. A comment whose redo chunk of
    several failed before goes in a chunk by itself."""
    rows = prompt_v6.fetch_thread_rows(conn, list(todo))
    conn.commit()
    split = _redo_split(conn, [c for cs in todo.values() for c in cs])
    jobs = []
    for tid, members in todo.items():
        th = rows.get(tid)
        if th is None:
            continue
        tree = T.Tree(th["comments"])
        chunks = T.chunk_thread(tid, th["comments"], set(members) - split, False, 0.0, opts.soft_comments,
                                opts.soft_tokens, opts.max_comments, tree=tree, lone_chars=opts.lone_chars)
        chunks += [T.Chunk(tid, False, [c]) for c in sorted(set(members) & split, key=lambda c: tree.pos.get(c, 0))]
        for ch in chunks:
            jobs.append(_job(ch, th, tree, opts.effort, new_chunk_id(redo=True)))
    return jobs


def _redo_again(conn, before, tids, opts, waiting=()):
    """Jobs for the comments of these threads whose redo chunk of several just
    failed (and that are not waiting to be sent already), one to a chunk, so
    the run retries them at once instead of leaving them for the next."""
    todo = redo_candidates(conn, before, tids, opts.subs) if tids else {}
    ids = [c for cs in todo.values() for c in cs if c not in waiting]
    split = _redo_split(conn, ids) if ids else set()
    todo = {t: [c for c in cs if c in split] for t, cs in todo.items()}
    return build_redo_jobs(conn, {t: cs for t, cs in todo.items() if cs}, opts)


class _RedoQueue:
    """The redo's batch queue for _run_batches. A redo chunk of several that
    comes back failed has its comments queued again at once, one to a chunk
    (_redo_again); anything else a collected batch hands back is left to the
    next run, whose redo selection picks up again any item still not redone.
    _run_batches' other answers are already stored."""

    def __init__(self, conn, jobs, batch_size, before, opts):
        self.conn, self.jobs, self.batch_size, self.before, self.opts = conn, jobs, batch_size, before, opts

    def take(self, room):
        return _fit(self.jobs[:self.batch_size], room) if self.jobs else None

    def sent(self, batch):
        self.jobs = self.jobs[len(batch):]

    def returned(self, bid, shape, retry):
        if shape != "chunks" or not retry[0]:
            return
        waiting = {i for j in self.jobs for i in j.chunk.members}
        self.jobs = _redo_again(self.conn, self.before, retry[0], self.opts, waiting) + self.jobs


# A direct redo sends its chunks, then the comments of failed chunks of
# several one to a chunk, then those once more if they fail alone.
REDO_PASSES = 3


def run_redo(conn, cl, budget, opts, before, batch=False, batch_size=BATCH_SIZE, max_inflight=MAX_INFLIGHT,
             poll_seconds=POLL_SECONDS, workers=WORKERS, log=print, sleep=time.sleep, stats=None):
    """Extract again, under the run's cap and ceiling, the comments thread
    mode read with the old cut before `before` (redo_candidates). Through
    batches it first settles pending submissions and collects every batch
    in flight, as a batch run does, so the run that follows starts clean.
    Each answer replaces the item's mentions of the thread prompt in the
    transaction that records it (Done.replace). A failed chunk of several
    is retried in the same run, one comment to a chunk. Returns Stats."""
    stats = stats or Stats()
    now = dt.datetime.now(dt.timezone.utc)
    if before > now:
        raise SystemExit(f"--redo-cut-before {before.isoformat()} is in the future: it must be a time after the "
                         "last extraction with the old cut and no later than now")
    inflight = []
    if batch:
        sleep = _keeping_alive(conn, sleep)    # every wait from here on keeps the lock's connection open
        _settle_pending(conn, cl, log, sleep)
        inflight = _reattach(conn, budget, log)
    todo = redo_candidates(conn, before, subs=opts.subs)
    jobs = build_redo_jobs(conn, todo, opts)
    log(f"redo of comments cut at {OLD_MEMBER_CHARS:,} characters before {before:%Y-%m-%d %H:%M}Z: "
        f"{sum(len(v) for v in todo.values()):,} comment(s) in {len(todo):,} thread(s), {len(jobs):,} chunk(s)")
    if batch:
        queue = _RedoQueue(conn, jobs, batch_size, before, opts)
        try:
            _run_batches(conn, cl, budget, queue, inflight, max_inflight, poll_seconds, log, sleep, stats)
        finally:
            stats.refused += sum(len(j.chunk) for j in queue.jobs)
            stats.threads_open |= {j.chunk.thread_id for j in queue.jobs}
        return stats
    stop = threading.Event()
    for _ in range(REDO_PASSES):
        if not jobs or stop.is_set():
            break
        retry = _direct_chunks(conn, cl, budget, jobs, workers, stats, stop, threading.Event(), log)
        jobs = _redo_again(conn, before, sorted(retry), opts)
    return stats


def dry_run_threads(conn, opts, limit=None, since=None, ids=None, newest_first=False, show=2, log=print):
    """Chunk, render and price what a thread-mode run would send. Reads only.

    Prices are batch prices for every chunk at both efforts: typical (the
    measured output for the chunk's size, anthropic_v6.thread_output_tokens, with the
    system prompt all cached and all fresh) and the worst case the cap
    holds (all input as cache writes, all 32k out)."""
    conn.rollback()
    conn.set_session(readonly=True)
    try:
        return _dry_run_threads(conn, opts, limit, since, ids, newest_first, show, log)
    finally:
        conn.rollback()
        conn.set_session(readonly=False)


def _dry_run_threads(conn, opts, limit, since, ids, newest_first, show, log):
    tids = thread_candidates(conn, limit, since, ids, newest_first, opts.posts, opts.subs, opts.min_age)
    chunks, alone, shown = [], 0, 0
    t = {"user_chars": 0, "context_chars": 0, "context_lines": 0, "worst": 0.0,
         "medium": [0.0, 0.0], "low": [0.0, 0.0]}
    for start in range(0, len(tids), THREAD_PAGE):
        jobs, a = build_thread_jobs(conn, tids[start:start + THREAD_PAGE], opts, write=False, log=log)
        alone += len(a)
        for j in jobs:
            chunks.append(j.chunk)
            t["user_chars"] += len(j.user)
            head = j.user.split(prompt_v6.thread.CONTEXT_HEADER, 1)
            if len(head) == 2:
                block = head[1].split("\n\n", 1)[0]
                t["context_chars"] += len(block)
                t["context_lines"] += block.count("\n")
            t["worst"] += j.worst(batch=True)
            for effort in ("medium", "low"):
                out = AV.thread_output_tokens(effort, len(j.chunk))
                t[effort][0] += AV.estimate(j.system, j.user, batch=True, cached=True, output_tokens=out)
                t[effort][1] += AV.estimate(j.system, j.user, batch=True, cached=False, output_tokens=out)
            if shown < show:
                shown += 1
                log(f"--- {j.chunk.thread_id} chunk of {len(j.chunk)} item(s) (prompt {j.prompt_hash})\n{j.user}\n")
    s = T.stats(chunks)
    if not s["chunks"] and not alone:
        log("nothing due")
        return {"threads": len(tids), **s}
    n = s["items"]
    log(f"threads: {len(tids):,}, chunks: {s['chunks']:,}, items: {n:,} ({s.get('posts', 0):,} posts as item [0])"
        + (f", plus {alone:,} item(s) owed a retry alone" if alone else ""))
    if s["chunks"]:
        log(f"items per chunk: min {s['min']}, p50 {s['p50']}, p90 {s['p90']}, max {s['max']} "
            f"(soft {opts.soft_comments} items / {opts.soft_tokens} tokens, hard max {opts.max_comments})")
        log(f"quoted context: {t['context_lines']:,} line(s), {t['context_chars']:,} of {t['user_chars']:,} "
            f"user-message characters ({t['context_chars'] / max(t['user_chars'], 1):.1%})")
        for effort in ("medium", "low"):
            c, f = t[effort]
            log(f"batch, effort {effort}: typical ${c:.2f} (cached) to ${f:.2f} (uncached), "
                f"${c / n * 1000:.3f}-${f / n * 1000:.3f} per 1,000 items")
        log(f"worst case the cap holds (any effort): ${t['worst']:.2f}; direct calls cost twice the batch price")
    return {"threads": len(tids), "alone": alone, **s, **{k: v for k, v in t.items()}}


# ---------------------------------------------------------------- dry run
def dry_run(conn, kinds=KINDS, limit=None, since=None, ids=None, max_chars=None, show=2, log=print,
            subs=None):
    """Render and price what a run would send. Reads only; no API call.

    Three prices per kind: the worst case the cap reserves, and a typical
    cost at the benchmark's measured rate with the system prompt all cached
    and all fresh (a batch caches on a best-effort basis, so the truth is in
    between). Batch prices are half the direct ones.
    """
    conn.rollback()
    conn.set_session(readonly=True)
    try:
        return _dry_run(conn, kinds, limit, since, ids, max_chars, show, log, subs)
    finally:
        conn.rollback()
        conn.set_session(readonly=False)


def _dry_run(conn, kinds, limit, since, ids, max_chars, show, log, subs=None):
    totals = {}
    left = limit
    for kind in kinds:
        if left is not None and left <= 0:
            break
        todo = candidate_ids(conn, kind, left, since, ids, max_chars if kind == "comment" else None, subs=subs)
        if left is not None:
            left -= len(todo)
        t = totals.setdefault(kind, {"n": 0, "chars": 0, "worst": 0.0, "cached": 0.0, "fresh": 0.0})
        shown = 0
        for start in range(0, len(todo), 2000):
            for it in render_items(conn, kind, todo[start:start + 2000]):
                t["n"] += 1
                t["chars"] += len(it.user)
                t["worst"] += it.worst(batch=True)
                t["cached"] += AV.estimate(it.system, it.user, batch=True, cached=True)
                t["fresh"] += AV.estimate(it.system, it.user, batch=True, cached=False)
                if shown < show:
                    shown += 1
                    log(f"--- {it.id} ({kind}, prompt {it.prompt_hash})\n{it.user}\n")
    n = sum(t["n"] for t in totals.values())
    for kind, t in totals.items():
        if t["n"]:
            log(f"{kind}s: {t['n']:,}, user message avg {t['chars'] / t['n']:,.0f} chars | batch: typical "
                f"${t['cached']:.2f} (cached) to ${t['fresh']:.2f} (uncached), worst case ${t['worst']:.2f}; "
                f"direct: twice that")
    if n:
        cached = sum(t["cached"] for t in totals.values())
        fresh = sum(t["fresh"] for t in totals.values())
        log(f"total {n:,} items: batch ${cached:.2f}-${fresh:.2f} "
            f"(${cached / n * 1000:.2f}-${fresh / n * 1000:.2f} per 1,000); "
            f"a --max-usd below the worst case still runs, in smaller sub-batches")
    else:
        log("nothing due")
    return totals


# ---------------------------------------------------------------- status, switch
def status(conn, log=print):
    with conn.cursor() as cur:
        cur.execute("select read_version, updated_at from extraction_settings")
        row = cur.fetchone()
        log(f"board reads: {row[0] if row else 'legacy'}" + (f" (since {row[1]:%Y-%m-%d %H:%M})" if row else ""))
        cur.execute("""select kind,
                              count(*) filter (where extracted_at is not null),
                              count(*) filter (where extract_error is not null),
                              count(*) filter (where batch_id is not null and extracted_at is null),
                              count(*) filter (where extracted_at is null and extract_error is null
                                               and batch_id is null),
                              coalesce(sum(cost_usd), 0)
                       from extraction_state where version = %s group by kind order by kind""", (VERSION,))
        for kind, done, err, inb, queued, cost in cur.fetchall():
            log(f"{kind}s: {done:,} done, {err:,} parked, {inb:,} in a batch, {queued:,} owed a retry, "
                f"${float(cost):.2f} spent")
        cur.execute("""select split_part(extract_error, ':', 1), count(*) from extraction_state
                       where version = %s and extract_error is not null group by 1 order by 2 desc""",
                    (VERSION,))
        for code, n in cur.fetchall():
            log(f"  error {code}: {n:,}")
        cur.execute("""select status, count(*), coalesce(sum(hold_usd), 0), coalesce(sum(cost_usd), 0)
                       from extract_batches where version = %s group by 1 order by 1""", (VERSION,))
        for st, n, hold, cost in cur.fetchall():
            log(f"batches {st}: {n}, held ${float(hold):.2f}, cost ${float(cost):.2f}")
        cur.execute("""select count(*) from mentions where schema_version = %s""", (prompt_v6.SCHEMA_VERSION,))
        log(f"v6 mention rows: {cur.fetchone()[0]:,}")
        # Which prompt did what: comment mode, post mode and thread mode each
        # stamp their own hash, and --reset-hash works by it.
        cur.execute("""select kind, prompt_hash, count(*) filter (where extracted_at is not null),
                              count(*) filter (where extract_error is not null),
                              count(*) filter (where batch_id is not null and extracted_at is null),
                              coalesce(sum(cost_usd), 0)
                       from extraction_state where version = %s group by 1, 2 order by 1, 2""", (VERSION,))
        names = {ph: f"{mode} mode, r/{sub}" for ph, (mode, sub) in prompt_v6.all_hashes().items()}
        for kind, ph, done, err, inb, cost in cur.fetchall():
            log(f"  {kind}s under {ph} ({names.get(ph, 'an earlier prompt')}): {done:,} done, {err:,} parked, "
                f"{inb:,} in a batch, ${float(cost):.2f}")
        cur.execute("""select status, fallback, effort, count(*), coalesce(sum(cardinality(members)), 0),
                              coalesce(sum(cost_usd), 0), coalesce(sum(bad_ids), 0)
                       from extract_chunks where version = %s group by 1, 2, 3 order by 1, 2, 3""", (VERSION,))
        for st, fb, effort, n, items, cost, bad in cur.fetchall():
            what = {"queued": "queued (a retry owed; the next run retires any with nothing due)",
                    "batched": "in a batch", "done": "answered",
                    "failed": "failed, items sent alone" if fb else "failed, split in half",
                    "dropped": "dropped (nothing left due)"}[st]
            log(f"thread chunks {what}, effort {effort}: {n:,} chunk(s), {items:,} item(s), "
                f"${float(cost):.2f}" + (f", {bad:,} mention(s) dropped for a bad id" if bad else ""))
    conn.rollback()


def set_read_version(conn, version, refresh_views=True, log=print):
    """The board's switch: which extraction live_mentions (and so scoring and
    the API) reads. Refreshes the scoring views straight after, so the
    materialized board and the API's direct reads agree again.

    Not one transaction, on purpose: momentum_windows cannot refresh
    concurrently, and inside one transaction its exclusive lock would block
    every board read until the last view was done. So there is a window, as
    long as the refresh (minutes), in which the API's direct reads (a place's
    mention list, dishes, the feed's places) already show the new extraction
    while the leaderboard still ranks the old one. Flip at a quiet hour."""
    with conn.cursor() as cur:
        cur.execute("update extraction_settings set read_version = %s, updated_at = now()", (version,))
        if cur.rowcount == 0:
            cur.execute("insert into extraction_settings (read_version) values (%s)", (version,))
    conn.commit()
    log(f"board now reads {version} mentions")
    if refresh_views:
        import refresh
        refresh.refresh_views(conn)


# --read v6 refuses while more than this share of v6 items is parked: a board
# missing that many comments' mentions is a worse board, and parked items
# mostly need a look (and --retry-errors), not a flip.
FLIP_MAX_PARKED_SHARE = 0.002


# The old poller keeps extracting (and setting extracted_at) until it is
# switched to v6, right after the flip, so the newest of its comments can be
# a pass or two ahead of the last v6 sweep. The check forgives those, and
# only those.
FLIP_GRACE = dt.timedelta(hours=2)


def flip_check(conn, grace=FLIP_GRACE):
    """What --read v6 checks before it flips: {"missing", "recent", "parked",
    "done", "max_parked"} and a list of reasons to refuse (empty when it may go).

    missing is every r/FoodNYC comment the old extractor read (extracted_at
    set) more than `grace` ago that v6 has not finished: no state row, owed a
    retry, or in a batch. Those comments' mentions would disappear from the
    board at the flip. recent is the same for the last `grace`, which the old
    poller is still adding to; it is reported, not refused. Comments now
    [deleted]/[removed]/blank are not counted (v6 never takes them), and
    parked ones are counted apart, against the threshold."""
    with conn.cursor() as cur:
        cur.execute("""select count(*) filter (where c.extracted_at < now() - %s),
                              count(*) filter (where c.extracted_at >= now() - %s)
                       from comments c
                       left join extraction_state s on s.item_id = c.id and s.version = %s
                       where c.subreddit = %s and c.extracted_at is not null
                         and btrim(c.body) not in ('', '[deleted]', '[removed]')
                         and (s.item_id is null or (s.extracted_at is null and s.extract_error is null))""",
                    (grace, grace, VERSION, subreddits.HOME))
        missing, recent = cur.fetchone()
        cur.execute("""select count(*) filter (where extract_error is not null),
                              count(*) filter (where extracted_at is not null)
                       from extraction_state where version = %s""", (VERSION,))
        parked, done = cur.fetchone()
    conn.commit()
    max_parked = int(FLIP_MAX_PARKED_SHARE * (done + parked))
    out = {"missing": missing, "recent": recent, "parked": parked, "done": done, "max_parked": max_parked}
    reasons = []
    if missing:
        hours = grace.total_seconds() / 3600
        reasons.append(f"{missing:,} r/FoodNYC comment(s) the old extractor read over {hours:g}h ago have no "
                       "finished v6 extraction (run the catch-up: extract_v6.py --batch --max-usd N with no "
                       "--since, then extract_v6.py --max-usd 1)")
    if parked > max_parked:
        reasons.append(f"{parked:,} v6 item(s) are parked, over the {max_parked:,} allowed "
                       f"({FLIP_MAX_PARKED_SHARE:.1%} of {done + parked:,}); see --status, then --retry-errors")
    return out, reasons


# reset_hash's step that takes reset items off every `alone` list. Only failed
# fallback rows have one, and the predicate implies extract_chunks_fallback_idx's
# (where fallback), so each 5,000-item part reads that small index rather than
# scanning the whole table.
_UNROUTE_ALONE = """
    update extract_chunks set alone = array(select a from unnest(alone) as a where a <> all(%(ids)s::text[])),
                              updated_at = now()
    where version = %(v)s and fallback and status = 'failed' and alone && %(ids)s::text[]"""


def reset_hash(conn, prompt_hash, kinds=KINDS, yes=False, chunk=5000, log=print):
    """Undo every v6 extraction made with this prompt hash, so the items are
    due again (and go out under the current prompt): their mention rows and
    their extraction_state rows are deleted, `chunk` items per transaction,
    an item's mentions and its state row in the same one, so an interruption
    never leaves an item marked done with its mentions gone. Old (legacy)
    rows are never touched: only schema_version 6 rows are.

    Refuses while any item of that hash is in a batch (pending, submitted or
    lost): its answers would come back to nothing, or the batch would be paid
    for twice. Without yes=True it only counts. Returns (items, mentions)."""
    kinds = list(kinds)
    with conn.cursor() as cur:
        # Any item attached to a batch, done ones included: a redo's batch
        # carries items that are done, and would write them back on collection.
        cur.execute("""select count(*) filter (where batch_id is not null),
                              count(*)
                       from extraction_state where version = %s and prompt_hash = %s and kind = any(%s)""",
                    (VERSION, prompt_hash, kinds))
        inflight, items = cur.fetchone()
        # A redo's items keep the hash they were first read under until its
        # answer is stored (_submit), so what is out under this one is asked
        # of the batched chunks too.
        cur.execute("""select count(distinct s.item_id)
                       from extract_chunks k
                       join extraction_state s on s.item_id = any(k.members) and s.version = k.version
                       where k.version = %s and k.status = 'batched' and k.prompt_hash = %s
                         and s.prompt_hash <> k.prompt_hash and s.batch_id is not null and s.kind = any(%s)""",
                    (VERSION, prompt_hash, kinds))
        inflight += cur.fetchone()[0]
        cur.execute("""select count(*) from mentions
                       where schema_version = %s and prompt_hash = %s
                         and ((comment_id is not null and 'comment' = any(%s))
                              or (comment_id is null and 'post' = any(%s)))""",
                    (prompt_v6.SCHEMA_VERSION, prompt_hash, kinds, kinds))
        mentions = cur.fetchone()[0]
    conn.commit()
    log(f"prompt {prompt_hash} ({', '.join(kinds)}): {items:,} item(s) in extraction_state, "
        f"{mentions:,} v6 mention row(s)")
    if inflight:
        raise SystemExit(f"{inflight:,} item(s) of prompt {prompt_hash} are in a batch (pending, submitted or "
                         "lost): let it finish (re-run to collect) or settle it with --resolve-pending / "
                         "--drop-batch first")
    if not yes:
        log("nothing deleted; re-run with --yes to delete them and queue the items again")
        return items, mentions
    with conn.cursor() as cur:
        cur.execute("select item_id, kind from extraction_state where version = %s and prompt_hash = %s "
                    "and kind = any(%s) order by item_id", (VERSION, prompt_hash, kinds))
        todo = cur.fetchall()
    conn.commit()
    gone_items = gone_mentions = 0
    for start in range(0, len(todo), chunk):
        part = todo[start:start + chunk]
        cids = [i for i, k in part if k == "comment"]
        tids = [i for i, k in part if k == "post"]
        with conn.cursor() as cur:
            cur.execute("""delete from mentions where schema_version = %s and prompt_hash = %s
                           and comment_id = any(%s)""", (prompt_v6.SCHEMA_VERSION, prompt_hash, cids))
            gone_mentions += cur.rowcount
            cur.execute("""delete from mentions where schema_version = %s and prompt_hash = %s
                           and comment_id is null and thread_id = any(%s)""",
                        (prompt_v6.SCHEMA_VERSION, prompt_hash, tids))
            gone_mentions += cur.rowcount
            cur.execute("delete from extraction_state where version = %s and prompt_hash = %s "
                        "and item_id = any(%s)", (VERSION, prompt_hash, cids + tids))
            gone_items += cur.rowcount
            # A reset item starts afresh: a failed half that once sent it out
            # alone routes it no longer, and it is chunked like any due item.
            cur.execute(_UNROUTE_ALONE, {"v": VERSION, "ids": cids + tids})
        conn.commit()
        log(f"  {min(start + chunk, len(todo)):,} / {len(todo):,} item(s) reset")
    # Rows of that hash whose state row is gone or names another hash (an
    # item since re-extracted under a newer prompt): the view already hides
    # them; delete them too, by id, in chunks.
    with conn.cursor() as cur:
        cur.execute("""select id from mentions where schema_version = %s and prompt_hash = %s
                         and ((comment_id is not null and 'comment' = any(%s))
                              or (comment_id is null and 'post' = any(%s)))""",
                    (prompt_v6.SCHEMA_VERSION, prompt_hash, kinds, kinds))
        stray = [r[0] for r in cur.fetchall()]
    conn.commit()
    for start in range(0, len(stray), chunk):
        with conn.cursor() as cur:
            cur.execute("delete from mentions where id = any(%s)", (stray[start:start + chunk],))
            gone_mentions += cur.rowcount
        conn.commit()
    # Queued halves of that prompt's chunks would send its items as halves of
    # an old failure; the items start afresh instead.
    with conn.cursor() as cur:
        cur.execute("""update extract_chunks set status = 'dropped', updated_at = now(), finished_at = now()
                       where version = %s and prompt_hash = %s and status = 'queued'""", (VERSION, prompt_hash))
        dropped = cur.rowcount
    conn.commit()
    log(f"reset prompt {prompt_hash}: {gone_items:,} item(s) are due again, {gone_mentions:,} mention row(s) "
        f"deleted" + (f", {dropped:,} queued chunk(s) dropped" if dropped else ""))
    return gone_items, gone_mentions


def restore_unkeyed(conn, yes=False, log=print):
    """Store the mentions that were dropped for a name with no Latin key.

    Until normalize_entity kept other scripts, a name such as 불짬뽕 made an
    empty entity_key and no mentions row, though the item was marked done
    and the model's answer kept in extraction_state.output. This writes
    those mentions from the stored answers, under the key normalize_entity
    gives them now and the item's own prompt hash, with no API call; nothing
    else of the item changes. Only names whose Latin key is empty: a name
    keyed by a fragment before ("산수갚산 2" as "2") has its row already,
    and a second under the new key would count it twice, so stored rows are
    never re-keyed. Rows already there are left alone (the insert's conflict
    target), so it can be run again. Counts only, unless yes. Returns
    (items, mention rows)."""
    with conn.cursor() as cur:
        # A cheap first cut in SQL: a name with no ASCII letter or digit, or
        # with anything outside ASCII. latin_key below is the real test (Ñ
        # alone keys as "n"; "and 鹿" as nothing).
        cur.execute("""select item_id, kind, prompt_hash, output from extraction_state s
                       where version = %s and extracted_at is not null
                         and jsonb_typeof(output->'mentions') = 'array'
                         and exists (select 1 from jsonb_array_elements(output->'mentions') m
                                     where coalesce(m->>'name', '') !~ '[A-Za-z0-9]'
                                        or m->>'name' ~ '[^[:ascii:]]')""", (VERSION,))
        rows = cur.fetchall()
    conn.commit()
    by_kind, items = {}, set()
    for item_id, kind, ph, output in rows:
        it = Item(kind, item_id, None, None, ph)
        for m in output["mentions"]:
            name = m.get("name") if isinstance(m, dict) else None
            if not isinstance(name, str) or extract.latin_key(name.strip()):
                continue
            r = mention_row(it, m)
            if r:
                by_kind.setdefault(kind, {}).setdefault((item_id, r["entity_key"]), r)
                items.add(item_id)
    n = sum(len(v) for v in by_kind.values())
    if not yes:
        log(f"{len(items):,} done item(s) have {n:,} mention(s) named in another script and not stored; "
            "--yes stores them")
        return len(items), 0
    written = 0
    with conn.cursor() as cur:
        for kind, rs in by_kind.items():
            got = execute_values(cur, _INSERT.format(target=_TARGET[kind]),
                                 [[r[c] for c in COLUMNS] for r in rs.values()], page_size=len(rs), fetch=True)
            written += len(got)
    conn.commit()
    log(f"{len(items):,} item(s): {written:,} mention row(s) stored ({n - written:,} were there already)")
    return len(items), written


def active_key(conn, log=print):
    """The key the stored switch names, 'main' or 'backup' (extraction_key).
    'main' when the table is not there yet (a database from before the
    backup key): the switch then works for the run and is not remembered."""
    try:
        with conn.cursor() as cur:
            cur.execute("select active from extraction_key")
            row = cur.fetchone()
        conn.commit()
    except psycopg2.errors.UndefinedTable:
        conn.rollback()
        log("  extraction_key is missing (apply extract_v6_schema.sql): starting on the main key, and a "
            "switch to the backup will not be remembered")
        return "main"
    return row[0] if row else "main"


def store_active_key(name):
    """Flip the stored switch. On a connection of its own: the switch
    happens inside a request, on a worker thread in direct runs, while the
    run's connection may be in the middle of a transaction."""
    conn = db.connect()
    try:
        with conn.cursor() as cur:
            cur.execute("""insert into extraction_key (active) values (%s)
                           on conflict (only_row) do update set active = excluded.active, updated_at = now()""",
                        (name,))
        conn.commit()
    finally:
        conn.close()


def connect_api(conn, log=print):
    """The API client for a run (anthropic_v6.connect): with a backup key
    set, both keys, starting on the one the stored switch names and storing
    every switch."""
    if not AV.backup_key():
        return AV.connect(log=log)
    cl = AV.connect(log=log, start=active_key(conn, log), on_switch=store_active_key)
    if isinstance(cl, AV.Keys):
        log(f"two API keys: on the {cl.name()} key; the other takes over when it runs out of spend")
    return cl


def read_version(conn):
    with conn.cursor() as cur:
        cur.execute("select read_version from extraction_settings")
        row = cur.fetchone()
    conn.commit()
    return row[0] if row else "legacy"


# ---------------------------------------------------------------- cli
def _parse_since(s):
    if s is None:
        return None
    if s.endswith("d") and s[:-1].isdigit():
        return dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=int(s[:-1]))
    t = dt.datetime.fromisoformat(s)
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def parse_subreddits(value):
    """--subreddit / EXTRACT_SUBREDDITS: names as subreddits.parse reads them
    (a typo refuses the run), r/FoodNYC when unset."""
    return subreddits.parse(value, [subreddits.HOME])


def parse_floors(value, subs=None):
    """--since / EXTRACT_SINCE: None for no floor ("all" too), one time for
    every subreddit, or, in thread mode (`subs` given), SUB=TIME pairs for a
    floor each: {subreddit: time or None}. Pairs must name every subreddit
    the run takes (SUB=all for no floor) and no other, as a typo or an
    addition to the list would otherwise drop a floor without a word."""
    if value is None or not value.strip() or value.strip().lower() == "all":
        return None
    if "=" not in value:
        return _floor(value.strip())
    if subs is None:
        raise SystemExit("--since SUB=TIME is for thread mode, which takes subreddits")
    out = {}
    for part in value.split(","):
        if not part.strip():
            continue
        name, sep, when = part.partition("=")
        if not sep:
            raise SystemExit(f"--since: {part.strip()!r} is not SUB=TIME (give every subreddit its own pair)")
        sub = subreddits.parse(name, [])
        if len(sub) != 1 or sub[0] not in subs:
            raise SystemExit(f"--since: {name.strip()!r} is not one of the subreddits this run takes "
                             f"({', '.join(subs)})")
        if sub[0] in out:
            raise SystemExit(f"--since: {sub[0]} is given twice; give each subreddit one floor")
        w = when.strip()
        out[sub[0]] = None if w.lower() == "all" else _floor(w)
    # A subreddit left out would get no floor and its whole history taken;
    # that has to be asked for in so many words (SUB=all).
    missing = [s for s in subs if s not in out]
    if missing:
        raise SystemExit(f"--since: no floor for {', '.join(missing)}; give each subreddit the run takes its "
                         "own SUB=DATE, or SUB=all for its whole history")
    return out


def _floor(text):
    try:
        return _parse_since(text)
    except ValueError:
        raise SystemExit(f"--since: {text!r} is not a date (YYYY-MM-DD, an ISO time, or Nd)")


def parse_age(value):
    """--min-post-age / EXTRACT_MIN_POST_AGE_HOURS: '48h', '2d' or a number
    of hours, as a timedelta; None when unset."""
    if value is None or not str(value).strip():
        return None
    v = str(value).strip().lower()
    unit = {"h": 1, "d": 24}.get(v[-1])
    try:
        hours = float(v[:-1] if unit else v) * (unit or 1)
    except ValueError:
        raise SystemExit(f"--min-post-age must be hours, like 48h or 2d, not {value!r}")
    if not hours >= 0 or hours == float("inf"):
        raise SystemExit(f"--min-post-age must be zero or more hours, not {value!r}")
    return dt.timedelta(hours=hours)


def _parse_ids(s):
    if not s:
        return None
    if s.startswith("@"):
        with open(s[1:], encoding="utf-8") as f:
            return [x.strip() for x in f if x.strip()]
    return [x.strip() for x in s.split(",") if x.strip()]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--batch", action="store_true", help="use the Message Batches API (half price)")
    ap.add_argument("--max-usd", type=float, help="hard spend cap for this run (required to call the API)")
    ap.add_argument("--dry-run", action="store_true", help="render and price; no API call, no write")
    ap.add_argument("--scope", choices=("comments", "posts", "both"), default="both")
    ap.add_argument("--limit", type=int, help="at most N items this run")
    ap.add_argument("--since", help="only items created on or after this date (YYYY-MM-DD) or in the last Nd; "
                                    "in thread mode also SUB=DATE,SUB=DATE for a floor per subreddit")
    ap.add_argument("--ids", help="only these ids: t1_x,t3_y or @file with one per line")
    ap.add_argument("--max-chars", type=int, help="only comments at most N characters long (the short-comment pilot)")
    ap.add_argument("--workers", type=int, default=WORKERS, help="concurrent direct calls")
    ap.add_argument("--batch-size", type=int, default=BATCH_SIZE)
    ap.add_argument("--max-inflight", type=int, default=MAX_INFLIGHT)
    ap.add_argument("--poll-seconds", type=float, default=POLL_SECONDS)
    ap.add_argument("--retry-errors", action="store_true", help="return parked items to the queue first")
    ap.add_argument("--status", action="store_true", help="print the v6 cursor, errors, batches and spend")
    ap.add_argument("--read", choices=("legacy", "v6"), help="switch what the board reads, then refresh")
    ap.add_argument("--no-refresh", action="store_true",
                    help="leave the scores to the poller, which takes new mentions in within half an hour: for the "
                         "extract-runner, which is deployed by itself and may hold older scoring files than the board's")
    ap.add_argument("--resolve-pending", nargs=2, metavar=("PENDING_ID", "BATCH_ID"),
                    help="settle a submission with an unknown outcome: the batch id the Console shows, "
                         "'none' if it made none, or 'auto' to match the API's batch list")
    ap.add_argument("--drop-batch", metavar="BATCH_ID",
                    help="return a lost batch's items to the queue (only once the Console confirms it is gone)")
    ap.add_argument("--reset-hash", metavar="PROMPT_HASH",
                    help="delete the v6 mentions and cursor rows of this prompt hash (by --scope), so those "
                         "items are extracted again; counts only, unless --yes")
    ap.add_argument("--restore-unkeyed", action="store_true",
                    help="store, from the answers on record, the mentions dropped for a name in no Latin letter "
                         "(불짬뽕, Генатсвале); no API call. Counts only, unless --yes")
    ap.add_argument("--yes", action="store_true", help="with --reset-hash or --restore-unkeyed: really write")
    ap.add_argument("--flip-grace-hours", type=float, default=FLIP_GRACE.total_seconds() / 3600,
                    help="with --read v6: forgive comments the old extractor read this recently "
                         "(default 2; it keeps running until the poller is switched)")
    ap.add_argument("--force", action="store_true",
                    help="with --read v6: flip even though v6 has not covered the old extractor's comments "
                         "or too many items are parked")
    th = ap.add_argument_group("thread mode (--mode thread)")
    th.add_argument("--mode", choices=("comment", "thread"), default="comment",
                    help="comment: one request per comment or post (the benchmarked default); thread: one per "
                         "chunk of a thread, the post as item [0] while it is due. With thread, --limit counts "
                         "threads, --ids takes thread ids, --since is on the post's date, and --scope comments "
                         "keeps posts as context only")
    # Thread mode's settings default to None so that comment mode can tell
    # one was given at all, even at its default value, and refuse it.
    th.add_argument("--effort", choices=prompt_v6.THREAD_EFFORTS,
                    help=f"thread mode's effort (default {prompt_v6.THREAD_EFFORT})")
    th.add_argument("--newest-first", action="store_true", help="newest threads first, so a capped run spends "
                                                                "on recent months first")
    th.add_argument("--chunk-comments", type=int,
                    help=f"soft budget: items per chunk (default {T.SOFT_COMMENTS})")
    th.add_argument("--chunk-tokens", type=int,
                    help=f"soft budget: estimated tokens of comment text per chunk (default {T.SOFT_TOKENS})")
    th.add_argument("--chunk-max", type=int,
                    help=f"hard max: comments in one chunk; only bigger reply groups are split "
                         f"(default {T.MAX_COMMENTS})")
    th.add_argument("--subreddit", metavar="NAMES",
                    help=f"the subreddits whose threads are taken (and redone), comma-separated (default "
                         f"{subreddits.HOME}; 'all' is every collected one), in every mode. Each item gets its own "
                         "city's prompt (subreddits.CITIES); only r/FoodNYC's have been graded")
    th.add_argument("--min-post-age", metavar="AGE",
                    help="leave out, whole, every thread whose post is younger than this: 48h, 2d, or hours "
                         "(the daily run's 48h). No upper bound: older threads with anything due are all taken")
    th.add_argument("--redo-cut-before", metavar="TIME",
                    help=f"first extract again the thread-mode comments that were cut at {OLD_MEMBER_CHARS:,} "
                         "characters and finished before TIME (ISO, UTC unless it says), replacing their "
                         "mentions; then the run goes on as usual. Safe to repeat: a redone item is not redone")
    sp = ap.add_argument_group("spend")
    sp.add_argument("--ceiling-usd", type=float,
                    help=f"cumulative ceiling on all v6 spend, recorded plus in flight, checked before every "
                         f"submission; {CEILING_ENV} sets it too, and the stricter of the two wins")
    sp.add_argument("--lock-wait", type=float, default=0.0,
                    help="seconds to wait for another v6 run (the poller's pass) to let go of the lock")
    args = ap.parse_args(argv)
    kinds = {"comments": ("comment",), "posts": ("post",), "both": KINDS}[args.scope]
    thread = args.mode == "thread"
    subs = parse_subreddits(args.subreddit)
    since, ids = parse_floors(args.since, subs if thread else None), _parse_ids(args.ids)
    opts = None
    given = [f for f, v in (("--effort", args.effort), ("--chunk-comments", args.chunk_comments),
                            ("--chunk-tokens", args.chunk_tokens), ("--chunk-max", args.chunk_max),
                            ("--redo-cut-before", args.redo_cut_before), ("--min-post-age", args.min_post_age))
             if v is not None] + (["--newest-first"] if args.newest_first else [])
    args.redo_before = _parse_since(args.redo_cut_before)
    if thread:
        # Posts stay with post mode only if asked: --scope comments. A
        # thread-mode run never takes posts alone; post mode does that.
        if args.scope == "posts":
            raise SystemExit("--mode thread extracts comments, and posts as item [0]; for posts alone use "
                             "--mode comment --scope posts")
        if args.max_chars is not None:
            raise SystemExit("--max-chars is a comment-mode filter")
        sizes = [T.SOFT_COMMENTS if args.chunk_comments is None else args.chunk_comments,
                 T.SOFT_TOKENS if args.chunk_tokens is None else args.chunk_tokens,
                 T.MAX_COMMENTS if args.chunk_max is None else args.chunk_max]
        if min(sizes) < 1:
            raise SystemExit("chunk sizes must be positive")
        opts = ThreadOpts(args.effort or prompt_v6.THREAD_EFFORT, *sizes, posts=args.scope == "both", subs=subs,
                          min_age=parse_age(args.min_post_age))
    elif given:
        raise SystemExit(f"{', '.join(given)}: thread-mode settings (comment mode runs as benchmarked)")

    conn = db.connect()
    require_schema(conn)
    # Each of these returns 0, the exit status, never what the helper returned.
    if args.status:
        status(conn)
        return 0
    if args.dry_run:
        if thread:
            dry_run_threads(conn, opts, args.limit, since, ids, args.newest_first)
        else:
            dry_run(conn, kinds, args.limit, since, ids, args.max_chars, subs=subs)
        return 0
    # Everything below changes v6 state, so it waits for no other v6 run, or
    # for --lock-wait seconds at most (an unattended run started while the
    # poller's pass holds the lock would otherwise just fail).
    give_up = time.monotonic() + max(args.lock_wait, 0.0)
    locked = try_lock(conn)
    while not locked and time.monotonic() < give_up:
        time.sleep(min(15.0, max(give_up - time.monotonic(), 0.0)))
        locked = try_lock(conn)
    if not locked:
        raise SystemExit("another v6 extraction is running (the poller's pass or a manual run); "
                         "try again when it is done")
    try:
        return _main_locked(conn, args, kinds, since, ids, opts, subs)
    finally:
        unlock(conn)


def _main_locked(conn, args, kinds, since, ids, opts=None, subs=None):
    if args.read:
        if args.read == VERSION:
            counts, reasons = flip_check(conn, dt.timedelta(hours=args.flip_grace_hours))
            print(f"v6 coverage: {counts['done']:,} item(s) done, {counts['parked']:,} parked "
                  f"(at most {counts['max_parked']:,}), {counts['missing']:,} old-extractor comment(s) "
                  f"without a finished v6 extraction, and {counts['recent']:,} more from the last "
                  f"{args.flip_grace_hours:g}h (allowed)")
            if reasons and not args.force:
                raise SystemExit("not flipping:\n  " + "\n  ".join(reasons) + "\n(--force flips anyway)")
        set_read_version(conn, args.read)
        return 0
    if args.reset_hash:
        items, mentions = reset_hash(conn, args.reset_hash, kinds, yes=args.yes)
        # Deleting live rows changes what the API reads at once; refresh the
        # materialized board too, as set_read_version does, so the two agree.
        if args.yes and (items or mentions) and read_version(conn) == VERSION:
            import refresh
            print("refreshing scoring views")
            refresh.refresh_views(conn)
        return 0
    if args.drop_batch:
        print(f"{drop_batch(conn, args.drop_batch):,} item(s) of {args.drop_batch} returned to the queue")
        return 0
    if args.restore_unkeyed:
        _, written = restore_unkeyed(conn, yes=args.yes)
        if written and read_version(conn) == VERSION:
            import refresh
            print("refreshing scoring views")
            refresh.refresh_views(conn)
        return 0
    if args.resolve_pending and args.resolve_pending[1] != "auto":
        resolve_pending(conn, *args.resolve_pending)
        return 0

    key = AV.api_key()
    if args.resolve_pending:
        if not key:
            raise SystemExit(f"{AV.KEY_VAR} is not set")
        # The list read backs off when the API refuses it, a wait like a run's.
        found = resolve_pending_auto(conn, connect_api(conn), args.resolve_pending[0],
                                     sleep=_keeping_alive(conn, time.sleep))
        return 0 if found else 4

    if args.max_usd is None:
        raise SystemExit("--max-usd is required: every run that calls the API has a hard cap")
    if not key:
        raise SystemExit(f"{AV.KEY_VAR} is not set (extraction uses its own key and no other)")
    if not args.max_usd > 0:
        raise SystemExit("--max-usd must be above zero")
    # No silent $0 accounting: a model without a full, non-zero price list
    # would make every cap and the ceiling count nothing.
    try:
        AV.check_prices()
    except AV.PriceMissing as e:
        raise SystemExit(str(e))
    limit = ceiling_limit(args.ceiling_usd)
    if args.retry_errors:
        with conn.cursor() as cur:
            cur.execute("""update extraction_state set extract_error = null, attempts = 0, updated_at = now()
                           where version = %s and extract_error is not null and kind = any(%s)""",
                        (VERSION, list(kinds)))
            print(f"cleared {cur.rowcount:,} error(s)")
        conn.commit()

    cl = connect_api(conn)
    keep_spend(conn)
    ceiling = Ceiling(limit, db.connect) if limit is not None else None
    budget = Budget(args.max_usd, ceiling)
    if ceiling is not None:
        recorded, inflight = ceiling.read()
        print(f"ceiling ${limit:.2f}: ${recorded:.4f} recorded, ${inflight:.4f} held for batches in flight, "
              f"${ceiling.room():.4f} of room")
    stats = Stats()
    began = time.time()
    code = 0
    try:
        if args.redo_before is not None:
            run_redo(conn, cl, budget, opts, args.redo_before, args.batch, args.batch_size, args.max_inflight,
                     args.poll_seconds, args.workers, stats=stats)
        if opts is not None and args.batch:
            run_batch_threads(conn, cl, budget, opts, args.limit, since, ids, args.newest_first,
                              args.batch_size, args.max_inflight, args.poll_seconds, stats=stats)
        elif opts is not None:
            run_direct_threads(conn, cl, budget, opts, args.limit, since, ids, args.newest_first, args.workers,
                               stats=stats)
        elif args.batch:
            run_batch(conn, cl, budget, kinds, args.limit, since, ids, args.max_chars,
                      args.batch_size, args.max_inflight, args.poll_seconds, stats=stats, subs=subs)
        else:
            run_direct(conn, cl, budget, kinds, args.limit, since, ids, args.max_chars, args.workers,
                       stats=stats, subs=subs)
    except Tripped:
        code = TRIPPED           # _trip has said why, loudly
    except AV.AmbiguousSubmit as e:
        print(f"\nSTOPPED: a batch submission's outcome is unknown ({e}). It is kept as pending; the "
              "next run matches it against the API's batch list, or use --resolve-pending")
        code = 2
    except (AV.FatalAPIError, AV.TransientAPIError) as e:
        print(f"\nSTOPPED: {type(e).__name__}: {e}\nnothing unsent was marked; fix the cause and re-run")
        code = 2
    except KeyboardInterrupt:
        print("\ninterrupted -- finished items are committed and batches in flight re-attach on the next run")
        code = 130
    print(f"\n{stats.line()}  ({(time.time() - began) / 60:.1f} min)")
    print(f"cap ${budget.max:.2f}: ${budget.spent:.4f} spent, ${sum(budget.held.values()):.4f} "
          f"still held for batches in flight")
    if stats.refused or stats.threads_left:
        where = f" in {len(stats.threads_open):,} thread(s)" if stats.threads_open else ""
        left = f", and {stats.threads_left:,} thread(s) not reached" if stats.threads_left else ""
        print(f"{stats.refused:,} item(s) built and not sent{where}{left}. Re-run to resume (with a higher "
              "--max-usd if the cap stopped it).")
        code = code or 3
    if stats.held_scope:
        # Not the cap: re-running the same command cannot send these.
        print(f"{stats.held_scope:,} comment(s) in {len(stats.held_scope_threads):,} thread(s) wait in queued "
              "chunks that number the post: a thread-mode run with --scope both sends them.")
        code = code or 3
    # Whether the ceiling is what left work undone is read afresh now, not
    # from what refused a request mid-run: room comes back as batches in
    # flight are collected, and a run the cap stopped must still exit 3.
    binds = False
    if ceiling is not None:
        recorded, inflight = ceiling.read()
        print(f"ceiling ${limit:.2f}: ${recorded:.4f} recorded, ${inflight:.4f} still held for batches in flight")
        # Only when a limit refused work: a run that left work for another
        # reason (the scope, threads not reached) is not the ceiling's doing.
        binds = code == 3 and budget.refused_by is not None and budget.ceiling_binds()
        ceiling.close()
    if budget.tripped:
        print(f"\nTRIPWIRE: {budget.tripped}. Exit {TRIPPED}: do not restart until the cause is understood.")
        code = TRIPPED
    elif binds:
        # A restart cannot do more than this run did, so the exit is clean:
        # a restart policy must not loop on it.
        print(f"\nCEILING REACHED: nothing more fits under ${limit:.2f} of v6 spend; stopping cleanly. "
              "Raise the ceiling to go on.")
        code = 0
    if stats.done and read_version(conn) == VERSION and not args.no_refresh:
        import refresh
        print("refreshing scoring views")
        refresh.refresh_views(conn)
    return code


if __name__ == "__main__":
    sys.exit(main() or 0)
