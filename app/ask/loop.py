"""Ask: a Claude model answers a question by calling tools over the site's data.

One request is a manual tool-use loop on the Messages API:

  1. The first look (app/ask/first.py): the lookups any answer to this
     question would begin with, chosen by rules from its words and run
     before the model is asked anything. They are steps of round 0, and what
     they found stands above the reader's message.
  2. The model is sent the conversation, the system prompt (app/ask/prompt.py)
     and the tool definitions (app/ask/tools.py). Four questions in ten it
     answers from the first look, in this one call.
  3. If it asks for tools, every call of that turn runs at once (a "round"),
     and the replies are added together under the reader's message
     (_hand_over).
  4. Repeat until it answers, up to ASK_MAX_ROUNDS model calls. The last
     allowed call, or one the spend cap or the clock forces early, is sent
     with tool_choice "none" and a one-line notice to answer now, so a
     request never ends on a tool call it cannot make.
  5. Every [c:<comment_id>] and [p:<entity_key>] in the answer is checked:
     it must be an id the model was shown in a tool's reply during this
     request, and it must exist in the city. A comment marker that fails is
     removed; a place marker that fails becomes the place's name as plain
     text, so the sentence keeps its subject. The reader is told either way.

The loop never interprets tool output. A reply goes to the model as text and
into the trace; the only thing taken from it is which ids it showed, to
decide what may be cited. find, place and comments say which those are
(look.Reply); sql returns columns and rows, and its ids are read out of
those (harvest).

Replies as text. They go back inside the reader's own message and not as
tool_result blocks, because the model streams an answer as it writes it only
in a turn that follows plain text (_hand_over has the measurement). So the
model's own turns that asked for tools are never sent back, and with them go
their thinking blocks: each call thinks afresh, over all that was found so
far with what was asked beside it. The message only ever grows at its end.

Thinking and effort. Adaptive thinking at effort "low" by default
(ASK_THINKING, ASK_EFFORT). An earlier Ask ran at "high", because below it
questions were answered with their conditions never checked place by place.
Now the first look and the tools do that checking, each condition at each
place. On 106 questions judged blind "low" did as well as "medium" (3.80 and
3.78 of 4) in 9.5 seconds instead of 12, for a fifth less money.

Caching. The request is ordered tools -> system -> messages. The static
system block carries an explicit breakpoint, so the tool definitions (the
sql tool's schema text is a good part of them) and the prompt are written
once and read from cache by every later round and every later request
within five minutes. A top-level automatic breakpoint also caches the
growing conversation, so round three reads rounds one and two from cache.
The city, the date and the time there ride in a second system block after
the breakpoint.

Time. A request has ASK_SECONDS. Every call but a forced final one must
leave FINAL_RESERVE seconds unused, so when a call or a round of tools runs
long there is still time to ask for the answer; each attempt's timeout is
computed from the time actually left, and no call starts with less than
MIN_CALL seconds.

Refusals. Server-side fallback (`fallbacks: "default"`) is on unless
ASK_FALLBACKS=off: a category the API reroutes (cyber, frontier_llm) is
retried on another model inside the same call; anything else comes back as
stop_reason "refusal" and the reader is told the question was declined.
A fallback answer is priced at the model that actually answered.
"""

import concurrent.futures
import datetime as dt
import json
import logging
import os
import re
import string
import threading
import time
import types
from dataclasses import dataclass, field

import anthropic_v6

from . import first, prompt, tools
from .common import pooled
from .. import narrow, reading
from .look import Reply
from .session import Session

log = logging.getLogger("uvicorn.error")

# Tests point this at tests/fake_anthropic.py.
BASE_URL = None

# USD per token, from the claude-api skill's price table (Nov 2026): input,
# output (thinking included), 5-minute cache writes (1.25x input) and cache
# reads. Only models Ask may run on, or that a fallback may answer with. A
# dated id ("claude-sonnet-5-5-2026...") is priced as its alias (rates()); a
# response from a model that matches nothing here is priced at the dearest
# rates, so spend is never under-counted.
PRICES = {
    "claude-sonnet-5-6": {"in": 2.00e-6, "out": 10.00e-6, "cache_write": 2.50e-6, "cache_read": 0.10e-6},
    "claude-opus-5-6":   {"in": 4.00e-6, "out": 20.00e-6, "cache_write": 5.00e-6, "cache_read": 0.20e-6},
    "claude-sonnet-5-5": {"in": 2.00e-6, "out": 10.00e-6, "cache_write": 2.50e-6, "cache_read": 0.10e-6},
    "claude-sonnet-5":   {"in": 2.00e-6, "out": 10.00e-6, "cache_write": 2.50e-6, "cache_read": 0.20e-6},
    "claude-opus-5-5":   {"in": 4.00e-6, "out": 20.00e-6, "cache_write": 5.00e-6, "cache_read": 0.20e-6},
    "claude-opus-5":     {"in": 5.00e-6, "out": 25.00e-6, "cache_write": 6.25e-6, "cache_read": 0.50e-6},
    # Base rates, for prompts up to 100k tokens; an Ask prompt stays far below.
    "claude-haiku-5-5":  {"in": 0.10e-6, "out": 0.50e-6, "cache_write": 0.125e-6, "cache_read": 0.01e-6},
}
_DEAREST = {k: max(p[k] for p in PRICES.values()) for k in ("in", "out", "cache_write", "cache_read")}
# Models that take a mid-conversation {"role": "system"} message. Elsewhere
# the final notice goes as a text block after the tool results.
MID_SYSTEM_MODELS = {"claude-sonnet-5-6", "claude-opus-5-6", "claude-sonnet-5-5", "claude-opus-5-5", "claude-opus-5", "claude-haiku-5-5"}
FALLBACK_BETA = "server-side-fallback-2026-07-01"
EFFORTS = ("low", "medium", "high", "xhigh", "max")
THINKING = ("adaptive", "between_tools")

# Seconds kept at the end of a request for the final model call: no other
# call, and no round of tools, may run into them. Sized for the brief final
# call the clock forces (_params): at effort "low", with at most
# FINAL_MAX_TOKENS of thinking and answer, which at Sonnet's 60-100 output
# tokens a second is 25-40 s in the worst case and much less in the usual
# one, plus a few seconds to read the conversation uncached. Not measured
# (that is a paid call); the ASK_SECONDS budget and this are the levers if
# the logs show final calls timing out. If it still fails, the request ends
# with what was found (_partial), not a 502.
FINAL_RESERVE = 35.0
FINAL_MAX_TOKENS = 2500
# No model call starts with less time than this; a call cut off sooner than
# the model can answer would be paid for and thrown away.
MIN_CALL = 10.0
# The longest any one model call may take.
CALL_TIMEOUT = 90.0
# How long a round waits past its deadline for calls that are just finishing.
WAVE_GRACE = 0.5
# For spend estimates: characters per token for text not yet counted by the
# API (Claude's tokenizer averages near 3.5 on English; 3 over-counts), and
# the output a call is assumed to write before any has been seen.
CHARS_PER_TOKEN = 3.0
ASSUMED_OUTPUT = 2000
# A tool reply past this many characters is cut by the loop. The sql tool caps
# itself at 30,000; the others have only the limits on what one call may ask
# for, and most replies stay far below this.
RESULT_CEILING = 32_000
# Tool calls running at once in this process, across every Ask request. Each
# takes its own short database connections, within Ask's share of the pool
# (common.DB_SLOTS, where the arithmetic is).
TOOL_SLOT_COUNT = int(os.environ.get("ASK_TOOL_SLOTS", "4"))
TOOL_SLOTS = threading.BoundedSemaphore(TOOL_SLOT_COUNT)


class AskError(Exception):
    """`detail` is for the log; `public` is what the reader is told; `wait`
    is how many seconds until asking again could go better."""
    status = 500
    wait = 60.0

    def __init__(self, detail, public=None):
        super().__init__(detail)
        self.detail = detail
        self.public = public or detail


class Unavailable(AskError):
    """Ask is not configured here (no key, an unknown model, broken tools).
    The reader is told only that: the detail names variables and modules."""
    status = 503
    PUBLIC = "Ask is not available on this site right now."

    def __init__(self, detail):
        super().__init__(detail, self.PUBLIC)


class Limited(AskError):
    """A rate or spend limit says no to this request."""
    status = 429

    def __init__(self, detail, public=None, wait=60.0):
        super().__init__(detail, public)
        self.wait = wait


