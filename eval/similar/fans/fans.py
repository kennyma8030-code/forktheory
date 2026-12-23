"""Similar restaurants from shared fans: two places are alike when the same
people praise both, anywhere in their history.

Every version tried is kept in VERSIONS and stays runnable, because each round
scores the earlier versions again on the newer seeds.

    python fans.py v1 [v2 ...]      answers for every seed in every city
"""

import json
import os
for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "3")

import re
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
import scipy.sparse as sp
from sklearn.utils.extmath import randomized_svd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import lab  # noqa: E402
import names  # noqa: E402

WIDE = 50

BASE = {
    "who": "positive",    # whose mention counts: positive, or named (anyone who
                          # named the place and did not speak against it)
    "breadth": None,      # how a person's vote shrinks with the places they praise
    "norm": "cosine",     # correction for both places being popular
    "shrink": 5,          # shared people at which half the strength is kept
    "min_shared": 2,      # fewer shared people than this is no evidence
    "occasion": 0,        # what praise of both in one thread adds, per person
    "history": 1,         # what praise of both at any time adds, per person
    "alone": True,        # whether that history is evidence with no shared thread
    "neighbours": 0,      # weight of support from the seed's other matches
    "reach": 0,           # share of that support given to places nobody listed with the seed
    "size": 0.5,          # how far a place's own popularity is divided out
    "factors": 0,         # weight of closeness on 256 learned directions
    "asks": 1,            # what a thread counts when its title asks for anywhere good
    "focus": 1,           # what a thread counts when its title names no kind of
                          # place that the places named there turn out to be
    "fit": False,         # ask that of the two places, not of everything in the thread
    "names": False,       # hold back other spellings of the seed, and of each other
}
VERSIONS = {
    "v1": {},
    "v2": {"breadth": "sqrt"},
    # Somebody answering one post names places for one reason. A single such
    # person is enough evidence, where two strangers' whole histories were not.
    "v3": {"breadth": "sqrt", "occasion": 1, "history": 0.3, "shrink": 1},
    # One list names a pizza place, a ramen place and four pho places. The pho
    # places are also listed with each other, so they back each other up. v4
    # only reorders the places listed with the seed, v5 may go one step past them.
    "v4": {"breadth": "sqrt", "occasion": 1, "history": 0.3, "shrink": 1, "neighbours": 1},
    "v5": {"breadth": "sqrt", "occasion": 1, "history": 0.3, "shrink": 1, "neighbours": 1, "reach": 0.5},
    # Of the labelled pairs that only shared people's histories, one in twenty
    # was a good match. From here on, history can add to a pair but not make it.
    "v6": {"breadth": "sqrt", "occasion": 1, "history": 0.3, "shrink": 1, "neighbours": 1, "reach": 0.5, "alone": False},
    # Naming two places in one thread says as much about what they are as
    # praising them does, and thin places have few praises to spare.
    "v7": {"breadth": "sqrt", "occasion": 1, "history": 0.3, "shrink": 1, "neighbours": 1, "reach": 0.5, "alone": False, "who": "named"},
    "v8": {"breadth": "sqrt", "occasion": 1, "history": 0.3, "shrink": 1, "neighbours": 1, "reach": 0.5, "alone": False, "who": "named",
           "names": True},
    # History turned out to add nothing once a shared thread is required, so it
    # goes. Backing counts double, and size is divided out a little less.
    "v9": {"breadth": "sqrt", "occasion": 1, "history": 0, "shrink": 1, "neighbours": 2, "reach": 0.5, "alone": False, "who": "named",
           "names": True, "size": 0.4},
    # Compress who is named with whom into a few hundred directions, so two
    # places can be close through many weak links and not only through one.
    "v10": {"breadth": "sqrt", "occasion": 1, "history": 0, "shrink": 1, "neighbours": 2, "reach": 0.5, "alone": False, "who": "named",
            "names": True, "size": 0.4, "factors": 0.5},
    # "What should I eat this weekend" collects whatever is good or nearby.
    "v11": {"breadth": "sqrt", "occasion": 1, "history": 0, "shrink": 1, "neighbours": 2, "reach": 0.5, "alone": False, "who": "named",
            "names": True, "size": 0.4, "factors": 0.5, "asks": 0.5},
    # The same thought without a list of phrases: "best ramen" is about the ramen
    # shops named under it, "what should I eat on Friday" is about nothing.
    "v12": {"breadth": "sqrt", "occasion": 1, "history": 0, "shrink": 1, "neighbours": 2, "reach": 0.5, "alone": False, "who": "named",
            "names": True, "size": 0.4, "factors": 0.5, "focus": 0.2},
    "v13": {"breadth": "sqrt", "occasion": 1, "history": 0, "shrink": 1, "neighbours": 2, "reach": 0.5, "alone": False, "who": "named",
            "names": True, "size": 0.4, "factors": 0.5, "focus": 0.2, "asks": 0.5},
    # One off-topic name in "best sandwiches" should not count as a sandwich shop.
    "v14": {"breadth": "sqrt", "occasion": 1, "history": 0, "shrink": 1, "neighbours": 2, "reach": 0.5, "alone": False, "who": "named",
            "names": True, "size": 0.4, "factors": 0.5, "focus": 0.2, "fit": True},
    # v12 with its constants set again, now that the threads are cleaner.
    "v15": {"breadth": None, "occasion": 1, "history": 0, "shrink": 0.5, "neighbours": 2, "reach": 0.5, "alone": False, "who": "named",
            "names": True, "size": 0.3, "factors": 0.5, "focus": 0.2},
}


