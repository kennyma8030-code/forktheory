"""The Anthropic Messages API path for v6 extraction: direct calls and Message Batches.

Every model-facing setting is the benchmark's (extraction-v6:
eval/anthropic_backend.py, run as eval/bench_v6.py steps o and p), so what
production sends is what the Opus review measured:

  * model claude-haiku-5-5, max_tokens 16,000 (thinking counts toward it);
  * thinking {"type": "adaptive"}, depth set by output_config.effort "medium".
    No temperature, top_p, top_k, budget_tokens or prefill: Haiku 5.5
    rejects them;
  * output_config.format is the strict json_schema, with nullable type unions
    rewritten as anyOf (strict_schema), which is the form structured outputs
    documents;
  * the system prompt carries cache_control {"type": "ephemeral"}.

The benchmark's code validators are not used: at medium effort they were
measured to add nothing.

Failures are sorted three ways, and the callers act on the sort:
  * a 200 that is no answer (stop_reason max_tokens or refusal, JSON that does
    not parse or has no mentions list) is the item's problem: ItemError, with
    a code that goes into extraction_state.extract_error;
  * a 4xx other than 429 is about the request or the account (a bad
    parameter, a revoked key, no credit), so every item would get it:
    FatalAPIError, with the response body, and the pass stops without
    marking anything;
  * 429, 5xx (529 overloaded included) and connection failures are
    transient: they are retried with backoff, and if they outlast it,
    TransientAPIError stops the pass, again without marking anything. A
    timeout may have been billed, so its retry needs a fresh reservation
    under the cap (call's retry_ok), or the request is given up (CapReached);
  * a batch submission that times out or gets a 5xx may have been accepted
    anyway: AmbiguousSubmit, which the caller must never resubmit;
  * reading a batch back (status, results, the list) is safe to repeat, so
    any failure there short of a 404 or another 4xx is retried for several
    minutes before it becomes TransientAPIError (GET_WAITS).

Cost is computed from the usage block at Haiku 5.5's prices: $0.10/MTok in,
$0.50 out (thinking included), $0.01 cache reads, $0.125 cache writes, all
halved in a batch. A prompt over 100k input tokens is billed at five times
that, and both the cost and the worst case use that rate when a request is
(or may be) that long. A model with no prices here, or a zero price, stops a
paid run before it starts (check_prices), so nothing is ever counted as free.
"""

import copy
import json
import os
import random
import threading
import time

import prompt_v6

KEY_VAR = "EXTRACT_ANTHROPIC_API_KEY"
# A second key, on its own balance. Whichever of the two is in use, the other
# takes over when it runs out of spend (class Keys). Optional: unset,
# extraction has the one key.
BACKUP_KEY_VAR = "EXTRACT_ANTHROPIC_BACKUP"
# USD per token by model. Haiku 5.5's "base" rates are for prompts of 100k
# input tokens or fewer (cache reads and writes included); a longer prompt is
# billed at the "long" rates, five times as much, on every token of that
# request. The long cache rates are assumed to scale with the rest.
PRICE_KEYS = ("in", "out", "cache_read", "cache_write")
PRICE_TABLE = {
    "claude-haiku-5-5": {
        "base": {"in": 0.10e-6, "out": 0.50e-6, "cache_read": 0.01e-6, "cache_write": 0.125e-6},
        "long_above": 100_000,
        "long": {"in": 0.50e-6, "out": 2.50e-6, "cache_read": 0.05e-6, "cache_write": 0.625e-6},
    },
}
# The model's base rates, or {} for a model with no entry (check_prices refuses those).
PRICES = PRICE_TABLE.get(prompt_v6.MODEL, {}).get("base", {})
BATCH_DISCOUNT = 0.5
# The benchmark's probe billed 8,724 characters of v6 input as 4,746 tokens,
# 1.84 chars/token with the strict schema's own overhead included. The worst
# case bounds input at chars/1.5 plus a fixed allowance for that overhead, so
# a reservation can't be undercut by the tokenizer.
CHARS_PER_TOKEN_UPPER = 1.5
SCHEMA_OVERHEAD_TOKENS = 2500
# For estimates only (dry runs): the measured rate, and the output the
# benchmark planned round 4 at medium with (900 thinking + 300 visible).
CHARS_PER_TOKEN = 1.84
ASSUMED_OUTPUT_TOKENS = 1200