def _until_tomorrow():
    """Seconds to midnight UTC, when both daily limits start over."""
    now = dt.datetime.now(dt.timezone.utc)
    midnight = dt.datetime.combine(now.date() + dt.timedelta(days=1), dt.time(), dt.timezone.utc)
    return (midnight - now).total_seconds()


class Failed(AskError):
    """The model call failed, or produced nothing usable."""
    status = 502


def rates(model):
    """The price list for a model id: exact, else the longest alias the id
    extends ("claude-sonnet-5-5-20261101" is claude-sonnet-5-5, never
    claude-sonnet-5), else None."""
    if model in PRICES:
        return PRICES[model]
    known = [k for k in PRICES if str(model).startswith(k + "-")]
    return PRICES[max(known, key=len)] if known else None


@dataclass(frozen=True)
class Settings:
    key: str = None
    model: str = "claude-sonnet-5-6"
    max_rounds: int = 10
    max_usd: float = 0.25
    daily_usd: float = 5.0
    # What one caller may spend of a day, in this process (Ledger.spent_by).
    # A question is let in while they are under it, so it can end up to one
    # question's max_usd over.                                         TUNE
    caller_daily_usd: float = 1.0
    effort: str = "low"
    thinking: str = "adaptive"
    max_tokens: int = 8000
    seconds: float = 120.0
    tool_seconds: float = 20.0
    tool_workers: int = 4
    fallbacks: bool = True

    @classmethod
    def from_env(cls, env=None):
        """Read every ASK_* variable now, so a change takes effect without a
        code path that caches it. A value that cannot be honoured is a
        configuration error (Unavailable), never a silent default."""
        env = os.environ if env is None else env
        try:
            s = cls(
                key=env.get("ASK_ANTHROPIC_API_KEY") or None,
                model=env.get("ASK_MODEL") or cls.model,
                max_rounds=int(env.get("ASK_MAX_ROUNDS") or cls.max_rounds),
                max_usd=float(env.get("ASK_MAX_USD") or cls.max_usd),
                daily_usd=float(env.get("ASK_DAILY_USD") or cls.daily_usd),
                caller_daily_usd=float(env.get("ASK_CALLER_DAILY_USD") or cls.caller_daily_usd),
                effort=env.get("ASK_EFFORT") or cls.effort,
                thinking=env.get("ASK_THINKING") or cls.thinking,
                max_tokens=int(env.get("ASK_MAX_TOKENS") or cls.max_tokens),
                seconds=float(env.get("ASK_SECONDS") or cls.seconds),
                tool_seconds=float(env.get("ASK_TOOL_SECONDS") or cls.tool_seconds),
                tool_workers=int(env.get("ASK_TOOL_WORKERS") or cls.tool_workers),
                fallbacks=(env.get("ASK_FALLBACKS") or "default").lower() != "off",
            )
        except ValueError as e:
            raise Unavailable(f"Ask is misconfigured: {e}") from None
        s.check()
        return s

    def check(self):
        bad = []
        if rates(self.model) is None:
            bad.append(f"ASK_MODEL {self.model!r} has no prices in app/ask/loop.py")
        if self.effort not in EFFORTS:
            bad.append(f"ASK_EFFORT must be one of {', '.join(EFFORTS)}")
        if self.thinking not in THINKING:
            bad.append(f"ASK_THINKING must be one of {', '.join(THINKING)}")
        if self.thinking == "between_tools" and (not self.model.startswith("claude-sonnet-5-5")
                                                 or self.effort in ("xhigh", "max")):
            bad.append("ASK_THINKING=between_tools needs claude-sonnet-5-5 at effort high or below")
        if self.max_rounds < 1 or self.max_tokens < 1024 or self.tool_workers < 1:
            bad.append("ASK_MAX_ROUNDS, ASK_MAX_TOKENS (1024 or more) and ASK_TOOL_WORKERS must be positive")
        if not (self.max_usd > 0 and self.daily_usd > 0 and self.caller_daily_usd > 0
                and self.tool_seconds > 0
                and self.seconds >= FINAL_RESERVE + 2 * MIN_CALL):
            bad.append("the spend caps must be above zero and ASK_SECONDS at least "
                       f"{FINAL_RESERVE + 2 * MIN_CALL:g}")
        if bad:
            raise Unavailable("Ask is misconfigured: " + "; ".join(bad))


def price(usage, model):
    """Dollars for one response's usage block."""
    p = rates(model)
    if p is None:
        log.warning("ask: priced a response from %s at the dearest known rates", model)
        p = _DEAREST
    u = usage or {}
    return ((u.get("input_tokens") or 0) * p["in"]
            + (u.get("cache_creation_input_tokens") or 0) * p["cache_write"]
            + (u.get("cache_read_input_tokens") or 0) * p["cache_read"]
            + (u.get("output_tokens") or 0) * p["out"])


# --------------------------------------------------------------- storage
class Store:
    """The database side of Ask: today's spend, the log row, and the lookups
    that turn cited ids into comments and places. spent_since and write fail
    soft: a local run is read-only against production and the log table may
    not exist yet, and neither may fail a question. Tests pass a stand-in."""

    def spent_since(self, start):
        """Dollars logged since `start` across every worker, or None when
        the log cannot be read (the Ledger says so, once)."""
        from ..db import fetch_value
        try:
            with pooled() as conn:
                return float(fetch_value(conn, "select coalesce(sum(usd), 0)::float8 from ask_log "
                                               "where created_at >= %s", (start,), 0.0))
        except Exception as e:
            log.debug("ask spend not read: %s", type(e).__name__)
            return None

    def write(self, row):
        """Insert the log row. True when it was stored."""
        from psycopg2.extras import Json

        try:
            with pooled() as conn, conn.cursor() as cur:
                cur.execute("""
                    insert into ask_log (subreddit, signed_in, question, turns, model, rounds,
                                         input_tokens, output_tokens, cache_read_tokens,
                                         cache_write_tokens, usd, ms, outcome, answer, notes, trace)
                    values (%(sub)s, %(signed_in)s, %(question)s, %(turns)s, %(model)s, %(rounds)s,
                            %(input_tokens)s, %(output_tokens)s, %(cache_read_tokens)s,
                            %(cache_write_tokens)s, %(usd)s, %(ms)s, %(outcome)s, %(answer)s,
                            %(notes)s, %(trace)s)
                """, dict(row, notes=Json(row["notes"]), trace=Json(row["trace"])))
            return True
        except Exception as e:
            # As search._keep: a read-only session or no table yet.
            log.debug("ask not logged: %s", type(e).__name__)
            return False

    def resolve(self, sub, comment_ids, keys):
        """({comment_id: row}, {entity_key: place}, {comment_id: [entity_key]})
        for the ids that exist in this city. A deleted comment's permalink is
        null (queries.permalink_sql), as everywhere on the site."""
        from .. import queries
        from ..db import fetch_all
        from ..routers.ledger import display_name
        comments, places, mentioned = {}, {}, {}
        with pooled() as conn:
            if comment_ids:
                for r in fetch_all(conn, f"""
                    select c.id, c.author, c.body, c.score, c.created_utc,
                           {queries.permalink_sql("c")} as permalink,
                           t.id as thread_id, t.title as thread_title
                    from comments c join threads t on t.id = c.thread_id
                    where t.subreddit = %s and c.id = any(%s)
                """, (sub, list(comment_ids))):
                    comments[r["id"]] = r
                for r in fetch_all(conn, """
                    select m.comment_id, w.entity_key
                    from mention_weights w join mentions m on m.id = w.mention_id
                    where w.subreddit = %s and m.comment_id = any(%s)
                    order by m.id
                """, (sub, list(comments))):
                    mentioned.setdefault(r["comment_id"], []).append(r["entity_key"])
            want = set(keys) | {k for ks in mentioned.values() for k in ks}
            if want:
                for r in fetch_all(conn, """
                    select entity_key, official_name, cuisine, boroughs[1] as borough
                    from entity_leaderboard where subreddit = %s and entity_key = any(%s)
                """, (sub, list(want))):
                    r["name"] = display_name(r.pop("official_name"), r["entity_key"])
                    places[r["entity_key"]] = r
        return comments, places, mentioned


STORE = Store()


