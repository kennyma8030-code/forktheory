"""Tells when two names are one place, so a seed is not answered with itself.

The snapshot still holds the same restaurant under several keys: a misspelling
("juene et jolie"), a word more or less ("tasty noodle", "tasty noodle house"),
a run-together name ("makfam", "mak fam"). What was said about such a pair is
nearly identical, so they are the first thing any method suggests.
"""

import collections
import functools
import re

from rapidfuzz import fuzz

import facts

PLAIN = {"house", "restaurant", "cafe", "bar", "grill", "kitchen", "shop", "place", "co", "inc", "the"}
COMMON = 12     # a word in this many names, over all cities, says what a place is and not which


@functools.lru_cache(maxsize=1)
def name_words():
    """In how many places' names each word appears, over the seven cities."""
    c = collections.Counter()
    for sub in facts.lab.CITIES:
        for k in facts.lab.seeds(sub).key:
            c.update(set(k.split()))
    return c


@functools.lru_cache(maxsize=None)
def rare_together(pair):
    """Two everyday words can still name one place: "easy" and "street" are each
    in many names, together in a couple."""
    return sum(pair <= n for n in _name_sets()) <= 4


@functools.lru_cache(maxsize=1)
def _name_sets():
    return [frozenset(k.split()) for sub in facts.lab.CITIES for k in facts.lab.seeds(sub).key]


def _near(w, v):
    return w == v or (w[0] == v[0] and min(len(w), len(v)) >= 5 and fuzz.ratio(w, v) >= 85)


def same_place(a, b, seen=None):
    """Wrongly calling two places one costs a seed a single suggestion, so this
    leans that way: "murrays" is taken for both "murrays bagels" and "murrays
    cheese", which are kept apart from each other."""
    seen = name_words() if seen is None else seen
    a, b = (re.sub(r"\bk[ae]b[ao]b(s?)\b", r"kebab\1", n) for n in (a, b))
    x, y = a.replace(" ", ""), b.replace(" ", "")
    if x == y or (min(len(x), len(y)) >= 6 and x[0] == y[0] and fuzz.ratio(x, y) >= 88):
        return True
    p, q = sorted((a.split(), b.split()), key=len)
    if not all(any(_near(w, v) for v in q) for w in p):
        return False
    # The shorter name is inside the longer. The same place if they share a
    # word that names it, and the rest only says what kind of place it is.
    rest = [v for v in q if not any(_near(w, v) for w in p)]
    if any(seen.get(w, 0) < COMMON for w in p):
        return all(seen.get(v, 0) >= COMMON for v in rest)
    if len(p) < 2:
        return False
    return (all(v in PLAIN for v in rest)       # "tasty noodle", "tasty noodle house"
            or all(seen.get(v, 0) >= COMMON for v in rest) and rare_together(frozenset(p)))
