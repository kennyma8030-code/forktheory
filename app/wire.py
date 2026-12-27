"""How an answer leaves the server: whole, once, and as small as it goes.

Wire is a middleware (app/main.py) that does four things to a GET's answer,
all of them about the trip to the browser and none about what it says:

  * It lets the route finish before the first byte is sent. FastAPI gives a
    route's database connection back only once its answer has been sent, so a
    phone on a slow network held one of a worker's ten connections, and one of
    its caller's places (app/ratelimit.py), for as long as its download took.
  * It names an API answer by its bytes (ETag), and answers 304 to a browser that
    already holds the same ones. The data moves a few times a day, so most of
    what a returning reader asks for is what they were sent last time.
  * It compresses, and keeps what it compressed under that name. The same few
    answers go out again and again, and packing the longest of them (the city's
    names, over a megabyte) takes longer than looking everything up. Starlette's
    own gzip packs each answer afresh, and on the event loop, where every other
    request of the process waits for it.
  * It says the browser may keep the answer but has to ask before using it,
    where the route said nothing. Without that a browser may keep nothing at
    all, and the page has nothing to draw while it asks (frontend/src/lib/keep.ts).

An answer a route sends in pieces (Ask's stream of words) goes straight
through, untouched.
"""

import gzip
import hashlib
import threading
from collections import OrderedDict

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders

# Below this an answer fits in one packet either way.
MIN_SIZE = 1024
# From here on packing takes long enough (about a millisecond) to be worth a
# thread instead of the event loop.
THREAD_SIZE = 64 * 1024
# Level 9 is five times slower than 6 and saves two or three percent.
LEVEL = 6
# What one worker keeps of its packed answers, in bytes. The longest is about
# 0.2 MB and a list about 25 KB, so this is every city's names and pins and
# some hundreds of places.
KEPT_BYTES = 6 * 1024 * 1024


class Packed:
    """Compressed answers by the name of what they hold, the least recently
    used dropped first once they take more than `limit` bytes together. The
    name is a digest of the answer, so an entry can never be out of date."""

    def __init__(self, limit=KEPT_BYTES):
        self.limit = limit
        self._by = OrderedDict()
        self._size = 0
        self._lock = threading.Lock()

    def get(self, name):
        with self._lock:
            packed = self._by.get(name)
            if packed is not None:
                self._by.move_to_end(name)
            return packed

    def put(self, name, packed):
        with self._lock:
            if len(packed) > self.limit or name in self._by:
                return
            self._by[name] = packed
            self._size += len(packed)
            while self._size > self.limit:
                self._size -= len(self._by.popitem(last=False)[1])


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


def name_of(body):
    """What an answer is called: the same bytes always have the same name."""
    return hashlib.blake2b(body, digest_size=16).hexdigest()


def etag_of(body):
    # Weak, because the packed and the plain answer share it.
    return f'W/"{name_of(body)}"'


def pack(body):
    # No time in the header, so that the same answer packs to the same bytes.
    return gzip.compress(body, compresslevel=LEVEL, mtime=0)


def _compressible(content_type):
    kind = (content_type or "").partition(";")[0].strip().lower()
    return kind.startswith("text/") and kind != "text/event-stream" or kind in (
        "application/json", "application/javascript", "image/svg+xml")


class Wire:
    def __init__(self, app, packed=None):
        self.app = app
        self.packed = packed or Packed()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        start = None        # the headers, held until the body is whole
        body = None         # the whole body; None once it is sent in pieces

        async def hold(message):
            nonlocal start, body
            kind = message["type"]
            if kind == "http.response.start":
                start = message
            elif kind == "http.response.body" and start is not None and not message.get("more_body"):
                body = message.get("body", b"")
            else:
                # The first of several pieces, or something else entirely.
                if start is not None:
                    first, start = start, None
                    await send(first)
                await send(message)

        await self.app(scope, receive, hold)
        if start is None:
            return
        if body is None:
            # Headers and no body: not an answer. The server says so better.
            await send(start)
            return
        await self._send(scope, start, body, send)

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

        name = name_of(body) if named or packable else None
        if named:
            headers["Cache-Control"] = keepable(headers.get("cache-control"))
            etag = headers.get("etag")
            if etag is None:
                etag = headers["ETag"] = f'W/"{name}"'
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
                packed = self.packed.get(name)
                if packed is None:
                    packed = await run_in_threadpool(pack, body) if len(body) >= THREAD_SIZE else pack(body)
                    self.packed.put(name, packed)
                body = packed
                headers["Content-Encoding"] = "gzip"
                headers["Content-Length"] = str(len(body))
        await send({**start, "headers": headers.raw})
        await send({"type": "http.response.body", "body": body})