class Ledger:
    """Today's Ask spend, for the daily cap, as well as two workers that
    share nothing but the database can know it.

    The total is the log table's sum for today (UTC), read at most every
    READ_EVERY seconds, plus what this process spent that the last read
    cannot include: requests still running, rows logged since, and rows that
    could not be logged at all. So with the table in place the cap holds
    across workers and restarts, overshooting by at most what the other
    worker spends in its running requests and its last READ_EVERY seconds
    (each request is itself capped at ASK_MAX_USD).

    When the table cannot be read (not applied yet, or a read-only role) the
    cap is this process's alone and starts at zero on a restart. That is said
    once at warning level, shows in each trace as daily_cap "per_process",
    and the table is not asked again for RETRY_AFTER seconds, so a missing
    table does not cost a pooled connection on every model round.

    It also keeps what each caller spent today, so one of them cannot use up
    the day for everyone. That part is this process's memory alone: the log
    table says nothing about who asked, and it stays that way.
    """

    READ_EVERY = 15.0
    RETRY_AFTER = 300.0

    def __init__(self):
        self._lock = threading.Lock()
        self._warned = False
        self.shared = None              # True: from the table; False: per process; None: not read yet
        self._reset(None)

    def _reset(self, day):
        self._day = day
        self._db = 0.0
        self._next_read = float("-inf")
        self._since_read = 0.0
        self._unlogged = 0.0
        self._running = {}
        self._owner = {}                # a running request -> its caller
        self._callers = {}              # caller -> dollars finished today

    def _roll(self):
        today = dt.datetime.now(dt.timezone.utc).date()
        if today != self._day:
            running, owner = self._running, self._owner
            self._reset(today)
            self._running, self._owner = running, owner
        return today

    def spent(self, store):
        with self._lock:
            today = self._roll()
            due = time.monotonic() >= self._next_read
            if due:
                # Claimed under the lock, so concurrent requests do not all read.
                self._next_read = time.monotonic() + self.READ_EVERY
        if due:
            start = dt.datetime.combine(today, dt.time(), dt.timezone.utc)
            total = store.spent_since(start)
            with self._lock:
                if total is None:
                    self._next_read = time.monotonic() + self.RETRY_AFTER
                    self.shared = False
                    if not self._warned:
                        self._warned = True
                        log.warning("ask: the daily cap is running per process until ask_log_schema.sql "
                                    "is applied (ask_log could not be read)")
                elif self._day == today:
                    self._db, self._since_read = total, 0.0
                    self.shared, self._warned = True, False
        with self._lock:
            self._roll()
            return self._db + self._since_read + self._unlogged + sum(self._running.values())

    def spent_by(self, caller):
        """Dollars this caller has spent today in this process, their
        running questions included."""
        with self._lock:
            self._roll()
            return self._callers.get(caller, 0.0) + sum(
                usd for token, usd in self._running.items() if self._owner.get(token) == caller)

    def start(self, caller=None):
        token = object()
        with self._lock:
            self._running[token] = 0.0
            if caller is not None:
                self._owner[token] = caller
        return token

    def update(self, token, usd):
        with self._lock:
            if token in self._running:
                self._running[token] = usd

    def finish(self, token, usd, logged):
        with self._lock:
            self._running.pop(token, None)
            caller = self._owner.pop(token, None)
            self._roll()
            if caller is not None and usd > 0:
                self._callers[caller] = self._callers.get(caller, 0.0) + usd
            if logged:
                self._since_read += usd
            else:
                self._unlogged += usd

    def clear(self):
        with self._lock:
            self._reset(None)


LEDGER = Ledger()


class _Abandoned:
    """Tool calls given up on that are still running in this process. They
    keep their tool slots until they return (see _round), so while too many
    are stuck, new Ask requests are turned away instead of queueing behind
    them for slots that will not come free."""

    def __init__(self):
        self._lock = threading.Lock()
        self.count = 0

    def add(self, n=1):
        with self._lock:
            self.count += n


ABANDONED = _Abandoned()


# --------------------------------------------------------------- the result
@dataclass
class Result:
    """Everything one Ask did. `public()` is the endpoint's body; `trace()`
    is the whole record, for the log, the evaluation harness and the dev
    view's flow (app/ask/flow.py shapes it for a reader).

    Each step and each model call carries `at`, its start in milliseconds
    from the request's start, beside its `ms`; a step's `round` is the model
    call that asked for it, which is what groups them into waves."""
    answer: str = ""
    citations: dict = field(default_factory=dict)
    places: dict = field(default_factory=dict)
    steps: list = field(default_factory=list)      # each with its full result
    calls: list = field(default_factory=list)      # one per model call
    notes: list = field(default_factory=list)
    model: str = ""
    effort: str = ""
    thinking: str = ""
    outcome: str = "failed"
    # Why the loop stopped asking: "finished" (the model wrote its answer),
    # one of FINAL_NOTES' reasons or "empty" (a final call was forced), or
    # "no_answer" / "client_left" when it ended without one.
    stopped: str = ""
    daily_cap: str = "unknown"                      # shared | per_process
    tools_left_out: list = field(default_factory=list)  # unavailable here (dev traces only)
    # What the citation check did to the answer's markers (cite's report).
    citation_check: dict = field(default_factory=dict)
    ms: int = 0
    rounds: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    usd: float = 0.0
    # Of usd, what tools spent outside the model. Nothing today, since every
    # lookup runs in this process; it stays in the trace, whose readers
    # (flow.py, older log rows) know a request's cost by its two parts.
    tool_usd: float = 0.0

    def usage(self):
        return {"rounds": self.rounds,
                "input_tokens": self.input_tokens + self.cache_read_tokens + self.cache_write_tokens,
                "output_tokens": self.output_tokens, "usd": round(self.usd, 6)}

    def public(self):
        """`outcome` lets a client tell an answer from a question that ended
        without one but still returned 200 with its usage: "refused" and
        "incomplete" (_partial)."""
        return {"answer": self.answer, "outcome": self.outcome, "citations": self.citations,
                "places": self.places,
                "steps": [_public_step(s) for s in self.steps],
                "usage": self.usage(), "notes": self.notes}

    def trace(self):
        return {"model": self.model, "effort": self.effort, "thinking": self.thinking,
                "outcome": self.outcome, "stopped": self.stopped, "ms": self.ms, "steps": self.steps,
                "calls": self.calls, "daily_cap": self.daily_cap, "tools_left_out": self.tools_left_out,
                "citation_check": self.citation_check,
                "usage": dict(self.usage(), uncached_input_tokens=self.input_tokens,
                              cache_read_tokens=self.cache_read_tokens,
                              cache_write_tokens=self.cache_write_tokens, usd=self.usd,
                              tool_usd=self.tool_usd)}


def _public_step(step):
    """A tool call as every reader may see it: what was asked and one line
    about what came back, never the reply itself."""
    return {k: step[k] for k in ("tool", "args", "ms", "summary", "error")}


# --------------------------------------------------------------- the client
_clients = {}
_clients_lock = threading.Lock()


def _client(key):
    """One SDK client per key, its own retries off (_send decides). It is
    made by anthropic_v6.client, which also drops ambient ANTHROPIC_*
    variables, as it does for search's parse, so only ASK_ANTHROPIC_API_KEY
    is billed."""
    with _clients_lock:
        cl = _clients.get((key, BASE_URL))
        if cl is None:
            cl = _clients[(key, BASE_URL)] = anthropic_v6.client(key, BASE_URL)
        return cl


class _OutOfTime(Exception):
    pass


class _StreamLate(Exception):
    """A streamed call still sending past the time it was given. A stream's
    timeout is between two events, not for the whole answer, so the loop
    ends an overlong one itself."""


def _send(settings, params, deadline, reserve, on_text=None):
    """One model call, through anthropic_v6.call for its failure sorting
    (FatalAPIError for a 4xx; TransientAPIError for a 429, a 5xx, a timeout
    or a lost connection, with maybe_billed set for the last two).

    One attempt at a time, each with a timeout from the time actually left
    minus `reserve`. A 429 or 5xx (not billed) is tried once more if at
    least MIN_CALL seconds remain after a short wait; a timeout is never
    retried here. The beta messages resource is what takes `fallbacks`, so
    call() is handed an object whose .messages is that resource.

    With `on_text` the call is streamed and each piece of the turn's text is
    handed to it as it arrives; the Message returned is the same. A stream
    that outlives its time is ended and reported as a timeout is: possibly
    billed, never retried here."""
    for attempt in (0, 1):
        left = deadline - reserve - time.monotonic()
        if left < MIN_CALL:
            raise _OutOfTime()
        allowed = min(CALL_TIMEOUT, left)
        cl = _client(settings.key).with_options(timeout=allowed)
        beta = types.SimpleNamespace(messages=cl.beta.messages)
        relay = None
        if on_text is not None:
            end_by = time.monotonic() + allowed

            def relay(event, end_by=end_by):
                if time.monotonic() > end_by:
                    raise _StreamLate()
                if event.type == "content_block_delta" and event.delta.type == "text_delta":
                    on_text(event.delta.text)
        try:
            return anthropic_v6.call(beta, params, attempts=1, log=lambda line: log.warning("ask:%s", line),
                                     retry_ok=lambda: False, stream=relay is not None, on_event=relay)
        except _StreamLate:
            late = anthropic_v6.TransientAPIError(f"the streamed call ran past its {allowed:.0f} s")
            late.maybe_billed = True
            raise late from None
        except anthropic_v6.TransientAPIError as e:
            if attempt or getattr(e, "maybe_billed", False) \
                    or deadline - reserve - time.monotonic() - RETRY_WAIT < MIN_CALL:
                raise
            time.sleep(RETRY_WAIT)


