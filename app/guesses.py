"""How many times the site password may be got wrong (app/routers/password.py).

A caller has three guesses, then waits; then three more, and each wait is
twice the one before, from 30 seconds up to an hour. During a wait nothing is
checked, the right password included, or the wait would cost a guesser
nothing. Getting it right clears the caller's count, and a day without a
wrong guess forgets them.

There is also a ceiling on wrong guesses from everyone together. A caller is
told apart by network address, which someone with many addresses has many of,
and which is only as honest as the proxy header it is read from
(app/ratelimit.py address). The ceiling holds whatever that is worth. Its
price is that enough wrong guesses keep newcomers out for a while; anyone
already let in carries a cookie and notices nothing.

The counts live in a file, not in memory, because production runs two uvicorn
workers and each would otherwise hand out three guesses of its own. A lock on
the file makes reading, deciding and writing one step. A deploy starts a new
container and so starts everyone over, and a second replica would have a file
of its own.

This limit is not ratelimit.py's and RATE_LIMIT does not turn it off: that
one protects capacity and may run log-only, this one is what makes a short
password worth anything.
"""

import json
import logging
import os
import tempfile
import threading
import time
from dataclasses import dataclass

try:
    import fcntl
except ImportError:       # Windows, which only ever runs one local process
    fcntl = None

log = logging.getLogger("uvicorn.error")

PER_ROUND = 3
FIRST_WAIT = 30
LONGEST_WAIT = 3600
FORGET_AFTER = 24 * 3600
# Wrong guesses from all callers together in any EVERYONE_SECONDS. It also
# bounds the file: a record is only made by a wrong guess that was counted, so
# there can never be more of them than this many an hour for a day, and nobody
# can push another's record out by inventing callers.
EVERYONE = 200
EVERYONE_SECONDS = 3600

DEFAULT_PATH = os.path.join(tempfile.gettempdir(), "nyceats-password-guesses.json")


@dataclass(frozen=True)
class Outcome:
    ok: bool = False       # the password was right and was looked at
    wait: float = 0.0      # seconds until a guess will be looked at again
    left: int = 0          # guesses before the next wait, when there is none
    everyone: bool = False  # the wait is the shared ceiling's, not the caller's


class Guesses:
    def __init__(self, path=DEFAULT_PATH, clock=time.time):
        # The wall clock: the workers share these times through the file.
        self.path, self._clock = path, clock
        self._lock = threading.Lock()

    def status(self, client) -> Outcome:
        """Where a caller stands, without using a guess."""
        with self._lock, self._open() as (state, now):
            return self._standing(state, client, now)

    def attempt(self, client, correct: bool) -> Outcome:
        """Use one guess. `correct` is only believed outside a wait."""
        with self._lock, self._open() as (state, now):
            standing = self._standing(state, client, now)
            if standing.wait:
                return standing
            if correct:
                state["clients"].pop(client, None)
                return Outcome(ok=True)
            entry = state["clients"].setdefault(client, {"used": 0, "rounds": 0, "until": 0})
            entry["used"] += 1
            entry["seen"] = now
            state["all"].append(now)
            if entry["used"] >= PER_ROUND:
                entry["until"] = now + min(FIRST_WAIT * 2 ** min(entry["rounds"], 20), LONGEST_WAIT)
                entry["rounds"] += 1
                entry["used"] = 0
                log.warning("password: caller %s waits %ds after %d rounds of wrong guesses",
                            client[:8], entry["until"] - now, entry["rounds"])
            if len(state["all"]) == EVERYONE:
                log.warning("password: %d wrong guesses in %ds, refusing everyone for now",
                            EVERYONE, EVERYONE_SECONDS)
            return self._standing(state, client, now)

    @staticmethod
    def _standing(state, client, now) -> Outcome:
        entry = state["clients"].get(client)
        own = max(0.0, entry["until"] - now) if entry else 0.0
        hits = state["all"]
        shared = max(0.0, hits[-EVERYONE] + EVERYONE_SECONDS - now) if len(hits) >= EVERYONE else 0.0
        if own or shared:
            return Outcome(wait=max(own, shared), everyone=shared > own)
        return Outcome(left=PER_ROUND - (entry["used"] if entry else 0))

    def _open(self):
        return _State(self.path, self._clock)


class _State:
    """The file's contents for the length of a `with`, locked against the
    other worker, with the stale records dropped, and written back if they
    changed. A file that cannot be opened raises, so no guess goes uncounted."""

    def __init__(self, path, clock):
        self.path, self.clock = path, clock

    def __enter__(self):
        self.file = open(os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600), "r+", encoding="utf-8")
        try:
            if fcntl:
                fcntl.flock(self.file, fcntl.LOCK_EX)
            self.was = self.file.read()
            now = self.clock()
            try:
                data = json.loads(self.was) if self.was else {}
                self.state = {
                    "all": sorted(t for t in data.get("all", []) if now - t < EVERYONE_SECONDS),
                    "clients": {k: v for k, v in data.get("clients", {}).items()
                                if now - max(v["seen"], v["until"]) < FORGET_AFTER},
                }
            except (ValueError, KeyError, TypeError, AttributeError):
                # Only a write cut short by the process dying could do this.
                log.error("password: the guess counts were unreadable and start over")
                self.state = {"all": [], "clients": {}}
        except BaseException:
            self.file.close()
            raise
        return self.state, now

    def __exit__(self, kind, error, trace):
        try:
            if kind is None:
                text = json.dumps(self.state, separators=(",", ":"))
                if text != self.was:
                    self.file.seek(0)
                    self.file.write(text)
                    self.file.truncate()
        finally:
            self.file.close()      # which lets the lock go
