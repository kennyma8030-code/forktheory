"""Is one place's name another spelling, or a branch, of the other's?

Reddit writes "via carotta" and "tacos el gordo chula vista". The site already
joins the spellings it is sure of; what is left would put a restaurant at the top
of its own suggestions, so this errs toward calling two names the same.
"""

import functools
import re
import unicodedata

import numpy as np
from rapidfuzz import fuzz, process

# Words that say what or where a place is and not which one it is.
GENERIC = set("""the and a an of at on in la le el los las il de du di by restaurant restaurants ristorante trattoria osteria
cafe caffe coffee bar grill kitchen house shop bakery deli pizza pizzeria tacos taco taqueria sushi ramen bbq barbecue
burger burgers noodle noodles food foods co company market place room dim sum thai chinese mexican italian indian korean
japanese vietnamese pho bistro brasserie tavern pub brewery steakhouse diner donuts bagels bagel ice cream creamery
sandwich sandwiches shoppe grille cantina eatery cuisine express original new old east west north south upper lower side
village heights park downtown uptown midtown city street st ave avenue nyc ny york manhattan brooklyn queens bronx
flushing chinatown williamsburg bushwick greenpoint astoria chelsea soho tribeca harlem la los angeles hollywood pasadena
sgv chicago loop toronto scarborough markham yonge denver aurora boulder rino austin domain lamar san diego convoy
no number 1 2 3 4 5 i ii""".split())


@functools.lru_cache(None)
def words(name):
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower() or name.lower()
    return re.findall(r"[^\W_]+", s.replace("'", "").replace("&", " and "))


@functools.lru_cache(None)
def core(name):
    """The words that tell this place from others; all of them when none do."""
    w = words(name)
    return [x for x in w if x not in GENERIC] or w


def same(a, b):
    ca, cb = core(a), core(b)
    ja, jb = "".join(ca), "".join(cb)
    if not ja or not jb:
        return False
    if ja == jb:
        # "thai" and "thai cafe" have nothing but generic words to share.
        return not set(ca) <= GENERIC or "".join(words(a)) == "".join(words(b))
    short, long_ = sorted((ca, cb), key=len)
    if len("".join(short)) >= 4 and long_[:len(short)] == short and not set(short) <= GENERIC:
        return True
    # "ccg" for Cherry Creek Grill, "brig" for Brigantine.
    one, all_ = sorted((words(a), words(b)), key=len)
    if len(one) == 1 and one[0] not in GENERIC:
        if len(all_) >= 3 and one[0] == "".join(x[0] for x in all_):
            return True
        if len(all_) == 1 and 4 <= len(one[0]) < len(all_[0]) and all_[0].startswith(one[0]) and len(all_[0]) - len(one[0]) >= 4:
            return True
    if set(ca + cb) <= GENERIC:
        # "los tacos" and "los tacos no 1": two shared words will do.
        return len(short) >= 2 and long_[:len(short)] == short
    return min(len(ja), len(jb)) >= 5 and max(fuzz.ratio(ja, jb), fuzz.ratio("".join(words(a)), "".join(words(b)))) >= 86


def pairs(left, right):
    """{name in left: set of names in right that are the same place}. `same` on
    every pair of a city would take minutes, so the two ways it can say yes, a
    shared start and a close spelling, are each looked up first."""
    out = {}
    starts = {}
    for n in right:
        c = core(n)
        for i in range(1, len(c) + 1):
            starts.setdefault("".join(c[:i]), set()).add(n)
    whole = {}
    for n in right:
        whole.setdefault("".join(core(n)), set()).add(n)
    for n in left:
        c = core(n)
        near = set(starts.get("".join(c), ()))
        for i in range(1, len(c) + 1):
            near |= whole.get("".join(c[:i]), set())
        out[n] = {m for m in near if m != n and same(n, m)}
    short = {}
    for n in set(left) | set(right):
        w = words(n)
        if len(w) >= 3:
            short.setdefault("".join(x[0] for x in w), set()).add(n)
        elif len(w) == 1 and len(w[0]) >= 8:
            for i in range(4, len(w[0]) - 3):
                short.setdefault(w[0][:i], set()).add(n)
    here, there = set(left), set(right)
    for n in here | there:
        w = words(n)
        for m in short.get(w[0], ()) if len(w) == 1 else ():
            if n != m and same(n, m):
                if n in here and m in there:
                    out[n].add(m)
                if m in here and n in there:
                    out[m].add(n)
    for form in (core, words):
        a, b = ["".join(form(n)) for n in left], ["".join(form(n)) for n in right]
        for i in range(0, len(a), 1000):
            hit = process.cdist(a[i:i + 1000], b, scorer=fuzz.ratio, score_cutoff=86, dtype=np.uint8, workers=3)
            for r, k in zip(*np.nonzero(hit)):
                n, m = left[i + r], right[k]
                if n != m and same(n, m):
                    out[n].add(m)
    return out