RETRY_WAIT = 1.0


def _params(settings, system, tool_defs, convo, final, brief=False):
    """The request. `brief` is the final call the clock forced: it must fit
    in FINAL_RESERVE, so it asks for a short answer (prompt.FINAL["time"])
    with a smaller max_tokens and, where the thinking mode allows a change,
    effort "low", which is what shortens the thinking before the answer.

    The lower effort is set on the request itself. It restarts the cache of
    the conversation for this one call (the tools and system prompt stay
    cached), costing it the conversation at the uncached rate: a few cents at
    the end of a question that is out of time. The per-message form of an
    effort change would keep the cache, but it takes effect only after a new
    user turn, and here the last one has only grown. Thinking itself stays
    on: Sonnet 5.5 refuses "disabled", and "between_tools" cannot be switched
    on mid-conversation with a change of effort."""
    effort = settings.effort
    if brief and settings.thinking == "adaptive" and EFFORTS.index(effort) > 0:
        effort = "low"
    p = {"model": settings.model,
         "max_tokens": min(settings.max_tokens, FINAL_MAX_TOKENS) if brief else settings.max_tokens,
         "system": system, "tools": tool_defs, "messages": convo,
         "thinking": {"type": settings.thinking},
         "output_config": {"effort": effort},
         "cache_control": {"type": "ephemeral"}}
    if settings.fallbacks:
        p["betas"] = [FALLBACK_BETA]
        p["fallbacks"] = "default"
    if final:
        p["tool_choice"] = {"type": "none"}
    return p


# --------------------------------------------------------------- citeable ids
_REDDIT_ID = re.compile(r"t[13]_[0-9a-z]{1,20}")
_ID_NAMES = {"id", "ids", "key", "keys", "entity_key", "entity_keys", "place", "places"}
# Fields that hold writing, never ids, whatever the writing looks like.
_TEXT_NAMES = {"body", "text", "title", "thread_title", "selftext", "snippet", "quote", "content",
               "summary", "note", "notes", "about", "name", "context", "excerpt"}


def _is_id_name(name):
    """Whether a field (a dict key or an SQL column) holds ids. Tools name
    their fields freely, so this goes by the names the data itself uses
    (comments.id, thread_id, entity_key, mention ids) and their plurals.
    A list of places under a qualified name ("top_places") holds entity keys
    too."""
    n = str(name).lower()
    return n in _ID_NAMES or n.endswith(("_id", "_ids", "_key", "_keys", "_places"))


def _column_names(columns):
    """An SQL-shaped reply's column names, whether it lists them as names,
    as [name, type] pairs or as {"name": ...} objects; None otherwise."""
    if not isinstance(columns, list) or not columns:
        return None
    out = []
    for c in columns:
        if isinstance(c, str):
            out.append(c)
        elif isinstance(c, (list, tuple)) and c and isinstance(c[0], str):
            out.append(c[0])
        elif isinstance(c, dict) and isinstance(c.get("name"), str):
            out.append(c["name"])
        else:
            return None
    return out


# Fields a query may as well name for a thread's title as for its id: only a
# thread id is taken from them, so a title that is nothing but a comment id
# does not make that comment citeable.
_THREAD_NAMES = {"thread", "threads"}
_THREAD_ID = re.compile(r"t3_[0-9a-z]{1,20}")


def _kind(name):
    """True for an id field, False for a text field, "thread" for a field
    whose only ids are thread ids, None for none of these."""
    n = str(name).lower()
    if n in _TEXT_NAMES:
        return False
    if n in _THREAD_NAMES:
        return "thread"
    return True if _is_id_name(name) else None


class _Ordered(dict):
    """A set that remembers the order ids were shown in (harvest calls add)."""

    def add(self, x):
        self.setdefault(x, None)


def harvest(value, out, as_id=None):
    """Add to `out` every id a structured tool result shows in an id position.
    (A reply in plain text brings its own list: look.Reply.)

    The sql tool returns whatever columns the model's query names, with JSON
    in some of their cells, so a field is judged by its name. A
    string is an id when it sits under an id-named field (id, comment_id,
    entity_key, ids, places ...), in an id-named column of an SQL-shaped
    reply ({"columns": [...], "rows": [[...], ...]}), or when the whole
    string is a Reddit id (t1_..., t3_...) under a field that is neither
    (a plain list of ids, say). A text-named field (body, title, snippet,
    summary ...) never yields one, so a comment that quotes t1_abc does not
    make t1_abc citeable."""
    if isinstance(value, str):
        if as_id == "thread":
            if _THREAD_ID.fullmatch(value):
                out.add(value)
        elif as_id or (as_id is None and _REDDIT_ID.fullmatch(value)):
            out.add(value)
    elif isinstance(value, dict):
        cols = _column_names(value.get("columns"))
        rows = value.get("rows")
        tabular = cols is not None and isinstance(rows, list)
        if tabular:
            kinds = [_kind(c) for c in cols]
            for row in rows:
                if isinstance(row, (list, tuple)):
                    for i, cell in enumerate(row[:len(kinds)]):
                        harvest(cell, out, kinds[i])
                else:
                    harvest(row, out)
        for k, v in value.items():
            if not (tabular and k == "rows"):
                harvest(v, out, _kind(k))
    elif isinstance(value, (list, tuple)):
        for v in value:
            harvest(v, out, as_id)


# --------------------------------------------------------------- tools
def summarize(result):
    """One line about a tool's reply, for the reader's list of steps."""
    if isinstance(result, str):
        n = len(set(re.findall(r"\[p:([^\[\]\n]{1,200})\]", result))), len(set(re.findall(r"\bt1_[0-9a-z]+", result)))
        said = [_plural(x, w) for x, w in zip(n, ("place", "comment")) if x]
        return " and ".join(said) if said else "nothing found"
    if isinstance(result, dict):
        for k in ("summary", "about", "note"):
            if isinstance(result.get(k), str) and result[k].strip():
                return " ".join(result[k].split())[:200]
        parts = []
        if isinstance(result.get("row_count"), int):
            parts.append(f"{result['row_count']} rows")
        for k, v in result.items():
            if k in ("notes", "omitted", "filters", "columns") or (k == "rows" and "row_count" in result):
                continue
            if isinstance(v, list):
                parts.append(f"{len(v)} {k}")
            elif k in ("total", "count", "rows", "people", "matches") and isinstance(v, int):
                parts.append(f"{k} {v}")
        if parts:
            return ", ".join(parts)[:200]
    return "done"


GENERIC_FAILURE = ("The tool failed unexpectedly. This is not something you did; try another "
                   "approach or another tool.")
NOT_STARTED_BUSY = ("Not run: the server was busy with other lookups. Trying the same call again "
                    "is reasonable.")
NOT_STARTED_TIME = ("Not run: this round's time ran out before the call could start. Trying it "
                    "again is reasonable, or ask for fewer things at once.")
OUT_OF_TIME = "Not run: this question is out of time. Answer with what you have."


def _overran(seconds):
    return (f"Stopped: it ran for more than {seconds:g} seconds. Narrow it (fewer places or "
            "conditions, tighter filters, a smaller limit) before trying again.")


# Each distinct cause of a tool fault is logged at most once per this many
# seconds: a missing view would otherwise be logged by every question, and a
# once-per-process rule would hide a second, different fault behind it.
LOG_CAUSE_EVERY = 600.0
_logged_causes = {}
_logged_lock = threading.Lock()


def _cause(name, e):
    """A fault's cause without its particulars (numbers, quoted names), so
    one condition is one cause however often it recurs."""
    first = (str(e).strip().splitlines() or [""])[0]
    return (name, type(e).__name__, re.sub(r"\d+|'[^']*'|\"[^\"]*\"", "#", first)[:200])


