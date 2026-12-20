"""Ask: a question answered by a model that reads the site's data (app/ask/loop.py).

Like search, the route takes no connection through get_conn: a request waits
on the model for most of its life and must hold no database connection while
it does. The tools take their own short ones.

A request costs real money, so it passes four gates before the model is
called: Ask must be configured (503), the body must be a conversation that
ends on the user's question (422), the process must have a free Ask slot,
and then the caller must be under their rate limits (429). The daily budget
is checked inside the loop (429 too). A 503 tells the reader only that Ask
is off; why goes to the log.

Nothing about the caller is kept. The signed-in address, when the sign-in
gate is on, only tells callers apart for the rate limit, which is more
honest than the address of a shared network; the log row records only
whether the caller was signed in.
"""

import json
import os
import logging
import queue
import threading
import time
import types
from collections import deque

import anyio.from_thread
from typing import Annotated, Literal

from fastapi import APIRouter, Body, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from .. import auth
from ..ask import flow, loop
from ..city import Sub
from .search import caller as ip_of

log = logging.getLogger("uvicorn.error")

router = APIRouter()

# A conversation the client resends whole. Questions are short. An earlier
# answer is accepted at any length the loop could have written (ASK_MAX_TOKENS
# of 8,000 is at most about 32,000 characters). Past MAX_MESSAGES or
# MAX_TOTAL the conversation is not refused but trimmed (trim): the first
# question and the latest turns are sent, and the reader is told. The
# frontend trims by the same rule (frontend/src/lib/ask.ts trimHistory), so
# these numbers are in both places.                                      TUNE
MAX_MESSAGES = 21
MAX_QUESTION = 1000
MAX_ANSWER = 36_000
MAX_TOTAL = 48_000
# What a request body may hold at all, before trimming: a bound on what a
# hostile client can make the server parse, far past any real conversation.
MAX_SENT = 101

class Rate:
    """At most `limit` questions per `seconds` for each caller, for every
    (limit, seconds) pair at once, per process; with two workers a caller
    gets up to twice this, as with search.Window.

    Unlike search.Window it checks every window before it records a hit in
    any, and the route asks only once the question has a slot to run in: a
    caller told "busy" or refused by the hourly limit has not used up a
    question."""

    def __init__(self, windows):
        self.windows = list(windows)
        self._hits = {}
        self._lock = threading.Lock()

    def take(self, key):
        now = time.monotonic()
        longest = max(s for _, s in self.windows)
        with self._lock:
            if len(self._hits) > 10_000:        # a scan of addresses: start over
                self._hits.clear()
            q = self._hits.setdefault(key, deque())
            while q and now - q[0] > longest:
                q.popleft()
            for limit, seconds in self.windows:
                if sum(1 for t in q if now - t <= seconds) >= limit:
                    return False
            q.append(now)
            return True


#                                                                       TUNE
RATE = Rate([(int(os.environ.get("ASK_RATE_PER_MIN", "4")), 60),
             (int(os.environ.get("ASK_RATE_PER_HOUR", "30")), 3600)])
# Ask requests running at once in this process. Each holds a threadpool
# thread for up to ASK_SECONDS, and the pool's 40 threads also serve every
# other route; the image route's semaphore is the same idea.
SLOTS = threading.BoundedSemaphore(int(os.environ.get("ASK_CONCURRENCY", "3")))
SLOT_WAIT = 0.5


class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=MAX_ANSWER)


class AskBody(BaseModel):
    messages: list[Message] = Field(min_length=1, max_length=MAX_SENT)


class AskResponse(BaseModel):
    answer: str
    # answered | cut_off | incomplete | refused | search_unavailable. The
    # last is not an answer: `answer` is a generic sentence to show as a
    # failure the reader may retry (app/ask/loop.py SEARCH_DOWN).
    outcome: str
    citations: dict
    places: dict
    steps: list
    usage: dict
    notes: list
    # Only with ?trace=true (app/ask/flow.py); trace_error when it failed.
    trace: dict | None = None
    trace_error: str | None = None