def config(version):
    return {**BASE, **VERSIONS[version]}


def fans(m, who="positive"):
    """The mentions that make someone a fan."""
    ok = ~m.is_negated.astype(bool)
    level = m.overall_level.fillna(0)
    ok &= ~m.avoid.fillna(False).astype(bool)
    if who == "positive":
        ok &= (m.opinion == "endorse") | ((m.opinion == "stated") & (level > 0))
    elif who == "named":
        ok &= level >= 0
    else:
        raise ValueError(who)
    return m[ok]


def breadth_weight(n, how):
    """What one person's vote is worth when they praise n places. Someone who
    praises two hundred places says little about any pair of them."""
    n = np.asarray(n, dtype=float)
    if how is None:
        return np.ones_like(n)
    if how == "log":
        return 1 / np.log2(1 + np.maximum(n, 2))
    if how == "sqrt":
        return 1 / np.sqrt(np.maximum(n, 1))
    if how == "inverse":
        return 1 / np.maximum(n, 1)
    raise ValueError(how)


def matrix(rows, cols, shape, data=None):
    """0/1 sparse matrix (or weighted), repeats counted once."""
    x = sp.csr_matrix((np.ones(len(rows)), (rows, cols)), shape=shape)
    x.data[:] = 1
    if data is not None:
        x = sp.diags(data) @ x
    return x.tocsr()


def load(sub, who="positive"):
    m = lab.load("mentions", sub, ["key", "person", "comment_id", "thread_id", "is_negated", "opinion", "overall_level", "avoid"])
    m = fans(m, who)[["key", "person", "comment_id", "thread_id"]].drop_duplicates()
    m["p"] = pd.factorize(m.person)[0]
    m["k"], keys = pd.factorize(m.key)
    return m, np.array(keys, dtype=object)


def occasions(m):
    """Every pair of places one person praised in one thread: person, a, b
    (a < b), how many places that person praised there, and the thread."""
    q = m[["p", "thread_id", "k"]].drop_duplicates()
    g = q.groupby(["p", "thread_id"], sort=False).ngroup().values
    o = np.lexsort((q.k.values, g))
    g, k, p, t = g[o], q.k.values[o], q.p.values[o], q.thread_id.values[o]
    start = np.r_[0, np.flatnonzero(np.diff(g)) + 1]
    size = np.diff(np.r_[start, len(g)])
    out = []
    for n in np.unique(size[size > 1]):
        at = start[size == n]
        block = k[at[:, None] + np.arange(n)]
        i, j = np.triu_indices(n, 1)
        out.append((np.repeat(p[at], len(i)), block[:, i].ravel(), block[:, j].ravel(), np.full(len(at) * len(i), n), np.repeat(t[at], len(i))))
    return pd.DataFrame({c: np.concatenate([x[z] for x in out]) if out else np.array([], int) for z, c in enumerate(["p", "a", "b", "n", "thread"])})


