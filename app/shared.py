"""One answer for everybody who asks the same thing at about the same time.

A city's list, its places on the map, its filters and its names are the same
for every reader and move only when the scores are rebuilt, a few times a
day. Shared is the innermost middleware (app/main.py). It keeps those answers
as they left the route, already packed, so that asking for one again needs no
thread, no database connection and no JSON, and three things follow:

  * Readers who arrive together cost one query. The first request for an
    answer asks the route and the others wait for that one, without a
    connection in their hands. The names of a city are the clearest case:
    building them takes some 25 MB of rows for the length of the request,
    and a worker that built ten at once grew by 500 MB it never gave back.
  * Nobody waits for an answer to be made again. One past its time is still
    sent, and asked for afresh behind it.
  * A worker has the first screen ready before its first visitor (warm).

It is a cache of answers, never a store: each worker has its own, and one that
is lost costs only the route's own work. Only the paths in ROUTES take part,
and the route is asked without the reader's cookies, so an answer that
depended on who was asking could not end up here.
"""

import asyncio
import gzip
import logging
import time
from collections import OrderedDict
from urllib.parse import urlencode

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders

from . import wire

log = logging.getLogger("uvicorn.error")

# How old an answer may be and still be sent while the next is made. The
# scores are rebuilt every few hours, so an older one is at most a rebuild
# behind, for one reader, once.
STALE = 6 * 3600.0
# How many seconds each path's answer is sent before it is asked for again,
# and how long after that it may still be sent. A minute for a ranking, as the
# rankings themselves are kept (queries.LEDGER_CACHE). The names and the
# search's words are for matching as someone types.
#
# Nothing here holds a comment, and nothing that does may be added: one found
# deleted must lose its link at once, not when this has been made again. The
# pages about one restaurant are kept by app/pagecache.py, which knows.
ROUTES = {
    "/api/cities": (60.0, STALE),
    "/api/facets": (60.0, STALE),
    "/api/neighborhoods": (60.0, STALE),
    "/api/ledger": (60.0, STALE),
    "/api/ledger/entity": (60.0, STALE),
    "/api/ledger/pins": (60.0, STALE),
    "/api/boards": (60.0, STALE),
    "/api/boards/pins": (60.0, STALE),
    "/api/names": (300.0, STALE),
    "/api/search/vocabulary": (300.0, STALE),
}
# An answer that could not be made again is not asked for by every request
# that would have liked it, only every so often.
RETRY = 5.0
# What one worker keeps, in bytes, as packed: a page of a list is 25 KB, a
# city's pins 60 KB and its names 0.2 MB.
KEPT_BYTES = 8 * 1024 * 1024


class Answer:
    __slots__ = ("status", "headers", "body", "packed", "made", "due")

    def __init__(self, status, headers, body, packed):
        self.status, self.headers, self.body, self.packed = status, headers, body, packed
        self.made = None    # when it was kept, None for one that is not
        self.due = 0.0      # when it is next asked for

    def size(self):
        return len(self.body) + 512