def check(messages):
    """The sentence that says what is wrong with a conversation, or None."""
    if messages[-1].role != "user":
        return "The last message must be the user's question."
    for i, m in enumerate(messages):
        if m.role != ("user" if i % 2 == 0 else "assistant"):
            return "Messages must alternate, starting with the user."
        if not m.content.strip():
            return "A message is empty."
        if m.role == "user" and len(m.content) > MAX_QUESTION:
            return f"A question can be at most {MAX_QUESTION} characters."
    return None


def trim(messages):
    """(the messages to send, how many earlier turns were left out). A
    conversation past MAX_MESSAGES or MAX_TOTAL keeps its first question and
    its most recent turns: earlier answer-and-question pairs go from the
    middle, oldest first, so the turns still alternate and end on the
    question being asked. check() has made sure they alternate."""
    out = list(messages)
    dropped = 0
    while len(out) >= 5 and (len(out) > MAX_MESSAGES
                             or sum(len(m["content"]) for m in out) > MAX_TOTAL):
        del out[1:3]
        dropped += 1
    return out, dropped


def trimmed_note(dropped):
    return (f"This conversation is long, so its {dropped} earliest follow-up"
            f"{'s were' if dropped != 1 else ' was'} not sent with this question: Ask saw the first "
            "question and the most recent turns.")


def who(request: Request):
    """The rate-limit key: the signed-in address when the gate is on and
    the cookie is good, else the client's address as search reads it."""
    if auth.CONFIG is not None:
        email = auth.read_session(auth.CONFIG, request.cookies.get(auth.SESSION_COOKIE))
        if email:
            return "user:" + email, True
    return "ip:" + ip_of(request), False


@router.post("/api/ask", response_model=AskResponse, summary="Ask a question about restaurants")
def ask(request: Request, sub: Sub, body: Annotated[AskBody, Body()],
        trace: Annotated[bool, Query(description="Add the request's whole flow (the dev view)")] = False,
        stream: Annotated[bool, Query(description="Send progress and the answer's words as they "
                                                  "come (text/event-stream)")] = False):
    """A model answers the conversation's last question by calling tools over
    this city's comments, places and ratings, and cites every claim.

    Send the whole conversation each time; nothing is kept between requests
    but a log row. `answer` is plain text with `**bold**`, `- ` list lines,
    `[c:<comment_id>]` citations (each in `citations`, with a null permalink
    when Reddit deleted the comment) and `[p:<entity_key>]` place references
    (each in `places`). `steps` lists the tool calls made; `notes` says what
    the reader should know about how far to trust the answer. `outcome` says
    how the question ended; "search_unavailable" means search could not run
    and `answer` only says to try again in a minute.

    With `trace=true` the body also carries `trace`: every model turn and
    tool call in order, with arguments, replies, timings and cost
    (app/ask/flow.py). Like the rest of ?dev=1 it is open to anyone who can
    ask: it holds what the model was shown from data the site already
    serves, and what the question cost, never the prompt or a key.

    With `stream=true` a question that passes the gates is answered as
    server-sent events, each `data:` line one JSON object: `round` (a model
    call began; any text shown so far was not the answer and is dropped),
    `text` (the next words of that call), `tools` and `steps` (the lookups
    it asked for, and how each came back), then one `done` whose `reply` is
    the body described above, or one `error` with the `status` and `detail`
    the plain request would have failed with. The words in `text` events
    are provisional: only `done` carries the answer with its citations
    checked. A refusal at the gates is an ordinary error response, not a
    stream."""
    try:
        settings = loop.Settings.from_env()
        if not settings.key:
            raise loop.Unavailable("ASK_ANTHROPIC_API_KEY is not set")
    except loop.AskError as e:
        raise _refusal(e) from None
    problem = check(body.messages)
    if problem:
        raise HTTPException(status_code=422, detail=problem)
    messages, dropped = trim([m.model_dump() for m in body.messages])
    key, signed_in = who(request)
    notes = [trimmed_note(dropped)] if dropped else None
    mine = admit(key, request)
    if stream:
        # From here the worker owns the slot and gives it back (streamed).
        return streamed(request, sub, messages, settings, signed_in, notes, mine, trace)
    try:
        result = loop.ask(sub, messages, settings=settings, signed_in=signed_in,
                          client_gone=lambda: mine.stop.is_set() or client_left(request), notes=notes)
    except loop.Gone:
        # Nobody is waiting for this response; it is logged as abandoned.
        return JSONResponse({"detail": "The question was stopped."}, status_code=499)
    except loop.AskError as e:
        raise _refusal(e) from None
    finally:
        release(mine)
    out = result.public()
    if trace:
        out.update(traced(result))
    return JSONResponse(out, headers={"Cache-Control": "no-store"})


