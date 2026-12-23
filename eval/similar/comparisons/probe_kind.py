"""Does looser evidence say anything the two places' own descriptions do not?

Once an edge has to join places of one kind, almost any edge looks right,
because two pizza places usually are alike. So each looser sort (places in one
run of names, one step through a shared rival) is drawn at the same agreement
of kind as a control: pairs nobody joined at all. A sort is worth adding only
if it beats the control, else it is the terms method in disguise.

    probe_kind.py draw NAME     probe_kind.py rival NAME     probe_kind.py side NAME     probe_kind.py read NAME
"""

import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import judge  # noqa: E402
import lab  # noqa: E402
import rank  # noqa: E402
from evidence import WORK  # noqa: E402
from kinds import alike, profiles  # noqa: E402
from probe import blind  # noqa: E402
from rounds import LABELS  # noqa: E402
from twins import twins  # noqa: E402

BINS = ((0.11, 0.2), (0.2, 0.35), (0.35, 1.01))


def draw(name, per=8, sorts=None, floor=0.0):
    strata = defaultdict(list)
    for sub in lab.CITIES:
        places, what = lab.load("places", sub).set_index("key"), profiles(sub)
        dev, cand = set(lab.dev_seeds(sub).key), sorted(lab.candidates(sub).key)
        ok, near = set(cand), defaultdict(set)
        e = pd.read_parquet(WORK / f"evidence_{sub}.parquet")
        kinds = defaultdict(set)
        for r in e.itertuples():
            kinds[r.a, r.b].add(r.kind)
            kinds[r.b, r.a].add(r.kind)
        for r in rank.r3(sub, places):
            near[r["seed"]].add(r["match"])
        mark = lambda s: hashlib.md5(f"{name}|{sub}|{s}".encode()).hexdigest()

        def put(kind, a, b):
            same = alike(what.get(a), what.get(b))
            for lo, hi in BINS:
                if same is not None and lo <= same < hi and lo >= floor and (sorts is None or kind in sorts):
                    strata[kind, lo].append((mark(f"{kind}{a}|{b}"), sub, a, b))
        for (a, b), ks in kinds.items():
            if a in dev and b in ok and ks in ({"either"}, {"together"}):
                put(next(iter(ks)), a, b)
        for a in sorted(dev, key=mark)[:900]:
            mine = near.get(a, set())
            if len(mine) < 5:
                shared = Counter(b for r in mine for b in near.get(r, ()) if b != a and b not in mine and b in ok)
                for b, n in shared.items():
                    if (a, b) not in kinds:
                        put("rival 1" if n == 1 else "rival 2+", a, b)
            for b in sorted(cand, key=lambda b: mark(a + b))[:40]:
                if a != b and (a, b) not in kinds:
                    put("control", a, b)
    picked = [(k, lo, *x[1:]) for (k, lo), xs in sorted(strata.items()) for x in sorted(xs)[:per]]
    print({f"{k} {lo}": len(v) for (k, lo), v in sorted(strata.items())})
    (WORK / f"probe_{name}.json").write_text(json.dumps(picked), encoding="utf-8")
    blind(picked)


def draw_side(name):
    """Side by side against the control again, on more pairs at the agreement
    round 4 lets through, because the rival step looked good on 24 and was not."""
    draw(name, per=15, sorts=("either", "together", "control"), floor=0.2)


def draw_rival(name, per=20):
    """The step through a shared rival again, on more pairs, taken from round 5's
    edges and only for seeds with fewer than five of their own: the first probe
    had 24 pairs a sort, too few to tell .75 from .94."""
    strata = defaultdict(list)
    for sub in lab.CITIES:
        places, what = lab.load("places", sub).set_index("key"), profiles(sub)
        dev, cand = set(lab.dev_seeds(sub).key), sorted(lab.candidates(sub).key)
        same_place = twins(places.people.to_dict(), what)
        near = defaultdict(set)
        for r in rank.r5(sub, places):
            near[r["seed"]].add(r["match"])
        mark = lambda s: hashlib.md5(f"{name}|{sub}|{s}".encode()).hexdigest()
        for a in sorted((k for k in dev if 0 < len(near.get(k, ())) < 5), key=mark)[:400]:
            step = {b for r in near[a] for b in near.get(r, ())} - near[a] - {a}
            sorts = {"rival": step & set(cand), "control": [b for b in sorted(cand, key=lambda b: mark(a + b))[:60] if b not in step | near[a] | {a}]}
            for kind, bs in sorts.items():
                for b in bs:
                    same = alike(what.get(a), what.get(b))
                    for lo, hi in BINS[1:]:
                        if same is not None and lo <= same < hi and b not in same_place.get(a, ()):
                            strata[kind, lo].append((mark(f"{kind}{a}|{b}"), sub, a, b))
    picked = [(k, lo, *x[1:]) for (k, lo), xs in sorted(strata.items()) for x in sorted(xs)[:per]]
    print({f"{k} {lo}": len(v) for (k, lo), v in sorted(strata.items())})
    (WORK / f"probe_{name}.json").write_text(json.dumps(picked), encoding="utf-8")
    blind(picked)


def read(name):
    labels, got = judge.read_labels(LABELS), defaultdict(Counter)
    for k, lo, sub, a, b in json.loads((WORK / f"probe_{name}.json").read_text(encoding="utf-8")):
        got[k, lo][labels[sub, a, b]] += 1
        got[k, "all"][labels[sub, a, b]] += 1
    for (k, lo), c in sorted(got.items(), key=str):
        t = sum(c.values())
        print(f"{k:10} {lo!s:5} {t:3} good {(c['3'] + c['2']) / t:.2f} clear {c['3'] / t:.2f}  {dict(c)}")


if __name__ == "__main__":
    {"draw": draw, "rival": draw_rival, "side": draw_side, "read": read}[sys.argv[1]](sys.argv[2])
