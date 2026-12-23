"""From evidence rows to answers, one function a version.

Old versions are kept as they were, because each round scores all of them again
on the enlarged set: a gain only counts against the old version on the same
seeds.
"""

import math
import sys
from collections import defaultdict
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import lab  # noqa: E402
from evidence import WORK  # noqa: E402
from kinds import alike, profiles  # noqa: E402

METHOD = "comparisons"


def pairs(e):
    """{seed: {match: rows}} both ways round."""
    out = defaultdict(lambda: defaultdict(list))
    for r in e.itertuples():
        out[r.a][r.b].append(r)
        out[r.b][r.a].append(r)
    return out


def r1(sub, places):
    """Baseline: every place ranked against the seed, by how many people did it,
    then by how known the place is."""
    f = WORK / f"part_ranked_{sub}.parquet"
    if not f.exists():
        return
    for seed, others in pairs(pd.read_parquet(f)).items():
        for match, rows in others.items():
            n = len({r.person for r in rows})
            yield {"seed": seed, "match": match, "score": n + places.people.get(match, 0) / 1e6, "people": n,
                   "kind": "ranked", "evidence": [r.comment_id for r in rows],
                   "reasons": [f"weighed against it by {n} {'person' if n == 1 else 'people'}"]}


SAID = {"ranked": "weighed against it by", "swap": "named in its place by", "like": "likened to it by", "versus": "considered beside it by",
        "peers": "named in one breath by", "asked": "suggested as something like it by", "chose": "picked between by",
        "either": "offered as the other choice by", "together": "named side by side with it by"}


def reason(kind, n):
    return f"{SAID[kind]} {n} {'person' if n == 1 else 'people'}"


# What one person's word is worth, by how it was said: the share of single
# mentions of each sort that were good on the first probe (probe.py, p1).
WORTH = {"ranked": 0.8, "swap": 0.75, "like": 0.5, "versus": 0.6, "peers": 0.6, "asked": 0.6, "chose": 0.3}


def tallied(rows, worth):
    """One pair's rows as {kind: people}, each person counted once, for the most
    telling thing they said, and the sum of what that is worth."""
    best = {}
    for r in rows:
        if worth.get(r.kind, 0) > worth.get(best.get(r.person), 0):
            best[r.person] = r.kind
    by = defaultdict(int)
    for k in best.values():
        by[k] += 1
    return dict(by), sum(worth[k] for k in best.values())


def edges(sub, places, worth):
    """Every pair the given sorts of evidence join, each person once."""
    e = pd.read_parquet(WORK / f"evidence_{sub}.parquet")
    for seed, others in pairs(e[e.kind.isin(worth)]).items():
        for match, rows in others.items():
            by, score = tallied(rows, worth)
            yield {"seed": seed, "match": match, "score": score + places.people.get(match, 0) / 1e6, "people": sum(by.values()),
                   "by": by, "kind": max(by, key=lambda k: (by[k], worth[k])), "evidence": [r.comment_id for r in rows if r.comment_id],
                   "reasons": [reason(k, n) for k, n in sorted(by.items(), key=lambda x: -x[1]) if k != "chose"]}


def r2(sub, places):
    """Everything read from comments and post titles, in all seven cities, each
    person once. 'asked in text' is left out: the probe found 1 good in 12."""
    return edges(sub, places, WORTH)


def chance(worth, same):
    """How likely an edge is to be a good suggestion, from what the people behind
    it are worth and how far the two places are the same kind of place. Fitted
    on the labels of rounds 1 and 2 and the first probe (331 pairs): one person
    is enough between two places of one kind, and between two unlike places it
    takes a crowd."""
    same = 0.05 if same is None else min(same, 0.5)
    return 1 / (1 + math.exp(2.32 - 8.76 * math.sqrt(same) - 0.89 * math.log(worth)))


ENOUGH = 0.6            # the share right above it was 0.92, and it kept 0.93 of the good


def gated(rows, sub):
    """The edges that are likely enough to be good, scored by how likely."""
    what = profiles(sub)
    for r in rows:
        same = alike(what.get(r["seed"]), what.get(r["match"]))
        p = chance(r["score"], same)
        if p >= ENOUGH:
            yield {**r, "score": p, "worth": r["score"], "same": same}


def r3(sub, places):
    """r2's edges, dropped where the places are of different kinds and too few
    people drew the comparison ("I'd rather eat at McDonald's")."""
    return gated(edges(sub, places, WORTH), sub)


# Places set side by side ("A or B", "A and B"). Between places of one kind the
# second probe found 20 of 24 and 23 of 24 good, against 15 of 24 for pairs just as
# alike that nobody joined, so they say something the descriptions do not.
WIDER = {**WORTH, "either": 0.6, "together": 0.5}


def r4(sub, places):
    """r3 with places named side by side in one comment."""
    return gated(edges(sub, places, WIDER), sub)


VERSIONS = {"r1": r1, "r2": r2, "r3": r3, "r4": r4}


def answers(version, sub, top=lab.TOP):
    """A version's rows for one city, only for places that may be asked about and suggested."""
    places = lab.load("places", sub).set_index("key")
    seeds, cands = set(lab.seeds(sub).key), set(lab.candidates(sub).key)
    by = defaultdict(list)
    for r in VERSIONS[version](sub, places) or ():
        if r["seed"] in seeds and r["match"] in cands:
            by[r["seed"]].append(r)
    rows = []
    for seed, rs in by.items():
        rs.sort(key=lambda r: (-r["score"], r["match"]))
        rows += [{**r, "rank": i} for i, r in enumerate(rs[:top], 1)]
    return rows


def save(version, cities=lab.CITIES):
    for sub in cities:
        rows = answers(version, sub)
        lab.save_run(METHOD, version, sub, rows)
        print(version, sub, len({r["seed"] for r in rows}), "seeds", len(rows), "answers", flush=True)


if __name__ == "__main__":
    for v in sys.argv[1:]:
        save(v)
