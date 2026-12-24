"""When two keys are one restaurant, for similar.py.

What people say of a place under a misspelling, a short form or a branch
matches what they say of the place better than any other restaurant does, so
without this a tenth of the suggestions are the restaurant itself. Words
cannot tell such a pair apart; names can.

Three tests, written separately while the methods were being compared
(eval/similar), each catching pairs the others miss. One of them saying yes is
enough: on labelled pairs a lone yes was right 16 times in 20, a repeat wastes
a slot for certain, and a place wrongly left out is replaced by the next.
They are only ever asked about places that already match, which is what lets
their rules be this loose. They are not good enough to merge places by;
resolve.sql does that.
"""

import re
import unicodedata
from collections import Counter

from rapidfuzz import fuzz
from rapidfuzz.distance import OSA


# --- by spelling, and by the words that name the place ------------------------

# What a name can gain or lose and stay the same place. FOOD words say what is
# sold, so "ace pizza" is not "ace eat serve"; VENUE words say nothing.
VENUE = set("""the a n birrieria of on at in by and y el la le los las il l de del di da bar cafe restaurant restaurante house kitchen
grill room shop place tavern pub inn club lounge hall market company co inc llc cuisine eatery food foods spot express bistro
trattoria osteria ristorante taqueria cantina brasserie hotel original new old city downtown st street ave avenue blvd boulevard
north south east west central square park village location truck stand cart store factory family brothers bros sons nyc ny la
chicago toronto denver austin sd dtla atx""".split())
FOOD = set("""pizza pizzeria bakery sushi coffee tea diner thai chinese japanese korean indian italian mexican greek vietnamese
burger bagel deli bbq barbecue barbeque q taco burrito chicken noodle ramen pho dumpling rice bread cake donut doughnut sandwich
sub ice cream gelato dessert pie cookie seafood fish oyster steak steakhouse wine beer brewing brewery taproom cocktail curry
kebab kabob shawarma falafel gyro banh mi omakase izakaya wing hot dog pasta cheese creamery patisserie chocolate juice poke boba
buffet halal vegan soup salad breakfast brunch biscuit bean roaster cheesesteak hoagie dim sum pot roti jerk
cheesecake birria himalayan szechuan sichuan hunan tandoori pancake lobster roll winery sausage fusion mediterranean hawaiian cajun caribbean jamaican
cuban filipino peruvian ethiopian lebanese turkish persian french spanish german american asian deep dish soul southern smokehouse""".split())


def tokens(name):
    s = unicodedata.normalize("NFKD", name.lower())
    s = "".join(c for c in s if not unicodedata.combining(c)).replace("'", "").replace("’", "")
    return [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in re.findall(r"\w+", s)]


