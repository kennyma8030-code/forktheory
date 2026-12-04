"""Ask: a Claude model answers a question by calling tools over the site's data.

One request is a manual tool-use loop on the Messages API:

  1. The model is sent the conversation, the system prompt (app/ask/prompt.py)
     and the four tool definitions (app/ask/tools.py).
  2. If it asks for tools, every call of that turn runs at once (a "round"),
     and all the results go back together in one user message. Splitting
     them across messages teaches the model to stop calling tools in
     parallel.
  3. Repeat until it answers, up to ASK_MAX_ROUNDS model calls. The last
     allowed call, or one the spend cap or the clock forces early, is sent
     with tool_choice "none" and a one-line notice to answer now, so a
     request never ends on a tool call it cannot make.
  4. Every [c:<comment_id>] and [p:<entity_key>] in the answer is checked:
     it must be an id some tool returned during this request, and it must
     exist in the city. Anything else is removed and the reader is told.

The loop never interprets tool output. Results go to the model as
tool_result content and into the trace; the only thing read out of them is
the set of strings they contain, to decide which ids may be cited.

Thinking and effort. Adaptive thinking at effort "medium" by default
(ASK_THINKING, ASK_EFFORT). The skill's guidance for Claude Sonnet 5.5 is
"medium" for multistep tool use and "low" for chat and search; an Ask is a
short plan (which searches to run together), a second look, and a synthesis
that has to weigh people and cite them, which is the former. "low" is the
lever if answers come back slower than people will wait; at "low" the model
is likelier to stop early. Thinking blocks are passed back unchanged with
each assistant turn, as the API requires within a tool loop.

Caching. The request is ordered tools -> system -> messages. The static
system block carries an explicit breakpoint, so the tool definitions (the
sql tool's schema text is most of their size) and the prompt are written
once and read from cache by every later round and every later request
within five minutes. A top-level automatic breakpoint also caches the
growing conversation, so round three reads rounds one and two from cache.
The city and the date ride in a second system block after the breakpoint.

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
import threading
import time
import types
from dataclasses import dataclass, field

import anthropic_v6

from . import prompt, tools
from .session import Session

log = logging.getLogger("uvicorn.error")

# Tests point this at tests/fake_anthropic.py.
BASE_URL = None

# USD per token, from the claude-api skill's price table (Nov 2026): input,
# output (thinking included), 5-minute cache writes (1.25x input) and cache
# reads. Only models Ask may run on, or that a fallback may answer with. A
# response from a model not listed is priced at the dearest rates here, so
# spend is never under-counted.
PRICES = {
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
MID_SYSTEM_MODELS = {"claude-sonnet-5-5", "claude-opus-5-5", "claude-opus-5", "claude-haiku-5-5"}
FALLBACK_BETA = "server-side-fallback-2026-07-01"
EFFORTS = ("low", "medium", "high", "xhigh", "max")
THINKING = ("adaptive", "between_tools")

# Room kept at the end of a request for the final model call; a round that
# would eat into it is not started, and tools are not run past it.
FINAL_RESERVE = 30.0
# For spend estimates: characters per token for text not yet counted by the
# API (Claude's tokenizer averages near 3.5 on English; 3 over-counts), and
# the output a call is assumed to write before any has been seen.
CHARS_PER_TOKEN = 3.0
ASSUMED_OUTPUT = 2000
# A tool reply past this many characters is cut by the loop. Tools cap
# themselves at 30,000 (the contract); this is the backstop.
RESULT_CEILING = 32_000
# Tool calls running at once in this process, across every Ask request. Each
# takes its own short database connections and the pool has ten per process;
# this leaves the rest of the site at least half of them.
TOOL_SLOTS = threading.BoundedSemaphore(int(os.environ.get("ASK_TOOL_SLOTS", "4")))


class AskError(Exception):
    status = 500

    def __init__(self, detail):
        super().__init__(detail)
        self.detail = detail


class Unavailable(AskError):
    """Ask is not configured here (no key, an unknown model, broken tools)."""
    status = 503


class Limited(AskError):
    """A rate or spend limit says no to this request."""
    status = 429


class Failed(AskError):
    """The model call failed, or produced nothing usable."""
    status = 502


@dataclass(frozen=True)
class Settings:
    key: str = None
    model: str = "claude-sonnet-5-5"
    max_rounds: int = 6
    max_usd: float = 0.25
    daily_usd: float = 5.0
    effort: str = "medium"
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
        if self.model not in PRICES:
            bad.append(f"ASK_MODEL {self.model!r} has no prices in app/ask/loop.py")
        if self.effort not in EFFORTS:
            bad.append(f"ASK_EFFORT must be one of {', '.join(EFFORTS)}")
        if self.thinking not in THINKING:
            bad.append(f"ASK_THINKING must be one of {', '.join(THINKING)}")
        if self.thinking == "between_tools" and (self.model != "claude-sonnet-5-5"
                                                 or self.effort in ("xhigh", "max")):
            bad.append("ASK_THINKING=between_tools needs claude-sonnet-5-5 at effort high or below")
        if self.max_rounds < 1 or self.max_tokens < 1024 or self.tool_workers < 1:
            bad.append("ASK_MAX_ROUNDS, ASK_MAX_TOKENS (1024 or more) and ASK_TOOL_WORKERS must be positive")
        if not (self.max_usd > 0 and self.daily_usd > 0 and self.seconds > FINAL_RESERVE
                and self.tool_seconds > 0):
            bad.append(f"the spend caps must be above zero and ASK_SECONDS above {FINAL_RESERVE:g}")
        if bad:
            raise Unavailable("Ask is misconfigured: " + "; ".join(bad))


def price(usage, model):
    """Dollars for one response's usage block."""
    p = PRICES.get(model)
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
    that turn cited ids into comments and places. Every method fails soft
    except resolve: a local run is read-only against production and the log
    table may not exist yet, and neither may fail a question. Tests pass a
    stand-in."""

    def spent_since(self, start):
        """Dollars logged since `start` across every worker, or None when
        the log cannot be read."""
        from ..db import connection, fetch_value
        try:
            with connection() as conn:
                return float(fetch_value(conn, "select coalesce(sum(usd), 0)::float8 from ask_log "
                                               "where created_at >= %s", (start,), 0.0))
        except Exception as e:
            log.debug("ask spend not read: %s", type(e).__name__)
            return None

    def write(self, row):
        """Insert the log row. True when it was stored."""
        from psycopg2.extras import Json

        from ..db import connection
        try:
            with connection() as conn, conn.cursor() as cur:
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
        from ..db import connection, fetch_all
        from ..routers.ledger import display_name
        comments, places, mentioned = {}, {}, {}
        with connection() as conn:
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
    (each request is itself capped at ASK_MAX_USD). Without the table it is
    per process and starts again at zero on a restart.
    """

    READ_EVERY = 15.0

    def __init__(self):
        self._lock = threading.Lock()
        self._day = None
        self._reset(None)

    def _reset(self, day):
        self._day = day
        self._db = 0.0
        self._read_at = float("-inf")
        self._since_read = 0.0
        self._unlogged = 0.0
        self._running = {}

    def _roll(self):
        today = dt.datetime.now(dt.timezone.utc).date()
        if today != self._day:
            running = getattr(self, "_running", {})
            self._reset(today)
            self._running = running
        return today

    def spent(self, store):
        with self._lock:
            today = self._roll()
            stale = time.monotonic() - self._read_at > self.READ_EVERY
        if stale:
            start = dt.datetime.combine(today, dt.time(), dt.timezone.utc)
            total = store.spent_since(start)
            with self._lock:
                if total is not None and self._day == today:
                    self._db, self._since_read = total, 0.0
                    self._read_at = time.monotonic()
        with self._lock:
            self._roll()
            return self._db + self._since_read + self._unlogged + sum(self._running.values())

    def start(self):
        token = object()
        with self._lock:
            self._running[token] = 0.0
        return token

    def update(self, token, usd):
        with self._lock:
            if token in self._running:
                self._running[token] = usd

    def finish(self, token, usd, logged):
        with self._lock:
            self._running.pop(token, None)
            self._roll()
            if logged:
                self._since_read += usd
            else:
                self._unlogged += usd

    def clear(self):
        with self._lock:
            self._reset(None)


