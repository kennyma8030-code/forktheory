"""Everything the five methods say about a pair, in one table a city.

Each method saved its fifty best a seed. A pair one of them suggested is also
worth asking the others about, so the two that can score any pair are asked:
terms (its shared words and its topics apart, which its author advised) and
profile. The other three speak only of pairs they found, and a blank there
means they found nothing, which is not the same as unlike.
"""

import functools
import json
import os
import sys
from pathlib import Path

for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "4")

import numpy as np
import pandas as pd
import scipy.sparse as sp

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import lab  # noqa: E402

WORK = lab.DATA / "work" / "combined"
METHODS = ("terms", "profile", "fans", "questions", "comparisons")
SHORT = {"terms": "t", "profile": "p", "fans": "f", "questions": "q", "comparisons": "c"}


def wide(method, sub):
    return pd.read_parquet(lab.RUNS / method / "final" / "wide" / f"{sub}.parquet")


def word_tables(sub):
    """terms' final word matrix and its topics for every seed, kept on disk:
    working them out takes most of a minute for New York."""
    out = WORK / "terms" / sub
    if not (out / "z.npy").exists():
        sys.path.insert(0, str(HERE.parent / "terms"))
        for name in ("names", "words"):
            sys.modules.pop(name, None)
        import terms as T
        cfg = T.config("v7b")
        _, x, words, keys, twin = T.rank(sub, cfg)
        out.mkdir(parents=True, exist_ok=True)
        sp.save_npz(out / "x.npz", x.tocsr())
        (out / "keys.txt").write_text("\n".join(keys), encoding="utf-8", newline="\n")
        np.save(out / "z.npy", T.latent(x, words, cfg).astype(np.float32))
        sys.path.remove(str(HERE.parent / "terms"))
        for name in ("names", "words"):
            sys.modules.pop(name, None)
    keys = (out / "keys.txt").read_text(encoding="utf-8").split("\n")
    return sp.load_npz(out / "x.npz"), np.load(out / "z.npy"), {k: i for i, k in enumerate(keys)}


class Profile:
    """profile's final score for any pair, from the vectors it left behind. The
    same sum as soft_scores in ../profile/rank.py, without scoring a whole city."""

    def __init__(self, sub):
        d = lab.DATA / "work" / "profile" / "final" / sub
        n = len((d / "terms.txt").read_text(encoding="utf-8").split("\n"))
        self.t = np.fromfile(d / "terms.f16", np.float16).reshape(n, 1024).astype(np.float32)
        b = pd.read_parquet(d / "bags.parquet")
        self.bag = {k: (g.term_row.to_numpy(), g.weight.to_numpy(np.float32)) for k, g in b.groupby("key", sort=False)}
        places = (d / "places.txt").read_text(encoding="utf-8").split("\n")
        self.at = {k: i for i, k in enumerate(places)}
        self.text = np.fromfile(d / "text.f16", np.float16).reshape(len(places), 1024)
        self.size = functools.lru_cache(None)(self._size)

    def _size(self, k):
        ix, w = self.bag[k]
        return float(np.sqrt(w @ np.clip(self.t[ix] @ self.t[ix].T, 0, 1) ** 2 @ w))

    def scores(self, seed, matches):
        out = np.zeros(len(matches), np.float32)
        have = [i for i, m in enumerate(matches) if m in self.bag]
        if seed not in self.bag or not have:
            return out
        ix, w = self.bag[seed]
        lens = [len(self.bag[matches[i]][0]) for i in have]
        flat = np.concatenate([self.bag[matches[i]][0] for i in have])
        weight = np.concatenate([self.bag[matches[i]][1] for i in have])
        uniq, back = np.unique(flat, return_inverse=True)
        near = (w @ np.clip(self.t[ix] @ self.t[uniq].T, 0, 1) ** 2)[back] * weight
        own = np.add.reduceat(near, np.cumsum([0] + lens[:-1])) / (self.size(seed) * np.array([self.size(matches[i]) for i in have]))
        text = self.text[[self.at[matches[i]] for i in have]].astype(np.float32) @ self.text[self.at[seed]].astype(np.float32)
        out[have] = np.where(own > 0, own + 0.2 * text, 0)
        return out


