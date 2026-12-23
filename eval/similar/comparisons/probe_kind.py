"""Does looser evidence say anything the two places' own descriptions do not?

Once an edge has to join places of one kind, almost any edge looks right,
because two pizza places usually are alike. So each looser sort (places in one
run of names, one step through a shared rival) is drawn at the same agreement
of kind as a control: pairs nobody joined at all. A sort is worth adding only
if it beats the control, else it is the terms method in disguise.

    probe_kind.py draw NAME     probe_kind.py read NAME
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

BINS = ((0.11, 0.2), (0.2, 0.35), (0.35, 1.01))


def draw(name, per=8):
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
                if same is not None and lo <= same < hi:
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


def read(name):
    labels, got = judge.read_labels(LABELS), defaultdict(Counter)
    for k, lo, sub, a, b in json.loads((WORK / f"probe_{name}.json").read_text(encoding="utf-8")):
        got[k, lo][labels[sub, a, b]] += 1
        got[k, "all"][labels[sub, a, b]] += 1
    for (k, lo), c in sorted(got.items(), key=str):
        t = sum(c.values())
        print(f"{k:10} {lo!s:5} {t:3} good {(c['3'] + c['2']) / t:.2f} clear {c['3'] / t:.2f}  {dict(c)}")


if __name__ == "__main__":
    {"draw": draw, "read": read}[sys.argv[1]](sys.argv[2])