LEDGER = Ledger()


# --------------------------------------------------------------- the result
@dataclass
class Result:
    """Everything one Ask did. `public()` is the endpoint's body; `trace()`
    is the whole record, for the log and for the evaluation harness."""
    answer: str = ""
    citations: dict = field(default_factory=dict)
    places: dict = field(default_factory=dict)
    steps: list = field(default_factory=list)      # each with its full result
    calls: list = field(default_factory=list)      # one per model call
    notes: list = field(default_factory=list)
    model: str = ""
    outcome: str = "failed"
    ms: int = 0
    rounds: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    usd: float = 0.0

    def usage(self):
        return {"rounds": self.rounds,
                "input_tokens": self.input_tokens + self.cache_read_tokens + self.cache_write_tokens,
                "output_tokens": self.output_tokens, "usd": round(self.usd, 6)}

    def public(self):
        return {"answer": self.answer, "citations": self.citations, "places": self.places,
                "steps": [{k: s[k] for k in ("tool", "args", "ms", "summary", "error")} for s in self.steps],
                "usage": self.usage(), "notes": self.notes}

    def trace(self):
        return {"model": self.model, "outcome": self.outcome, "ms": self.ms, "steps": self.steps,
                "calls": self.calls,
                "usage": dict(self.usage(), uncached_input_tokens=self.input_tokens,
                              cache_read_tokens=self.cache_read_tokens,
                              cache_write_tokens=self.cache_write_tokens, usd=self.usd)}


