"""How far would r/FoodNYC's comments sink if every city shared one index?

    python dilution.py                 r/FoodNYC thread vectors as stand-in queries (free)
    python dilution.py --typed         also about forty typed searches (paid, under $0.0001)

Exact search over every finished city's comments. For each query, the depth
is the place in the all-city neighbour list where the 100th (500th, 1,000th)
r/FoodNYC comment turns up. pgvector's iterative scan gives up after
hnsw.max_scan_tuples = 20,000 graph elements looked at, and it looks at more
than it returns, so these depths are the least it would have to do.
"""

import argparse
import random

import numpy as np

import common as C
import store

import embedding as E
from embed_local import query

KS = (100, 500, 1000)
KEEP = max(KS)
CHUNK = 20000
SEED = 20261223

# What people type into the site's search box: no city named, because the
# reader already chose one.
TYPED = """cozy date night italian
best cheap dumplings
where to take my parents for dinner
late night food after a concert
quiet place to work with good coffee
great vegetarian tasting menu
crispy thin crust pizza
spicy sichuan hot pot
best breakfast sandwich
birthday dinner for ten people
good happy hour oysters
omakase under 100 dollars
authentic birria tacos
fluffy pancakes brunch without a line
overrated tourist trap
rude service and long wait
best croissant
soup for a cold day
korean bbq for a group
rooftop bar with a view
gluten free bakery
solo dining at the bar
hand pulled noodles
smoky brisket
fried chicken sandwich
romantic anniversary restaurant
hole in the wall thai
fresh handmade pasta
best burger
outdoor seating dog friendly
ethiopian food
dim sum with carts
ice cream worth the trip
kid friendly restaurant with real food
steakhouse worth the money
natural wine bar with small plates
banh mi
indian buffet
lobster roll
halal cart style chicken over rice""".splitlines()


def city_top(vecs, q, keep, floors=None, skip=None):
    """The `keep` best similarities per query (descending), and how many rows
    beat each of `floors` (queries x k). `skip` is a per-query list of row
    numbers to leave out (a thread's own comments)."""
    best = np.full((len(q), 0), 0, np.float32)
    above = None if floors is None else np.zeros(floors.shape, np.int64)
    for i in range(0, len(vecs), CHUNK):
        s = q @ vecs[i:i + CHUNK].astype(np.float32).T
        if skip is not None:
            for j, rows in enumerate(skip):
                r = rows[(rows >= i) & (rows < i + s.shape[1])] - i
                s[j, r] = -2.0
        if above is not None:
            for k in range(floors.shape[1]):
                above[:, k] += (s > floors[:, k:k + 1]).sum(1)
        if s.shape[1] > keep:
            s = -np.partition(-s, keep - 1, axis=1)[:, :keep]
        best = np.concatenate([best, s], axis=1)
        if best.shape[1] > keep:
            best = -np.partition(-best, keep - 1, axis=1)[:, :keep]
    return -np.sort(-best, axis=1), above


def report(name, q, home, others, skip=None):
    top, _ = city_top(home, q, KEEP, skip=skip)
    floors = top[:, [k - 1 for k in KS]]
    depth = np.tile(np.array(KS), (len(q), 1)).astype(np.int64)
    rest = np.zeros((len(q), 0), np.float32)
    for sub, vecs in others.items():
        t, above = city_top(vecs, q, KEEP, floors)
        depth += above
        rest = np.concatenate([rest, t], axis=1)
    print(f"\n{name}: {len(q)} queries")
    for j, k in enumerate(KS):
        d = depth[:, j]
        print(f"  depth to {k:5,} r/{C.HOME} comments: median {int(np.median(d)):8,}  p90 {int(np.percentile(d, 90)):8,}"
              f"  max {d.max():8,}  over 20,000: {(d > 20000).sum()}/{len(d)} ({(d > 20000).mean():.0%})")
    # The site's search takes the 500 nearest first and filters by city after.
    for k in (100, 500):
        both = np.concatenate([top, rest], axis=1)
        last_in = -np.partition(-both, k - 1, axis=1)[:, k - 1:k]
        kept = (top >= last_in).sum(1)
        print(f"  r/{C.HOME} comments among the nearest {k}: median {int(np.median(kept))}"
              f"  p10 {int(np.percentile(kept, 10))}  min {kept.min()}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--queries", type=int, default=400)
    ap.add_argument("--typed", action="store_true")
    a = ap.parse_args()
    C.load_env()
    hids, home = store.Table(C.ROOT, C.HOME, "comments").load()
    others = {c: store.Table(C.ROOT, c, "comments").load()[1] for c in C.CITIES}
    total = len(home) + sum(map(len, others.values()))
    print(f"{total:,} comments, {len(home):,} of them r/{C.HOME} ({len(home) / total:.1%})")

    tids, tvecs = store.Table(C.ROOT, C.HOME, "threads").load()
    pick = sorted(random.Random(SEED).sample(range(len(tids)), a.queries))
    q = np.stack([tvecs[i] for i in pick]).astype(np.float32)
    report("threads as queries", q, home, others)

    # A thread's own comments carry its title, so they are near it for free;
    # leaving them out is closer to a search nobody has asked before.
    own = {tids[i].decode(): [] for i in pick}
    for cid, tid in query("""select c.id, c.thread_id from comments c where c.thread_id = any(%s)""",
                          (list(own),)):
        r = np.searchsorted(hids, cid.encode())
        if r < len(hids) and hids[r] == cid.encode():
            own[tid].append(r)
    report("threads as queries, their own comments left out", q, home, others,
           [np.array(own[tids[i].decode()], dtype=np.int64) for i in pick])

    if a.typed:
        with C.LedgerBudget() as budget:
            got = E.embed_batch([E.format_query(t) for t in TYPED], budget)
            print(f"\n(typed searches cost ${budget.spent - budget.before:.6f})")
        report("typed searches, with the site's instruction",
               np.array([v for v, _ in got], dtype=np.float32), home, others)


if __name__ == "__main__":
    main()
