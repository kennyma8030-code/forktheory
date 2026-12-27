"""How much one caller may ask of the site, so no one of them can use it up.

Two kinds of limit, because they protect two different things:

  * Window: at most so many in any stretch of time. For what costs money, a
    search (app/routers/search.py) and a question to Ask (app/routers/ask.py),
    where the count itself is the promise.
  * Bucket: a burst that refills steadily. For plain reads, where a page
    opening asks for many things at once and is then quiet, and what matters
    is the pace a script could keep up. It is also two numbers a caller,
    however many requests they send.

ReadLimit puts every /api route behind the buckets, so a new route is covered
without anyone remembering to, and holds each caller to a few reads running
at once. That last one is what protects the database: a worker has twenty
connections (app/db.py), and a few callers' slow queries fill them at a rate
no per-second limit would notice. A read past it waits its turn instead of
being refused, because one page of the site opens with more than that.

Everything here is in memory and per process. There is one (Procfile); with
two a caller would get up to twice each limit. A deploy starts everyone over. That
is still a ceiling, and the alternative is a shared store written on every
request. More workers or replicas would change that answer.

Nothing about a caller is kept: the address or the signed-in email is a key
in these tables until it is pushed out or the process ends, and the log
names callers by a tag that means nothing outside this process.
"""

import asyncio
import hashlib
import ipaddress
import logging
import math
import os
import secrets
import threading
import time
from collections import OrderedDict, deque
from urllib.parse import parse_qs

from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse

from . import auth, ready
from .routers import admin
from .routers import auth as auth_routes

log = logging.getLogger("uvicorn.error")

# Callers remembered at once by each limit. Past it the one heard from
# longest ago is forgotten, which only gives that one a fresh allowance;
# forgetting everyone would let a scan of addresses lift every limit.
MAX_CALLERS = 10_000


# --------------------------------------------------------------- the limits
class _Limit:
    def __init__(self, max_callers=MAX_CALLERS, clock=time.monotonic):
        self._max, self._clock = max_callers, clock
        self._by = OrderedDict()
        self._lock = threading.Lock()

    def _entry(self, key, new):
        """This caller's record, made if there is none; the lock is held."""
        entry = self._by.get(key)
        if entry is None:
            entry = self._by[key] = new()
            if len(self._by) > self._max:
                self._by.popitem(last=False)
        else:
            self._by.move_to_end(key)
        return entry

    def clear(self):
        with self._lock:
            self._by.clear()


class Window(_Limit):
    """At most `limit` in any `seconds`, for every (limit, seconds) pair at
    once.

    take() answers with the seconds to wait: 0.0 means go ahead, and only
    then is it counted. Every pair is checked before anything is recorded,
    so a caller refused by the hour has not used up any of their minute.
    """

    def __init__(self, limits, **kwargs):
        super().__init__(**kwargs)
        self.limits = list(limits)
        self._longest = max(seconds for _, seconds in self.limits)

    def take(self, key):
        with self._lock:
            now = self._clock()
            hits = self._entry(key, deque)
            while hits and now - hits[0] >= self._longest:
                hits.popleft()
            wait = 0.0
            for limit, seconds in self.limits:
                inside = [t for t in hits if now - t < seconds]
                if len(inside) >= limit:
                    # Until enough of them are too old to count. A limit of
                    # nothing never has room; say the whole stretch.
                    frees = inside[len(inside) - limit] + seconds - now if limit > 0 else seconds
                    wait = max(wait, frees)
            if wait <= 0:
                hits.append(now)
            return wait


class Bucket(_Limit):
    """`burst` at once, refilled at `per_second`. take() as Window's."""

    def __init__(self, burst, per_second, **kwargs):
        super().__init__(**kwargs)
        self.burst, self.per_second = float(burst), float(per_second)
        if self.burst < 1 or self.per_second <= 0:
            # At boot, rather than as a failure on some later request.
            raise ValueError("a bucket must hold at least 1 and refill faster than 0 a second")

    def take(self, key):
        with self._lock:
            now = self._clock()
            entry = self._entry(key, lambda: [self.burst, now])
            have = min(self.burst, entry[0] + (now - entry[1]) * self.per_second)
            wait = 0.0 if have >= 1 else (1 - have) / self.per_second
            entry[:] = [have if wait else have - 1, now]
            return wait


def retry_after(wait):
    """The Retry-After header for a wait: whole seconds, never early."""
    return {"Retry-After": str(max(1, math.ceil(wait)))}


