"""Posting a case's conversation to POST /api/ask, paced to the server's limits.

The server lets one client ask 4 questions a minute and 30 an hour, and one
caller has one question running at a time (a second one stops the first:
app/routers/ask.py Running). So the eval asks one question at a time and
waits for a free slot in both windows before each, rather than being refused.
If it is refused anyway (the windows are per server process, and a browser
on the same address counts too), it waits as long as Retry-After says and
asks again. A refusal that waiting cannot fix (the daily budget is spent, Ask
is not configured, the server is not there) stops the run: every later case
would fail the same way, and each would be recorded as an error that says so.
"""

import collections
import time

import requests

DEFAULT_BASE = "http://127.0.0.1:8000"
PER_MINUTE = 4
PER_HOUR = 30
# Seconds added to each window, so a clock that differs a little from the
# server's never lands a question one moment too early.
MARGIN = 2.0
# How long one case may spend waiting out 429s before it is recorded as an
# error: past an hour, the hourly window has had every chance to clear.
MAX_WAIT = 3700.0
# A request is the model's whole tool loop (ASK_SECONDS, 120 s by default)
# plus the citation lookups; this leaves room for a server set longer.
TIMEOUT = (10, 300)


class Stop(Exception):
    """Nothing more can be asked in this run; `reason` says why."""


class Pacer:
    """Waits until one more question fits in every (limit, seconds) window.
    A question counts from the moment it is sent, as the server counts it
    once it has a slot."""

    def __init__(self, per_minute=PER_MINUTE, per_hour=PER_HOUR, clock=time.monotonic, sleep=time.sleep,
                 say=print):
        self.windows = [(per_minute, 60.0 + MARGIN), (per_hour, 3600.0 + MARGIN)]
        self.sent = collections.deque()
        self.clock, self.sleep, self.say = clock, sleep, say

    def wait(self):
        while True:
            now = self.clock()
            longest = max(s for _, s in self.windows)
            while self.sent and now - self.sent[0] > longest:
                self.sent.popleft()
            delay = 0.0
            for limit, seconds in self.windows:
                inside = [t for t in self.sent if now - t <= seconds]
                if len(inside) >= limit:
                    # The oldest hit that keeps the window full must leave it.
                    delay = max(delay, inside[-limit] + seconds - now)
            if delay <= 0:
                return
            if delay > 30:
                self.say(f"  waiting {delay / 60:.1f} min for the server's rate limit")
            self.sleep(delay)

    def hit(self):
        self.sent.append(self.clock())


def ask(base, case, pacer, post=None, clock=time.monotonic, sleep=time.sleep, say=print):
    """Post the case's messages once. Returns the record saved for it:
    {"status", "body", "seconds", "error", "waited", "attempts"}, where
    `status` is the HTTP status (None when no answer came) and `error` is a
    sentence when the case did not produce an answer. Raises Stop when the
    run cannot go on."""
    post = post or requests.post
    url = base.rstrip("/") + "/api/ask"
    params = {"subreddit": case["city"], "trace": "true"}
    body = {"messages": case["messages"]}
    waited, attempts = 0.0, 0
    while True:
        pacer.wait()
        pacer.hit()
        attempts += 1
        t = clock()
        try:
            r = post(url, params=params, json=body, timeout=TIMEOUT)
        except requests.ConnectionError as e:
            raise Stop(f"the server at {base} could not be reached ({type(e).__name__}); is it running?")
        except requests.Timeout:
            return _record(None, None, clock() - t, f"no answer within {TIMEOUT[1]} s", waited, attempts)
        seconds = clock() - t
        try:
            data = r.json()
        except ValueError:
            data = None
        detail = data.get("detail") if isinstance(data, dict) else None
        if r.status_code == 200 and isinstance(data, dict):
            return _record(200, data, seconds, None, waited, attempts)
        if r.status_code == 429:
            if detail and "budget" in str(detail).lower():
                raise Stop(f"Ask's daily budget is spent: {detail}")
            delay = _retry_after(r)
            if waited + delay > MAX_WAIT:
                return _record(429, data, seconds, f"still refused (429) after waiting {waited:.0f} s: {detail}",
                               waited, attempts)
            say(f"  429 ({detail}); waiting {delay:.0f} s")
            sleep(delay)
            waited += delay
            continue
        if r.status_code == 503:
            raise Stop(f"Ask is not available on {base} (503): is ASK_ANTHROPIC_API_KEY set for the server?")
        text = detail if detail else (r.text or "")[:300]
        return _record(r.status_code, data, seconds, f"HTTP {r.status_code}: {text}", waited, attempts)


def _record(status, body, seconds, error, waited, attempts):
    return {"status": status, "body": body, "seconds": round(seconds, 2), "error": error,
            "waited": round(waited, 1), "attempts": attempts}


def _retry_after(r):
    try:
        return max(1.0, min(float(r.headers.get("Retry-After", "60")), 3600.0))
    except (TypeError, ValueError):
        return 60.0