def _log_fault(name, e, level=logging.WARNING, what="unavailable"):
    key = _cause(name, e)
    now = time.monotonic()
    with _logged_lock:
        if now - _logged_causes.get(key, float("-inf")) < LOG_CAUSE_EVERY:
            return
        _logged_causes[key] = now
        if len(_logged_causes) > 1000:
            _logged_causes.clear()
    log.log(level, "ask: the %s tool is %s: %s", name, what, str(e)[:300])


def _unavailable(name):
    return (f"The {name} tool is unavailable on this site right now. Do not call it again for "
            "this question; use the other tools.")


def _passing(name):
    return (f"The {name} tool failed on our side (the database connection, most likely). "
            "This is not something you did; the same call may work if you try it once more.")


# A tool that fails for a passing reason this many times in one question is
# then treated as unavailable for the rest of it: one retry, as promised.
TRANSIENT_LIMIT = 2


def _run_one(registry, ctx, name, call, args):
    """(status, value) for one call, on a worker thread. status is "ok",
    "error" (value is the message for the model), "unavailable" (value is
    the tool), "busy" (no tool slot came free in time) or "abandoned" (given
    up on before it could start)."""
    call.waiting = True
    if not TOOL_SLOTS.acquire(timeout=max(0.0, call.deadline - time.monotonic())):
        return "busy", None
    try:
        if not ctx.begin(call):
            return "abandoned", None
        module = registry.find(name)
        if module is None:
            return "error", f"There is no tool named {str(name)[:60]!r}. The tools are: {', '.join(registry.names())}."
        if module.TOOL["name"] in ctx.disabled:
            return "unavailable", module.TOOL["name"]
        if not isinstance(args, dict):
            return "error", "Tool input must be a JSON object."
        try:
            return "ok", module.run(call, args)
        except ValueError as e:
            return "error", str(e)[:1000] or "The tool could not use those arguments."
        except (NotImplementedError, RecursionError):
            log.exception("ask: tool %s failed", name)
            return "error", GENERIC_FAILURE
        except tools.ToolUnavailable as e:
            # The tools' word for "cannot run here" (the sql tool's views are
            # missing, or its role is not the restricted one): a fact about
            # the deployment, so the model is told not to try again.
            _log_fault(module.TOOL["name"], e)
            return "unavailable", module.TOOL["name"]
        except RuntimeError as e:
            # A passing fault (a dropped connection, a driver error nobody
            # mapped). The model may try once more; a second one in the
            # same question takes the tool out for the rest of it.
            tool = module.TOOL["name"]
            _log_fault(tool, e, logging.ERROR, "failing")
            if ctx.note_transient(tool) >= TRANSIENT_LIMIT:
                return "unavailable", tool
            return "error", _passing(tool)
        except Exception:
            log.exception("ask: tool %s failed", name)
            return "error", GENERIC_FAILURE
    finally:
        # Released only here, when the call's thread is really done: an
        # overrunning call is still using a database connection, and releasing
        # its slot early would let Ask hold more connections than TOOL_SLOTS
        # promises the rest of the site.
        TOOL_SLOTS.release()
        if ctx.finish(call):
            ABANDONED.add(-1)


def _timed(registry, ctx, name, call, args):
    t = time.monotonic()
    status, value = _run_one(registry, ctx, name, call, args)
    return status, value, int((time.monotonic() - t) * 1000), t


def _round(settings, registry, ctx, calls, deadline, round_no):
    """Run one turn's tool calls together; return (replies, steps), both in
    the order the model asked for them. A reply is {"content": the text for
    the model} with "is_error" when the call failed.

    Each step says how it ended (`status`): "ok"; "error", a message the
    model can act on; "unavailable", the tool cannot run here; "timed_out",
    it started and ran past the round's time; "not_started", it never got to
    run. `message` is what the model was told for any but "ok", `chars` the
    size of the reply it was sent."""
    replies, steps = [], []

    def at(t):
        return max(0, int((t - ctx.started) * 1000))

    def add(b, status, value, ms, start, text=None, result=None, cut=False):
        ok = status == "ok"
        reply = {"content": text if ok else value}
        if not ok:
            reply["is_error"] = True
        replies.append(reply)
        step = {"round": round_no, "id": b.id, "tool": b.name, "args": b.input, "ms": ms,
                "summary": summarize(result) if ok else value[:200], "error": not ok,
                "result": result, "status": status, "at": at(start),
                "chars": len(reply["content"])}
        if not ok:
            step["message"] = value
        if cut:
            step["cut"] = True                  # the model saw only the first RESULT_CEILING
        steps.append(step)

    if deadline - FINAL_RESERVE - time.monotonic() < 1.0:
        now = time.monotonic()
        for b in calls:
            add(b, "not_started", OUT_OF_TIME, 0, now)
        return replies, steps
    wave_deadline = min(time.monotonic() + settings.tool_seconds, deadline - FINAL_RESERVE)
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=min(len(calls), settings.tool_workers),
                                                 thread_name_prefix="ask-tool")
    started = time.monotonic()
    jobs = []
    for b in calls:
        call = ctx.call(wave_deadline)
        jobs.append((b, call, pool.submit(_timed, registry, ctx, b.name, call, b.input)))
    try:
        # One wait for the whole round, not one after another.
        concurrent.futures.wait([f for _, _, f in jobs],
                                timeout=max(0.0, wave_deadline + WAVE_GRACE - time.monotonic()))
        for b, call, fut in jobs:
            ms = int((time.monotonic() - started) * 1000)
            start = started
            if fut.done() and not fut.cancelled():
                status, value, ms, start = fut.result()
            else:
                fut.cancel()
                if ctx.abandon(call):
                    ABANDONED.add(1)
                # Still waiting for a slot when the round ended: the server was busy.
                status, value = ("busy" if call.waiting and not call.started else "abandoned", None)
            if status == "ok":
                text = value.text if isinstance(value, Reply) else json.dumps(value, ensure_ascii=False, default=str)
                cut = len(text) > RESULT_CEILING
                if cut:
                    text = (text[:RESULT_CEILING] + f"\n[The loop cut this reply at {RESULT_CEILING:,} "
                            "characters; ask for less at once.]")
                if isinstance(value, Reply):
                    # Only what the model was shown: an id past the cut was
                    # never seen, and a short place key can stand in any text.
                    found = [i for i in value.ids if not cut or f"[{i}]" in text or f"[p:{i}]" in text]
                    value = text
                else:
                    found = _Ordered()
                    harvest(value, found)
                    if cut:
                        found = [i for i in found if json.dumps(i, ensure_ascii=False) in text]
                for i in found:
                    if i not in ctx.seen:
                        ctx.seen.add(i)
                        ctx.seen_order.append(i)
                add(b, "ok", None, ms, start, text=text, result=value, cut=cut)
            elif status == "error":
                add(b, "error", value, ms, start)
            elif status == "unavailable":
                ctx.disabled.add(value)
                add(b, "unavailable", _unavailable(value), ms, start)
            elif status == "busy":
                add(b, "not_started", NOT_STARTED_BUSY, ms, start)
            elif call.started:
                add(b, "timed_out", _overran(settings.tool_seconds), ms, start)
            else:
                add(b, "not_started", NOT_STARTED_TIME, ms, start)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return replies, steps


def _first_look(settings, registry, ctx, convo, deadline, emit):
    """The lookups an answer would begin with (app/ask/first.py), run before
    the first model call and put above the question, which goes last. Their
    steps are round 0. Never what fails a question: without them the model
    starts from its tools."""
    try:
        if not all(registry.find(n) for n in ("find", "place", "comments")):
            return []
        plan = first.plan(ctx.sub, convo, ctx.today)
        calls = [types.SimpleNamespace(id=f"first_{i}", name=n, input=a) for i, (n, a) in enumerate(plan)]
        emit({"type": "tools", "calls": [{"tool": b.name, "args": b.input} for b in calls]})
        replies, steps = _round(settings, registry, ctx, calls, deadline, 0)
        text = first.shown([(s["tool"], r["content"]) for s, r in zip(steps, replies) if s["status"] == "ok"])
        emit({"type": "steps", "steps": [_public_step(s) for s in steps]})
        if text:
            convo[-1] = {"role": "user", "content": [{"type": "text", "text": text},
                                                     {"type": "text", "text": "The reader's message:\n" + convo[-1]["content"]}]}
        return steps
    except Exception:
        log.exception("ask: the first look failed")
        return []


