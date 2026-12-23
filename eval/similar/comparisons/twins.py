"""One place under two names: "via carotta" and "via carota", "riot" and "riot bbq".

Production joins the spellings it is sure of; what it leaves behind is a small
second place, which then gets suggested for itself, or has no answers while its
better known self has plenty.
"""

from collections import Counter, defaultdict

from rapidfuzz import fuzz

from kinds import alike
from names import GENERIC, squash

#: Words that end a name without telling two places apart.
TAIL = GENERIC | frozenset("shoppe st street ave avenue mexican american cocktail cocktails wine shawarma falafel dumplings dumpling "
                           "burrito burritos seafood omakase oyster oysters brewing brewery taproom company inc llc pop up".split())


def core(key):
    """The part of a name that says which place it is: the words left after
    dropping what sort of place it is from the end, or all of it."""
    words = key.split()
    while len(words) > 1 and words[-1] in TAIL:
        words.pop()
    return " ".join(words)


def related(a, b):
    """How two names could be one place's, or None. Names alone: whether they
    are also one kind of place is the caller's to check."""
    if squash(a) == squash(b):
        return "spacing"
    x, y = core(a), core(b)
    if x == y and x not in TAIL and len(x) >= 4:
        return "same name"
    if min(len(squash(x)), len(squash(y))) >= 7 and x[0] == y[0] and fuzz.ratio(squash(x), squash(y)) >= 90:
        return "misspelling"
    short, long = sorted((x, y), key=len)
    if long.startswith(short + " ") and len(squash(short)) >= 8:
        return "shortened"
    return None


def plain_words(what, places=25):
    """Words this city uses to say what sort of place somewhere is ("mediterranean").
    A name with nothing else in it does not single a place out."""
    n = Counter(w for v in what.values() for w in {w for t in v if not t.startswith("dish ") for w in t.split()})
    return {w for w, c in n.items() if c >= places}


def twins(people, what, floor=0.2):
    """{key: {twin: how}} both ways. people: {key: people} of the places to look
    at. A misspelled name often has one or two mentions, so a silent profile
    does not rule a twin out for the two ways that rest on the letters alone."""
    blocks = defaultdict(set)
    for k in people:
        x = squash(core(k))
        for sig in {x[:4], x[-4:], squash(k)[:4]}:
            blocks[sig].add(k)
    plain, out = plain_words(what) | GENERIC, defaultdict(dict)
    for ks in blocks.values():
        ks = sorted(ks)
        for i, a in enumerate(ks):
            for b in ks[i + 1:]:
                how = related(a, b) if b not in out[a] else None
                if not how or (how in ("same name", "shortened") and set(min(core(a), core(b), key=len).split()) <= plain):
                    continue
                same = alike(what.get(a), what.get(b))
                if how == "spacing" or (same is None and how == "misspelling") or (same or 0) >= floor:
                    out[a][b] = out[b][a] = how
    return {k: v for k, v in out.items() if v}


def known_self(key, people, pairs, times=3):
    """The better known place this one is a second name of, or None. It has to be
    a good deal better known: between two places of a size, neither is a slip."""
    own = people[key]
    best = [(people[t], t) for t in pairs.get(key, ()) if people[t] >= max(10, times * own)]
    return max(best)[1] if best else None
