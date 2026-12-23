"""Is one name another spelling of the same place?

People who name a place under two spellings do it in the same threads, so
shared fans find misspellings and short forms eagerly, and "Carota" is not a
suggestion for someone reading about Via Carota. Names alone decide, so two
branches with unrelated names still get through, and now and then a different
place is held back. That costs one suggestion among many, a duplicate costs a
slot and some trust.
"""

from collections import Counter, defaultdict

import numpy as np
from rapidfuzz import fuzz, process

# Words that say what kind of place it is or join a name, never which place.
KIND = set("""a and at by co company de del el en in inc il la las le los n of on the to with
 bagel bagels bakery bar barbecue bbq beer bistro brewery brewing burger burgers cafe chicken club coffee
 coffeehouse creamery cuisine deli delicatessen diner dim donut donuts eatery espresso express fish food gelato
 grill house ice cream inn japanese italian indian chinese korean mexican thai vietnamese kitchen lounge market
 noodle noodles patisserie pho pizza pizzeria pub ramen restaurant room sandwich sandwiches seafood shop
 steakhouse sushi taco tacos taproom taqueria tavern tea trattoria wine""".split())


def city_words(keys):
    """How many names in the city use each word."""
    return Counter(w for k in keys for w in set(k.split()))


def digits(name):
    return [c for c in name if c.isdigit()]


def initials(short, long):
    words = long.split()
    return len(short) >= 3 and " " not in short and len(words) == len(short) and short == "".join(w[0] for w in words)


def same_place(a, b, words):
    if a == b or initials(a, b) or initials(b, a):
        return True
    a, b = (" ".join("street" if w == "st" else w for w in n.split()) for n in (a, b))
    x, y = a.replace(" ", ""), b.replace(" ", "")
    near = 100 if x == y else fuzz.ratio(x, y)
    # a number is a name of its own: Pho 777 is not Pho 888
    if min(len(x), len(y)) >= 5 and near >= 88 and digits(a) == digits(b):
        # the difference must not be a whole word: Taste of Peru, Taste of Persia
        odd = set(a.split()) ^ set(b.split())
        if near == 100 or len(x) < 12 or len(odd) < 2 or max(
                (fuzz.ratio(p, q) for p in set(a.split()) - set(b.split()) for q in set(b.split()) - set(a.split())), default=100) >= 70:
            return True
    if min(len(x), len(y)) >= 9 and (x.startswith(y) or y.startswith(x)):
        return True
    small, big = sorted((a.split(), b.split()), key=len)
    if len(small) == len(big) or not set(small) <= set(big):
        return False
    telling = [w for w in small if w not in KIND]
    if not telling:
        return False
    extra = [w for w in big if w not in small]
    if all(w in KIND for w in extra):
        return True
    # "eileens" for "eileens special cheesecake": the short form is the start
    # of the long one, and few other places in the city use the word
    return big[:len(small)] == small and min(words[w] for w in telling) <= 4


def twins(left, right, words):
    """{(a, b)} of the pairs that are one place. Asking same_place about every
    pair of a city's names takes minutes, so only pairs with something in
    common are asked: nearly the same letters, a shared word, or initials."""
    squash = lambda n: "".join("street" if w == "st" else w for w in n.split())  # noqa: E731
    ls, rs = [squash(k) for k in left], [squash(k) for k in right]
    ask = set()
    for lo in range(0, len(left), 2000):
        near = process.cdist(ls[lo:lo + 2000], rs, scorer=fuzz.ratio, score_cutoff=88, dtype=np.uint8, workers=3)
        ask |= {(lo + i, j) for i, j in zip(*map(list, np.nonzero(near)))}
    index = defaultdict(list)
    for j, k in enumerate(right):
        for w in {w for w in k.split() if w not in KIND}:
            index[w].append(j)
        index["#" + "".join(w[0] for w in k.split())].append(j)
        index["#" + k].append(j)
        index["^" + rs[j][:9]].append(j)
    for i, k in enumerate(left):
        marks = {w for w in k.split() if w not in KIND} | {"#" + k, "#" + "".join(w[0] for w in k.split()), "^" + ls[i][:9]}
        ask |= {(i, j) for w in marks for j in index.get(w, ())}
    return {(left[i], right[j]) for i, j in ask if same_place(left[i], right[j], words)}
