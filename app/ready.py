"""Finished answers, kept as the bytes that are sent.

The lists are the same for everyone who asks, and nearly everyone asks for
the same few. So an answer from memory (app/lists.py) is kept here, already
JSON and already compressed, under the path and query it was asked by, and
the next request for it is answered by the middleware below before a route,
a thread or a database connection is involved: a lookup in a dict.

That is worth more than the milliseconds. A worker has forty threads and ten
connections, and when the database is slow the requests that need it hold
all of them; the first page of the site must not stand in that queue.

An answer is served as it is for FRESH seconds. After that the next request
still gets it at once, and a thread of its own works it out again behind it;
past STALE it is not served. The window a count covers slides with the
clock, so a count can be that much behind it and no more: a year's window
that ends two minutes ago. A city's new pack
empties what was kept of that city (forget).
"""

import hashlib
import logging
import threading
import time
import zlib
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

from starlette.datastructures import Headers
from starlette.responses import Response

log = logging.getLogger("uvicorn.error")

FRESH = 60.0                                                 # TUNE
STALE = 600.0                                                # TUNE
# All answers of one worker together, compressed. A page of a list is about
# 10 KB, a city's pins 60, so this is a few hundred of them.
MAX_BYTES = 12 * 1024 * 1024
# 6, not the 9 the site compresses with elsewhere: a third of the time for
# one percent more bytes.
LEVEL = 6
# Below this a body is sent as it is, as GZipMiddleware's minimum_size has it.
SMALL = 1024


class Answer:
    """One body with its name. Kept compressed only; the rare client that
    does not take gzip has it unpacked."""

    __slots__ = ("packed", "gzipped", "etag", "cache_control")

    def __init__(self, body: bytes, cache_control="no-cache"):
        # Weak, because the same answer goes out compressed and not.
        self.etag = 'W/"%s"' % hashlib.blake2b(body, digest_size=12).hexdigest()
        self.gzipped = len(body) >= SMALL
        if self.gzipped:
            c = zlib.compressobj(LEVEL, zlib.DEFLATED, 16 + zlib.MAX_WBITS)
            body = c.compress(body) + c.flush()
        self.packed = body
        # no-cache: the browser may keep it, and asks each time whether it
        # still stands, which costs a 304 and not the body.
        self.cache_control = cache_control

    def body(self):
        return zlib.decompress(self.packed, 16 + zlib.MAX_WBITS) if self.gzipped else self.packed

    def response(self, headers) -> Response:
        out = {"ETag": self.etag, "Cache-Control": self.cache_control, "Vary": "Accept-Encoding"}
        if _matches(headers.get("if-none-match"), self.etag):
            return Response(status_code=304, headers=out)
        if self.gzipped and "gzip" in headers.get("accept-encoding", ""):
            # Named, so that GZipMiddleware (app/main.py) leaves it alone.
            return Response(self.packed, media_type="application/json", headers={**out, "Content-Encoding": "gzip"})
        return Response(self.body(), media_type="application/json", headers=out)


def _matches(asked, etag):
    """Whether If-None-Match names `etag`, weakly compared as a GET's is."""
    if not asked:
        return False
    names = [n.strip() for n in asked.split(",")]
    return "*" in names or etag.removeprefix("W/") in [n.removeprefix("W/") for n in names]


class _Kept:
    __slots__ = ("answer", "make", "of", "at", "busy")

    def __init__(self, answer, make, of, at):
        self.answer, self.make, self.of, self.at, self.busy = answer, make, of, at, False


class Answers:
    """Answers by (path, query string), the least recently asked for going
    first when they weigh more than `max_bytes`."""

    def __init__(self, max_bytes=MAX_BYTES, clock=time.monotonic):
        self.max_bytes, self.clock = max_bytes, clock
        self._lock = threading.Lock()
        self._by = OrderedDict()
        self._bytes = 0
        self._round = 0
        # One thread: these are worked out from memory, a few milliseconds
        # each, and are not what a worker's time should go to.
        self._later = ThreadPoolExecutor(1, thread_name_prefix="answers")

    def get(self, key):
        """The answer to `key` if one is kept, seeing to it that an old one
        is replaced; or None."""
        with self._lock:
            kept = self._by.get(key)
            if kept is None:
                return None
            age = self.clock() - kept.at
            if age >= STALE:
                self._drop(key)
                return None
            self._by.move_to_end(key)
            again = age >= FRESH and not kept.busy
            if again:
                kept.busy = True
                asked_in = self._round
        if again:
            self._later.submit(self._again, key, kept, asked_in)
        return kept.answer

    def make(self, key, make, of=None):
        """make() -> Answer, kept under `key`. make() is kept too, to work
        the answer out again when it has aged; it returns None when it no
        longer can (the packs are gone), and then nothing is kept. `of` is
        what the answer is about, for forget(); None is about everything."""
        with self._lock:
            asked_in = self._round
        answer = make()
        if answer is not None:
            self._put(key, answer, make, of, asked_in)
        return answer

    def _again(self, key, kept, asked_in):
        try:
            answer = kept.make()
        except Exception:
            # The old one stands until it is STALE, and is tried again.
            log.exception("could not renew the answer to %.200r", key)
            kept.busy = False
            return
        if answer is None:
            with self._lock:
                if self._by.get(key) is kept:
                    self._drop(key)
        else:
            self._put(key, answer, kept.make, kept.of, asked_in)

    def _put(self, key, answer, make, of, asked_in):
        with self._lock:
            # Worked out from what forget() has since thrown away.
            if asked_in != self._round:
                return
            if key in self._by:
                self._drop(key)
            self._by[key] = _Kept(answer, make, of, self.clock())
            self._bytes += len(answer.packed)
            while self._bytes > self.max_bytes and len(self._by) > 1:
                self._drop(next(iter(self._by)))

    def _drop(self, key):
        """With the lock held."""
        self._bytes -= len(self._by.pop(key).answer.packed)

    def forget(self, of=None):
        """Everything kept is from before, or everything about `of`: keep
        none of it, nor anything being worked out at this moment."""
        with self._lock:
            self._round += 1
            for key in [k for k, kept in self._by.items() if of is None or kept.of in (None, of)]:
                self._drop(key)

    def __len__(self):
        with self._lock:
            return len(self._by)


ANSWERS = Answers()


def key_of(scope):
    return scope["path"], scope.get("query_string", b"")


class Ready:
    """The middleware: what is kept is answered here, and everything else
    goes on to its route. Inside the sign-in gate and the read limit
    (app/main.py), so neither is got around. On the event loop, and safe
    there: a lookup under a lock nobody holds for long."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] == "GET":
            answer = ANSWERS.get(key_of(scope))
            if answer is not None:
                await answer.response(Headers(scope=scope))(scope, receive, send)
                return
        await self.app(scope, receive, send)