def _look(fit, thread, k):
    """fit at each (thread, place), by one integer key, since looking up
    millions of pairs in a two-level index takes minutes."""
    codes = pd.Index(fit.index.get_level_values(0).unique())
    wide = int(fit.index.get_level_values(1).max()) + 1
    at = pd.Series(fit.values, index=codes.get_indexer(fit.index.get_level_values(0)).astype(np.int64) * wide + fit.index.get_level_values(1).values)
    return at.reindex(codes.get_indexer(thread).astype(np.int64) * wide + k.values).fillna(0).values


# Titles that ask for anywhere good or anywhere near, and not for a kind of place.
ANYWHERE = re.compile(
    r"visit|first time|must.?(try|eat|have|go)|\bdays?\b|\bnights?\b|weekend|\btrip\b|travel|tourist|itinerary|coming to|in town|"
    r"moving|moved|near|around|neighbou?rhood|\bbucket|\btop \d|favou?rite (restaurant|spot|place)|"
    r"best (restaurant|spot|place|food)s?\b(?! for)|recommend|\brecs?\b|suggest|anniversary|birthday|\bdate\b|special occasion|honeymoon", re.I)


def singular(text):
    """The words of a phrase, with a plain plural s taken off."""
    return {w[:-1] if w.endswith("s") and len(w) > 3 else w for w in re.findall(r"[a-zà-ÿ]{3,}", text.lower())}


def focus(titles, said, named, prior=20, own=4):
    """How far each thread's title names what its places are, 0 to 1.

    titles is thread to title, said is {(place, word)} for the words people use
    of a place, named is one row a thread and place. For each word of a title,
    the share of the places named under it that are called that word, leaning
    on the same share over every thread with the word when the thread is small.
    The best word decides: "ramen" scores near one, "weekend" near nothing.

    Also the same for each place in the thread, counting only the words that
    are said of it. A place few words are said of gets the thread's number."""
    words = pd.DataFrame([(t, w) for t, x in titles.items() for w in singular(x)], columns=["thread_id", "w"])
    words = words[words.w.isin({w for _, w in said})]
    j = words.merge(named, on="thread_id")
    j["hit"] = [kw in said for kw in zip(j.k, j.w)]
    word = j.groupby("w").hit.agg(["sum", "size"])
    usual = word["sum"] / (word["size"] + prior)
    t = j.groupby(["thread_id", "w"]).hit.agg(["sum", "size"]).reset_index()
    t["rate"] = (t["sum"] + own * t.w.map(usual)) / (t["size"] + own)
    thread = t.groupby("thread_id").rate.max()
    j = j.merge(t[["thread_id", "w", "rate"]], on=["thread_id", "w"])
    own_fit = (j.hit * j.rate).groupby([j.thread_id, j.k]).max()
    fit = pd.Series(own_fit.reindex(pd.MultiIndex.from_frame(named[["thread_id", "k"]])).fillna(0).values,
                    index=pd.MultiIndex.from_frame(named[["thread_id", "k"]]))
    known = Counter(k for k, _ in said)
    unknown = np.array([known[k] < 3 for k in named.k])
    whole = named.thread_id.map(thread).fillna(0).values
    fit[:] = np.where(unknown, np.maximum(fit.values, whole), fit.values)
    return thread, fit


def said_of(sub, where, size):
    """{(place, word)}: what at least one in twenty of the people who named a
    place call it, or say they ate there."""
    m = lab.load("mentions", sub, ["key", "person", "descriptors", "dishes"])
    people = {}
    for key, person, a, b in zip(m.key, m.person, m.descriptors, m.dishes):
        if key not in where or (a == "[]" and b == "[]"):
            continue
        for w in set().union(*(singular(x) for x in json.loads(a) + json.loads(b) if isinstance(x, str)), set()):
            people.setdefault((where[key], w), set()).add(person)
    return {(k, w) for (k, w), p in people.items() if len(p) >= size[k] / 20}


def occasion_matrix(m, places, worth=None, fit=None):
    """Place x place: people who praised both in one thread. A list of forty
    favourites says less about any two of them than a list of three, and a
    person counts once however often they repeat the list. worth, when given,
    says what each thread counts; fit says it for each place in a thread, and
    the worse of the two places decides."""
    q = occasions(m)
    q["w"] = 1 / np.log2(q.n)
    if worth is not None:
        q["w"] *= q.thread.map(worth).values
    if fit is not None:
        q["w"] *= np.minimum(*(_look(fit, q.thread, q[c]) for c in "ab"))
    q = q.groupby(["p", "a", "b"], sort=False).w.max().reset_index()
    a, b, w = q.a.values, q.b.values, q.w.values
    return sp.csr_matrix((np.r_[w, w], (np.r_[a, b], np.r_[b, a])), shape=(places, places))


