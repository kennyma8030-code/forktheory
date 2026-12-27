"""Finished answers, kept as the bytes that are sent.

The lists are the same for everyone who asks, and nearly everyone asks for
the same few. So an answer from memory (app/lists.py) is kept here, already
JSON and already compressed, under the path and query it was asked by, and
the next request for it is answered by the middleware below before a route,
a thread or a database connection is involved: a lookup in a dict.

That is worth more than the milliseconds. A worker has forty threads and twenty
connections, and when the database is slow the requests that need it hold
all of them; the first page of the site must not stand in that queue.

What can change an answer is its city's pack, or a table beside it, and then
what was kept of it is emptied (forget); and the clock, because the window a
count covers slides with it. It slides in steps of STEP, the same for every
worker (moment), so two workers asked the same thing say the same bytes under
the same name, and a browser that was told by one is told by the other that
it has it already. An answer from before the last step is not served: to work
it out again takes a few milliseconds, which is less than it is worth to have
a list and its pins, asked for one after the other, disagree on the numbers.

What is kept is bounded in every way a caller could make it grow: under
the parameters its route knows, only for a query of a sensible length, and
with the query and the entry itself counted in what it weighs.

Nothing kept here may hold a comment: one found deleted must lose its link at
once, and this does not hear of it. app/pagecache.py does.
"""

import gzip
import threading
import time
from collections import Counter, OrderedDict
from concurrent.futures import Future
from urllib.parse import unquote_plus

from starlette.datastructures import Headers
from starlette.responses import Response

from . import wire

# What leaves a window at its far end leaves it up to this late: an hour in a
# week, a month or a year. What is new is counted as soon as it is packed.
STEP = 3600                                                  # TUNE
# All answers of one worker together, compressed. A page of a list is about
# 10 KB, a city's pins 60, so this is a few hundred of them.
MAX_BYTES = 12 * 1024 * 1024
MAX_ENTRIES = 2000
# What one entry takes beside its body and its query, about.
OVERHEAD = 1024
# A query longer than this is answered and not kept. Every filter at once is
# about half of it.
MAX_QUERY = 1024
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


class Answers:
    """Answers by (path, query string), the least recently asked for going
    first when there are more than `max_entries` or they weigh more than
    `max_bytes`."""

    def __init__(self, max_bytes=MAX_BYTES, max_entries=MAX_ENTRIES, clock=time.time):
        self.max_bytes, self.max_entries, self.clock = max_bytes, max_entries, clock
        self._lock = threading.Lock()
        self._by = OrderedDict()    # key -> (answer, what it is about, the step it is of)
        self._bytes = 0
        # How often everything, anything, and each city's was forgotten.
        self._all, self._any, self._of = 0, 0, Counter()
        self._making = {}           # (key, round, step) -> the Future of one being worked out

    def _round(self, of):
        """With the lock held: what an answer about `of` is worked out in.
        It ends when that is forgotten, and not when another city is."""
        return self._all, self._any if of is None else self._of[of]

    def get(self, key):
        """The answer to `key` if one is kept and still right, or None."""
        with self._lock:
            kept = self._by.get(key)
            if kept is None:
                return None
            if kept[2] != moment(self.clock()):
                self._drop(key)
                return None
            self._by.move_to_end(key)
            return kept[0]

    def make(self, key, make, of=None):
        """make() -> Answer, kept under `key`, or only made where that is None
        (key_of). It returns None when it cannot (the packs are gone), and
        then nothing is kept. `of` is what the answer is about, for forget();
        None is about everything.

        Asked for by many at once, it is worked out by the first of them: just
        after a city's new pack that is everyone who is reading, and a city's
        names are sixty milliseconds of one processor."""
        if key is None:
            return make()
        # The middleware looked under what was asked, word for word.
        kept = self.get(key)
        if kept is not None:
            return kept
        # Before it is worked out, so that a step in between has it made again.
        at = moment(self.clock())
        with self._lock:
            # Under its round, so that nobody waits for one already out of date.
            asked_in = self._round(of)
            job = (key, asked_in, at)
            flight = self._making.get(job)
            first = flight is None
            if first:
                flight = self._making[job] = Future()
        if not first:
            try:
                return flight.result(WAIT)
            except TimeoutError:
                return make()
        try:
            answer = make()
            if answer is not None:
                self._put(key, answer, of, asked_in, at)
            flight.set_result(answer)
            return answer
        except BaseException as e:
            flight.set_exception(e)
            raise
        finally:
            with self._lock:
                del self._making[job]

    def _put(self, key, answer, of, asked_in, at):
        with self._lock:
            # Worked out from what forget() has since thrown away.
            if asked_in != self._round(of):
                return
            if key in self._by:
                self._drop(key)
            self._by[key] = (answer, of, at)
            self._bytes += self._weight(key, answer)
            while len(self._by) > self.max_entries or self._bytes > self.max_bytes and len(self._by) > 1:
                self._drop(next(iter(self._by)))

    @staticmethod
    def _weight(key, answer):
        return len(answer.packed) + sum(map(len, key)) + OVERHEAD

    def _drop(self, key):
        """With the lock held."""
        self._bytes -= self._weight(key, self._by.pop(key)[0])

    def forget(self, of=None):
        """Everything kept is from before, or everything about `of`: keep
        none of it, nor anything being worked out at this moment."""
        with self._lock:
            self._any += 1
            if of is None:
                self._all += 1
            else:
                self._of[of] += 1
            for key in [k for k, kept in self._by.items() if of is None or kept[1] in (None, of)]:
                self._drop(key)

    def __len__(self):
        with self._lock:
            return len(self._by)


ANSWERS = Answers()


_known = {}         # a route's path -> the names of the parameters it takes


def _names(dependant):
    return {p.alias for p in dependant.query_params}.union(*map(_names, dependant.dependencies))


def key_of(scope):
    """What the answer to a request is kept under, or None where it is not to
    be. A parameter the route does not read is left out of it: it changes
    nothing in the answer, and would otherwise have the same one worked out
    and kept again for every word a caller makes up."""
    query = scope.get("query_string", b"")
    route = scope["route"]
    names = _known.get(route.path)
    if names is None:
        names = _known[route.path] = _names(route.dependant)
    query = b"&".join(part for part in query.split(b"&")
                      if unquote_plus(part.partition(b"=")[0].decode("latin-1")) in names)
    return (scope["path"], query) if len(query) <= MAX_QUERY else None


class Ready:
    """The middleware: what is kept is answered here, and everything else
    goes on to its route. Inside the sign-in gate and the read limit
    (app/main.py), so neither is got around. On the event loop, and safe
    there: a lookup under a lock nobody holds for long."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] == "GET":
            # Before there is a route to say what it reads, so word for word;
            # one with more in it is found by the route itself (make).
            answer = ANSWERS.get((scope["path"], scope.get("query_string", b"")))
            if answer is not None:
                await answer.response(Headers(scope=scope))(scope, receive, send)
                return
        await self.app(scope, receive, send)
