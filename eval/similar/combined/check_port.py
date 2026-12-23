"""Does similar.py, the version the site runs, give the answers that were tested?

The exam judged the `simple product` run. similar.py is that method written
again without pandas or the other four methods around it, so here it answers
the same frozen snapshot and the two are compared, place by place.

Since the exam it has been changed on purpose in three ways, so the lists are
no longer the same word for word: a place is given under the name most people
use, a closed twin no longer hides it, and one person's word does not close a
place many know. "same five" counts names, "same five places" counts a place
under another of its names as the same; the second is the one to watch.

    python check_port.py CITY CACHE

CACHE is a folder of vectors (similar.Vectors); nothing is bought: a word that
is missing from it is an error, since it would mean the texts differ too.
"""

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2]), str(HERE.parent)]
import pandas as pd  # noqa: E402

import embedding  # noqa: E402
import lab  # noqa: E402
import similar  # noqa: E402

COLUMNS = ["key", "person", "comment_id", "created_utc", "is_negated", "kind", "neighborhood_hint", "status", "timeframe",
           "descriptors", "dishes"]


def city(sub):
    p = lab.seeds(sub)
    out = similar.City(dict(zip(p.key, map(int, p.people))))
    m = lab.load("mentions", sub, COLUMNS)
    c = lab.load("comments", sub, ["comment_id", "gone"]).set_index("comment_id").gone
    m["deleted"] = m.comment_id.map(c).fillna(True).astype(bool)
    m = m.astype(object).where(m.notna(), None)
    listed = lambda x: (lambda v: v if isinstance(v, list) else None)(json.loads(x)) if x else None  # noqa: E731
    for r in m.itertuples(index=False):
        out.add(*r[:9], listed(r.descriptors), listed(r.dishes), r.deleted)
    return out


def main(sub, cache):
    began = time.time()
    everywhere = [k for s in lab.CITIES for k in lab.seeds(s).key]
    c = city(sub)
    read = time.time()
    got = similar.answers(c, everywhere, similar.Vectors(cache, embedding.Budget(0.0)))
    took = time.time() - read
    want = {k: list(g["match"]) for k, g in lab.load_run("combined", "simple product", sub).sort_values(["seed", "rank"]).groupby("seed")}
    mine = {k: [m for m, _, _ in v] for k, v in got.items()}
    both = set(want) & set(mine)
    five = sum(len(set(want[k][:5]) & set(mine[k][:5])) for k in both) / sum(len(want[k][:5]) for k in both)
    same = similar.SamePlace(c.places, everywhere, [h for h, n in c.hints.items() if n >= similar.HINT_MENTIONS])
    missing = {k: [m for m in want[k][:5] if not any(m == x or same(m, x) for x in mine[k][:5])] for k in both}
    places = 1 - sum(map(len, missing.values())) / sum(len(want[k][:5]) for k in both)
    print(json.dumps({
        "city": sub, "answered": len(mine), "expected": len(want), "only one side": len(set(want) ^ set(mine)),
        "first": round(sum(want[k][0] == mine[k][0] for k in both) / len(both), 4), "same five": round(five, 4), "same five places": round(places, 4),
        "all ten in order": round(sum(want[k] == mine[k] for k in both) / len(both), 4),
        "read s": round(read - began), "work s": round(took)}), flush=True)
    odd = [k for k in sorted(both) if missing[k]][:3]
    for k in odd:
        print(" ", k, "| tested:", want[k][:5], "| now:", mine[k][:5])


if __name__ == "__main__":
    main(*sys.argv[1:])
