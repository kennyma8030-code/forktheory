"""Answers seeds with a recipe: text, vectors, cosine, top ten.

    python rank.py r1            answers the development seeds, all cities
    python rank.py r1 --fresh    answers the fresh check instead, saved as "fresh r1"

final.py answers every seed.
"""

import argparse

import facts  # first: it caps the thread counts before numpy loads
import numpy as np
from scipy import sparse

import cards
import devset
import lab
import names
import store
from recipes import RECIPES


def tfidf_scores(sub, recipe, seeds, cands):
    c = weighed(sub, recipe)
    keys = {k: i for i, k in enumerate(sorted(c.key.unique()))}
    terms = {t: i for i, t in enumerate(sorted(c.term.unique()))}
    m = sparse.csr_matrix((c.w, (c.key.map(keys), c.term.map(terms))), shape=(len(keys) + 1, len(terms)))
    norm = np.sqrt(np.asarray(m.multiply(m).sum(1)).ravel())
    m = sparse.diags(1 / np.where(norm > 0, norm, 1)) @ m
    blank = len(keys)       # a place nobody described: an all-zero row
    return (m[[keys.get(k, blank) for k in seeds]] @ m[[keys.get(k, blank) for k in cands]].T).toarray()


def vectors(sub, recipe, seeds, cands, note):
    """Unit vectors for seeds and candidates; an all-zero row where there is no text."""
    want = sorted(set(seeds) | set(cands))
    zero = np.zeros(store.embedding.DIMS, np.float32)
    text = cards.texts(sub, recipe, want)
    has = [k for k in want if text.get(k)]
    v = dict(zip(has, store.get([text[k] for k in has], note)))
    if recipe.get("ask"):   # the seed put as a question, the candidates as documents
        asks = [k for k in seeds if text.get(k)]
        q = dict(zip(asks, store.get([recipe["ask"] + text[k] for k in asks], note)))
        return (np.stack([q.get(k, zero) for k in seeds]), np.stack([v.get(k, zero) for k in cands]))
    return (np.stack([v.get(k, zero) for k in seeds]), np.stack([v.get(k, zero) for k in cands]))


_held = {"sub": None}      # one city's term vectors at a time, so trying ten recipes reads them once


def held(sub, terms, note):
    if _held["sub"] != sub:
        _held.update(sub=sub, at={}, v=np.empty((0, store.embedding.DIMS), np.float32))
    new = [t for t in terms if t not in _held["at"]]
    if new:
        _held["at"].update({t: len(_held["at"]) + i for i, t in enumerate(new)})
        _held["v"] = np.concatenate([_held["v"], store.get(new, note)])
    return _held["v"][[_held["at"][t] for t in terms]]


def term_vectors(sub, terms, note, drop=0):
    """Each term's own vector, less what all terms share (their mean, and their
    `drop` strongest directions), so that unrelated words score near zero."""
    t = held(sub, terms, note)
    t -= t.mean(0)
    if drop:
        axes = np.linalg.eigh(t.T @ t)[1][:, ::-1][:, :drop]
        t -= (t @ axes) @ axes.T
    t /= np.linalg.norm(t, axis=1, keepdims=True)
    return t


def weighed(sub, recipe):
    return cards.weighed(sub, recipe.get("tf", "log"), recipe.get("idf", 1.0), recipe.get("formats", False),
                         recipe.get("dish", 1.0))


def bags(sub, recipe, keys, note):
    """({key: (indexes into the vectors, weights)}, the vectors, the terms they
    belong to) for the n strongest terms of each place."""
    c = weighed(sub, recipe)
    c = c[c.key.isin(set(keys)) & ~c.term.isin(cards.STATUS) & (c.w > 0)].groupby("key", sort=False).head(recipe["n"])
    terms = sorted(c.term.unique())
    at = {x: i for i, x in enumerate(terms)}
    return ({k: (np.array([at[x] for x in g.term]), g.w.to_numpy(np.float32)) for k, g in c.groupby("key", sort=False)},
            term_vectors(sub, terms, note, recipe.get("drop", 0)), terms)


def average_scores(sub, recipe, seeds, cands, note):
    """Each place as the weighted mean of its terms' own vectors, instead of one
    vector for a text that lists them: the weights then count."""
    bag, t, _ = bags(sub, recipe, [*seeds, *cands], note)

    def mean(keys):
        out = np.zeros((len(keys), t.shape[1]), np.float32)
        for i, k in enumerate(keys):
            if k in bag:
                ix, w = bag[k]
                v = w @ t[ix]
                out[i] = v / np.linalg.norm(v)
        return out
    s, c = mean(seeds), mean(cands)
    if recipe.get("center"):
        s, c = spread(s, c, recipe.get("shed", 0))
    return s @ c.T