def usable_posts(sub):
    """{place: posts it was named under that ask for something}: not about
    closures, and at most 60 places. questions' own measure of how far to trust it."""
    sys.path.insert(0, str(HERE.parent / "questions"))
    for name in ("names", "data"):
        sys.modules.pop(name, None)
    import data
    links, posts = data.get(sub)
    ok = posts[~posts.title.str.contains(data.GONE) | posts.title.str.contains(data.CLOSING_TIME)]
    ok = set(ok.thread_id[ok.places.between(2, 60)])
    sys.path.remove(str(HERE.parent / "questions"))
    for name in ("names", "data"):
        sys.modules.pop(name, None)
    return links[links.thread_id.isin(ok) & (links.ok > 0)].groupby("key").size()


def one_thing(sub):
    """How much of what is said about each place is one word: 0.9 for a cookie
    shop, 0.1 for the cafe whose cookies somebody also liked. The share its
    commonest descriptor has of all of them, singular and plural as one."""
    c = lab.load("mentions", sub, ["key", "descriptors"])
    c = c[c.descriptors.str.len() > 2]
    w = c.assign(w=c.descriptors.map(json.loads))[["key", "w"]].explode("w").dropna()
    n = w.assign(w=w.w.str.lower().str.rstrip("s")).groupby("key").w.value_counts()
    return n.groupby("key").max() / n.groupby("key").sum()


def with_one_thing(d, sub):
    """The same table with that share for the seed and for the match."""
    s = one_thing(sub)
    return d.assign(s_one=d.seed.map(s), m_one=d["match"].map(s))


def build(sub, only=None):
    """One row a pair any method suggested in its first fifty."""
    d = None
    for m in METHODS:
        w = wide(m, sub)
        if only is not None:
            w = w[w.seed.isin(only)]
        w = w.rename(columns={c: f"{SHORT[m]}_{c}" for c in w.columns if c not in ("seed", "match")})
        d = w if d is None else d.merge(w, on=["seed", "match"], how="outer")
    d = d.sort_values(["seed", "match"]).reset_index(drop=True)
    x, z, at = word_tables(sub)
    a, b = d.seed.map(at).to_numpy(), d["match"].map(at).to_numpy()
    d["t_words"] = np.concatenate([np.asarray(x[a[i:i + 50000]].multiply(x[b[i:i + 50000]]).sum(1)).ravel() for i in range(0, len(d), 50000)])
    d["t_topic"] = np.concatenate([np.einsum("ij,ij->i", z[a[i:i + 50000]], z[b[i:i + 50000]]) for i in range(0, len(d), 50000)])
    p = Profile(sub)
    d["p_all"] = np.concatenate([p.scores(s, list(g)) for s, g in d.groupby("seed", sort=False)["match"]])
    people = lab.load("places", sub, ["key", "people"]).set_index("key").people
    d["s_people"], d["m_people"] = d.seed.map(people), d["match"].map(people)
    d["s_posts"] = d.seed.map(usable_posts(sub)).fillna(0).astype(int)
    d.insert(0, "sub", sub)
    return with_one_thing(d, sub)


def main():
    import time
    more = "--more" in sys.argv  # only add the columns that came later
    for sub in [a for a in sys.argv[1:] if a != "--more"] or lab.CITIES:
        t = time.time()
        d = with_one_thing(pd.read_parquet(WORK / f"pairs_{sub}.parquet"), sub) if more else build(sub)
        d.to_parquet(WORK / f"pairs_{sub}.parquet", index=False)
        print(sub, d.shape, round(time.time() - t, 1), "s", flush=True)


if __name__ == "__main__":
    main()
