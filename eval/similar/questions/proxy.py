"""A quick, rough check on thousands of seeds, to choose what is worth labelling.

It asks how alike the words are that comments use for the seed and for its five
matches (descriptors and dishes, TF-IDF cosine). The method never sees those
words, but this is not a judgment of similarity: it cannot see occasion or mood
and leans toward food. Only the labels decide whether a version is kept.
"""

import functools
import json

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.preprocessing import normalize

from data import lab
import method


@functools.lru_cache(8)
def words(sub):
    m = lab.load("mentions", sub, ["key", "descriptors", "dishes", "is_negated"])
    m = m[~m.is_negated]
    said = {}
    for k, a, b in zip(m.key, m.descriptors, m.dishes):
        for v in (a, b):
            if isinstance(v, str) and len(v) > 2:
                said.setdefault(k, []).extend(x.lower() for x in json.loads(v) if isinstance(x, str))
    keys = lab.seeds(sub).key
    x = TfidfVectorizer(analyzer=lambda d: d, sublinear_tf=True, min_df=2, dtype=np.float32).fit_transform([said.get(k, []) for k in keys])
    y = TfidfVectorizer(analyzer=lambda d: [w for p in d for w in p.split()], sublinear_tf=True, min_df=2,
                        dtype=np.float32).fit_transform([said.get(k, []) for k in keys])
    return {k: i for i, k in enumerate(keys)}, normalize(x), normalize(y)


@functools.lru_cache(8)
def sample(sub, each=250):
    d = lab.dev_seeds(sub)
    d = d.assign(tier=d.people.map(lab.tier))
    return {t: list(g.sample(min(each, len(g)), random_state=3).key) for t, g in d.groupby("tier")}


def score(sub, cfg, each=250):
    """{tier: (mean likeness of the first five, silence counted as 0, share answered)}"""
    city = method.City(sub, cfg)
    at = {k: i for i, k in enumerate(city.places.key)}
    pos, x, y = words(sub)
    out = {}
    for t, keys in sample(sub, each).items():
        ans = method.answers(city, sorted(at[k] for k in keys), 5)
        tot = 0
        for s, ms in ans.items():
            r = [pos[m] for m, _ in ms]
            tot += float((x[r] @ x[pos[s]].T).sum() + (y[r] @ y[pos[s]].T).sum()) / 2
        out[t] = (tot / 5 / len(keys), sum(len(v) >= 3 for v in ans.values()) / len(keys))
    return out


def table(cfgs, subs=("FoodSanDiego", "FoodToronto", "chicagofood", "FoodNYC")):
    for name, cfg in cfgs.items():
        got = [score(s, cfg) for s in subs]
        cells = [f"{t} {np.mean([g[t][0] for g in got]):.4f} ({np.mean([g[t][1] for g in got]):.2f})" for t in ("popular", "known", "thin")]
        print(f"{name:28} all {np.mean([g[t][0] for g in got for t in g]):.4f} | {' | '.join(cells)}", flush=True)
