"""The answers handed on: the chosen version, with words a reader can be shown
and the comments behind them.

    python final.py            every city

A match is explained in one of three ways, the most direct first. People named
both places in one thread: their comments are the evidence. Nobody did, but
both are named with a third place: the comments for each half are the evidence.
Neither: the match rests on many weak links at once, no comment shows it, and
the reasons and evidence are left empty rather than filled with something that
looks like them.
"""

import sys
import time

import fans  # first, it sets the thread limits and the path to lab
import lab
import numpy as np
import pandas as pd

VERSION = "v12"
SHOWN = 6            # comment ids kept for a match
HALVES = 3           # comment ids kept for each half of a match through a third place


def best_bridges(left, right, pairs):
    """For each (row of left, column of right), the middle place on the
    strongest two-step path, or -1."""
    rows, cols, out = left.tocsr(), right.tocsc(), []
    for i, j in pairs:
        a, b = slice(*rows.indptr[i:i + 2]), slice(*cols.indptr[j:j + 2])
        mid, x, y = np.intersect1d(rows.indices[a], cols.indices[b], assume_unique=True, return_indices=True)
        out.append(mid[np.argmax(rows.data[a][x] * cols.data[b][y])] if len(mid) else -1)
    return np.array(out, int)


def together(q, comments, pairs, keep):
    """(place, place) -> how many people named both in one thread, how much that
    is worth, and up to `keep` comment ids, the most telling threads first."""
    want = pd.DataFrame(sorted({(min(a, b), max(a, b)) for a, b in pairs}), columns=["a", "b"])
    q = q.merge(want, on=["a", "b"]).sort_values(["a", "b", "w"], ascending=[True, True, False], kind="stable")
    q = q.drop_duplicates(["a", "b", "p"])
    out = {}
    for (a, b), g in q.groupby(["a", "b"], sort=False):
        ids = []
        for p, t in zip(g.p, g.thread):
            if len(ids) >= keep:
                break
            x, y = comments.get((p, t, a), []), comments.get((p, t, b), [])
            both = [c for c in x if c in y]
            new = [c for c in (both[:1] or x[:1] + y[:1]) if c not in ids]
            # half of a pair shows nothing, so a pair goes in whole or not at all
            if len(ids) + len(new) <= keep:
                ids += new
        out[a, b] = (len(g), float(g.w.sum()), ids)
    return out


def people(n):
    return "1 person" if n == 1 else f"{n} people"


def city(sub):
    cfg = fans.config(VERSION)
    wide, m = fans.answer(sub, VERSION)
    keys = pd.Series(m.key.values, index=m.k.values).groupby(level=0).first()
    where = {k: i for i, k in keys.items()}
    gone = lab.load("comments", sub, ["comment_id", "gone"])
    gone = set(gone.comment_id[gone.gone])
    here = m[~m.comment_id.isin(gone)]
    comments = here.groupby(["p", "thread_id", "k"]).comment_id.agg(lambda c: sorted(set(c))).to_dict()

    X = fans.matrix(m.p, m.k, (m.p.max() + 1, len(keys)))
    size_of = np.asarray(X.sum(0)).ravel()
    worth, fit = fans.thread_worth(sub, m, where, size_of, cfg)
    every = fans.occasion_matrix(m, len(keys), worth, fit)
    size = np.asarray(X.T @ fans.breadth_weight(np.asarray(X.sum(1)).ravel(), cfg["breadth"])).ravel()
    q = fans.occasions(m)
    q["w"] = q.thread.map(worth).values / np.log2(q.n)

    wide["a"], wide["b"] = wide.seed.map(where), wide["match"].map(where)
    direct = together(q, comments, zip(wide.a, wide.b), SHOWN)
    top = wide[wide["rank"] <= lab.TOP]
    alone = [(a, b) for a, b in zip(top.a, top.b) if (min(a, b), max(a, b)) not in direct]
    # only through places that may be suggested, as in the score
    cand = np.array([where[k] for k in lab.candidates(sub).key if k in where])
    link = fans.strength(every, size, size, cfg["shrink"], cfg["size"])
    mid = best_bridges(link[:, cand], link[cand], alone)
    bridge = {pair: cand[x] for pair, x in zip(alone, mid) if x >= 0}
    halves = together(q, comments, [h for (a, b), x in bridge.items() for h in ((a, x), (x, b))], HALVES)
    places = lab.load("places", sub, ["key", "official_name"]).set_index("key").official_name.dropna()
    name = lambda k: places.get(keys[k], keys[k].title())  # noqa: E731

    rows = []
    for r in top.itertuples():
        pair = (min(r.a, r.b), max(r.a, r.b))
        reasons, evidence = [], []
        if pair in direct:
            n, _, evidence = direct[pair]
            reasons = [f"{people(n)} named both in one thread"]
        elif (r.a, r.b) in bridge:
            x = bridge[r.a, r.b]
            reasons = [f"both named together with {name(x)}"]
            for h in ((r.a, x), (x, r.b)):
                evidence = evidence + [c for c in halves[min(h), max(h)][2] if c not in evidence]
        rows.append({"seed": r.seed, "rank": r.rank, "match": r.match, "score": r.score, "reasons": reasons, "evidence": evidence})
    lab.save_run("fans", "final", sub, rows)

    # the scores only compare a seed's matches with each other, so the wide list
    # also says how much direct evidence there is, which does compare across seeds
    got = [direct.get((min(a, b), max(a, b)), (0, 0.0, [])) for a, b in zip(wide.a, wide.b)]
    wide["together_people"], wide["together_worth"] = [g[0] for g in got], np.round([g[1] for g in got], 3)
    path = lab.RUNS / "fans" / "final" / "wide" / f"{sub}.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    wide.drop(columns=["a", "b"]).to_parquet(path, index=False)
    kinds = pd.Series(["together" if (min(a, b), max(a, b)) in direct else "bridge" if (a, b) in bridge else "neither" for a, b in zip(top.a, top.b)])
    return len(top), kinds.value_counts().to_dict()


if __name__ == "__main__":
    for sub in sys.argv[1:] or lab.CITIES:
        t = time.time()
        print(sub, *city(sub), round(time.time() - t, 1), flush=True)
