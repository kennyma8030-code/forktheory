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

import os
import logging
import threading
import time
from collections import deque
from typing import Annotated, Literal

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .. import auth
from ..ask import loop
from ..city import Sub
from .search import caller as ip_of

log = logging.getLogger("uvicorn.error")

router = APIRouter()

# A conversation the client resends whole. Questions are short; earlier
# answers can be long, but the frontend is the only writer of those and a
# cap keeps a hostile client from buying a huge prompt with our key.     TUNE
MAX_MESSAGES = 21
MAX_QUESTION = 1000
MAX_ANSWER = 8000
MAX_TOTAL = 40_000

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
    messages: list[Message] = Field(min_length=1, max_length=MAX_MESSAGES)


class AskResponse(BaseModel):
    answer: str
    citations: dict
    places: dict
    steps: list
    usage: dict
    notes: list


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
    if sum(len(m.content) for m in messages) > MAX_TOTAL:
        return "This conversation is too long to continue. Start a new one."
    return None


def who(request: Request):
    """The rate-limit key: the signed-in address when the gate is on and
    the cookie is good, else the client's address as search reads it."""
    if auth.CONFIG is not None:
        email = auth.read_session(auth.CONFIG, request.cookies.get(auth.SESSION_COOKIE))
        if email:
            return "user:" + email, True
    return "ip:" + ip_of(request), False


@router.post("/api/ask", response_model=AskResponse, summary="Ask a question about restaurants")
def ask(request: Request, sub: Sub, body: Annotated[AskBody, Body()]):
    """A model answers the conversation's last question by calling tools over
    this city's comments, places and ratings, and cites every claim.

    Send the whole conversation each time; nothing is kept between requests
    but a log row. `answer` is plain text with `**bold**`, `- ` list lines,
    `[c:<comment_id>]` citations (each in `citations`, with a null permalink
    when Reddit deleted the comment) and `[p:<entity_key>]` place references
    (each in `places`). `steps` lists the tool calls made; `notes` says what
    the reader should know about how far to trust the answer."""
    try:
        settings = loop.Settings.from_env()
        if not settings.key:
            raise loop.Unavailable("ASK_ANTHROPIC_API_KEY is not set")
    except loop.AskError as e:
        raise _refusal(e) from None
    problem = check(body.messages)
    if problem:
        raise HTTPException(status_code=422, detail=problem)
    key, signed_in = who(request)
    if not SLOTS.acquire(timeout=SLOT_WAIT):
        raise HTTPException(status_code=429, headers={"Retry-After": "10"},
                            detail="Ask is busy answering other questions. Try again in a few seconds.")
    try:
        # Counted only now that the question has somewhere to run.
        if not RATE.take(key):
            raise HTTPException(status_code=429, headers={"Retry-After": "60"},
                                detail="You have asked a lot of questions in a short time. "
                                       "Wait a minute and try again.")
        result = loop.ask(sub, [m.model_dump() for m in body.messages], settings=settings,
                          signed_in=signed_in)
    except loop.AskError as e:
        raise _refusal(e) from None
    finally:
        SLOTS.release()
    return JSONResponse(result.public(), headers={"Cache-Control": "no-store"})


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
