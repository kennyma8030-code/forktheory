"""The numbers RESULTS.md quotes about the final answers: coverage over every
seed (counted, not read), and how good each kind of evidence is on the
development and fresh seeds.

    python facts.py
"""

import json

import work  # first, it sets the path to lab and judge
import fans
import judge
import lab
import numpy as np
import pandas as pd


def rate(g):
    return f"pairs {len(g):4}  good {g.good.mean():.2f}  wrong {(g.label == '0').mean():.2f}  glad {(g.glad == 'y').mean():.2f}"


def main():
    labels = judge.read_labels(work.LABELS)
    glad = {(d["sub"], d["seed"], d["match"]): d["glad"] for d in map(json.loads, work.GLAD.read_text(encoding="utf-8").splitlines())}
    judged = [work.seedset("r10"), work.seedset("fresh")]
    got, cover = [], []
    for sub in lab.CITIES:
        run = lab.load_run("fans", "final", sub)
        run["reasons"], run["evidence"] = run.reasons.map(json.loads), run.evidence.map(json.loads)
        comments = lab.load("comments", sub, ["comment_id", "gone"])
        alive = set(comments.comment_id[~comments.gone])
        ids = run.evidence.explode().dropna()
        assert set(ids) <= alive and run.evidence.str.len().le(6).all()
        assert ((run.reasons.str.len() > 0) == (run.evidence.str.len() > 0)).all()
        seeds = lab.seeds(sub)[["key", "people"]]
        seeds["tier"] = seeds.people.map(lab.tier)
        n = run.groupby("seed").size()
        seeds["n"] = seeds.key.map(n).fillna(0)
        run["kind"] = ["neither" if not len(r) else "bridge" if r[0].startswith("both") else "together" for r in run.reasons]
        seeds["direct"] = seeds.key.map(run[(run["rank"] <= 5) & (run.kind == "together")].groupby("seed").size()).fillna(0)
        cover.append(seeds.assign(sub=sub))
        wide = pd.read_parquet(lab.RUNS / "fans" / "final" / "wide" / f"{sub}.parquet")
        assert wide.groupby("seed")["rank"].max().le(50).all()
        five = run[run["rank"] <= 5].merge(wide.drop(columns=["rank", "score"]), on=["seed", "match"])
        five["tier"] = five.seed.map(seeds.set_index("key").tier)
        five = five[five.seed.isin([k for j in judged for k in j[sub]])]
        got.append(five.assign(sub=sub))
    c, f = pd.concat(cover), pd.concat(got, ignore_index=True)
    c["any"], c["five"], c["none_direct"] = c.n > 0, c.n >= 5, c.direct == 0
    print(c.groupby("tier")[["any", "five", "none_direct"]].mean().round(3).assign(seeds=c.groupby("tier").size()))
    print(c.groupby("sub")[["any", "five", "none_direct"]].mean().round(3).assign(seeds=c.groupby("sub").size()))
    pair = list(zip(f["sub"], f.seed, f["match"]))
    f["label"], f["glad"] = [labels[p] for p in pair], [glad.get(p) for p in pair]
    f["good"] = f.label.isin(["2", "3"])
    for by in ("kind", "tier", "rank", "label"):
        for k, g in f.groupby(by):
            print(f"{by:6} {k!s:10} {rate(g)}")
    for (t, k), g in f.groupby(["tier", "kind"]):
        print(f"{t:8} {k:10} {rate(g)}")
    for k, g in f[f.kind == "together"].groupby(pd.cut(f.together_worth, [0, .1, .35, .7, 1, 2, 5, np.inf])):
        print(f"worth  {k!s:12} {rate(g)}")
    for k, g in f[f.kind == "together"].groupby(pd.cut(f.together_people, [0, 1, 2, 4, 9, np.inf])):
        print(f"people {k!s:12} {rate(g)}")
    for k, g in f.groupby("sub"):
        n = 5 * sum(len(j[k]) for j in judged)
        print(f"city   {k:15} good@5 {g.good.sum() / n:.3f} of {n // 5} seeds")

    apart(labels, glad)


def apart(labels, glad):
    """What shared fans say when nobody named the two places in one thread:
    every judged pair of the baseline, split by that."""
    rows = []
    for sub in lab.CITIES:
        run = pd.read_parquet(lab.RUNS / "fans" / "v1" / "wide" / f"{sub}.parquet")
        m, _ = fans.load(sub, "named")
        at = m.groupby("key").apply(lambda g: set(zip(g.p, g.thread_id)), include_groups=False)
        for r in run[run["rank"] <= 5].itertuples():
            p = (sub, r.seed, r.match)
            if p in labels:
                rows.append({"label": labels[p], "glad": glad.get(p), "good": labels[p] in ("2", "3"), "people": r.shared_people,
                             "once": bool(at.get(r.seed, set()) & at.get(r.match, set()))})
    f = pd.DataFrame(rows)
    for k, g in f.groupby("once"):
        print(f"v1, in one thread {k!s:6} {rate(g)}")
    g = f[~f.once & (f.people >= 5)]
    print(f"v1, never, 5 or more people {rate(g)}")


if __name__ == "__main__":
    main()
