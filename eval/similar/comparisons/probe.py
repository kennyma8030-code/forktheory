"""How far each sort of evidence can be trusted, measured pair by pair.

good@5 says how a version does; it cannot say whether one person's "X or Y?" is
worth showing. So pairs are drawn by hash from each sort of evidence at each
strength, over all cities and only from development seeds, mixed, labelled
blind on one sheet like any other, and then read back by sort.

    probe.py draw NAME [per]     probe.py read NAME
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
from evidence import WORK  # noqa: E402
from rounds import LABELS, show  # noqa: E402

# Which sort a pair is filed under when it has several: the first it has.
ORDER = ("listed", "like", "swap", "ranked", "post", "versus", "peers", "asked", "asked in text", "chose")


def sorts(sub):
    """{(seed, match): {sort: people}} for every pair, both ways round."""
    e = pd.read_parquet(WORK / f"evidence_{sub}.parquet")
    listed = {(r.a, r.b, r.comment_id) for r in pd.read_parquet(WORK / f"part_ranked_{sub}.parquet").itertuples()}
    out = defaultdict(lambda: defaultdict(set))
    for r in e.itertuples():
        k = "post" if r.person.startswith("post ") else "listed" if (r.a, r.b, r.comment_id) in listed else r.kind
        out[r.a, r.b][k].add(r.person)
        out[r.b, r.a][k].add(r.person)
    return {p: {k: len(v) for k, v in by.items()} for p, by in out.items()}


def draw(name, per):
    strata = defaultdict(list)
    for sub in lab.CITIES:
        dev, cand = set(lab.dev_seeds(sub).key), set(lab.candidates(sub).key)
        for (a, b), by in sorts(sub).items():
            if a in dev and b in cand and len(by) == 1:
                (k, n), = by.items()
                if k != "chose":
                    strata[k, min(n, 3)].append((hashlib.md5(f"{name}|{sub}|{a}|{b}".encode()).hexdigest(), sub, a, b))
    picked = [(k, n, *x[1:]) for (k, n), xs in sorted(strata.items()) for x in sorted(xs)[:per if n < 3 or k == "listed" else per // 2]]
    (WORK / f"probe_{name}.json").write_text(json.dumps(picked), encoding="utf-8")
    print({f"{k} {n}": len(v) for (k, n), v in sorted(strata.items())})
    return picked


def blind(picked):
    """The same sheet judge.sheet writes, for chosen pairs instead of a run's."""
    have, by = judge.read_labels(LABELS), defaultdict(set)
    for _, _, sub, a, b in picked:
        if (sub, a, b) not in have:
            by[sub, a].add(b)
    lines = []
    for sub in lab.CITIES:
        mine = {a: ms for (s, a), ms in by.items() if s == sub}
        c = judge.cards(sub, {k for a, ms in mine.items() for k in (a, *ms)}) if mine else {}
        lines += [json.dumps({"sub": sub, "seed": c[a], "matches": [c[m] for m in sorted(mine[a])]}, ensure_ascii=False)
                  for a in sorted(mine, key=lambda a: hashlib.md5(a.encode()).hexdigest())]
    out = WORK / "sheet.jsonl"
    out.write_text("\n".join(lines), encoding="utf-8")
    show(out)


def read(name):
    labels, got = judge.read_labels(LABELS), defaultdict(Counter)
    for k, n, sub, a, b in json.loads((WORK / f"probe_{name}.json").read_text(encoding="utf-8")):
        got[k, n][labels[sub, a, b]] += 1
    for (k, n), c in sorted(got.items(), key=lambda x: (ORDER.index(x[0][0]), x[0][1])):
        t = sum(c.values())
        print(f"{k:14} {n}{'+' if n == 3 else ' '} {t:3} good {(c['3'] + c['2']) / t:.2f}  {dict(c)}")


if __name__ == "__main__":
    what, name, *rest = sys.argv[1:]
    if what == "draw":
        blind(draw(name, int(rest[0]) if rest else 12))
    else:
        read(name)