def in_words(wait):
    """The same wait for a reader: "in 40 seconds", "in about 12 minutes"."""
    seconds = max(1, math.ceil(wait))
    if seconds < 90:
        return f"in {seconds} second{'' if seconds == 1 else 's'}"
    return f"in about {math.ceil(seconds / 60)} minutes"


# ------------------------------------------------------------- the callers
def address(request):
    """The network address a request came from.

    Behind Railway's edge the socket's peer is the proxy, so the address is
    read from the headers the edge sets. The LAST X-Forwarded-For entry is
    the one the edge itself appended; anything before it is whatever the
    client sent and cannot be trusted to tell callers apart.

    An IPv6 address is cut to its /64, the block one household or server is
    given: whoever holds one can send every request from a new address in it.
    """
    real = request.headers.get("x-real-ip")
    forwarded = request.headers.get("x-forwarded-for")
    if real:
        text = real.strip()
    elif forwarded:
        text = forwarded.split(",")[-1].strip()
    else:
        text = request.client.host if request.client else "unknown"
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return text[:64]
    if ip.version == 4:
        return str(ip)
    if ip.ipv4_mapped:
        return str(ip.ipv4_mapped)
    return str(ipaddress.ip_network((int(ip), 64), strict=False))


def caller(request):
    """(the key every limit counts by, whether they are signed in).

    The signed-in address where there is one, which is more honest than the
    address of a network that many people share; else that address."""
    email = auth.signed_in(request.cookies)
    return ("user:" + email.lower(), True) if email else ("ip:" + address(request), False)


# --------------------------------------------------------------- the reads
MODES = ("off", "log", "on")


def mode_from(env):
    """RATE_LIMIT: `on` refuses, `log` only says what it would have refused,
    `off` does neither. A misspelling stops the boot, as the sign-in gate's
    does (app/auth.py): a limit someone believes is on must not be off."""
    mode = (env.get("RATE_LIMIT") or "log").strip().lower()
    if mode not in MODES:
        raise RuntimeError(f"RATE_LIMIT must be one of {', '.join(MODES)}, not {mode!r}")
    return mode


# `log` until the numbers below have been checked against real readers. The
# limits on searches and on Ask do not depend on it; they are always on.
MODE = mode_from(os.environ)

# Routes that rank a city or look through the text of comments, which cost
# the database many times what the rest do.
HEAVY = frozenset({"/api/ledger", "/api/ledger/pins", "/api/boards", "/api/boards/pins",
                   "/api/search/matched"})
PLACE = "/api/restaurants/"


def kind_of(method, path, query_string=b""):
    """Which bucket a request draws from: "read", "heavy", "sign in", or None
    when it is not limited here. Pages, their files and /healthz touch little
    or nothing, and neither do signing out and setting off to sign in; only
    the way back from Google makes a call of its own. A question to Ask has
    limits of its own and may run for two minutes, which would count against
    the reads made beside it."""
    if path == "/auth/callback":
        return "sign in"
    if not path.startswith("/api/") or (path == "/api/ask" and method == "POST"):
        return None
    if path in HEAVY:
        return "heavy"
    query = parse_qs(query_string.decode("latin-1"))

    def says(name):
        return any(v.strip() for v in query.get(name, []))

    place, _, part = path[len(PLACE):].partition("/") if path.startswith(PLACE) else ("", "", "")
    if path == "/api/feed" or part in ("mentions", "voices"):
        # Only with words to look for; without them each is an indexed page.
        return "heavy" if says("q") else "read"
    if path == "/api/leaderboard":
        # A table of a few thousand rows, until a topic is looked for in
        # every mention of the city.
        return "heavy" if says("topic") else "read"
    if place and not part:
        # The workings add up every mention of the place, and during a refresh
        # may take a mean over the whole city (queries.aspect_detail). The
        # site's own page leaves them out (routers/restaurants.py detail).
        off = query.get("workings", [""])[-1].strip().lower() in ("false", "0", "no", "off", "f", "n")
        return "read" if off else "heavy"
    return "read"