# --------------------------------------------------------------- the client
_clients = {}
_clients_lock = threading.Lock()


def _client(key):
    """One SDK client per key, its own retries off (anthropic_v6.call
    decides). anthropic_v6.client also drops ambient ANTHROPIC_* variables,
    as it does for search's parse, so only ASK_ANTHROPIC_API_KEY is billed."""
    with _clients_lock:
        cl = _clients.get((key, BASE_URL))
        if cl is None:
            cl = _clients[(key, BASE_URL)] = anthropic_v6.client(key, BASE_URL)
        return cl


def _send(settings, params, timeout):
    """One model call, through anthropic_v6.call for its failure sorting: a
    4xx is the request's fault (FatalAPIError); a 429 or 5xx is retried once
    after a short wait; a timeout is not retried (the clock is the limit
    here). The beta messages resource is what takes `fallbacks`, so call()
    is handed an object whose .messages is that resource."""
    cl = _client(settings.key).with_options(timeout=timeout)
    beta = types.SimpleNamespace(messages=cl.beta.messages)
    return anthropic_v6.call(beta, params, attempts=2, sleep=lambda w: time.sleep(min(w, 2.0)),
                             log=lambda line: log.warning("ask:%s", line), retry_ok=lambda: False)


def _params(settings, system, tool_defs, convo, final):
    p = {"model": settings.model, "max_tokens": settings.max_tokens, "system": system,
         "tools": tool_defs, "messages": convo,
         "thinking": {"type": settings.thinking},
         "output_config": {"effort": settings.effort},
         "cache_control": {"type": "ephemeral"}}
    if settings.fallbacks:
        p["betas"] = [FALLBACK_BETA]
        p["fallbacks"] = "default"
    if final:
        p["tool_choice"] = {"type": "none"}
    return p


# --------------------------------------------------------------- tools
_REDDIT_ID = re.compile(r"\bt[13]_[0-9a-z]{1,20}\b")


