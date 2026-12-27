"""How an answer leaves the server: whole, once, and as small as it goes.

Wire is a middleware (app/main.py) that does four things to a GET's answer,
all of them about the trip to the browser and none about what it says (and it
turns away an address no page of the site would ask, before anything reads,
logs or keeps it):

  * It lets the route finish while its answer is sent. FastAPI gives a
    route's database connection back only once its answer has been sent, so a
    phone on a slow network held one of a worker's connections, and one of
    its caller's places (app/ratelimit.py), for as long as its download took.
    The answer leaves meanwhile and waits for nothing: what a route does
    after it (a background task) may take minutes.
  * It names an API answer by its bytes (ETag), and answers 304 to a browser that
    already holds the same ones. The data moves a few times a day, so most of
    what a returning reader asks for is what they were sent last time.
  * It compresses what is not compressed already, a long answer in a thread:
    Starlette's own gzip does it on the event loop, where every other request
    of the process waits for it.
  * It says the browser may keep the answer but has to ask before using it,
    where the route said nothing. Without that a browser may keep nothing at
    all, and the page has nothing to draw while it asks (frontend/src/lib/keep.ts).

It keeps nothing. The answers worth keeping come to it finished, packed and
named by the functions below (ready.Answer), from the two places that keep
them: the lists' (app/ready.py) and the places' (app/pagecache.py).

An answer a route sends in pieces (Ask's stream of words) goes straight
through, untouched.
"""

import asyncio
import gzip
import hashlib

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse

# Below this an answer fits in one packet either way.
MIN_SIZE = 1024
# From here on packing takes long enough (about a millisecond) to be worth a
# thread instead of the event loop.
THREAD_SIZE = 64 * 1024
# Level 9 is five times slower than 6 and saves two or three percent.
LEVEL = 6
# The longest address answered. The longest the site itself asks, a search of
# 200 characters in an alphabet that takes nine letters to write each, is
# under a quarter of it.
MAX_URL = 8 * 1024


def accepts(header, coding):
    """Does an Accept-Encoding header take `coding`? A coding named with q=0
    is refused outright, which is how a client says "anything but"."""
    for part in (header or "").split(","):
        name, _, params = part.partition(";")
        if name.strip().lower() == coding:
            q = params.strip().lower().removeprefix("q=")
            try:
                return not params.strip() or float(q) > 0
            except ValueError:
                return False
    return False


def matches(header, etag):
    """Does an If-None-Match header name `etag`? Compared weakly, as the
    header asks: a proxy that repacks an answer marks its name W/."""
    if not header:
        return False
    bare = etag.removeprefix("W/")
    return any(t.strip() == "*" or t.strip().removeprefix("W/") == bare for t in header.split(","))


def keepable(control):
    """A Cache-Control that lets a browser keep an answer and has it ask
    before using it, unless the route already said how long it stays good."""
    parts = [p.strip() for p in (control or "").split(",") if p.strip()]
    said = {p.partition("=")[0].lower() for p in parts}
    return ", ".join(parts if said & {"max-age", "no-cache"} else [*parts, "no-cache"])


def etag_of(body):
    """What an answer is called: the same bytes have the same name whichever
    worker sends them. Weak, because the packed and the plain one share it."""
    return f'W/"{hashlib.blake2b(body, digest_size=12).hexdigest()}"'


def pack(body):
    # No time in the header, so that the same answer packs to the same bytes.
    return gzip.compress(body, compresslevel=LEVEL, mtime=0)


def _compressible(content_type):
    kind = (content_type or "").partition(";")[0].strip().lower()
    return kind.startswith("text/") and kind != "text/event-stream" or kind in (
        "application/json", "application/javascript", "image/svg+xml")


class Wire:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if len(scope.get("raw_path") or b"") + len(scope.get("query_string", b"")) > MAX_URL:
            await JSONResponse({"detail": "that address is too long"}, 414)(scope, receive, send)
            return

        start = None        # the headers, held until the body is whole
        leaving = None      # the whole answer on its way; None where it is sent in pieces

        async def hold(message):
            nonlocal start, leaving
            kind = message["type"]
            if kind == "http.response.start":
                start = message
            elif kind == "http.response.body" and start is not None and not message.get("more_body"):
                # Beside the route and not after it, nor in its way.
                whole, start = start, None
                leaving = asyncio.create_task(self._send(scope, whole, message.get("body", b""), send))
            else:
                # The first of several pieces, or something else entirely.
                if start is not None:
                    first, start = start, None
                    await send(first)
                await send(message)

        try:
            await self.app(scope, receive, hold)
        except BaseException:
            # What failed after the answer (a background task) does not take
            # it back, as it would not without this.
            if leaving is not None:
                await asyncio.wait([leaving])
            raise
        if leaving is not None:
            await leaving
        elif start is not None:
            # Headers and no body: not an answer. The server says so better.
            await send(start)

    async def _send(self, scope, start, body, send):
        asked = Headers(scope=scope)
        headers = MutableHeaders(raw=list(start["headers"]))
        # Only a read of the API that worked is worth keeping, and one marked
        # no-store (a reader's own places, app/routers/me.py) must not even
        # be named. The page and its files say all of this for themselves
        # (app/pages.py).
        named = (scope["method"] == "GET" and start["status"] == 200 and scope["path"].startswith("/api/")
                 and "no-store" not in (headers.get("cache-control") or "").lower())
        packable = (len(body) >= MIN_SIZE and "content-encoding" not in headers
                    and _compressible(headers.get("content-type")))

        if named:
            headers["Cache-Control"] = keepable(headers.get("cache-control"))
            etag = headers.get("etag")
            if etag is None:
                etag = headers["ETag"] = etag_of(body)
            if matches(asked.get("if-none-match"), etag):
                for gone in ("content-length", "content-type", "content-encoding"):
                    if gone in headers:
                        del headers[gone]
                if packable:
                    headers.add_vary_header("Accept-Encoding")
                await send({**start, "status": 304, "headers": headers.raw})
                await send({"type": "http.response.body", "body": b""})
                return

        if packable:
            headers.add_vary_header("Accept-Encoding")
            if accepts(asked.get("accept-encoding"), "gzip"):
                body = await run_in_threadpool(pack, body) if len(body) >= THREAD_SIZE else pack(body)
                headers["Content-Encoding"] = "gzip"
                headers["Content-Length"] = str(len(body))
        await send({**start, "headers": headers.raw})
        await send({"type": "http.response.body", "body": body})