# Credentials and endpoints the SDK would otherwise pick up from the
# environment. Extraction uses EXTRACT_ANTHROPIC_API_KEY and nothing else, so
# a key meant for something else can never be billed by accident.
_ENV_OVERRIDES = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE", "ANTHROPIC_BASE_URL",
                  "ANTHROPIC_FEDERATION_RULE_ID", "ANTHROPIC_IDENTITY_TOKEN", "ANTHROPIC_IDENTITY_TOKEN_FILE")

# Direct calls: how long one may take, and how often a transient failure is
# retried before the pass gives up and leaves the rest for the next one.
# Comment and post mode send a plain request, which has to finish inside
# TIMEOUT. Thread mode streams (call's stream=True), because a chunk may write
# 20 to 32k tokens, which can take longer than that; a stream only has to
# keep sending (the API pings while the model thinks), so TIMEOUT bounds the
# silence between two events instead of the whole answer.
TIMEOUT = 300
ATTEMPTS = 6
MAX_WAIT = 120


class ItemError(Exception):
    """The API answered, but not with a usable extraction. Charged, recorded on the item."""

    def __init__(self, code, detail=""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


class FatalAPIError(Exception):
    """A request-level refusal (4xx other than 429). Stop the pass; mark nothing."""


class CapReached(Exception):
    """A retry after a possibly-billed attempt would not fit under the spend cap."""


class AmbiguousSubmit(Exception):
    """A batch submission whose outcome is unknown (timeout, dropped connection,
    5xx): the batch may exist and be billing. Never resubmit; resolve the
    pending row first (extract_v6.py --resolve-pending)."""


class NotFound(Exception):
    """The API has no such batch for this key (404): expired past retention,
    or made under another key."""


class TransientAPIError(Exception):
    """Rate limits, overload or the network outlasted the backoff. Stop the pass; mark nothing."""


def api_key():
    return os.environ.get(KEY_VAR) or None


def client(key, base_url=None, timeout=None):
    """The SDK client, with its own retries off: call() retries, so it can
    count what each attempt may have cost. timeout is per request, TIMEOUT
    unless given: summarize.py runs inside the poller's pass, so its calls
    get less."""
    import anthropic
    for var in _ENV_OVERRIDES:
        os.environ.pop(var, None)
    kw = {"api_key": key, "max_retries": 0, "timeout": timeout or TIMEOUT}
    if base_url:
        kw["base_url"] = base_url
    return anthropic.Anthropic(**kw)


def backup_key():
    return os.environ.get(BACKUP_KEY_VAR) or None


class Keys:
    """The main key's client and the backup's, one of them in use.

    Everything that spends (a direct call, a batch submission) goes to the
    key in use. When the API refuses that key because it is out of spend
    (out_of_spend), the other key takes over and the refused request is sent
    again on it: a refusal created and billed nothing, so sending it twice
    cannot pay twice. It goes both ways: when the backup runs out in its
    turn, the main key (topped up by then, or not) is tried again. One
    request tries each key at most once, so two empty keys end the run as
    one empty key always did, instead of passing it back and forth.

    Which key is in use is a switch the caller stores (extract_v6 keeps it
    in the database, extraction_key): `start` is the stored name and
    on_switch(name) stores a new one, so the next run, and the poller's
    pass, begin on the key that last worked.

    A batch belongs to the key that submitted it, and another key gets a 404
    for it. So reads do not follow the switch: they ask every key (_owner),
    and a batch the main key submitted before it ran dry is still collected
    with the main key. Reading costs nothing, whatever the balance.

    The spend cap and the ceiling count what was spent, not which key paid:
    one total across both keys.
    """

    def __init__(self, clients, log=print, start=None, on_switch=None):
        self.clients = list(clients)          # [(name, SDK client)], the main key first
        names = [n for n, _ in self.clients]
        self.at = names.index(start) if start in names else 0
        self.owner = {}                       # batch id -> the client that can read it
        self.log = log
        self.on_switch = on_switch
        self._lock = threading.Lock()         # direct runs call from worker threads

    def name(self):
        return self.clients[self.at][0]

    def active(self):
        return self.clients[self.at][1]

    def next_after(self, used):
        """`used` was refused as out of spend: put the other key in use,
        unless another thread already has, and store the switch."""
        with self._lock:
            if used is not self.active() or len(self.clients) < 2:
                return
            old = self.name()
            self.at = (self.at + 1) % len(self.clients)
            self.log(f"!!!! the {old} key is out of spend: switching to the {self.name()} key")
            if self.on_switch is not None:
                try:
                    self.on_switch(self.name())
                except Exception as e:
                    # The run goes on with the key that works; only the next
                    # run starts on the old one and pays one refused request.
                    self.log(f"  could not store the switch to the {self.name()} key: {type(e).__name__}: {e}")

    def readers(self, batch_id=None):
        """The clients to ask about a batch: its known owner, else the key in
        use first and then the others."""
        if batch_id in self.owner:
            return [self.owner[batch_id]]
        active = self.active()
        return [active] + [c for _, c in self.clients if c is not active]


def connect(base_url=None, log=print, start=None, on_switch=None):
    """What extraction talks to the API with: the main key's client, or, when
    EXTRACT_ANTHROPIC_BACKUP is set to a different key, both (Keys), starting
    on the one named `start`. None without a main key: a missing main key
    stays the loud configuration error it was."""
    key, backup = api_key(), backup_key()
    if not key:
        return None
    def one(k):
        return client(k, base_url) if base_url else client(k)
    if not backup or backup == key:
        return one(key)
    return Keys([("main", one(key)), ("backup", one(backup))], log, start, on_switch)


def _active(cl):
    return cl.active() if isinstance(cl, Keys) else cl


def out_of_spend(e):
    """Whether an API refusal says the key has no money left to spend: a
    billing_error (402), or the 400s the API answers when the credit balance
    is too low or the workspace has reached its spend limit. Nothing else
    moves extraction to the backup key: a revoked key or a bad request would
    fail the same way on it, and should stop the run where someone sees it."""
    body = getattr(e, "body", None)
    kind = ((body if isinstance(body, dict) else {}).get("error") or {}).get("type")
    if getattr(e, "status_code", None) == 402 or kind == "billing_error":
        return True
    text = _body(e).lower()
    return "credit balance is too low" in text or "usage limits" in text


def _next_key(cl, used, e, tried):
    """After a refusal `e` on `used`: True when the request should go out
    again on another key. `tried` is the keys this one request has been
    refused on; a key is never asked twice for it."""
    if not isinstance(cl, Keys) or not out_of_spend(e):
        return False
    tried.add(id(used))
    cl.next_after(used)
    return id(cl.active()) not in tried


def strict_schema(schema):
    """The repo's strict schema in the form structured outputs documents.

    Verbatim from the benchmark's anthropic_backend.strict_schema: drops the
    $schema/title annotations, and rewrites type unions
    ({"type": ["string", "null"], "enum": [..., null]}) as anyOf. The meaning
    is unchanged.
    """
    def walk(n):
        if isinstance(n, list):
            return [walk(x) for x in n]
        if not isinstance(n, dict):
            return n
        n = {k: walk(v) for k, v in n.items() if k not in ("$schema", "title")}
        t = n.get("type")
        if isinstance(t, list) and "null" in t:
            rest = [x for x in t if x != "null"]
            base = {k: v for k, v in n.items() if k != "type"}
            if "enum" in base:
                base["enum"] = [x for x in base["enum"] if x is not None]
            first = {"type": rest[0] if len(rest) == 1 else rest, **base}
            return {"anyOf": [first, {"type": "null"}]}
        return n
    return walk(copy.deepcopy(schema))


OUTPUT_SCHEMA = strict_schema(prompt_v6.SCHEMA)
OUTPUT_SCHEMA_THREAD = strict_schema(prompt_v6.SCHEMA_THREAD)


def params(system, user, effort=None, max_tokens=None, schema=None):
    """One request's parameters: the benchmark's params() at effort medium,
    with the schema and the cache marker it ran with.

    Comment and post mode never pass the keywords, so what they send is
    exactly the benchmark's. Thread mode passes its own effort, its 32k
    max_tokens and the thread schema (an integer "id" in every mention)."""
    return {"model": prompt_v6.MODEL, "max_tokens": max_tokens or prompt_v6.MAX_TOKENS,
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": user}],
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": effort or prompt_v6.EFFORT,
                              "format": {"type": "json_schema", "schema": schema or OUTPUT_SCHEMA}}}


