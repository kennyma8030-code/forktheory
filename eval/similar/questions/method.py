"""Two places are alike when people recommend them in answer to similar posts.

Every version is one settings dict in VERSIONS, run by the same code, so an
earlier version can be scored again whenever the development set grows.

    python eval/similar/questions/method.py v1 [city ...]
    python eval/similar/questions/method.py final [city ...]    v8, with reasons and comments

The sum behind every version: a place is a row of posts with weights, two posts
are alike by a kernel (1 for the same post, less for a similar one), and two
places are as alike as their posts are, taken together and divided by how much
of that each place has anyway, so a place named everywhere is not near everything.
"""

import os

for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "3")

import functools
import sys

import numpy as np
import scipy.sparse as sp
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.preprocessing import normalize

import data
import names
from data import lab

WIDE = 50

VERSIONS = {
    # Same post only: posts naming more than 40 places say nothing, and a post
    # counts less the more places it names.
    "v1": {"kernel": "same", "max_places": 40, "link": "any"},
    # Similar posts count too, not just the same one: a place named under two
    # posts has few to share, but many that ask much the same.
    "v2": {"kernel": "vec", "floor": 0.2, "near": 0.6, "max_places": 40, "link": "any"},
    # Tiny posts no longer outweigh all others, and big ones are only turned
    # down, not thrown away: for a thin place they are often all there is.
    "v3": {"kernel": "vec", "floor": 0.2, "near": 0.6, "weight": "idf", "shrink": 0.2, "link": "any"},
    # One stray post, or one about an address, no longer decides: many posts
    # that each say a little win, posts that only name a neighborhood or ask for
    # nothing in particular count a third, and place is taken out of the vectors.
    "v4": {"kernel": "vec", "floor": 0.2, "near": 0.6, "weight": "idf", "shrink": 0.2, "link": "any",
           "spread": 0.7, "beta": 0.6, "vague": 0.3, "nearby": 0.3, "strip": 20},
    # Post pairs say who answered the same question; a place's posts taken
    # together say what it is asked for. The second steadies the first.
    "v5": {"kernel": "vec", "floor": 0.2, "near": 1, "weight": "idf", "shrink": 0.2, "link": "any",
           "spread": 0.7, "beta": 0.6, "vague": 0.3, "nearby": 0.3, "strip": 20, "asked": 0.3, "mean": 0.2},
    # How narrow a request is comes from a fit to the post's own text and not
    # from a list of words, which missed misspellings ("Columbian") and took
    # "Albany Park food crawl" for a kind of food.
    "v6": {"kernel": "vec", "floor": 0.1, "near": 1, "weight": "idf", "shrink": 0.2, "link": "any",
           "spread": 0.7, "beta": 0.6, "sharp": 1, "strip": 20, "asked": 0.3, "mean": 0.2},
    # A post whose answers sit in one part of town asked where, not what, even
    # when its words do not say so.
    "v7": {"kernel": "vec", "floor": 0.1, "near": 1, "weight": "idf", "shrink": 0.2, "link": "any",
           "spread": 0.7, "beta": 0.6, "sharp": 1, "strip": 20, "asked": 0.3, "mean": 0.2, "geo": 2},
    # v6 again, with posts that collect closed places counted a tenth: a place
    # that closed was found alike to whatever else had closed.
    "v8": {"kernel": "vec", "floor": 0.1, "near": 1, "weight": "idf", "shrink": 0.2, "link": "any",
           "spread": 0.7, "beta": 0.6, "sharp": 1, "strip": 20, "asked": 0.3, "mean": 0.2, "gone": 0.1},
}


def post_weight(posts, cfg):
    n = np.maximum(posts.places.to_numpy(), 1)
    how = cfg.get("weight", "log")
    w = {"log": 1 / np.log2(1 + n), "root": 1 / np.sqrt(n), "idf": np.log(1 + len(posts) / n) / np.log(1 + len(posts)),
         "sharp": 1 / np.log2(1 + n) ** 2}[how]
    if cfg.get("max_places"):
        w = np.where(posts.places > cfg["max_places"], 0, w)
    # "Food recs" and "where to eat near the arena" draw places that share
    # nothing, or nothing but an address.
    empty = (posts.what == "") & (posts.named == 0)
    w = np.where(empty & (posts["where"] == ""), w * cfg.get("vague", 1), w)
    w = np.where(empty & (posts["where"] != ""), w * cfg.get("nearby", 1), w)
    # A post about one place ("X is a gem", "X closed") asks for nothing, so the
    # others under it are asides; one that asks for something like X, or weighs
    # X against Y, is the opposite.
    swap = posts["like"] | ((posts.named > 1) & posts.choice)
    w = np.where(swap & (posts.named > 0), w * cfg.get("swap", 1), w)
    w = np.where(posts.sour & ~swap & ~(posts.asks & (posts.named > 0)), w * cfg.get("sour", 1), w)
    if "gone" in cfg:
        w = np.where(posts.title.str.contains(data.GONE) & ~posts.title.str.contains(data.CLOSING_TIME), w * cfg["gone"], w)
    return w.astype(np.float32)


