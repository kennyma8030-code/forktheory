"""Answers seeds with a recipe: text, vectors, cosine, top ten.

    python rank.py r1            answers the development seeds, all cities
    python rank.py r1 --all      answers every seed (buys the vectors it lacks)
"""

import argparse

import facts  # first: it caps the thread counts before numpy loads
import numpy as np
from scipy import sparse

import cards
import devset
import lab
import store
from recipes import RECIPES


def tfidf_scores(sub, seeds, cands):
    c = cards.merged(facts.weigh(facts.counts(sub), len(lab.seeds(sub))))
    keys = {k: i for i, k in enumerate(sorted(c.key.unique()))}
    terms = {t: i for i, t in enumerate(sorted(c.term.unique()))}
    m = sparse.csr_matrix((c.w, (c.key.map(keys), c.term.map(terms))), shape=(len(keys) + 1, len(terms)))
    norm = np.sqrt(np.asarray(m.multiply(m).sum(1)).ravel())
    m = sparse.diags(1 / np.where(norm > 0, norm, 1)) @ m
    blank = len(keys)       # a place nobody described: an all-zero row
    return (m[[keys.get(k, blank) for k in seeds]] @ m[[keys.get(k, blank) for k in cands]].T).toarray()


def vectors(sub, recipe, seeds, cands, note):
    """Unit vectors for seeds and candidates; an all-zero row where there is no text."""
    text = cards.texts(sub, recipe)
    want = sorted(set(seeds) | set(cands))
    has = [k for k in want if text.get(k)]
    v = dict(zip(has, store.get([text[k] for k in has], note)))
    zero = np.zeros(store.embedding.DIMS, np.float32)
    return (np.stack([v.get(k, zero) for k in seeds]), np.stack([v.get(k, zero) for k in cands]))


def scores(sub, name, seeds, cands):
    recipe = RECIPES[name]
    if recipe.get("kind") == "tfidf":
        return tfidf_scores(sub, seeds, cands)
    s, c = vectors(sub, recipe, seeds, cands, f"{name} {sub}")
    return s @ c.T


def top(row, cands, seed, n, floor=1e-6):
    """[(match, score)], best first, never the seed itself."""
    order = np.argsort(-row, kind="stable")[:n + 1]
    return [(cands[i], float(row[i])) for i in order if cands[i] != seed and row[i] > floor][:n]


def run(name, seedset):
    for sub, seeds in seedset.items():
        cands = list(lab.candidates(sub).key)
        s = scores(sub, name, seeds, cands)
        rows = [{"seed": seed, "rank": r, "match": m, "score": v, "reasons": [], "evidence": []}
                for i, seed in enumerate(seeds) for r, (m, v) in enumerate(top(s[i], cands, seed, lab.TOP), 1)]
        lab.save_run("profile", name, sub, rows)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("names", nargs="+")
    a = ap.parse_args()
    for n in a.names:
        run(n, devset.seedset())
        print("answered", n, flush=True)