def admit(key, request):
    """This caller's place among the running questions, with a slot to run
    in and a question counted against their rate, or the 429 that says which
    of the three said no. Whoever is admitted must release()."""
    mine = RUNNING.begin(caller_key(key, request))
    try:
        if not mine.ready:
            raise HTTPException(status_code=429, headers={"Retry-After": "5"},
                                detail="Your previous question is still finishing. Ask again in a few "
                                       "seconds.")
        if not SLOTS.acquire(timeout=SLOT_WAIT):
            raise HTTPException(status_code=429, headers={"Retry-After": "10"},
                                detail="Ask is busy answering other questions. Try again in a few seconds.")
        # Counted only now that the question has somewhere to run.
        if not RATE.take(key):
            SLOTS.release()
            raise HTTPException(status_code=429, headers={"Retry-After": "60"},
                                detail="You have asked a lot of questions in a short time. "
                                       "Wait a minute and try again.")
    except BaseException:
        RUNNING.end(mine)
        raise
    return mine


def release(mine):
    SLOTS.release()
    RUNNING.end(mine)


# Seconds between two looks at whether the reader of a stream is still
# there, and how many of them pass in silence before a comment line is sent
# so that no proxy on the way takes the quiet for a dead connection.
STREAM_TICK = 1.0
STREAM_KEEPALIVE_TICKS = 10
STREAM_FAILED = "Ask failed unexpectedly. Try again in a minute."


