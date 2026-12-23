"""What people said about each place, counted in people: the raw material of a profile.

A term's count is the number of different people who used it for the place, so
one enthusiast repeating "best pastrami" in ten threads is still one voice.
Negated mentions ("not a deli") are left out. The counts are cached per city
outside the repo, because parsing the mentions takes longer than everything else.
"""

import json
import os
import sys
from pathlib import Path

for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "3")

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
for _p in (str(HERE), str(HERE.parent), str(ROOT)):
    if _p not in sys.path:
        sys.path.append(_p)     # appended, so nothing here can shadow the standard library

import lab  # noqa: E402

WORK = lab.DATA / "work" / "profile"


def clean(term):
    return " ".join(term.lower().replace("’", "'").split())


def mention_terms(sub):
    """One row per (mention, term): key, person, comment_id, field, term."""
    m = lab.load("mentions", sub, ["key", "person", "comment_id", "is_negated", "descriptors", "dishes"])
    m = m[~m.is_negated]
    rows = {"key": [], "person": [], "comment_id": [], "field": [], "term": []}
    for key, person, cid, desc, dish in zip(m.key, m.person, m.comment_id, m.descriptors, m.dishes):
        for field, raw in (("said", desc), ("dish", dish)):
            if not isinstance(raw, str) or raw == "[]":
                continue
            for t in {clean(t) for t in json.loads(raw) or [] if isinstance(t, str)}:
                if t:
                    for c, v in zip(rows, (key, person, cid, field, t)):
                        rows[c].append(v)
    return pd.DataFrame(rows)


def counts(sub):
    """key, field, term, n (people who said it), for every place that is a seed."""
    path = WORK / "facts" / f"{sub}.parquet"
    if path.exists():
        return pd.read_parquet(path)
    t = mention_terms(sub)
    t = t[t.key.isin(set(lab.seeds(sub).key))]
    out = t.groupby(["key", "field", "term"], sort=True).person.nunique().rename("n").reset_index()
    path.parent.mkdir(parents=True, exist_ok=True)
    out.to_parquet(path, index=False)
    return out


def weigh(c, n_places, tf="log", idf=1.0):
    """Add df (places using the term) and w = (1 + log people) * log(N / df),
    or with the count's square root in place of its log, or a tempered rarity."""
    # A term counts once for a place whether it was said of the place or of a dish.
    df = c.drop_duplicates(["key", "term"]).groupby("term").size()
    c = c.assign(df=c.term.map(df))
    count = {"log": 1 + np.log(c.n), "sqrt": np.sqrt(c.n), "p75": c.n ** 0.75}[tf]
    return c.assign(w=count * np.log(n_places / c.df).clip(lower=0) ** idf)


FORMATS = {"bakery": "bakery", "bar": "bar", "cafe": "cafe", "deli": "deli", "food_hall": "food hall",
           "truck_or_cart": "food truck", "market_stall": "market stall"}


def formats(sub):
    """What kind of business people took each place for, as if it were one more
    word said of it. "restaurant" is left out: it is what the rest of the
    profile describes."""
    m = lab.load("mentions", sub, ["key", "person", "is_negated", "kind"])
    m = m[~m.is_negated & m.kind.isin(FORMATS.keys()) & m.key.isin(set(lab.seeds(sub).key))]
    out = m.groupby(["key", "kind"]).person.nunique().rename("n").reset_index()
    return out.assign(field="said", term=out.kind.map(FORMATS))[["key", "field", "term", "n"]]