def text(posts):
    return (posts.title + " . " + posts.title + " . " + posts.selftext.str.slice(0, 400)).tolist()


def word_vectors(posts):
    v = TfidfVectorizer(ngram_range=(1, 2), min_df=2, max_df=0.2, sublinear_tf=True, stop_words="english",
                        strip_accents="unicode", dtype=np.float32)
    return v.fit_transform(text(posts))


def without_places(x, posts, found, dims, least=12):
    """The vectors with the directions that tell one neighborhood's posts from
    another's taken out, so "tacos near La Jolla" is nearer to tacos elsewhere
    than to fine dining in La Jolla."""
    at = {}
    for i, w in enumerate(posts["where"]):
        if found[i] and w:
            for t in w.split(", "):
                at.setdefault(t, []).append(i)
    means = np.array([x[i].mean(0) * np.sqrt(min(len(i), 100)) for i in at.values() if len(i) >= least])
    if not len(means):
        return x
    axes = np.linalg.svd(means, full_matrices=False)[2][:dims]
    return x - (x @ axes.T) @ axes


def post_vectors(sub, posts, strip=0):
    """Unit vectors for the posts with the city's average post taken out: every
    post here is about food in one city, and without that step it is most of
    what two posts have in common. Zeros where there is no text to go by."""
    got = data.vectors(sub, posts.thread_id)
    if got is None:
        raise SystemExit(f"{sub}: no post vectors yet")
    x, found = got
    # A post whose title was removed says nothing about what it asked.
    found &= ~posts.title.str.contains(r"^\[ *(?:removed|deleted)", case=False).to_numpy()
    x = normalize(x)
    x = normalize(x - x[found].mean(0))
    if strip:
        x = normalize(without_places(x, posts, found, strip))
    x[~found] = 0
    return x


def base_kernel(sub, posts, kind, strip=0, keep=300, step=1000):
    """Each post's `keep` nearest posts and how near, sparse, cached: versions
    differ in what they make of a likeness, not in the likeness itself."""
    path = data.WORK / sub / f"near_{kind}{strip or ''}.npz"
    if path.exists():
        return sp.load_npz(path)
    x = word_vectors(posts) if kind == "words" else post_vectors(sub, posts, strip)
    n, rows = len(posts), []
    keep = min(keep, n)
    for i in range(0, n, step):
        s = x[i:i + step] @ x.T
        s = s.toarray() if sp.issparse(s) else s
        cut = np.partition(s, -keep, axis=1)[:, -keep][:, None]
        rows.append(sp.csr_matrix(np.where((s >= cut) & (s > 0.05), s, 0).astype(np.float32)))
    k = sp.vstack(rows).tocsr()
    sp.save_npz(path, k)
    return k


def kernel(sub, posts, cfg):
    """posts x posts, sparse, 1 on the diagonal."""
    n = len(posts)
    if cfg["kernel"] == "same":
        return sp.identity(n, np.float32, "csr")
    k = base_kernel(sub, posts, cfg["kernel"], cfg.get("strip", 0))
    k.data = cfg.get("near", 1.0) * np.clip((k.data - cfg["floor"]) / (1 - cfg["floor"]), 0, None) ** cfg.get("power", 1)
    k.eliminate_zeros()
    k = k.maximum(k.T).tocsr()
    return (k - sp.diags_array(k.diagonal()) + sp.identity(n, np.float32, "csr")).tocsr().astype(np.float32)


def by_top(s):
    """Each row over its largest value among the first few, so that parts on
    different scales can be added and one freak match does not set the scale."""
    top = np.partition(s, -5, axis=1)[:, -5:].mean(1, keepdims=True)
    return s / np.maximum(top, 1e-9)