class ByCore:
    """A name less the words that only say what kind of place it is or where."""

    def __init__(self, keys, hints=()):
        self.where = {w for h in hints for w in tokens(h)} - FOOD
        self.tok = {k: tokens(k) for k in keys}
        self.core = {k: self._core(t) for k, t in self.tok.items()}
        self.holds = Counter()
        for c in self.core.values():
            # Every run of words inside a name, so a short form's rarity is a lookup.
            self.holds.update({c[i:j] for i in range(len(c)) for j in range(i + 1, len(c) + 1)})
        self.words = Counter(w for t in self.tok.values() for w in set(t))

    def _core(self, tok):
        core = tuple(w for w in tok if w not in VENUE and w not in FOOD and w not in self.where)
        return core or tuple(tok)

    def _food_agrees(self, a, b):
        """No clash in what is sold: one name's food words are within the other's."""
        fa, fb = set(self.tok[a]) & FOOD, set(self.tok[b]) & FOOD
        return fa <= fb or fb <= fa

    def _spelled_alike(self, a, b):
        """One name typed two ways."""
        ja, jb = "".join(self.tok[a]), "".join(self.tok[b])
        if ja == jb:
            return True
        if re.findall(r"\d+", ja) != re.findall(r"\d+", jb):
            return False
        # Two everyday words a letter apart ("el rey", "el ray") are two names.
        odd = set(self.tok[a]) ^ set(self.tok[b])
        if odd and min(len(ja), len(jb)) < 9 and all(self.words[w] >= 4 for w in odd):
            return False
        if not self._food_agrees(a, b):
            return False
        for x, y in ((self.tok[a], self.tok[b]), (self.core[a], self.core[b])):
            jx, jy = "".join(x), "".join(y)
            n = min(len(jx), len(jy))
            if n < 5 or (x == y and self.tok[a] != self.tok[b]):
                continue        # one core under two names is for same() to weigh
            if OSA.distance(jx, jy) <= 1:
                return True
            # Two slips only when no short word took both: "york" is not "kent".
            if n >= 9 and len(x) == len(y) and OSA.distance(jx, jy) == 2 and all(
                    OSA.distance(v, w) <= (1 if min(len(v), len(w)) < 7 else 2) for v, w in zip(x, y)):
                return True
        return False

    def same(self, a, b):
        if self._spelled_alike(a, b):
            return True
        ca, cb = self.core[a], self.core[b]
        if ca == cb:
            # "saigon cafe" and "pho saigon" share a name half the city uses.
            ta, tb = set(self.tok[a]), set(self.tok[b])
            return self._food_agrees(a, b) and (self.holds[ca] <= 6 or (ta & FOOD == tb & FOOD and (ta <= tb or tb <= ta)))
        short, long_ = (a, b) if len(ca) < len(cb) else (b, a)
        cs, cl = self.core[short], self.core[long_]
        inside = any(cl[i:i + len(cs)] == cs for i in range(len(cl) - len(cs) + 1))
        if inside and set(self.tok[short]) & FOOD <= set(self.tok[long_]) and self.holds[cs] <= 6 and len("".join(cs)) >= 3:
            return True
        for x, y in ((a, b), (b, a)):       # initials
            if len(self.tok[x]) == 1 and 2 <= len(x) <= 5 and len(self.tok[y]) > 1 and x == "".join(w[0] for w in self.tok[y]):
                return True
        return False


# --- by how rare the shared words are, over every city ------------------------

PLAIN = {"house", "restaurant", "cafe", "bar", "grill", "kitchen", "shop", "place", "co", "inc", "the"}
COMMON = 12     # a word in this many names says what a place is and not which


class ByRarity:
    """Reads every city's names, because one city has too few to say whether
    a word is an everyday one."""

    def __init__(self, names):
        self.sets = [frozenset(k.split()) for k in names]
        self.seen = Counter(w for s in self.sets for w in s)
        self._rare = {}

    def _rare_together(self, pair):
        """Two everyday words can still name one place: "easy" and "street" are
        each in many names, together in a couple."""
        if pair not in self._rare:
            self._rare[pair] = sum(pair <= n for n in self.sets) <= 4
        return self._rare[pair]

    @staticmethod
    def _near(w, v):
        return w == v or (w[0] == v[0] and min(len(w), len(v)) >= 5 and fuzz.ratio(w, v) >= 85)

    def same(self, a, b):
        near, seen = self._near, self.seen
        a, b = (re.sub(r"\bk[ae]b[ao]b(s?)\b", r"kebab\1", n) for n in (a, b))
        x, y = a.replace(" ", ""), b.replace(" ", "")
        if x == y or (min(len(x), len(y)) >= 6 and x[0] == y[0] and fuzz.ratio(x, y) >= 88):
            return True
        p, q = sorted((a.split(), b.split()), key=len)
        if not all(any(near(w, v) for v in q) for w in p):
            return False
        # The shorter name is inside the longer. The same place if they share a
        # word that names it, and the rest only says what kind of place it is.
        rest = [v for v in q if not any(near(w, v) for w in p)]
        if any(seen.get(w, 0) < COMMON for w in p):
            return all(seen.get(v, 0) >= COMMON for v in rest)
        if len(p) < 2:
            return False
        return (all(v in PLAIN for v in rest)       # "tasty noodle", "tasty noodle house"
                or all(seen.get(v, 0) >= COMMON for v in rest) and self._rare_together(frozenset(p)))