# --------------------------------------------------------------- citations
MARK = re.compile(r"\[(c|p):([^\[\]\n]{1,300})\]")


# "[they went in March](c:t1_ab)": now and then the model writes what it cites
# as a link. The marker would not be seen as one, and the link leads nowhere.
_LINK = re.compile(r"\[(?![cp]:)([^\[\]\n]+)\]\(([^()\n]*)\)")
_REDDIT = re.compile(r"(?:https?://)?(?:www\.|old\.)?reddit\.com|#|$", re.I)


def unlink(text):
    """The text with each link said in words: a cited id becomes a marker after
    them, a web address or a note stands in brackets, and a link to Reddit's
    front page goes (lib/ask.ts does the same as the answer streams)."""
    def plain(m):
        words, to = m[1], m[2].strip()
        if re.fullmatch(r"(?:c:)?t1_[0-9a-z]+(?:\s*,\s*(?:c:)?t1_[0-9a-z]+)*", to):
            return f"{words} [c:{to.replace('c:', '')}]"
        if to.startswith("p:"):
            return f"[{to}]"
        return words if _REDDIT.match(to) else f"{words} ({to})"
    return _LINK.sub(plain, text)


_GAP_AFTER = re.compile(r"(?:$|[\s.,;:!?)])")


def _close_gap(out, after):
    """A marker was removed and nothing took its place: the spaces before
    it go too when what follows is punctuation, a space or the end, so "a
    claim [c:x], then" reads "a claim, then". Only there: the rest of the
    answer is the model's, spacing included (lib/askMarkup.ts closeGap does
    the same for a citation the frontend cannot show)."""
    if not _GAP_AFTER.match(after):
        return
    i = len(out) - 1
    while i > 0 and out[i] == "":       # past markers removed just before this one
        i -= 1
    if i >= 0:
        out[i] = out[i].rstrip(" \t")


def _plain_name(key):
    """A place's name from its key alone, as the site writes a key with no
    stored name (routers.ledger.display_name)."""
    return string.capwords(key)


def _plural(n, word):
    return f"{n} {word}{'s' if n != 1 else ''}"


def cite(answer, ctx, sub, store, report=None):
    """The answer with every marker checked, and (citations, places, notes).

    `report`, when given, is a dict filled with what the check did, for the
    trace: "kept" and "removed" as [{"kind": "comment" | "place", "id"}],
    each removed one with "why" ("not_shown": the model was never shown the
    id; "not_found": no such comment or place in this city), and
    "lookup_failed" when the lookup itself failed and the shown markers were
    kept unchecked.

    A marker counts only when its id was shown to the model in a tool result
    during this request (ctx.seen) and names a comment or place in this
    city. Each kept marker carries one id: "[c:a, b]" comes back as
    "[c:a][c:b]". A comment marker that fails is removed; a place marker
    that fails is replaced by the key as a plain name. If the lookup itself
    fails, the markers the model was shown are kept with empty details
    rather than stripped from a good answer for a moment's outage."""
    answer = unlink(answer)
    marks = []
    for m in MARK.finditer(answer):
        # A place key may hold spaces and commas (never brackets), so it is
        # taken whole; comment ids have neither, so "[c:a, b]" is two.
        raw = m.group(2).split(",") if m.group(1) == "c" else [m.group(2)]
        ids = [x.strip() for x in raw if x.strip()]
        if m.group(1) == "c":
            # The model sometimes drops the "t1_" every comment id starts
            # with. The id is still one it was shown, so it is restored
            # rather than the citation stripped from a sourced claim.
            ids = [i if i in ctx.seen or "t1_" + i not in ctx.seen else "t1_" + i for i in ids]
        marks.append((m, m.group(1), ids))
    cids = list(dict.fromkeys(i for _, kind, ids in marks if kind == "c" for i in ids if i in ctx.seen))
    keys = list(dict.fromkeys(i for _, kind, ids in marks if kind == "p" for i in ids if i in ctx.seen))
    notes = []
    comments, places, mentioned = {}, {}, {}
    unchecked = False
    if cids or keys:
        try:
            comments, places, mentioned = store.resolve(sub, cids, keys)
        except Exception:
            log.exception("ask: citations not resolved")
            unchecked = True
    citations = {}
    if unchecked:
        named = set(keys)
        places = {k: {"name": _plain_name(k), "cuisine": None, "borough": None} for k in keys}
        for cid in cids:
            citations[cid] = {"id": cid, "author": None, "body": None, "score": None, "created_utc": None,
                              "permalink": None, "thread_id": None, "thread_title": None,
                              "entity_key": None, "name": None}
        notes.append("The comments and places this answer cites could not be looked up just now, "
                     "so their details are missing.")
    else:
        named = {k for k in keys if k in places}
        for cid in cids:
            r = comments.get(cid)
            if r is None:
                continue
            options = mentioned.get(cid) or []
            key = next((k for k in options if k in named), options[0] if options else None)
            created = r.get("created_utc")
            citations[cid] = {
                "id": cid, "author": r.get("author"), "body": r.get("body"), "score": r.get("score"),
                "created_utc": created.isoformat() if hasattr(created, "isoformat") else created,
                "permalink": r.get("permalink"), "thread_id": r.get("thread_id"),
                "thread_title": r.get("thread_title"), "entity_key": key,
                "name": places[key]["name"] if key in places else None}
    dropped_c = dropped_p = 0
    out, last = [], 0
    checked = {}

    def judged(kind, i, kept):
        if (kind, i) in checked:
            return
        entry = {"kind": "comment" if kind == "c" else "place", "id": i}
        if not kept:
            entry["why"] = "not_shown" if i not in ctx.seen else "not_found"
        checked[(kind, i)] = (kept, entry)

    for m, kind, ids in marks:
        out.append(answer[last:m.start()])
        last = m.end()
        kept = len(out)
        for i in ids:
            if kind == "c":
                if i in citations:
                    out.append(f"[c:{i}]")
                    judged(kind, i, True)
                else:
                    dropped_c += 1
                    judged(kind, i, False)
            elif i in named:
                out.append(f"[p:{i}]")
                judged(kind, i, True)
            else:
                dropped_p += 1
                out.append(_plain_name(i))
                judged(kind, i, False)
        if len(out) == kept:
            _close_gap(out, answer[last:])
    out.append(answer[last:])
    text = "".join(out).strip()
    if dropped_c:
        notes.append(f"Removed {_plural(dropped_c, 'citation')} that did not match a comment read "
                     "while answering.")
    if dropped_p:
        notes.append(f"{_plural(dropped_p, 'place link')} could not be checked, so "
                     f"{'its name is' if dropped_p == 1 else 'their names are'} shown as plain text.")
    if text and not citations:
        notes.append("This answer cites no comments, so nothing in it can be checked against "
                     "the subreddit.")
    used = {k: v for k, v in places.items()
            if k in named or any(c["entity_key"] == k for c in citations.values())}
    places_out = {k: {"entity_key": k, "name": v.get("name"), "cuisine": v.get("cuisine"),
                      "borough": v.get("borough"), "location": _location(sub, k)}
                  for k, v in used.items()}
    if report is not None:
        report.clear()
        report.update(kept=[e for ok, e in checked.values() if ok],
                      removed=[e for ok, e in checked.values() if not ok],
                      lookup_failed=unchecked)
    return text, citations, places_out, notes


def _location(sub, key):
    """[lat, lng] where the map pins the place (app/geo.py), or None. Read
    from memory, so it costs the answer nothing."""
    from .. import geo
    found = geo.locations(sub, key)
    return [found[0]["lat"], found[0]["lng"]] if found else None


# --------------------------------------------------------------- the loop
FINAL_NOTES = {
    "rounds": "The answer was written after the most rounds of looking a question gets.",
    "spend": "Looking stopped early to stay within this question's spending limit.",
    "time": "Looking stopped early to stay within this question's time limit.",
}
REFUSED = "I can't help with that question."
OUT_OF_TIME_ANSWER = "Ask ran out of time before the model could write an answer. Try a narrower question."
EMPTY_ANSWER = "The model did not write an answer. Try again."