def asked(a, posts):
    """places x words, how much each place is recommended to people asking for
    pho, a birthday dinner, a patio. Rare words count more."""
    words, rows, cols = {}, [], []
    for i, w in enumerate(posts.what):
        for t in sorted(set(w.split(", ")) - {""}):
            rows.append(i)
            cols.append(words.setdefault(t, len(words)))
    m = sp.csr_matrix((np.ones(len(rows), np.float32), (rows, cols)), (len(posts), max(len(words), 1)))
    p = (a @ m).tocsr()
    df = np.asarray((p > 0).sum(0)).ravel()
    p = p @ sp.diags_array(np.log((1 + p.shape[0]) / (1 + df)).astype(np.float32))
    size = np.sqrt(np.asarray(p.power(2).sum(1)).ravel()) + 0.5
    return (sp.diags_array(1 / size) @ p).tocsr(), words


def sharpness(a, v, raw, least=4, ridge=30.0):
    """How narrow a request each post makes, read off its own text. The lesson
    comes from the bigger posts: how alike the places under one are in what
    they are asked for everywhere else. Ramen posts draw places alike, "where to
    eat on Colfax" does not. A ridge fit from the post's vector then says it
    for posts too small to show it, and for words no list would know."""
    b = a.tocsc()
    total = a @ v
    seen = np.asarray((a > 0).sum(1)).ravel()
    y, n = np.full(a.shape[1], np.nan, np.float32), np.zeros(a.shape[1])
    for q in range(a.shape[1]):
        r, w = b.indices[b.indptr[q]:b.indptr[q + 1]], b.data[b.indptr[q]:b.indptr[q + 1]]
        keep = seen[r] > 2
        r, w = r[keep], w[keep]
        if len(r) >= least:
            u = total[r] - w[:, None] * v[q]
            u /= np.maximum(np.linalg.norm(u, axis=1, keepdims=True), 1e-6)
            n[q] = len(r)
            y[q] = ((u.sum(0) ** 2).sum() - len(r)) / (len(r) * (len(r) - 1))
    known = np.flatnonzero(n)
    said, fold = np.zeros(a.shape[1], np.float32), known % 2
    c = np.average(y[known], weights=np.minimum(n[known], 30))
    fits = []
    for f in (0, 1):
        t = known[fold != f]
        w = np.sqrt(np.minimum(n[t], 30) / 10)[:, None]
        x = raw[t] * w
        fits.append(np.linalg.solve(x.T @ x + ridge * np.eye(x.shape[1]), x.T @ ((y[t] - c)[:, None] * w)).ravel())
    said = c + raw @ (fits[0] + fits[1]) / 2
    for f in (0, 1):
        said[known[fold == f]] = c + raw[known[fold == f]] @ fits[f]
    return np.maximum(said, 0.01).astype(np.float32), y


@functools.lru_cache(2)
def areas(sub):
    """{place: the area its comments most often put it in}"""
    m = lab.load("mentions", sub, ["key", "neighborhood_hint"]).dropna()
    m["area"] = [" ".join(names.words(x)) for x in m.neighborhood_hint]
    n = m.groupby(["key", "area"]).size().reset_index(name="n").sort_values("n", ascending=False)
    return dict(n.drop_duplicates("key")[["key", "area"]].values)


def crowded(a, keys, sub, least=2.0):
    """How often two answers to a post are in the same area, held toward the
    city's usual rate where few answers have a known area. High means the post
    asked where and not what, whatever its words."""
    at = areas(sub)
    ids = {}
    area = np.array([ids.setdefault(at[k], len(ids)) if k in at else -1 for k in keys])
    b, pairs, same = (a > 0).tocsc(), np.zeros(a.shape[1]), np.zeros(a.shape[1])
    for q in range(a.shape[1]):
        z = area[b.indices[b.indptr[q]:b.indptr[q + 1]]]
        z = z[z >= 0]
        n = np.bincount(z) if len(z) else np.zeros(1)
        pairs[q], same[q] = len(z) * (len(z) - 1) / 2, (n * (n - 1) / 2).sum()
    usual = same.sum() / pairs.sum()
    root = np.sqrt(pairs)
    return (same / np.maximum(pairs, 1) * root + usual * least) / (root + least), usual


def latent(a, k, dims):
    """Places in a few hundred directions of who is named where, so two places
    can be near through posts that neither was named under."""
    from sklearn.decomposition import TruncatedSVD
    x = a @ k.minimum(1)
    x.data = np.log1p(x.data)
    x = normalize(x)
    return normalize(TruncatedSVD(dims, n_iter=3, random_state=0).fit_transform(x).astype(np.float32))