def strength(c, row, col, shrink, size=0.5):
    """Shared praise over the geometric mean of what each place has to share,
    pulled toward zero when there is little of it."""
    c = c.tocoo()
    v = c.data / (row[c.row] * col[c.col]) ** size * c.data / (c.data + shrink)
    return sp.csr_matrix((v, (c.row, c.col)), shape=c.shape)


def scale(x):
    """Each seed's best match becomes 1, so two kinds of evidence can be added."""
    top = x.max(1).toarray().ravel()
    return (sp.diags(1 / np.where(top > 0, top, 1)) @ x).tocsr(), top


def learned(m, si, ci, directions=256, top=50):
    """Seed x candidate cosine after compressing the place x place links into
    a few hundred directions, the nearest `top` for each seed."""
    use = np.unique(np.r_[si, ci])
    u, s, _ = randomized_svd(m[use][:, use], directions, n_iter=4, random_state=0)
    e = (u * s).astype(np.float32)
    e /= np.maximum(np.linalg.norm(e, axis=1, keepdims=True), 1e-9)
    left, right = e[np.searchsorted(use, si)], e[np.searchsorted(use, ci)].T
    row, col, val = [], [], []
    for lo in range(0, len(si), 1000):
        x = left[lo:lo + 1000] @ right
        j = np.argpartition(-x, top, axis=1)[:, :top]
        i = np.repeat(np.arange(len(x)), top)
        row.append(i + lo), col.append(j.ravel()), val.append(np.maximum(x[i, j.ravel()], 0))
    return sp.csr_matrix((np.concatenate(val), (np.concatenate(row), np.concatenate(col))), shape=(len(si), len(ci)))


def thread_worth(sub, m, where, people, cfg):
    """What each thread counts (None for one apiece), and, when asked for, what
    it counts for each place named there."""
    if cfg["asks"] == 1 and cfg["focus"] == 1:
        return None, None
    t = lab.load("threads", sub, ["thread_id", "title"]).set_index("thread_id").title.reindex(m.thread_id.unique()).fillna("")
    worth = pd.Series([cfg["asks"] if ANYWHERE.search(x) else 1.0 for x in t], index=t.index)
    if cfg["focus"] == 1:
        return worth, None
    full = lambda x: cfg["focus"] + (1 - cfg["focus"]) * np.minimum(1, x / 0.6)  # noqa: E731
    f, fit = focus(t, said_of(sub, where, people), m[["thread_id", "k"]].drop_duplicates())
    if cfg["fit"]:
        return worth, full(fit)
    return worth * full(f.reindex(t.index).fillna(0)), None