def _strings(value, out):
    """Every string in a tool result, at any depth, and every Reddit id
    written inside a longer one (a thread's context, a note). Ids are cited
    from here."""
    if isinstance(value, str):
        out.add(value)
        if len(value) > 3 and "_" in value:
            out.update(_REDDIT_ID.findall(value))
    elif isinstance(value, dict):
        for k, v in value.items():
            _strings(v, out)
    elif isinstance(value, (list, tuple)):
        for v in value:
            _strings(v, out)


def summarize(result):
    """One line about a tool's reply, for the reader's list of steps."""
    if isinstance(result, dict):
        for k in ("summary", "about", "note"):
            if isinstance(result.get(k), str) and result[k].strip():
                return " ".join(result[k].split())[:200]
        parts = []
        if isinstance(result.get("set"), str):
            parts.append(f"saved {result['set']}")
        for k, v in result.items():
            if isinstance(v, list):
                parts.append(f"{len(v)} {k}")
            elif k in ("total", "count", "rows", "people", "matches") and isinstance(v, int):
                parts.append(f"{k} {v}")
        if parts:
            return ", ".join(parts)[:200]
    return "done"


GENERIC_FAILURE = ("The tool failed unexpectedly. This is not something you did; try another "
                   "approach or another tool.")


def _run_one(registry, name, ctx, args):
    """(ok, result-or-message). Runs on a worker thread."""
    if not TOOL_SLOTS.acquire(timeout=max(0.0, ctx.deadline - time.monotonic())):
        return False, "The server was too busy to run this tool in time."
    try:
        module = registry.find(name)
        if module is None:
            return False, f"There is no tool named {str(name)[:60]!r}. The tools are: {', '.join(registry.names())}."
        if not isinstance(args, dict):
            return False, "Tool input must be a JSON object."
        try:
            return True, module.run(ctx, args)
        except ValueError as e:
            return False, str(e)[:1000] or "The tool could not use those arguments."
        except Exception:
            log.exception("ask: tool %s failed", name)
            return False, GENERIC_FAILURE
    finally:
        TOOL_SLOTS.release()


def _round(settings, registry, ctx, calls, deadline, round_no):
    """Run one turn's tool calls together; return (tool_result blocks, steps).
    Results come back in the order the model asked for them."""
    wave_deadline = min(time.monotonic() + settings.tool_seconds, deadline - FINAL_RESERVE)
    blocks, steps = [], []
    if deadline - FINAL_RESERVE - time.monotonic() < 1.0:
        for b in calls:
            message = "Not run: this question is out of time. Answer with what you have."
            blocks.append({"type": "tool_result", "tool_use_id": b.id, "content": message, "is_error": True})
            steps.append({"round": round_no, "id": b.id, "tool": b.name, "args": b.input, "ms": 0,
                          "summary": message, "error": True, "result": None})
        return blocks, steps
    ctx.deadline = wave_deadline
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=min(len(calls), settings.tool_workers),
                                                 thread_name_prefix="ask-tool")
    started = time.monotonic()
    futures = [(b, pool.submit(_timed, registry, b.name, ctx, b.input)) for b in calls]
    try:
        for b, fut in futures:
            try:
                ok, value, ms = fut.result(timeout=max(0.0, wave_deadline - time.monotonic()) + 0.5)
            except concurrent.futures.TimeoutError:
                ok, ms = False, int((time.monotonic() - started) * 1000)
                value = (f"Timed out after {settings.tool_seconds:g} seconds. Ask for less, or "
                         "narrow the filters.")
                fut.cancel()
            if ok:
                text = json.dumps(value, ensure_ascii=False, default=str)
                if len(text) > RESULT_CEILING:
                    text = (text[:RESULT_CEILING] + f"\n[The loop cut this reply at {RESULT_CEILING:,} "
                            "characters; ask for less with the tool's limit or offset.]")
                _strings(value, ctx.seen)
                summary = summarize(value)
            else:
                text, summary = value, value[:200]
            block = {"type": "tool_result", "tool_use_id": b.id, "content": text}
            if not ok:
                block["is_error"] = True
            blocks.append(block)
            steps.append({"round": round_no, "id": b.id, "tool": b.name, "args": b.input, "ms": ms,
                          "summary": summary, "error": not ok, "result": value if ok else None})
    finally:
        # A call that overran keeps its thread until it returns (Python
        # cannot stop it); it still holds its TOOL_SLOTS place until then, so
        # an overrun cannot multiply into more connections than the slots.
        pool.shutdown(wait=False, cancel_futures=True)
    return blocks, steps