class City:
    """One city's places and posts, weighted by one version's settings."""

    def __init__(self, sub, cfg):
        self.sub, self.cfg = sub, cfg
        links, self.posts = data.get(sub)
        self.places = lab.seeds(sub)
        self.cand = np.flatnonzero(self.places.people >= lab.MATCH_PEOPLE)
        pi = {k: i for i, k in enumerate(self.places.key)}
        ti = {k: i for i, k in enumerate(self.posts.thread_id)}
        links = links[links.key.isin(pi) & (links[cfg["link"]] > 0)]
        if cfg.get("drop_prompted"):
            links = links[~links.prompted]
        self.w = post_weight(self.posts, cfg)
        r, c = links.key.map(pi).to_numpy(), links.thread_id.map(ti).to_numpy()
        v = np.log2(1 + links[cfg["link"]].to_numpy()) * self.w[c]
        about = ((self.posts.named > 0) & ~self.posts["like"] & ~((self.posts.named > 1) & self.posts.choice)).to_numpy()[c]
        mine = links.titled.to_numpy()
        v = v * np.where(about & ~mine, cfg.get("aside", 1), 1) * np.where(about & mine, cfg.get("own", 1), 1)
        self.a = sp.csr_matrix((v.astype(np.float32), (r, c)), (len(self.places), len(self.posts)))
        self.a.eliminate_zeros()
        self.v = self.ac = None
        if cfg.get("sharp"):
            raw = post_vectors(sub, self.posts)
            v = post_vectors(sub, self.posts, cfg.get("strip", 0))
            self.sharp, self.alike = sharpness(self.a, v, raw)
            some = np.abs(raw).sum(1) > 0
            m = np.where(some, np.clip(self.sharp / np.median(self.sharp[some]), 0.1, 4) ** cfg["sharp"], 1)
            self.a = (self.a @ sp.diags_array(m.astype(np.float32))).tocsr()
        if cfg.get("geo"):
            c, usual = crowded(self.a, self.places.key, sub)
            self.crowd = c
            m = np.clip((1 - c) / (1 - usual), 0.02, 1) ** cfg["geo"]
            self.a = (self.a @ sp.diags_array(m.astype(np.float32))).tocsr()
        self.asked, self.word_ids = asked(self.a, self.posts)
        if cfg.get("typical") or cfg.get("agree") or cfg.get("mean"):
            self.v = post_vectors(sub, self.posts, cfg.get("strip", 0))
        if cfg.get("typical") or cfg.get("agree"):
            self.reweigh()
        self.k = kernel(sub, self.posts, cfg)
        if cfg.get("latent"):
            self.u = latent(self.a, self.k, cfg.get("dims", 150))

    def reweigh(self):
        """Weigh a match's link by how usual this kind of post is for it, and a
        post by how usual it is for the places it drew: a neighborhood crawl or a
        list of favorites is usual for none of them. Both leave the post itself
        out, or every post would agree with itself."""
        a, v, cfg = self.a.tocoo(), self.v, self.cfg
        total = self.a @ v
        fit, size = np.zeros(a.nnz, np.float32), np.asarray((self.a > 0).sum(1)).ravel()
        for i in range(0, a.nnz, 8000):
            r, c, w = a.row[i:i + 8000], a.col[i:i + 8000], a.data[i:i + 8000, None]
            rest = total[r] - w * v[c]
            fit[i:i + 8000] = (rest * v[c]).sum(1) / np.maximum(np.linalg.norm(rest, axis=1), 1e-6)
        many = size[a.row] > 1
        fit[~many] = np.median(fit[many])
        self.fit = fit
        w = a.data.copy()
        if cfg.get("agree"):
            by = np.bincount(a.col, fit * many, len(self.posts)) / (np.bincount(a.col, many, len(self.posts)) + 2)
            self.agree = by
            w *= np.clip(by[a.col] / np.median(by[a.col]), 0.1, 3) ** cfg["agree"]
        self.a = sp.csr_matrix((w.astype(np.float32), (a.row, a.col)), a.shape)
        if cfg.get("typical"):
            w = w * np.clip(fit / np.median(fit), 0.1, 3) ** cfg["typical"]
            self.ac = sp.csr_matrix((w.astype(np.float32), (a.row, a.col)), a.shape)

    def scores(self, only=None, step=400):
        """Yields (seed rows, seeds x candidates scores), for some rows or all:
        the sum over post pairs, blended with how alike the places' average
        post is and how alike the words are that their posts ask for."""
        cfg = self.cfg
        mean, words, lat = cfg.get("mean", 0), cfg.get("asked", 0), cfg.get("latent", 0)
        if mean:
            v = self.a @ self.v
            heft = np.sqrt(np.asarray(self.a.power(2).sum(1)).ravel())
            v = v / (np.linalg.norm(v, axis=1) + 0.5 * heft + 1e-6)[:, None]
        for r, s in self.first(only, step):
            if mean or words or lat:
                s = (1 - mean - words - lat) * by_top(s)
                if lat:
                    s = s + lat * by_top(np.clip(self.u[r] @ self.u[self.cand].T, 0, None))
                if mean:
                    s = s + mean * by_top(np.clip(v[r] @ v[self.cand].T, 0, None))
                if words:
                    s = s + words * by_top(np.asarray((self.asked[r] @ self.asked[self.cand].T).todense()))
            yield r, s

    def first(self, only=None, step=400):
        """Yields (seed rows, seeds x candidates scores), for some rows or all."""
        a, k, cfg = self.a, self.k, self.cfg
        ac = a if self.ac is None else self.ac
        own = np.asarray((ac @ k).multiply(ac).sum(1)).ravel()
        only = np.arange(a.shape[0]) if only is None else np.asarray(only)
        lam = cfg.get("shrink", 1.0)
        size_c = (own[self.cand] + lam) ** cfg.get("beta", 0.5)
        # Below 1, many posts that each say a little beat one that says a lot.
        spread = cfg.get("spread", 1)
        left = a[only] if spread == 1 else a[only].power(spread)
        # Posts by candidates is nearly full, over a gigabyte for New York, so
        # it is made for a few hundred candidates at a time.
        out = np.empty((len(only), len(self.cand)), np.float32)
        for i in range(0, len(self.cand), step):
            right = (k @ ac[self.cand[i:i + step]].T).toarray()
            out[:, i:i + step] = left @ (right if spread == 1 else right ** spread)
        for i in range(0, len(only), step):
            yield only[i:i + step], out[i:i + step] ** (1 / spread) / size_c[None]