def streamed(request, sub, messages, settings, signed_in, notes, mine, trace):
    """The question answered as server-sent events (see ask).

    The loop runs on a thread of its own and hands its events to a queue;
    the response reads the queue. They are apart because the loop blocks on
    the model for seconds at a time and a response body can only be written
    from the generator: one thread cannot both wait on the model and yield.
    The worker gives the slot back when the loop ends, whether or not anyone
    is still reading, so a reader who leaves cannot strand it; the reader's
    leaving sets `mine.stop`, which the loop sees before its next model call.

    text/event-stream on purpose: the gzip middleware leaves that type
    alone, where it would hold back any other until its buffer filled.
    """
    events = queue.Queue()

    def work():
        try:
            result = loop.ask(sub, messages, settings=settings, signed_in=signed_in,
                              client_gone=mine.stop.is_set, notes=notes, on_event=events.put)
            out = result.public()
            if trace:
                out.update(traced(result))
            events.put({"type": "done", "reply": out})
        except loop.Gone:
            events.put({"type": "error", "status": 499, "detail": "The question was stopped."})
        except loop.AskError as e:
            if e.status == 503:
                log.warning("ask unavailable: %s", e.detail)
            events.put({"type": "error", "status": e.status, "detail": e.public})
        except Exception:
            log.exception("ask: a streamed question failed")
            events.put({"type": "error", "status": 500, "detail": STREAM_FAILED})
        finally:
            release(mine)
            events.put(None)

    threading.Thread(target=work, name="ask-stream", daemon=True).start()

    def body():
        quiet = 0
        try:
            while True:
                try:
                    event = events.get(timeout=STREAM_TICK)
                except queue.Empty:
                    if client_left(request):
                        return
                    quiet += 1
                    if quiet % STREAM_KEEPALIVE_TICKS == 0:
                        yield b": waiting\n\n"
                    continue
                if event is None:
                    return
                quiet = 0
                try:
                    line = json.dumps(event, ensure_ascii=False, allow_nan=False, default=str)
                except ValueError:
                    log.exception("ask: a stream event could not be written")
                    line = json.dumps({"type": "error", "status": 500, "detail": STREAM_FAILED})
                yield f"data: {line}\n\n".encode()
        finally:
            # The reader is gone or the answer is sent; either way nothing
            # more is wanted of the loop.
            mine.stop.set()

    return StreamingResponse(body(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


TRACE_FAILED = "The flow of this answer could not be built."


def traced(result):
    """{"trace": ...} for the dev view, or {"trace_error": ...} when it
    cannot be built. By now the answer is written, paid for and logged, so
    nothing about the trace may cost the reader it: a failure is logged and
    said in one line, and the answer goes out as usual. The trace is
    checked as the response will serialise it, which refuses NaN."""
    try:
        t = flow.view(result)
        json.dumps(t, ensure_ascii=False, allow_nan=False)
        return {"trace": t}
    except Exception:
        log.exception("ask: the trace could not be built")
        return {"trace_error": TRACE_FAILED}


def client_left(request):
    """Whether the client has closed the connection: the reader pressed Stop
    or left. Asked from the route's worker thread through anyio, as
    request.is_disconnected is a coroutine. Checked with uvicorn (h11 and
    httptools) and this app's middleware on 2026-12-03: noticed within a
    second of the socket closing. A proxy that keeps the upstream connection
    open after its client goes would hide it; then the question runs to the
    end as before."""
    try:
        return anyio.from_thread.run(request.is_disconnected)
    except Exception:
        return False


def caller_key(key, request):
    """One running question per caller: the rate-limit key, and the tab's own
    id (X-Ask-Session, frontend/src/api/client.ts) when sent, so people
    behind one shared address do not stop each other's questions."""
    tab = (request.headers.get("x-ask-session") or "")[:64]
    return f"{key}|{tab}"


class Running:
    """The question each caller has running in this process. A new question
    from the same caller supersedes the old one: the old one is told to stop
    (it does so before its next model call or after its current round of
    tools, logged as abandoned), and the new one waits up to SUPERSEDE_WAIT
    for it to end, so one caller never holds two of the process's slots.
    Pressing Stop and asking again is the usual way this happens."""

    SUPERSEDE_WAIT = 20.0

    def __init__(self):
        self._lock = threading.Lock()
        self._by = {}

    def begin(self, key):
        mine = types.SimpleNamespace(key=key, stop=threading.Event(), done=threading.Event(), ready=True)
        with self._lock:
            before = self._by.get(key)
            self._by[key] = mine
        if before is not None:
            before.stop.set()
            mine.ready = before.done.wait(self.SUPERSEDE_WAIT)
        return mine

    def end(self, mine):
        mine.done.set()
        with self._lock:
            if self._by.get(mine.key) is mine:
                del self._by[mine.key]


RUNNING = Running()


def _refusal(e):
    """The HTTP error for a loop error: its public sentence for the reader,
    and the detail (which can name variables and modules) for the log."""
    if e.status == 503:
        log.warning("ask unavailable: %s", e.detail)
    headers = {"Retry-After": "60"} if e.status in (429, 502, 503) else None
    return HTTPException(status_code=e.status, detail=e.public, headers=headers)


@router.get("/api/ask/status", summary="Whether Ask is available here")
def status():
    """`{"enabled": true}` when this site can answer questions: a model key
    is configured and the tools load. No model call, no database; the answer
    is kept for half a minute, so it is safe on every page load."""
    return JSONResponse({"enabled": loop.enabled()}, headers={"Cache-Control": "private, max-age=60"})
