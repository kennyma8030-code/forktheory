"""A cheap screen for ideas, run before any labelling.

Hand labels are slow, so ideas are first tried on thousands of development
seeds against two signals this method never sees: whether seed and match carry
the same cuisine label, and how alike the words people use for them are. The
screen only decides which ideas are worth a round. The labels decide what is
kept, because agreeing with a cuisine label is not the same as being similar.
Held-out seeds are left out here too.
"""

import json
from collections import Counter

import numpy as np
import pandas as pd
import scipy.sparse as sp
from rapidfuzz import fuzz

import fans
import lab


def words(sub, keys):
    """TF-IDF rows of the descriptors and dishes of each key, unit length."""
    m = lab.load("mentions", sub, ["key", "descriptors", "dishes", "is_negated"])
    m = m[m.key.isin(set(keys)) & ~m.is_negated]
    at, vocab, rows, cols = {k: i for i, k in enumerate(keys)}, {}, [], []
    for k, d, f in zip(m.key, m.descriptors, m.dishes):
        for v in (d, f):
            for t in (json.loads(v) or [] if isinstance(v, str) else []):
                if isinstance(t, str):
                    rows.append(at[k])
                    cols.append(vocab.setdefault(t.lower(), len(vocab)))
    x = sp.csr_matrix((np.ones(len(rows)), (rows, cols)), shape=(len(keys), len(vocab)))
    x.data = 1 + np.log(x.data)
    df = np.bincount(x.indices, minlength=len(vocab))
    x = x @ sp.diags(np.log(len(keys) / np.maximum(df, 1)))
    n = np.sqrt(np.asarray(x.multiply(x).sum(1)).ravel())
    return sp.diags(1 / np.maximum(n, 1e-9)) @ x


class Screen:
    def __init__(self, cities=("FoodNYC", "FoodLosAngeles", "chicagofood", "FoodToronto", "austinfood", "FoodSanDiego", "denverfood")):
        self.g = {}
        for sub in cities:
            p = lab.dev_seeds(sub)
            keys = list(p.key)
            self.g[sub] = {"at": {k: i for i, k in enumerate(keys)}, "cui": p.set_index("key").cuisine.to_dict(),
                           "tier": p.people.map(lab.tier).values, "w": words(sub, keys).tocsr(),
                           "all": lab.load("places", sub).set_index("key").cuisine.to_dict()}

    def rate(self, wide):
        """wide: {sub: frame of seed, rank, match}. One line per tier."""
        rows = []
        for sub, df in wide.items():
            g = self.g[sub]
            df = df[(df["rank"] <= 5) & df.seed.isin(g["at"])]
            # a held-out place may still be suggested to another seed, it only
            # has no word vector here, so it is left out of the word score
            i = df.seed.map(g["at"]).values
            j = df["match"].map(g["at"]).values
            ok = ~pd.isna(j)
            cos = np.zeros(len(df))
            jj = j[ok].astype(int)
            cos[ok] = np.asarray(g["w"][i[ok]].multiply(g["w"][jj]).sum(1)).ravel()
            dup = np.array([fuzz.ratio(a, b) >= 88 for a, b in zip(df.seed, df["match"])], bool)
            cs, cm = df.seed.map(g["cui"]), df["match"].map(g["all"])
            same = (cs == cm) & cs.notna() & ~dup
            cos[dup] = 0
            hit, c = np.zeros(len(g["at"])), np.zeros(len(g["at"]))
            np.add.at(hit, i, same.values)
            np.add.at(c, i, cos)
            has = np.array([isinstance(g["cui"][k], str) for k in g["at"]])
            rows += [(sub, t, h / 5 if u else np.nan, x / 5) for t, h, x, u in zip(g["tier"], hit, c, has)]
        r = pd.DataFrame(rows, columns=["sub", "tier", "cuisine", "words"])
        # every city counts the same, or New York would decide everything
        a = r.groupby(["tier", "sub"])[["cuisine", "words"]].mean().groupby("tier").mean()
        return " ".join(f"{t}: {a.cuisine[t]:.3f}/{a.words[t]:.3f}" for t in ("popular", "known", "thin")) + f"  mean {a.cuisine.mean():.3f}/{a.words.mean():.3f}"