class Keep:
    """The answers, and those being made. Everything here runs on the event
    loop, one thing at a time, so there is no lock."""

    def __init__(self, routes=None, limit=KEPT_BYTES, clock=time.monotonic):
        self.routes = ROUTES if routes is None else routes
        self.limit = limit
        self.clock = clock
        self.app = None             # the routes, once the middleware is built
        self._by = OrderedDict()    # (path, query) -> Answer, the one used longest ago first
        self._size = 0
        self._making = {}           # (path, query) -> the task making it

    def clear(self):
        self._by.clear()
        self._size = 0

    def times(self, path):
        """The path's (seconds until it is asked for again, seconds it may
        still be sent after that), or None for one that takes no part."""
        return self.routes.get(path)

    def find(self, key):
        """The kept answer for `key` if it may still be sent, else None."""
        answer = self._by.get(key)
        if answer is None:
            return None
        # What is open now is wrong once the hour has struck.
        stale = 0.0 if b"open_now=" in key[1] else self.times(key[0])[1]
        if self.clock() >= answer.due + stale:
            self._drop(key)
            return None
        self._by.move_to_end(key)
        return answer

    def _drop(self, key):
        gone = self._by.pop(key, None)
        if gone is not None:
            self._size -= gone.size()

    def _put(self, key, answer):
        self._drop(key)
        if answer.size() > self.limit:
            return
        self._by[key] = answer
        self._size += answer.size()
        while self._size > self.limit:
            self._drop(next(iter(self._by)))

    def make(self, key, scope):
        """The task that asks the route for `key`, started unless one is
        already under way. A task of its own rather than the first caller's,
        so that one who hangs up takes nobody else's answer along."""
        task = self._making.get(key)
        if task is None:
            task = self._making[key] = asyncio.get_running_loop().create_task(self._ask(key, scope))
            task.add_done_callback(lambda t: self._made(key, t))
        return task

    def _made(self, key, task):
        if self._making.get(key) is task:
            del self._making[key]
        # Read here so that a failure nobody was waiting for is not reported
        # as one that was forgotten; the route has logged its own.
        if not task.cancelled():
            task.exception()

    async def _ask(self, key, scope):
        old = self._by.get(key)
        if old is not None:
            # Until this one is made, or for good if it is not.
            old.due = max(old.due, self.clock() + RETRY)
        status, raw, pieces = 500, [], []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            nonlocal status, raw
            if message["type"] == "http.response.start":
                status, raw = message["status"], list(message["headers"])
            elif message["type"] == "http.response.body":
                pieces.append(message.get("body", b""))

        # Asked for by nobody in particular.
        plain = [(k, v) for k, v in scope["headers"] if k in (b"host", b"accept")]
        await self.app({**scope, "headers": plain, "state": {}}, receive, send)
        answer = await self._packed(status, raw, b"".join(pieces))
        if status == 200 and "no-store" not in (Headers(raw=raw).get("cache-control") or "").lower():
            answer.made = self.clock()
            answer.due = answer.made + self.times(key[0])[0]
            self._put(key, answer)
        return answer

    async def _packed(self, status, raw, body):
        if status != 200 or len(body) < wire.MIN_SIZE:
            return Answer(status, raw, body, False)
        headers = MutableHeaders(raw=raw)
        if "content-encoding" in headers:
            return Answer(status, raw, body, False)

        def pack():
            return wire.etag_of(body), wire.pack(body)

        etag, packed = await run_in_threadpool(pack)
        if "etag" not in headers:
            headers["ETag"] = etag
        headers.add_vary_header("Accept-Encoding")
        return Answer(status, headers.raw, packed, True)

    async def warm(self, app, paths):
        """Asks for `paths`, [(path, {parameter: value})], one after another,
        for a worker of `app` that has just started. A failure is only a
        visitor who waits as they would have."""
        for path, params in paths:
            query = urlencode(params).encode()
            scope = {"type": "http", "http_version": "1.1", "method": "GET", "scheme": "http", "path": path,
                     "raw_path": path.encode(), "root_path": "", "query_string": query, "headers": [],
                     "client": None, "server": None, "app": app}
            try:
                await self.make((path, query), scope)
            except Exception as e:
                log.warning("could not make %s ready ahead: %s", path, type(e).__name__)


class Shared:
    def __init__(self, app, keep):
        self.app = app
        self.keep = keep
        keep.app = app

    async def __call__(self, scope, receive, send):
        keep = self.keep
        if scope["type"] != "http" or scope["method"] != "GET" or keep.times(scope["path"]) is None:
            await self.app(scope, receive, send)
            return
        key = (scope["path"], scope["query_string"])
        answer = keep.find(key)
        if answer is None:
            answer = await asyncio.shield(keep.make(key, scope))
        elif keep.clock() >= answer.due:
            keep.make(key, scope)
        await _send(answer, scope, send, keep.clock())


async def _send(answer, scope, send, now):
    headers, body = answer.headers, answer.body
    if answer.made is not None:
        # The Date is when it is sent. Without this a page would take a list
        # made hours ago for today's, and not ask for the one being made. Said
        # of a new one too: a 304 leaves the browser every header it is silent on.
        headers = [*headers, (b"age", b"%d" % (now - answer.made))]
    if answer.packed:
        headers = MutableHeaders(raw=list(headers))
        if wire.accepts(Headers(scope=scope).get("accept-encoding"), "gzip"):
            headers["Content-Encoding"] = "gzip"
        else:
            body = await run_in_threadpool(gzip.decompress, body)
        headers["Content-Length"] = str(len(body))
        headers = headers.raw
    await send({"type": "http.response.start", "status": answer.status, "headers": headers})
    await send({"type": "http.response.body", "body": body})