def soft_scores(sub, recipe, seeds, cands, note, made=None):
    """Term overlap in which two words may match without being equal: every seed
    term against every candidate term, both weights, times (their cosine) ^ power.
    A high power lets only near-synonyms count and in the limit is plain
    overlap; a power of one is the average above."""
    bag, t = made or bags(sub, recipe, [*seeds, *cands], note)[:2]
    p = recipe["power"]

    def kernel(a, other):
        return np.clip(t[a] @ other.T, 0, 1) ** p
    full = [i for i, k in enumerate(cands) if k in bag]
    flat = np.concatenate([bag[cands[i]][0] for i in full])
    weight = np.concatenate([bag[cands[i]][1] for i in full])
    start = np.cumsum([0] + [len(bag[cands[i]][0]) for i in full])[:-1]

    def size(k):
        ix, w = bag[k]
        return np.sqrt(w @ kernel(ix, t[ix]) @ w)
    sizes = np.array([size(cands[i]) for i in full])
    if recipe.get("doubt"):
        # A place known by one word matches anything with that word perfectly. This
        # adds the same unknown to every candidate's length, which only the short feel.
        sizes = np.sqrt(sizes ** 2 + (recipe["doubt"] * np.median(sizes)) ** 2)
    uniq, back = np.unique(flat, return_inverse=True)
    words = t[uniq]     # copied out once; doing it for every seed was most of the time
    out = np.zeros((len(seeds), len(cands)), np.float32)
    cover, total = recipe.get("cover", 0), np.add.reduceat(weight, start)
    for r, k in enumerate(seeds):
        if k in bag:
            ix, w = bag[k]
            near = kernel(ix, words)
            got = np.add.reduceat((w @ near)[back] * weight, start) / (sizes * size(k))
            if cover:
                # How much of each place finds its nearest word in the other. A lot
                # of "bakery" cannot stand in for the missing "georgian" here.
                there = w @ np.maximum.reduceat(near[:, back], start, axis=1) / w.sum()
                here = np.add.reduceat(near.max(0)[back] * weight, start) / total
                got = (1 - cover) * got + cover * np.sqrt(there * here)
            out[r, full] = got
    return out


def blend(own, text, share):
    """The text only reorders places that share something to begin with. Works in
    text's own memory: for all of New York each array here is a quarter gigabyte."""
    text *= share
    text += own
    text[own <= 0] = 0
    return text


def scores(sub, name, seeds, cands):
    recipe = RECIPES[name]
    if recipe.get("text"):      # so much of a written profile's cosine on top
        other, share = recipe["text"]
        return blend(soft_scores(sub, recipe, seeds, cands, f"{name} {sub}"), scores(sub, other, seeds, cands), share)
    if recipe.get("kind") == "tfidf":
        return tfidf_scores(sub, recipe, seeds, cands)
    if recipe.get("kind") in ("average", "soft"):
        return (average_scores if recipe["kind"] == "average" else soft_scores)(sub, recipe, seeds, cands, f"{name} {sub}")
    s, c = vectors(sub, recipe, seeds, cands, f"{name} {sub}")
    if recipe.get("center") or recipe.get("drop"):
        s, c = spread(s, c, recipe.get("drop", 0))
    return s @ c.T


def spread(s, c, drop=0):
    """Take away what every profile in the city shares: the candidates' mean, and
    their `drop` strongest common directions. Short texts in one format sit close
    together, and the format is most of what they share."""
    full = c[np.any(c, 1)]
    mean = full.mean(0)
    axes = np.linalg.svd(full - mean, full_matrices=False)[2][:drop] if drop else None

    def move(x):
        y = x - mean
        if drop:
            y = y - (y @ axes.T) @ axes
        n = np.linalg.norm(y, axis=1, keepdims=True)
        return np.where(np.any(x, 1, keepdims=True), y / np.where(n > 0, n, 1), 0).astype(np.float32)
    return move(s), move(c)


def top(row, cands, seed, n, floor=1e-6, once=False):
    """[(match, score)], best first, never the seed itself. once: not under
    another spelling either, and no place twice in one list."""
    out = []
    for i in np.argsort(-row, kind="stable"):
        if len(out) == n or row[i] <= floor:
            break
        m = cands[i]
        if m == seed or (once and any(names.same_place(m, k) for k in (seed, *(k for k, _ in out)))):
            continue
        out.append((m, float(row[i])))
    return out


def run(name, seedset, saved_as=None):
    recipe = RECIPES[name]
    for sub, seeds in seedset.items():
        cands = list(lab.candidates(sub).key)
        s = scores(sub, name, seeds, cands)
        rows = [{"seed": seed, "rank": r, "match": m, "score": v, "reasons": [], "evidence": []}
                for i, seed in enumerate(seeds)
                for r, (m, v) in enumerate(top(s[i], cands, seed, lab.TOP, recipe.get("floor_score", 1e-6),
                                               recipe.get("once", False)), 1)]
        lab.save_run("profile", saved_as or name, sub, rows)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("names", nargs="+")
    ap.add_argument("--fresh", action="store_true")
    a = ap.parse_args()
    for n in a.names:
        run(n, devset.seedset(["fresh"] if a.fresh else None), f"fresh {n}" if a.fresh else None)
        print("answered", n, flush=True)