def scores(sub, cfg):
    """(seed x candidate scores, shared people, seed keys, candidate keys)"""
    m, keys = load(sub, cfg["who"])
    where = {k: i for i, k in enumerate(keys)}
    seed = [k for k in lab.seeds(sub).key if k in where]
    cand = [k for k in lab.candidates(sub).key if k in where]
    si, ci = np.array([where[k] for k in seed]), np.array([where[k] for k in cand])
    X = matrix(m.p, m.k, (m.p.max() + 1, len(keys)))
    w = breadth_weight(np.asarray(X.sum(1)).ravel(), cfg["breadth"])
    Xc = X.tocsc()
    A, B = Xc[:, si].T.tocsr(), Xc[:, ci].tocsr()
    shared = (A @ B).tocsr()
    size = np.asarray(X.T @ w).ravel()          # how much praise a place has to share
    if cfg["occasion"]:
        worth, fit = thread_worth(sub, m, where, np.asarray(X.sum(0)).ravel(), cfg)
        every = occasion_matrix(m, len(keys), worth, fit)
        same = every[si][:, ci].tocsr()
        c = (cfg["occasion"] * same + cfg["history"] * (A @ (sp.diags(w) @ B))).tocoo()
        s = np.asarray(shared[c.row, c.col]).ravel()
        once = np.asarray(same[c.row, c.col]).ravel() > 0
        v = c.data / (size[si][c.row] * size[ci][c.col]) ** cfg["size"] * c.data / (c.data + cfg["shrink"])
        keep = (s >= cfg["min_shared"]) | once if cfg["alone"] else once
        if cfg["neighbours"]:
            direct = sp.csr_matrix((v[keep], (c.row[keep], c.col[keep])), shape=c.shape)
            # only through places that may be suggested: a name three people
            # used links whatever those three happened to list
            step = strength(every[ci][:, ci].tocsr(), size[ci], size[ci], cfg["shrink"], cfg["size"])
            direct, top = scale(direct)
            near, _ = scale((strength(same, size[si], size[ci], cfg["shrink"], cfg["size"]) @ step).tocsr())
            listed = near.multiply(same > 0)
            total = direct + cfg["neighbours"] * ((1 - cfg["reach"]) * listed + cfg["reach"] * near)
            if cfg["factors"]:
                total = total + cfg["factors"] * learned(strength(every, size, size, cfg["shrink"]), si, ci)
            c = (sp.diags(top) @ total).tocoo()
            s = np.asarray(shared[c.row, c.col]).ravel()
            v, keep = c.data, c.data > 0
    else:
        c = (A @ (sp.diags(w) @ B)).tocoo()
        s = np.asarray(shared[c.row, c.col]).ravel()
        v = c.data / np.sqrt(size[si][c.row] * size[ci][c.col]) * s / (s + cfg["shrink"])
        keep = s >= cfg["min_shared"]
    keep &= si[c.row] != ci[c.col]
    out = pd.DataFrame({"i": c.row[keep], "j": c.col[keep], "score": v[keep], "shared_people": s[keep].astype(int)})
    return out, np.array(seed, object), np.array(cand, object), m


def rank(out, top):
    out = out.sort_values(["i", "score", "shared_people", "j"], ascending=[True, False, False, True])
    out["rank"] = out.groupby("i").cumcount() + 1
    return out[out["rank"] <= top]


def one_name_each(df, sub, top):
    """Drop other spellings of the seed. When two answers are one place, keep
    the higher slot and the spelling more people use."""
    people = lab.load("places", sub, ["key", "people"]).set_index("key").people
    words = names.city_words(people.index[people >= lab.SEED_PEOPLE])
    seeds, cands = sorted(set(df.seed)), sorted(set(df["match"]))
    itself = names.twins(seeds, cands, words)
    twin_of = {}
    for a, b in names.twins(cands, cands, words):
        twin_of.setdefault(a, set()).add(b)
    keep = []
    for seed, g in df.groupby("seed", sort=False):
        rows = []
        for r in g.itertuples(index=False):
            if (seed, r.match) in itself:
                continue
            twin = next((i for i, q in enumerate(rows) if q[1] in twin_of[r.match]), None)
            if twin is None:
                if len(rows) < top:
                    rows.append([seed, r.match, r.score, r.shared_people])
            elif people[r.match] > people[rows[twin][1]]:
                rows[twin][1], rows[twin][3] = r.match, r.shared_people
        keep += [[s, i, m, v, n] for i, (s, m, v, n) in enumerate(rows, 1)]
    return pd.DataFrame(keep, columns=["seed", "rank", "match", "score", "shared_people"])


def answer(sub, version, top=WIDE):
    cfg = config(version)
    out, seed, cand, m = scores(sub, cfg)
    out = rank(out, top + 10 * cfg["names"])
    out["seed"], out["match"] = seed[out.i], cand[out.j]
    out = out[["seed", "rank", "match", "score", "shared_people"]].reset_index(drop=True)
    return (one_name_each(out, sub, top) if cfg["names"] else out), m


def save(sub, version):
    wide, _ = answer(sub, version)
    path = lab.RUNS / "fans" / version / "wide" / f"{sub}.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    wide.to_parquet(path, index=False)
    rows = [{**r, "reasons": [f"{r['shared_people']} people like both"], "evidence": []}
            for r in wide[wide["rank"] <= lab.TOP].to_dict("records")]
    lab.save_run("fans", version, sub, rows)
    return len(wide)


if __name__ == "__main__":
    for version in sys.argv[1:]:
        for sub in lab.CITIES:
            t = time.time()
            print(version, sub, save(sub, version), round(time.time() - t, 1), flush=True)