class Reads:
    """What each caller has read lately, and what they have running now."""

    # Seconds between two looks for a free place. Looking, rather than being
    # woken, keeps this free of any one event loop; the bucket is asked
    # first, so it also bounds how many can be looking.
    LOOK = 0.05

    def __init__(self, read=(120, 5), heavy=(60, 2), sign_in=(20, 0.5), at_once=8, patience=5.0, **kwargs):
        self.buckets = {"read": Bucket(*read, **kwargs), "heavy": Bucket(*heavy, **kwargs),
                        "sign in": Bucket(*sign_in, **kwargs)}
        self.at_once, self.patience = at_once, patience
        self._running = {}
        self._lock = threading.Lock()

    def start(self, key, anyway=False):
        """Take one of the caller's places, if one is free or `anyway`.
        Whoever gets True must finish()."""
        with self._lock:
            n = self._running.get(key, 0)
            if n >= self.at_once and not anyway:
                return False
            self._running[key] = n + 1
            return True

    async def wait(self, key):
        """start(), waiting up to `patience` seconds for a place. Nothing is
        held meanwhile, neither a thread nor a database connection."""
        until = time.monotonic() + self.patience
        while time.monotonic() < until:
            await asyncio.sleep(self.LOOK)
            if self.start(key):
                return True
        return False

    def finish(self, key):
        with self._lock:
            left = self._running[key] - 1
            if left:
                self._running[key] = left
            else:
                del self._running[key]


#                                                                       TUNE
READS = Reads(read=(int(os.environ.get("READ_BURST", "120")),
                    float(os.environ.get("READ_PER_SEC", "5"))),
              heavy=(int(os.environ.get("READ_HEAVY_BURST", "60")),
                     float(os.environ.get("READ_HEAVY_PER_SEC", "2"))),
              at_once=int(os.environ.get("READ_AT_ONCE", "8")),
              patience=float(os.environ.get("READ_WAIT", "5")))

# One line a minute for each caller and limit: a script that is over the
# limit is over it on every request.
_said = Window([(1, 60)])
_SALT = secrets.token_bytes(16)


def _tag(key):
    """A caller's name in the log: enough to see that two lines are one
    caller, and nothing that says who."""
    return hashlib.blake2b(key.encode("utf-8", "replace"), key=_SALT, digest_size=4).hexdigest()


def _say(what, key, limit, method, path):
    if _said.take((key, limit)):
        return
    # The path without its query, which holds what someone searched for; as
    # a repr, because it arrives decoded and could carry a line break.
    log.warning("read limit: %s caller %s, over %r on %s %.200r",
                what, _tag(key), limit, method, path)


class ReadLimit:
    """The middleware. Like the sign-in gate it runs on the event loop, and
    is safe there for the same reason: arithmetic under a lock nobody holds
    for long, no database and no network. Keep it that way.

    It sits inside the gate (app/main.py), so a request the gate turns away
    costs its caller nothing here, and its 429 gets the CORS headers and the
    private Cache-Control every other answer does.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        mode = MODE
        kind = kind_of(scope["method"], scope["path"], scope.get("query_string", b"")) \
            if mode != "off" and scope["type"] == "http" else None
        if kind is None:
            await self.app(scope, receive, send)
            return
        conn = HTTPConnection(scope)
        # The owner's scripts, which work through long lists.
        if admin.token_matches(conn.headers.get("x-admin-token")):
            await self.app(scope, receive, send)
            return

        reads = READS
        key, _ = caller(conn)
        on = mode == "on"

        def say(what, limit):
            _say(what, key, limit, scope["method"], scope["path"])

        if kind == "heavy" and ready.ANSWERS.get((scope["path"], scope.get("query_string", b""))) is not None:
            kind = "read"           # kept and finished: it costs the database nothing
        wait = reads.buckets[kind].take(key)
        if wait:
            say("refused" if on else "would refuse", kind)
            if on:
                await refusal(kind, wait)(scope, receive, send)
                return
        if kind == "sign in":
            # No reads of the database, and never kept waiting behind them.
            await self.app(scope, receive, send)
            return
        if not reads.start(key):
            if not on:
                say("would hold", "at once")
                reads.start(key, anyway=True)
            elif not await reads.wait(key):
                say("refused", "at once")
                await refusal(kind, 1)(scope, receive, send)
                return
        # Until the route is done, not until the client has gone: a query
        # whose reader left still holds its connection.
        try:
            await self.app(scope, receive, send)
        finally:
            reads.finish(key)


def refusal(kind, wait):
    """The 429. Coming back from Google is a page load, not a fetch, so it
    is answered with a page and a way to try again."""
    if kind == "sign in":
        response = auth_routes.page(429, f"Too many sign-ins in a short time. Try again {in_words(wait)}.",
                                    auth_routes.SIGN_IN)
        response.headers.update(retry_after(wait))
        return response
    return JSONResponse({"error": "too many requests",
                         "detail": f"Too many requests in a short time. Try again {in_words(wait)}."},
                        status_code=429, headers={**retry_after(wait), "Cache-Control": "no-store"})