class PriceMissing(Exception):
    """The model has no complete, non-zero price list: its spend could not be counted.

    A plain Exception, not SystemExit: pricing raises it too, and inside the
    poller that must stay a failed step, not end the process. Paid runs and
    extract_runner.py check first and turn it into a refusal to start."""


def check_prices(model=None):
    """Refuse a model whose spend would be counted wrong: no entry in
    PRICE_TABLE, a tier missing a rate, or a rate that is zero or negative.
    Every paid run calls this before it starts, because a missing price
    would make every cap and ceiling count real spend as $0."""
    model = model or prompt_v6.MODEL
    entry = PRICE_TABLE.get(model)
    if not entry:
        raise PriceMissing(f"no prices for {model} in anthropic_v6.PRICE_TABLE: its spend cannot be counted")
    above = entry.get("long_above")
    if isinstance(above, bool) or not isinstance(above, (int, float)) or not above > 0:
        raise PriceMissing(f"{model}: long_above must be a positive number of input tokens")
    for tier in ("base", "long"):
        rates = entry.get(tier) or {}
        bad = [k for k in PRICE_KEYS
               if isinstance(rates.get(k), bool) or not isinstance(rates.get(k), (int, float)) or not rates[k] > 0]
        if bad:
            raise PriceMissing(f"{model}: {tier} price(s) {', '.join(bad)} missing or not above zero")