def _estimate(settings, last_in, last_out, new_chars, max_out):
    """A conservative guess at the next call's cost. What the last call read
    is in the cache for the rest of this request (the cache outlives a
    question many times over), so it is priced as a cached read; what was
    added since is priced as a cache write, the dearest input rate: the new
    lookups, and the last turn's output as well, though of that only what it
    asked for is sent again; output is as much as the most any
    call wrote so far. Pricing all of it uncached, as this once did, put the
    guess at three to four times the real cost by the fifth round and
    stopped hard questions at half their cap."""
    p = rates(settings.model)
    added = last_out + new_chars / CHARS_PER_TOKEN
    return (last_in * p["cache_read"] + added * max(p["cache_write"], p["in"])
            + max(max_out, ASSUMED_OUTPUT) * p["out"])


def _chars(value):
    return len(json.dumps(value, ensure_ascii=False, default=str))


def _hand_over(convo, calls, replies):
    """Put a round's replies under the reader's message, as the first look
    is put above it, instead of answering the turn with tool_result blocks.
    Returns how many characters that added.

    After a tool result the 5.6 models may write a progress note where an
    answer would stand, so the API holds all of a turn's text back until the
    turn is over, and nothing in the request changes that (measured December
    2026: the first word of an answer came with its last one, 3 to 6 seconds
    late). A turn that follows plain text streams as it is written. What is
    lost is the model's own thinking of the turn before; what it asked for
    stands beside each reply. The message only ever grows at its end, so the
    cache reads all that came before."""
    last = next(m for m in reversed(convo) if m["role"] == "user")
    if isinstance(last["content"], str):
        last["content"] = [{"type": "text", "text": last["content"]}]
    parts = []
    for b, reply in zip(calls, replies):
        asked = json.dumps(b.input, ensure_ascii=False, default=str)
        failed = " failed" if reply.get("is_error") else ""
        parts.append(f"<{b.name}{failed}>\nasked: {asked}\n{reply['content'].strip()}\n</{b.name}>")
    text = prompt.ASKED + "\n\n" + "\n\n".join(parts) + "\n\n" + prompt.GO_ON
    last["content"].append({"type": "text", "text": text})
    return len(text)


def _add_notice(convo, settings, reason):
    """Tell the model to answer now, without editing anything already sent
    (the cache needs an append-only history). A second notice joins a first
    one that was sent only with a reply that was thrown away."""
    notice = prompt.final_notice(reason)
    order = notice[len(prompt.FINAL[reason]):]          # what every notice ends with
    last = convo[-1]
    if last["role"] == "system":
        last["content"] = prompt.FINAL[reason] + " " + last["content"]
    elif last["role"] != "user":
        return                          # after a paused turn: tool_choice alone says it
    elif settings.model in MID_SYSTEM_MODELS:
        convo.append({"role": "system", "content": notice})
    elif isinstance(last["content"], list):
        if last["content"][-1]["text"].endswith(order):
            last["content"][-1]["text"] = prompt.FINAL[reason] + " " + last["content"][-1]["text"]
        else:
            last["content"].append({"type": "text", "text": notice})
    else:
        last["content"] = [{"type": "text", "text": last["content"]}, {"type": "text", "text": notice}]


def _partial(result, ctx, sub, store, e):
    """What an Ask that ran its tools but wrote no answer returns: a sentence
    saying so, the steps it took, and the places its tools turned up first
    (in the order they were shown, which for a grouped search is its own
    order), never presented as a ranking or an answer."""
    result.outcome = "incomplete"
    keys = [i for i in ctx.seen_order if not _REDDIT_ID.fullmatch(i)][:40]
    found = []
    if keys:
        try:
            _, places, _ = store.resolve(sub, [], keys)
            found = [k for k in keys if k in places][:PARTIAL_PLACES]
        except Exception:
            log.exception("ask: places for an unfinished answer not resolved")
    text = e.public if e.public else OUT_OF_TIME_ANSWER
    if found:
        text += ("\n\nThese places came up in what it read, in the order its tools returned them. "
                 "They are not ranked and nothing here says how good they are:\n"
                 + "\n".join(f"- [p:{k}]" for k in found))
    text, citations, places, notes = cite(text, ctx, sub, store, report=result.citation_check)
    result.answer, result.citations, result.places = text, citations, places
    result.stopped = "no_answer"
    result.notes.append("Ask stopped before it wrote an answer; what it looked at is listed in its "
                        "steps.")


PARTIAL_PLACES = 8


class Gone(AskError):
    """The client stopped waiting (pressed Stop, left the page). Nobody will
    read the answer, so nothing more is spent on it."""
    status = 499