def _timed(registry, name, ctx, args):
    t = time.monotonic()
    ok, value = _run_one(registry, name, ctx, args)
    return ok, value, int((time.monotonic() - t) * 1000)


# --------------------------------------------------------------- citations
MARK = re.compile(r"\[(c|p):([^\[\]\n]{1,300})\]")


def _clean_text(text):
    text = re.sub(r"[ \t]+([.,;:!?)])", r"\1", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    return text.strip()


def cite(answer, ctx, sub, store):
    """The answer with every marker checked, and (citations, places, notes).

    A marker stays only when its id was in some tool's reply during this
    request and names a comment or place in this city. "[c:a, b]" is read
    as two markers, since the model sometimes writes them that way."""
    marks = []
    for m in MARK.finditer(answer):
        # A place key may hold spaces and commas (never brackets), so it is
        # taken whole; comment ids have neither, so "[c:a, b]" is two.
        raw = m.group(2).split(",") if m.group(1) == "c" else [m.group(2)]
        ids = [x.strip() for x in raw if x.strip()]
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
            notes.append("Citations could not be checked just now, so they were removed.")
    named = {k for k in keys if k in places}
    citations = {}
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
    dropped = 0
    out, last = [], 0
    for m, kind, ids in marks:
        out.append(answer[last:m.start()])
        last = m.end()
        good = citations if kind == "c" else named
        for i in ids:
            if i in good:
                out.append(f"[{kind}:{i}]")
            else:
                dropped += 1
    out.append(answer[last:])
    text = _clean_text("".join(out))
    if dropped and not unchecked:
        notes.append(f"Removed {dropped} reference{'s' if dropped != 1 else ''} that did not match "
                     "anything read while answering.")
    if text and not citations and not unchecked:
        notes.append("This answer cites no comments, so nothing in it can be checked against "
                     "the subreddit.")
    used = {k: v for k, v in places.items()
            if k in named or any(c["entity_key"] == k for c in citations.values())}
    places_out = {k: {"entity_key": k, "name": v.get("name"), "cuisine": v.get("cuisine"),
                      "borough": v.get("borough"), "location": _location(sub, k)}
                  for k, v in used.items()}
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


def _estimate(settings, last_in, last_out, new_chars, max_out):
    """A conservative guess at the next call's cost: every input token at the
    uncached rate, and as much output as the most any call wrote so far."""
    p = PRICES[settings.model]
    tokens_in = last_in + last_out + new_chars / CHARS_PER_TOKEN
    return tokens_in * p["in"] + max(max_out, ASSUMED_OUTPUT) * p["out"]


def _chars(value):
    return len(json.dumps(value, ensure_ascii=False, default=str))


def _add_notice(convo, settings, reason):
    """Tell the model to answer now, without editing anything already sent
    (the cache and the thinking blocks depend on an append-only history)."""
    notice = prompt.final_notice(reason)
    last = convo[-1]
    if last["role"] != "user":
        return                          # after a paused turn: tool_choice alone says it
    if settings.model in MID_SYSTEM_MODELS:
        convo.append({"role": "system", "content": notice})
    elif isinstance(last["content"], list):
        last["content"].append({"type": "text", "text": notice})
    else:
        last["content"] = [{"type": "text", "text": last["content"]}, {"type": "text", "text": notice}]


def ask(sub, messages, *, settings=None, registry=None, store=None, ledger=None,
        signed_in=False, write_log=True, today=None):
    """Answer the last user message of `messages` ([{"role", "content"}]).

    Returns a Result; raises Unavailable, Limited or Failed. Everything is
    injectable so the evaluation harness and the tests can run it with their
    own tools, store and limits; the endpoint passes none of them.
    """
    settings = settings or Settings.from_env()
    store = store or STORE
    ledger = ledger or LEDGER
    if not settings.key:
        raise Unavailable("Ask is not available on this site: it has no model key configured.")
    settings.check()
    if ledger.spent(store) >= settings.daily_usd:
        raise Limited("Ask has used up today's budget. It will be back tomorrow (UTC).")
    if registry is None:
        try:
            registry = tools.default()
        except Exception:
            log.exception("ask: the tools did not load")
            raise Unavailable("Ask is not available right now: its tools did not load.") from None

    started = time.monotonic()
    deadline = started + settings.seconds
    today = today or dt.datetime.now(dt.timezone.utc).date()
    ctx = Session(sub=sub, deadline=deadline)
    result = Result(model=settings.model)
    system = prompt.system(sub, today)
    tool_defs = registry.definitions()
    convo = [{"role": m["role"], "content": m["content"]} for m in messages]
    token = ledger.start()
    last_in, last_out, max_out = 0, 0, 0
    new_chars = _chars(system) + _chars(tool_defs) + _chars(convo)
    reason = None
    try:
        while True:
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
                elif deadline - time.monotonic() < FINAL_RESERVE:
                    reason = "time"
                if reason:
                    _add_notice(convo, settings, reason)
            remaining = deadline - time.monotonic()
            if remaining < 5:
                raise Failed("Ask ran out of time before the model could answer.")
            params = _params(settings, system, tool_defs, convo, final=reason is not None)
            t = time.monotonic()
            try:
                response = _send(settings, params, timeout=min(remaining, 90.0))
            except (anthropic_v6.FatalAPIError, anthropic_v6.TransientAPIError, anthropic_v6.CapReached) as e:
                if getattr(e, "maybe_billed", False) or isinstance(e, anthropic_v6.CapReached):
                    result.usd += guess           # a timeout may have been billed
                log.warning("ask: model call failed: %s", str(e)[:300])
                raise Failed("The model could not be reached just now. Try again in a minute.") from None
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
            result.calls.append({"round": result.rounds, "model": answered_by, "stop": stop,
                                 "final": reason, "ms": int((time.monotonic() - t) * 1000),
                                 "usage": usage, "usd": cost})
            content = list(response.content)

            if stop == "tool_use" and reason is None:
                calls = [b for b in content if b.type == "tool_use"]
                convo.append({"role": "assistant", "content": content})
                blocks, steps = _round(settings, registry, ctx, calls, deadline, result.rounds)
                result.steps += steps
                convo.append({"role": "user", "content": blocks})
                new_chars = _chars(blocks)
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
            if stop == "max_tokens":
                if not text:
                    raise Failed("The model ran out of room before writing an answer. Try a narrower question.")
                result.notes.append("The answer was cut off at its length limit.")
                result.outcome = "cut_off"
            elif stop not in ("end_turn", "stop_sequence"):
                # tool_use on a call sent without tools, or a pause on the last round.
                if not text:
                    raise Failed("The model did not finish an answer. Try again.")
                result.notes.append("The model stopped before it finished.")
                result.outcome = "cut_off"
            else:
                result.outcome = "answered"
            if reason:
                result.notes.append(FINAL_NOTES[reason])
            result.answer = text
            break

        if result.outcome != "refused":
            text, citations, places, notes = cite(result.answer, ctx, sub, store)
            result.answer, result.citations, result.places = text, citations, places
            result.notes += notes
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