def _rates(input_tokens, model=None):
    """The rates a request with this many input tokens is billed at. Checks
    the table first, so a missing or zero price raises here too rather than
    pricing anything at $0."""
    model = model or prompt_v6.MODEL
    check_prices(model)
    entry = PRICE_TABLE[model]
    return entry["long"] if input_tokens > entry["long_above"] else entry["base"]


def cost(usage, batch, model=None):
    u = usage or {}
    tin = ((u.get("input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
           + (u.get("cache_read_input_tokens") or 0))
    p = _rates(tin, model)
    c = ((u.get("input_tokens") or 0) * p["in"]
         + (u.get("cache_creation_input_tokens") or 0) * p["cache_write"]
         + (u.get("cache_read_input_tokens") or 0) * p["cache_read"]
         + (u.get("output_tokens") or 0) * p["out"])
    return c * (BATCH_DISCOUNT if batch else 1.0)


def worst_case(system, user, batch, max_tokens=None, model=None):
    """The most one request can cost: all input billed as a cache write, all of
    max_tokens out, at the long-prompt rates when the input could be over
    their threshold."""
    tin = (len(system) + len(user)) / CHARS_PER_TOKEN_UPPER + SCHEMA_OVERHEAD_TOKENS
    p = _rates(tin, model)
    return (tin * p["cache_write"] + (max_tokens or prompt_v6.MAX_TOKENS) * p["out"]) \
        * (BATCH_DISCOUNT if batch else 1.0)


def estimate(system, user, batch, cached, output_tokens=None):
    """A typical request's cost, for dry runs: measured chars/token, the
    benchmark's assumed output (or the caller's), and the system prompt
    either all cache reads or all fresh input."""
    t_sys = len(system) / CHARS_PER_TOKEN + SCHEMA_OVERHEAD_TOKENS
    t_user = len(user) / CHARS_PER_TOKEN
    p = _rates(t_sys + t_user)
    c = (t_sys * (p["cache_read"] if cached else p["in"]) + t_user * p["in"]
         + (ASSUMED_OUTPUT_TOKENS if output_tokens is None else output_tokens) * p["out"])
    return c * (BATCH_DISCOUNT if batch else 1.0)


# Thread mode's expected output, for dry runs and cost plans: a + b * items
# tokens a chunk, thinking included. Fitted to the benchmark's round-1 thread
# runs on 361 chunks of v2 comments (medium with 32k: 2,640 + 490 an item;
# low: 2,250 + 345), then raised by the 12% round 4 added to comment mode's
# output at medium (low's did not grow). Those chunks were picked for
# diagnostic comments, 1.1 places a comment, so the backlog's typical thread
# should come in under this. The post as item [0] counts as an item; post
# mode measured about 700 output tokens a post in production.
THREAD_OUTPUT = {"medium": (2950, 550), "low": (2250, 345)}


def thread_output_tokens(effort, items, max_tokens=None):
    a, b = THREAD_OUTPUT[effort]
    return min(a + b * items, max_tokens or prompt_v6.THREAD_MAX_TOKENS)


def _dump(message):
    return message.model_dump() if hasattr(message, "model_dump") else message


def usage_of(message):
    """The usage block as a dict, without the fields the API left empty."""
    return {k: v for k, v in ((_dump(message) or {}).get("usage") or {}).items() if v is not None}


def parse(message, max_tokens=None):
    """The extraction in an Anthropic message, as {"mentions": [...]}, or ItemError.

    stop_reason is checked before the text: a max_tokens stop is cut-off JSON,
    and a refusal has none, and neither may be stored as "no mentions". A
    finished answer always says why it stopped, so a missing stop_reason (an
    answer assembled from a stream that never finished) is refused too.
    """
    obj = answer_json(message, max_tokens)
    if not isinstance(obj, dict) or not isinstance(obj.get("mentions"), list) \
            or not all(isinstance(x, dict) for x in obj["mentions"]):
        raise ItemError("invalid_json", "no mentions list")
    return obj


def answer_json(message, max_tokens=None):
    """The JSON a finished answer's text holds, or ItemError: parse()'s checks
    of how the answer stopped, shared with summarize.py, whose answer is a
    different object."""
    m = _dump(message) or {}
    stop = m.get("stop_reason")
    if stop == "max_tokens":
        raise ItemError("max_tokens", f"stopped at {max_tokens or prompt_v6.MAX_TOKENS} output tokens")
    if stop == "refusal":
        details = m.get("stop_details") or {}
        raise ItemError("refusal", str(details.get("category") or ""))
    if stop != "end_turn":
        raise ItemError("stop_" + str(stop))
    text = "".join(b.get("text") or "" for b in m.get("content") or [] if b.get("type") == "text")
    try:
        obj = json.loads(text)
    except (TypeError, ValueError) as e:
        raise ItemError("invalid_json", f"{type(e).__name__}: {e}"[:200])
    return obj


def _body(e):
    """What the API said, for the log: the parsed error body, else the raw text."""
    body = getattr(e, "body", None)
    if body is None:
        try:
            body = e.response.text
        except Exception:
            body = str(e)
    return json.dumps(body)[:2000] if not isinstance(body, str) else body[:2000]


def _retry_after(e):
    try:
        return float(e.response.headers.get("retry-after"))
    except Exception:
        return None


def _error_type(body):
    """The error's type in an error body ({"error": {"type": ...}}), or None
    for any other shape: a proxy or an outage can answer with "error" as a
    string, or with no JSON at all, and reading the type must not raise."""
    err = body.get("error") if isinstance(body, dict) else None
    return err.get("type") if isinstance(err, dict) else None


# An error event in the middle of a stream that is about the request or the
# account, not the API's load: as fatal as the same error before the stream.
_FATAL_STREAM_ERRORS = ("invalid_request_error", "authentication_error", "permission_error", "billing_error",
                        "not_found_error", "request_too_large")


class _StreamUnfinished(Exception):
    """A stream that closed cleanly before message_stop: the answer is cut off
    (or never began), though the model may have been billed for it."""


def _streamed(cl, p, seen, on_event=None):
    """The whole answer of a streamed request, as the same Message create()
    returns. `on_event`, when given, is handed every event as it arrives
    (Ask relays the answer's words to its reader); what it raises ends the
    stream and reaches the caller as it is. Raises _StreamUnfinished unless the stream both began
    (message_start) and reached message_stop: the SDK would hand back the
    part it got (with message_start's near-zero usage), or, with no
    message_start, fail in its own way (an assert in this version).
    seen["started"] is set at message_start, from which point the input is
    counted, so call() knows any later failure may have been billed."""
    with cl.messages.stream(**p) as s:
        stopped = False
        for event in s:
            if event.type == "message_start":
                seen["started"] = True
            elif event.type == "message_stop":
                stopped = True
            if on_event is not None:
                on_event(event)
        if not seen.get("started"):
            raise _StreamUnfinished("stream ended without message_start")
        if not stopped:
            raise _StreamUnfinished("stream ended before message_stop")
        return s.get_final_message()


def call(cl, p, attempts=None, sleep=None, log=print, retry_ok=None, stream=False, _tried=None,
         on_event=None):
    """One direct request. Returns the Message (SDK object); raises FatalAPIError,
    TransientAPIError or CapReached. ItemError is the caller's: parse() the result.

    A timeout or a dropped connection may have been billed with nothing to
    show for it. Before retrying after one, retry_ok() is asked: the caller
    charges the lost attempt and reserves the next one, and if that does not
    fit under the cap it returns False and the request is given up
    (CapReached). A 429 or 5xx answer was not billed, so it is retried
    without asking.

    stream=True (thread mode) sends the same parameters as a stream and
    returns the assembled message. A stream fails in three more ways: an
    error event part way (overloaded, say; one about the request is fatal),
    a connection cut while the body is read (which the SDK does not wrap),
    and a stream that closes cleanly before message_stop. One billing rule
    covers all three: once message_start has arrived the input is counted,
    so the failure is possibly billed (charged its worst case; a fatal one
    carries maybe_billed for the caller); before it, none is.
    """
    import anthropic
    attempts = attempts or ATTEMPTS
    sleep = sleep or time.sleep
    cut = _stream_errors() + (_StreamUnfinished,) if stream else ()
    last = None
    for attempt in range(attempts):
        billed = False
        seen = {}
        one = _active(cl)
        try:
            return _streamed(one, p, seen, on_event) if stream else one.messages.create(**p)
        except anthropic.APIStatusError as e:
            status = e.status_code
            # Out of spend, and another key to go to: the refusal billed
            # nothing, so the same request starts over on that key.
            _tried = set() if _tried is None else _tried
            if 400 <= status < 500 and status != 429 and _next_key(cl, one, e, _tried):
                return call(cl, p, attempts, sleep, log, retry_ok, stream, _tried, on_event)
            if status < 400:
                # An error event inside a stream that had already answered 200.
                kind = _error_type(e.body) or "error"
                if kind in _FATAL_STREAM_ERRORS:
                    log(f"  anthropic stream {kind}: {_body(e)}")
                    err = FatalAPIError(f"stream {kind}: {_body(e)[:500]}")
                    err.maybe_billed = bool(seen.get("started"))
                    err.status, err.kind = None, kind
                    raise err from e
                last, wait, billed = f"stream {kind}", None, bool(seen.get("started"))
            elif status != 429 and status < 500:
                log(f"  anthropic {status}: {_body(e)}")
                # status and kind let a caller tell a refusal of this request
                # (400, 413) from one every request would get (401, 403,
                # billing): summarize.py goes on past the first kind.
                err = FatalAPIError(f"http {status}: {_body(e)[:500]}")
                err.status = status
                err.kind = _error_type(e.body)
                raise err from e
            else:
                last = f"http {status}"
                wait = _retry_after(e)
        except anthropic.APIConnectionError as e:          # APITimeoutError included
            last = f"{type(e).__name__}: {e}"
            wait = None
            billed = True
        except cut as e:
            last = f"stream cut: {type(e).__name__}: {e}"
            wait = None
            billed = bool(seen.get("started"))
        if attempt == attempts - 1:
            break
        if billed and retry_ok is not None and not retry_ok():
            raise CapReached(f"no room under the cap to retry after {last}")
        wait = min(MAX_WAIT, wait if wait is not None else 5 * 2 ** attempt + random.uniform(0, 1))
        log(f"  anthropic {last}, retrying in {wait:.0f}s")
        sleep(wait)
    e = TransientAPIError(f"gave up after {attempts} attempts: {last}")
    e.maybe_billed = billed          # the last attempt timed out: charge it
    raise e


# ---------------------------------------------------------------- batches
def _batch_errors(what, e):
    """Map an SDK error on a batch endpoint to ours. 404 is NotFound: the batch
    is gone or belongs to another key, which is a fact about that batch, not
    about the run."""
    import anthropic
    if isinstance(e, anthropic.APIStatusError):
        if e.status_code == 404:
            return NotFound(f"{what}: http 404: {_body(e)[:300]}")
        if e.status_code != 429 and e.status_code < 500:
            return FatalAPIError(f"{what}: http {e.status_code}: {_body(e)[:500]}")
        return TransientAPIError(f"{what}: http {e.status_code}")
    return TransientAPIError(f"{what}: {type(e).__name__}: {e}")


def submit(cl, requests, _tried=None):
    """requests: [(custom_id, params)]. Returns the batch id.

    Three outcomes the caller must keep apart:
      * a 4xx other than 429 is a refusal of the whole batch (too large, a bad
        parameter), so nothing was created: FatalAPIError;
      * a 429 is a refusal too, nothing created: TransientAPIError;
      * a timeout, a dropped connection or a 5xx may come after the API
        accepted the batch, which then runs and bills: AmbiguousSubmit. The
        caller keeps its pending row and stops; resubmitting could pay twice.
    """
    import anthropic
    one = _active(cl)
    try:
        b = one.messages.batches.create(requests=[{"custom_id": cid, "params": p} for cid, p in requests])
    except anthropic.APIStatusError as e:
        if e.status_code == 429:
            raise TransientAPIError("batch submit http 429") from e
        if e.status_code < 500:
            # Out of spend: nothing was created, so the other key (if there
            # is one) takes the same batch, and owns it from here on.
            _tried = set() if _tried is None else _tried
            if _next_key(cl, one, e, _tried):
                return submit(cl, requests, _tried)
            raise FatalAPIError(f"batch submit http {e.status_code}: {_body(e)[:500]}") from e
        raise AmbiguousSubmit(f"batch submit http {e.status_code}: {_body(e)[:300]}") from e
    except anthropic.APIConnectionError as e:
        raise AmbiguousSubmit(f"batch submit: {type(e).__name__}: {e}") from e
    if isinstance(cl, Keys):
        cl.owner[b.id] = one
    return b.id


# Reading a batch (its status, its results, the key's batch list) changes
# nothing on the API's side, so it is safe to repeat. A backfill polls for a
# day or more, and one 529, a reset connection or a stream cut halfway through
# a results file must not end it: these are retried for several minutes
# (GET_WAITS adds up to about seven) before TransientAPIError stops the run.
GET_WAITS = (5, 10, 20, 40, 60, 60, 60, 60, 60, 60)


def _stream_errors():
    """What the SDK's HTTP library raises while a body is being read (a
    dropped connection, a truncated stream), which the SDK does not wrap."""
    # A results line cut mid-JSON or mid-character, not every ValueError: a
    # ValueError from a bug in our own parsing must surface, not be retried.
    out = [OSError, json.JSONDecodeError, UnicodeDecodeError]
    for name in ("httpx2", "httpx"):
        try:
            mod = __import__(name)
        except ImportError:
            continue
        out += [mod.HTTPError, mod.StreamError]
    return tuple(out)


def _get(what, fn, sleep=None, log=print):
    """fn() with retries, for a read that is safe to repeat. NotFound and
    FatalAPIError are facts about the batch or the request and are raised at
    once. Everything else is retried, then raised as TransientAPIError: 429,
    5xx, connection and stream failures, and the SDK's own errors (a missing
    results_url, say)."""
    import anthropic
    sleep = sleep or time.sleep
    waits = GET_WAITS
    stream = _stream_errors()
    last = cause = None
    for attempt in range(len(waits) + 1):
        wait = None
        try:
            return fn()
        except (anthropic.APIStatusError, anthropic.APIConnectionError) as e:
            err = _batch_errors(what, e)
            if not isinstance(err, TransientAPIError):
                raise err from e
            last, cause = err, e
            if isinstance(e, anthropic.APIStatusError):
                wait = _retry_after(e)
        except (anthropic.AnthropicError, *stream) as e:
            last, cause = TransientAPIError(f"{what}: {type(e).__name__}: {e}"), e
        if attempt == len(waits):
            break
        wait = min(MAX_WAIT, wait if wait is not None else waits[attempt] + random.uniform(0, 1))
        log(f"  {last}, retrying in {wait:.0f}s")
        sleep(wait)
    raise TransientAPIError(f"gave up after {len(waits) + 1} attempts: {last}") from cause


def _owner(cl, batch_id, what, read, sleep, log):
    """read(client) for a batch, on the key that owns it. With one key that is
    the key. With two, each is asked until one knows the batch (another key's
    batch is a 404), and the answer is remembered, so a backfill's polling
    does not ask the wrong key every time. NotFound only when no key has it."""
    if not isinstance(cl, Keys):
        return _get(what, lambda: read(cl), sleep, log)
    missing = None
    for one in cl.readers(batch_id):
        try:
            out = _get(what, lambda: read(one), sleep, log)
        except NotFound as e:
            missing = e
            continue
        cl.owner[batch_id] = one
        return out
    cl.owner.pop(batch_id, None)
    raise missing


def retrieve(cl, batch_id, sleep=None, log=print):
    return _owner(cl, batch_id, f"batch {batch_id}", lambda c: c.messages.batches.retrieve(batch_id), sleep, log)


def recent_batches(cl, until=None, limit=100, max_pages=50, sleep=None, log=print):
    """The key's batches, newest first, back to the first one created before
    `until` (or to the end of the list), at most max_pages pages.

    Returns (batches, covered). covered says the listing reached a batch older
    than `until`, or the end of the list, so a batch created after `until`
    that is not in it does not exist. A pending row may only be settled as
    "none" on a covered listing.

    With a backup key the listing is both keys', newest first: a submission
    whose outcome is unknown may have gone out on either, and it is covered
    only when each key's list is."""
    if isinstance(cl, Keys):
        lists = [recent_batches(c, until, limit, max_pages, sleep, log) for _, c in cl.clients]
        for (_, c), (batches, _) in zip(cl.clients, lists):
            cl.owner.update({b.id: c for b in batches})
        merged = sorted((b for batches, _ in lists for b in batches), key=lambda b: b.created_at, reverse=True)
        return merged, all(covered for _, covered in lists)
    out, after = [], None
    for _ in range(max_pages):
        kw = {"limit": limit} if after is None else {"limit": limit, "after_id": after}
        page = _get("batch list", lambda: cl.messages.batches.list(**kw), sleep, log)
        data = list(page.data)
        out += data
        if until is not None and any(b.created_at < until for b in data):
            return out, True
        if not data or not getattr(page, "has_more", False):
            return out, True
        after = getattr(page, "last_id", None) or data[-1].id
    return out, False


def results(cl, batch_id, sleep=None, log=print):
    """{custom_id: ("succeeded", message) | ("errored", error_type, message) | ("expired"|"canceled",)}.

    Results arrive in any order; they are keyed by custom_id, which is the
    item id itself. The whole file is read inside the retry, so a stream cut
    halfway is read again from the start, never half-used.
    """
    def read(c):
        out = {}
        for r in c.messages.batches.results(batch_id):
            res = r.result
            if res.type == "succeeded":
                out[r.custom_id] = ("succeeded", res.message)
            elif res.type == "errored":
                err = _dump(res.error) or {}
                inner = err.get("error") or {}
                out[r.custom_id] = ("errored", inner.get("type") or "error",
                                    str(inner.get("message") or "")[:300])
            else:
                out[r.custom_id] = (res.type,)
        return out
    return _owner(cl, batch_id, f"batch {batch_id} results", read, sleep, log)