def ask(sub, messages, *, settings=None, registry=None, store=None, ledger=None,
        caller=None, signed_in=False, write_log=True, today=None, client_gone=None, notes=None, on_event=None):
    """Answer the last user message of `messages` ([{"role", "content"}]).

    Returns a Result; raises Unavailable, Limited, Failed or Gone. Everything
    is injectable so the evaluation harness and the tests can run it with
    their own tools, store and limits. `client_gone`, when given, is asked
    before every model call and after every round of tools; when it says
    True the request stops there and is logged as abandoned. `caller` is
    whoever the question is charged to for the day, never stored; without
    one only the site's own daily cap applies.

    A model call that fails after tools have run does not fail the request:
    the reply says no answer was written and keeps the steps and the places
    found (_partial), since that work was paid for.

    `on_event`, when given, is told what happens as it happens, for a reader
    who is watching (routers/ask.py streams it): {"type": "round", "n"} as
    each model call starts; {"type": "text", "text"} for each piece of that
    call's words as the model writes them; {"type": "tools", "calls"} when
    the turn asked for tools instead of answering; {"type": "steps",
    "steps"} when they are back. The first look's "tools" and "steps" come
    before any "round". Text is provisional: a turn that goes on to
    call tools, or is thrown away, was not the answer, so a reader starts
    over at each "round"; and the answer as returned has had its citations
    checked, which the streamed words have not. Model calls are streamed
    only then; without it nothing about a request changes.
    """
    settings = settings or Settings.from_env()
    store = store or STORE
    ledger = ledger or LEDGER
    if not settings.key:
        raise Unavailable("ASK_ANTHROPIC_API_KEY is not set")
    settings.check()
    if ABANDONED.count >= max(1, TOOL_SLOT_COUNT - 1):
        raise Limited(f"{ABANDONED.count} abandoned tool calls still hold tool slots",
                      "Ask is busy answering other questions. Try again in a minute.")
    if ledger.spent(store) >= settings.daily_usd:
        raise Limited("Ask has used up today's budget. It will be back tomorrow (UTC).",
                      wait=_until_tomorrow())
    if caller is not None and ledger.spent_by(caller) >= settings.caller_daily_usd:
        # "budget" is what the evaluation harness stops on (eval/ask/client.py).
        raise Limited("You have used your share of today's Ask budget. "
                      "You can ask again tomorrow (UTC).", wait=_until_tomorrow())
    if registry is None:
        try:
            registry = tools.default()
        except Exception as e:
            log.exception("ask: the tools did not load")
            raise Unavailable(f"the tools did not load: {type(e).__name__}") from None

    started = time.monotonic()
    deadline = started + settings.seconds
    # The city's own day: from seven in the evening New York's Sunday is a
    # Monday in UTC, and "are they open today" was answered for the wrong day.
    now = None if today else reading.local(narrow.ZONES[sub])
    today = today or now.date()
    ctx = Session(sub=sub, started=started, today=today)
    result = Result(model=settings.model, effort=settings.effort, thinking=settings.thinking,
                    tools_left_out=list(getattr(registry, "left_out", [])), notes=list(notes or []))
    system = prompt.system(sub, today, now)
    tool_defs = registry.definitions()
    convo = [{"role": m["role"], "content": m["content"]} for m in messages]
    token = ledger.start(caller)
    last_in, last_out, max_out = 0, 0, 0
    new_chars = _chars(system) + _chars(tool_defs) + _chars(convo)
    reason = None
    asked_again = False

    def emit(event):
        """Tell the watcher, whose trouble is never the question's."""
        if on_event is not None:
            try:
                on_event(event)
            except Exception:
                log.exception("ask: an event could not be delivered")

    on_text = (lambda text: emit({"type": "text", "text": text})) if on_event is not None else None

    def still_wanted():
        """Stop paying for an answer nobody will read: the client has gone."""
        if client_gone is not None and client_gone():
            raise Gone("the client went away")

    lost_once = False
    try:
        still_wanted()
        result.steps += _first_look(settings, registry, ctx, convo, deadline, emit)
        new_chars = _chars(system) + _chars(tool_defs) + _chars(convo)
        while True:
            still_wanted()
            # The last call is one the cap or the clock leaves room for, or
            # the last allowed round; it is sent without tools.
            daily_left = settings.daily_usd - ledger.spent(store)
            room = min(settings.max_usd - result.usd, daily_left)
            guess = _estimate(settings, last_in, last_out, new_chars, max_out)
            if reason is None:
                if result.rounds + 1 >= settings.max_rounds:
                    reason = "rounds"
                elif 2 * guess > room:
                    reason = "spend"
                elif deadline - time.monotonic() < FINAL_RESERVE + MIN_CALL:
                    reason = "time"
                if reason:
                    _add_notice(convo, settings, reason)
            params = _params(settings, system, tool_defs, convo, final=reason is not None,
                             brief=reason == "time")
            t = time.monotonic()
            emit({"type": "round", "n": result.rounds + 1})
            try:
                # Every call but the final one leaves FINAL_RESERVE untouched.
                response = _send(settings, params, deadline, 0.0 if reason else FINAL_RESERVE, on_text)
            except _OutOfTime:
                raise Failed("no time left for a model call", OUT_OF_TIME_ANSWER) from None
            except (anthropic_v6.FatalAPIError, anthropic_v6.TransientAPIError, anthropic_v6.CapReached) as e:
                billed = getattr(e, "maybe_billed", False)
                if billed:
                    result.usd += guess           # a timeout may have been billed
                    ledger.update(token, result.usd)
                log.warning("ask: model call failed: %s", str(e)[:300])
                early = deadline - time.monotonic() >= FINAL_RESERVE + 2 * MIN_CALL
                if billed and reason is None and not lost_once and early:
                    # A connection lost early leaves most of the question's
                    # time unspent. The same call is sent once more instead
                    # of forcing an answer from whatever one round found.
                    lost_once = True
                    continue
                if billed and reason is None and deadline - time.monotonic() >= MIN_CALL:
                    # A call that timed out (or lost its connection) stopped
                    # at the reserve; one final call is what the reserve is for.
                    reason = "time"
                    _add_notice(convo, settings, reason)
                    continue
                raise Failed(f"model call failed: {str(e)[:200]}",
                             "The model could not be reached just now. Try again in a minute.") from None
            result.rounds += 1
            usage = anthropic_v6.usage_of(response)
            answered_by = getattr(response, "model", None) or settings.model
            cost = price(usage, answered_by)
            result.usd += cost
            ledger.update(token, result.usd)
            result.input_tokens += usage.get("input_tokens") or 0
            result.output_tokens += usage.get("output_tokens") or 0
            result.cache_read_tokens += usage.get("cache_read_input_tokens") or 0
            result.cache_write_tokens += usage.get("cache_creation_input_tokens") or 0
            last_in = ((usage.get("input_tokens") or 0) + (usage.get("cache_read_input_tokens") or 0)
                       + (usage.get("cache_creation_input_tokens") or 0))
            last_out = usage.get("output_tokens") or 0
            max_out = max(max_out, last_out)
            stop = response.stop_reason
            content = list(response.content)
            # What the reader of a trace may see of the turn: its words (the
            # preamble before tool calls, or the answer) and how many
            # thinking blocks it had. Their text is not kept: it is empty
            # unless thinking is set to display, and it is the model's
            # working, not what it said.
            result.calls.append({"round": result.rounds, "model": answered_by, "stop": stop,
                                 "final": reason, "ms": int((time.monotonic() - t) * 1000),
                                 "at": max(0, int((t - started) * 1000)),
                                 "effort": params["output_config"]["effort"],
                                 "usage": usage, "usd": cost,
                                 "text": "".join(b.text for b in content if b.type == "text"),
                                 "thinking_blocks": sum(1 for b in content
                                                        if b.type in ("thinking", "redacted_thinking")),
                                 "tool_calls": sum(1 for b in content if b.type == "tool_use")})

            if stop == "tool_use" and reason is None:
                calls = [b for b in content if b.type == "tool_use"]
                emit({"type": "tools", "calls": [{"tool": b.name, "args": b.input} for b in calls]})
                replies, steps = _round(settings, registry, ctx, calls, deadline, result.rounds)
                result.steps += steps
                emit({"type": "steps", "steps": [_public_step(s) for s in steps]})
                new_chars = _hand_over(convo, calls, replies)
                continue
            if stop == "pause_turn" and result.rounds < settings.max_rounds:
                # Only server tools pause, and Ask has none; resume as documented.
                convo.append({"role": "assistant", "content": content})
                new_chars = 0
                continue
            if stop == "refusal":
                details = getattr(response, "stop_details", None)
                log.info("ask: refused (%s)", getattr(details, "category", None))
                result.answer, result.outcome = REFUSED, "refused"
                result.notes.append("The model declined to answer this question.")
                break
            text = "".join(b.text for b in content if b.type == "text").strip()
            if not text:
                if stop == "max_tokens":
                    raise Failed("max_tokens with no text",
                                 "The model ran out of room before writing an answer. Try a narrower question.")
                # A turn with no words (thinking only, or empty text), most
                # likely on a forced final call. The reply is thrown away and
                # the model asked once more, if the budget and the clock allow.
                room = min(settings.max_usd - result.usd, settings.daily_usd - ledger.spent(store))
                if (not asked_again and guess <= room
                        and deadline - time.monotonic() >= MIN_CALL):
                    asked_again = True
                    reason = reason or "empty"
                    _add_notice(convo, settings, "empty")
                    continue
                raise Failed(f"no answer text (stop {stop})", EMPTY_ANSWER)
            if stop == "max_tokens":
                result.notes.append("The answer was cut off at its length limit.")
                result.outcome = "cut_off"
            elif stop not in ("end_turn", "stop_sequence"):
                result.notes.append("The model stopped before it finished.")
                result.outcome = "cut_off"
            else:
                result.outcome = "answered"
            if reason in FINAL_NOTES:
                result.notes.append(FINAL_NOTES[reason])
            result.answer = text
            break

        result.stopped = reason or "finished"
        still_wanted()
        if result.outcome != "refused":
            text, citations, places, notes = cite(result.answer, ctx, sub, store,
                                                  report=result.citation_check)
            result.answer, result.citations, result.places = text, citations, places
            result.notes += notes
        return result
    except Gone:
        result.outcome, result.stopped = "abandoned", "client_left"
        raise
    except Failed as e:
        if not result.steps:
            result.outcome, result.stopped = "failed", "no_answer"
            raise
        # Tools ran and were paid for: say honestly that no answer was
        # written, and keep what was found, rather than a 502 that throws
        # it all away.
        log.warning("ask: no answer written, returning what was found: %s", e.detail)
        _partial(result, ctx, sub, store, e)
        return result
    except AskError:
        result.outcome = "failed"
        raise
    except Exception:
        result.outcome = "failed"
        log.exception("ask: failed")
        raise
    finally:
        result.ms = int((time.monotonic() - started) * 1000)
        result.daily_cap = {True: "shared", False: "per_process"}.get(ledger.shared, "unknown")
        logged = False
        if write_log:
            logged = store.write(_log_row(sub, messages, signed_in, result))
        ledger.finish(token, result.usd, logged)


def _log_row(sub, messages, signed_in, result):
    question = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
    return {"sub": sub, "signed_in": bool(signed_in), "question": question[:4000],
            "turns": len(messages), "model": result.model, "rounds": result.rounds,
            "input_tokens": result.input_tokens, "output_tokens": result.output_tokens,
            "cache_read_tokens": result.cache_read_tokens, "cache_write_tokens": result.cache_write_tokens,
            "usd": result.usd, "ms": result.ms, "outcome": result.outcome,
            "answer": result.answer or None, "notes": result.notes,
            "trace": json.loads(json.dumps(result.trace(), ensure_ascii=False, default=str))}


# --------------------------------------------------------------- status
_status = {"at": float("-inf"), "enabled": False}
_status_lock = threading.Lock()
STATUS_TTL = 30.0


def enabled():
    """Whether Ask can answer here: a key, settings it can honour, and tools
    that load. Kept STATUS_TTL seconds, so a page load costs nothing; no
    model call and no database."""
    with _status_lock:
        if time.monotonic() - _status["at"] < STATUS_TTL:
            return _status["enabled"]
    try:
        s = Settings.from_env()
        ok = bool(s.key)
        if ok:
            tools.default()
    except Exception as e:
        log.warning("ask: not enabled: %s", getattr(e, "detail", None) or type(e).__name__)
        ok = False
    with _status_lock:
        _status.update(at=time.monotonic(), enabled=ok)
    return ok
