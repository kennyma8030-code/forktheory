"""The lists from memory against the scoring views, on real data.

    DATABASE_URL=... python tests/lists_compare.py [how many] [seed]

test_app_lists.py asks both the same questions about a few dozen places; this
asks them about every city of a copy of the real database, with questions
drawn at random and values nobody sensible sends. It prints each answer that
differs and the slowest from memory, and exits with 1 if any differed. Run it
after a change to app/pack.py, app/lists.py, serving_lists.sql or to a query
they stand in for. Not a test of its own: it needs a copy with the packs built
(refresh.py), and the views take a second or more a question.

It only reads, and says so to the database. Not for production all the same,
where the views' half of it is heavy: hence only a database on this machine,
or one named with --anywhere.
"""

import os
import random
import sys
import time
from urllib.parse import quote, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WINDOWS = (7, 14, 30, 90, 180, 365)
OVERALL, CATEGORIES = ("top", "popular", "gems"), ("taste", "value", "service", "atmosphere", "wait")
FILTERS = ("", "", "", "cuisine=Pizza", "cuisine=pizza", "cuisine=", "cuisine=Thai&need=food", "need=wait", "need=value&need=food",
           "borough=Brooklyn", "borough=brooklyn", "price=$$", "price=$&good=date", "good=drinks", "good=drinks&good=date",
           "hood=downtown", "hood=East Village", "hood= ", "open_now=true", "open_now=true&cuisine=Thai",
           "bbox=-74.02,40.70,-73.97,40.75", "bbox=170,30,-170,50", "bbox=-180,-90,180,90")
PAGES = ("", "", "offset=100", "offset=99999", "limit=100&offset=2000", "limit=1")
FLAWS = ("flaw=wait", "flaw=food&flaw=service")
TOPICS = ("omakase", "pizza", "date night", "%", "_", "café", "ta", '"', " ", "chicken", "Thai", "nobody says this", "\\")
KEYS = ("joes", "los tacos no 1", "katzs delicatessen", "franklin barbecue", "starbucks", "chipotle", "in n out", "nobody")


def questions(cities, n, draw):
    """Every question that has no choices, then `n` at random."""
    urls = ["/api/cities"]
    for s in cities:
        urls += [f"/api/{what}subreddit={s}" for what in ("names?", "names?min_mentions=5&", "facets?places=true&", "neighborhoods?",
                                                          "feed?limit=30&places_only=true&")]
    for _ in range(n):
        what = draw.choice(("ledger", "ledger", "ledger/pins", "boards", "boards/pins", "ledger/entity"))
        ask = [f"subreddit={draw.choice(cities)}"]
        if what != "boards/pins":
            ask.append(f"window={draw.choice(WINDOWS)}")
        if what.startswith("ledger") and draw.random() < 0.3:
            ask.append(f"topic={draw.choice(TOPICS)}")
        if what == "ledger/entity":
            ask.append(f"key={draw.choice(KEYS)}")
        else:
            ask.append(draw.choice(FILTERS))
        if what in ("ledger", "ledger/pins"):
            ask += [f"category={draw.choice(('top', 'rising', 'gems'))}", draw.choice(("", "", "", *FLAWS))]
        if what.startswith("boards"):
            ask += [f"board={draw.choice(OVERALL + CATEGORIES)}"]
        if what == "boards":
            ask.append(draw.choice(("", "", "rated=true")))
        if what in ("ledger", "boards"):
            ask.append(draw.choice(PAGES))
        urls.append(f"/api/{what}?" + "&".join(quote(a, safe="=&,") for a in ask if a))
    return urls


def differences(a, b, at=""):
    """Where two answers differ, as (path, one, other)."""
    if isinstance(a, dict) and isinstance(b, dict):
        return [d for k in sorted(a.keys() | b.keys()) for d in differences(a.get(k), b.get(k), f"{at}.{k}")]
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return [(f"{at}.length", len(a), len(b))]
        return [d for i, (x, y) in enumerate(zip(a, b)) for d in differences(x, y, f"{at}[{i}]")]
    return [] if a == b else [(at, a, b)]


def main(args):
    anywhere = "--anywhere" in args
    n, seed = ([int(a) for a in args if a != "--anywhere"] + [200, 1][len(args) - anywhere:])[:2]
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("set DATABASE_URL to a copy of the database")
    if urlparse(url).hostname not in ("127.0.0.1", "localhost", "::1") and not anywhere:
        raise SystemExit(f"refusing {urlparse(url).hostname} without --anywhere")
    os.environ["PGOPTIONS"] = "-c default_transaction_read_only=on"
    os.environ["DB_STATEMENT_TIMEOUT_MS"] = "120000"
    sys.path[:0] = [ROOT]
    from fastapi.testclient import TestClient
    from app import lists, main as web, pagecache, queries, ready

    client = TestClient(web.app)            # and not `with`: nothing starts, so the lists stand still
    lists.STORE.check()
    lists.STORE.check_feeds()
    cities = sorted(lists.STORE.cities)
    if not cities or lists.health().status != "ok":
        raise SystemExit(f"the packs are not all here: {lists.STORE.error or lists.health()}")

    def ask(url, memory):
        lists.ON = memory
        for kept in (ready.ANSWERS.forget, queries.LEDGER_CACHE.clear, queries.BOARD_ORDER.clear, pagecache.forget):
            kept()
        began = time.perf_counter()
        r = client.get(url)
        return (r.status_code, r.json()), time.perf_counter() - began

    wrong, times = 0, []
    for url in questions(cities, n, random.Random(seed)):
        for _ in range(3):                  # a mention can leave a window between the two
            (old, before), (new, after) = ask(url, False), ask(url, True)
            if old == new:
                break
        else:
            wrong += 1
            found = differences(old[1], new[1]) if old[0] == new[0] else [("status", old[0], new[0])]
            print("DIFFERS", url, len(found), found[:3], flush=True)
        times.append((after, before, url))
    times.sort(reverse=True)
    print(f"{len(times)} questions over {len(cities)} cities, {wrong} answered differently; "
          f"views {sum(t[1] for t in times):.1f}s, memory {sum(t[0] for t in times):.1f}s")
    for after, before, url in times[:5]:
        print(f"  {after:.2f}s from memory, {before:.2f}s from the views: {url}")
    slower = [t for t in times if t[0] > 0.3 and t[0] > t[1]]
    print(f"{len(slower)} took over 0.3s and longer than the views")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