def pick(name, order, cand_names, same, limit):
    """The best `limit`, without the seed under another spelling and without
    naming one match twice. same: names.pairs of every seed with the candidates."""
    out, taken = [], {name} | same.get(name, set())
    for j in order:
        n = cand_names[j]
        if n in taken:
            continue
        out.append(j)
        taken |= {n} | same.get(n, set())
        if len(out) == limit:
            break
    return out


def answers(city, only=None, limit=WIDE):
    """{seed: [(match, score), ...]} up to `limit` each."""
    keys = city.places.key.to_numpy()
    cn, out = keys[city.cand], {}
    same = same_places(city.sub, keys, cn)
    for rows, s in city.scores(only):
        top = np.argsort(-s, axis=1)[:, :limit * 2]
        for r, order, sr in zip(rows, top, s):
            got = pick(keys[r], [j for j in order if sr[j] > city.cfg.get("least", 0)], cn, same, limit)
            if got:
                out[keys[r]] = [(cn[j], float(sr[j])) for j in got]
    return out


@functools.lru_cache(8)
def _same(sub, keys, cn):
    return names.pairs(list(keys), list(cn))


def same_places(sub, keys, cn):
    return _same(sub, tuple(keys), tuple(cn))


def save(version, sub, ans):
    lab.save_run("questions", version, sub, [
        {"seed": s, "rank": i, "match": m, "score": x, "reasons": [], "evidence": []}
        for s, ms in ans.items() for i, (m, x) in enumerate(ms[:lab.TOP], 1)])


FINAL = "v8"


def finish(sub):
    """The final run for one city: the first ten with the posts and comments that
    carried them, and up to fifty with scores for the method that joins all five.
    A score is only comparable with others of the same seed."""
    import pandas as pd
    from reasons import Reasons
    city = City(sub, VERSIONS[FINAL])
    ans, why, rows = answers(city), Reasons(city), []
    for s, ms in ans.items():
        said = why.explain(s, [m for m, _ in ms[:lab.TOP]])
        rows += [{"seed": s, "rank": i, "match": m, "score": x, "reasons": said[m][0], "evidence": said[m][1]}
                 for i, (m, x) in enumerate(ms[:lab.TOP], 1)]
    lab.save_run("questions", "final", sub, rows)
    wide = [(s, i, m, x) for s, ms in ans.items() for i, (m, x) in enumerate(ms, 1)]
    path = lab.RUNS / "questions" / "final" / "wide" / f"{sub}.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(wide, columns=["seed", "rank", "match", "score"]).to_parquet(path, index=False)
    bare = sum(not r["evidence"] for r in rows)
    print("final", sub, len(ans), "seeds", len(rows), "rows", bare, "without evidence", flush=True)


def main():
    version, subs = sys.argv[1], sys.argv[2:] or lab.CITIES
    for sub in subs:
        if version == "final":
            finish(sub)
            continue
        ans = answers(City(sub, VERSIONS[version]))
        save(version, sub, ans)
        print(version, sub, len(ans), flush=True)


if __name__ == "__main__":
    main()