# --- by how much of the letters agree -----------------------------------------

# Words that say what kind of place it is or join a name, never which place.
KIND = set("""a and at by co company de del el en in inc il la las le los n of on the to with
 bagel bagels bakery bar barbecue bbq beer bistro brewery brewing burger burgers cafe chicken club coffee
 coffeehouse creamery cuisine deli delicatessen diner dim donut donuts eatery espresso express fish food gelato
 grill house ice cream inn japanese italian indian chinese korean mexican thai vietnamese kitchen lounge market
 noodle noodles patisserie pho pizza pizzeria pub ramen restaurant room sandwich sandwiches seafood shop
 steakhouse sushi taco tacos taproom taqueria tavern tea trattoria wine""".split())


def _digits(name):
    return [c for c in name if c.isdigit()]


def _initials(short, long):
    words = long.split()
    return len(short) >= 3 and " " not in short and len(words) == len(short) and short == "".join(w[0] for w in words)


class ByLetters:
    def __init__(self, keys):
        self.words = Counter(w for k in keys for w in set(k.split()))

    def same(self, a, b):
        if a == b or _initials(a, b) or _initials(b, a):
            return True
        x, y = a.replace(" ", ""), b.replace(" ", "")
        near = 100 if x == y else fuzz.ratio(x, y)
        # A number is a name of its own: Pho 777 is not Pho 888.
        if min(len(x), len(y)) >= 5 and near >= 88 and _digits(a) == _digits(b):
            # The difference must not be a whole word: Taste of Peru, Taste of Persia.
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
        if all(w in KIND for w in big if w not in small):
            return True
        # "eileens" for "eileens special cheesecake": the short form is the start
        # of the long one, and few other places in the city use the word.
        return big[:len(small)] == small and min(self.words[w] for w in telling) <= 4


# Words people write short, put in full before any test sees them. Added after
# the methods were compared: none of the three knew that "2nd ave deli" is
# "2nd avenue deli", and Katz's was given both.
SHORT = {"ave": "avenue", "av": "avenue", "blvd": "boulevard", "st": "street"}


def in_full(name):
    return " ".join(SHORT.get(w, w) for w in name.split())


class SamePlace:
    """The three together, for one city.

    keys: the city's names. everywhere: every city's, for ByRarity.
    hints: the neighborhoods its commenters name, which are part of many names
    and never what tells two apart.
    """

    def __init__(self, keys, everywhere, hints=()):
        keys, everywhere = [in_full(k) for k in keys], [in_full(k) for k in everywhere]
        self.core, self.rarity, self.letters = ByCore(keys, hints), ByRarity(everywhere), ByLetters(keys)
        self._known, self._rare = {}, {}

    def respelled(self, a, b):
        """One name typed two ways and nothing looser, for when a yes takes a
        place away for good: Frontera Grill is not the Frontier that closed.
        Short names a letter apart (Dennys, Bennys) are two names."""
        a, b = in_full(a), in_full(b)
        x, y = "".join(self.core.tok[a]), "".join(self.core.tok[b])
        return x == y or (x[:1] == y[:1] and min(len(x), len(y)) >= 8 and self.core._spelled_alike(a, b))

    def by_rarity(self, a, b):
        """The middle test alone, which the first cut of candidates is made with."""
        k = (a, b) if a < b else (b, a)
        if k not in self._rare:
            self._rare[k] = bool(self.rarity.same(*map(in_full, k)))
        return self._rare[k]

    def __call__(self, a, b):
        k = (a, b) if a < b else (b, a)
        if k not in self._known:
            x, y = map(in_full, k)
            self._known[k] = x == y or bool(self.core.same(x, y) or self.by_rarity(*k) or self.letters.same(x, y))
        return self._known[k]
