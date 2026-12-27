"""Finished answers, kept as the bytes that are sent.

The lists are the same for everyone who asks, and nearly everyone asks for
the same few. So an answer from memory (app/lists.py) is kept here, already
JSON and already compressed, under the path and query it was asked by, and
the next request for it is answered by the middleware below before a route,
a thread or a database connection is involved: a lookup in a dict.

That is worth more than the milliseconds. A worker has forty threads and ten
connections, and when the database is slow the requests that need it hold
all of them; the first page of the site must not stand in that queue.

What can change an answer is its city's pack, or a table beside it, and then
what was kept of it is emptied (forget); and the clock, because the window a
count covers slides with it. It slides in steps of STEP, the same for every
worker (moment), so two workers asked the same thing say the same bytes under
the same name, and a browser that was told by one is told by the other that
it has it already. When a step has passed, the next request still gets the
old answer at once and a thread of its own works it out again behind it; one
two steps old is not served.

Nothing kept here may hold a comment: one found deleted must lose its link at
once, and this does not hear of it. app/pagecache.py does.
"""

import gzip
import logging
import threading
import time
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor

from starlette.datastructures import Headers
from starlette.responses import Response

from . import wire

log = logging.getLogger("uvicorn.error")

# What leaves a window at its far end leaves it up to this late: an hour in a
# week, a month or a year. What is new is counted as soon as it is packed.
STEP = 3600                                                  # TUNE
# All answers of one worker together, compressed. A page of a list is about
# 10 KB, a city's pins 60, so this is a few hundred of them.
MAX_BYTES = 12 * 1024 * 1024
# How long one request waits for another's working out before doing its own.
WAIT = 5.0


def moment(now=None):
    """The time every window ends at: the last whole step of the clock."""
    return int((time.time() if now is None else now) // STEP * STEP)


class Answer:
    """One finished answer: packed, and named by its bytes (app/wire.py, which
    also tells a browser that names it that it has it already). Kept packed
    only; the rare client that does not take gzip has it unpacked."""

    __slots__ = ("packed", "gzipped", "etag", "cache_control")

    def __init__(self, body: bytes, cache_control="no-cache"):
        self.etag = wire.etag_of(body)
        self.gzipped = len(body) >= wire.MIN_SIZE
        self.packed = wire.pack(body) if self.gzipped else body
        # no-cache: the browser may keep it, and asks each time whether it
        # still stands, which costs a 304 and not the body.
        self.cache_control = cache_control

    def body(self):
        return gzip.decompress(self.packed) if self.gzipped else self.packed

    def response(self, headers) -> Response:
        out = {"ETag": self.etag, "Cache-Control": self.cache_control}
        if self.gzipped:
            out["Vary"] = "Accept-Encoding"
            if wire.accepts(headers.get("accept-encoding"), "gzip"):
                return Response(self.packed, media_type="application/json", headers={**out, "Content-Encoding": "gzip"})
        return Response(self.body(), media_type="application/json", headers=out)


class _Kept:
    __slots__ = ("answer", "make", "of", "at", "busy")

    def __init__(self, answer, make, of, at):
        self.answer, self.make, self.of, self.at, self.busy = answer, make, of, at, False


class Answers:
    """Answers by (path, query string), the least recently asked for going
    first when they weigh more than `max_bytes`."""

    def __init__(self, max_bytes=MAX_BYTES, clock=time.time):
        self.max_bytes, self.clock = max_bytes, clock
        self._lock = threading.Lock()
        self._by = OrderedDict()
        self._bytes = 0
        self._round = 0
        self._making = {}           # (key, round) -> the Future of one being worked out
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
            age = moment(self.clock()) - kept.at
            if not 0 <= age < 2 * STEP:
                self._drop(key)
                return None
            self._by.move_to_end(key)
            again = age > 0 and not kept.busy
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
        what the answer is about, for forget(); None is about everything.

        Asked for by many at once, it is worked out by the first of them: just
        after a city's new pack that is everyone who is reading, and a city's
        names are sixty milliseconds of one processor."""
        with self._lock:
            asked_in = self._round
            # Under its round, so that nobody waits for one already out of date.
            flight = self._making.get((key, asked_in))
            first = flight is None
            if first:
                flight = self._making[key, asked_in] = Future()
        if not first:
            try:
                return flight.result(WAIT)
            except TimeoutError:
                return make()
        # Before it is worked out, so that a step in between has it made again.
        at = moment(self.clock())
        try:
            answer = make()
            if answer is not None:
                self._put(key, answer, make, of, asked_in, at)
            flight.set_result(answer)
            return answer
        except BaseException as e:
            flight.set_exception(e)
            raise
        finally:
            with self._lock:
                del self._making[key, asked_in]

    def _again(self, key, kept, asked_in):
        at = moment(self.clock())
        try:
            answer = kept.make()
        except Exception:
            # The old one stands for its second step, and is tried again.
            log.exception("could not renew the answer to %.200r", key)
            kept.busy = False
            return
        if answer is None:
            with self._lock:
                if self._by.get(key) is kept:
                    self._drop(key)
        else:
            self._put(key, answer, kept.make, kept.of, asked_in, at)

    def _put(self, key, answer, make, of, asked_in, at):
        with self._lock:
            # Worked out from what forget() has since thrown away.
            if asked_in != self._round:
                return
            if key in self._by:
                self._drop(key)
            self._by[key] = _Kept(answer, make, of, at)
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
