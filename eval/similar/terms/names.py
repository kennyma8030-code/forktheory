"""Telling when two keys are one restaurant.

A tenth of the first answers were the seed again: a misspelling ("anime" for
"animae"), a short form ("ace" for "ace eat serve") or a branch. The bags of
such a pair agree better than any real match does, so the words alone cannot
tell them apart; the names can. A pair is only asked about when the bags
already agree, which is what lets the rules here be loose.
"""

import re
import unicodedata
from collections import Counter

from rapidfuzz.distance import OSA

# What a name can gain or lose and stay the same place. FOOD words say what is
# sold, so "ace pizza" is not "ace eat serve"; VENUE words say nothing.
VENUE = set("""the a n birrieria of on at in by and y el la le los las il l de del di da bar cafe restaurant restaurante house kitchen
grill room shop place tavern pub inn club lounge hall market company co inc llc cuisine eatery food foods spot express bistro
trattoria osteria ristorante taqueria cantina brasserie hotel original new old city downtown st street ave avenue blvd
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


def shorter(s, most=2):
    """The string with up to one letter gone, two in a long one. Two strings an
    edit or two apart share one of these, which finds them without comparing all."""
    out = {s}
    for _ in range(min(most, 0 if len(s) < 5 else 1 if len(s) < 9 else 2)):
        out |= {v[:i] + v[i + 1:] for v in out for i in range(len(v))}
    return out


class Names:
    """The names of one city, which say how common each word is there."""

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

    def spelled_alike(self, a, b):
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

    def one_name(self, a, b):
        """The same letters, whatever the spaces, marks and plurals."""
        return "".join(self.tok[a]) == "".join(self.tok[b])

    def same(self, a, b):
        """The same place or a branch of it, for a pair whose bags already agree."""
        if self.spelled_alike(a, b):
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
        for x, y in ((a, b), (b, a)):
            if len(self.tok[x]) == 1 and 2 <= len(x) <= 5 and len(self.tok[y]) > 1 and x == "".join(w[0] for w in self.tok[y]):
                return True
        return False

    def likely(self, a, b):
        """Weaker than same(): one name opens the other, but the shared word is
        not rare ("ans", "ans hatmakers"). Good only with bags that agree well."""
        ca, cb = sorted((self.core[a], self.core[b]), key=len)
        return cb[:len(ca)] == ca and self.holds[ca] <= 15 and len("".join(ca)) >= 3 and not set(ca) & FOOD and self._food_agrees(a, b)

    def others(self, keys, cands):
        """{key: the candidates that are the same place}. Only pairs that could
        pass are tested: a word in common, close spelling, or initials."""
        by_word, by_first = {}, {}
        for c in cands:
            for w in set(self.core[c]):
                by_word.setdefault(w, []).append(c)
            t = self.tok[c]
            by_first.setdefault("".join(w[0] for w in t) if len(t) > 1 else c, []).append(c)
        maybe = {k: {c for w in set(self.core[k]) for c in by_word.get(w, [])} for k in keys}
        for k in keys:
            t = self.tok[k]
            maybe[k].update(by_first.get(k, []), by_first.get("".join(w[0] for w in t), []) if len(t) > 1 else [])
        for part in (self.tok, self.core):
            index = {}
            for c in cands:
                for v in shorter("".join(part[c])):
                    index.setdefault(v, []).append(c)
            for k in keys:
                for v in shorter("".join(part[k])):
                    maybe[k].update(index.get(v, []))
        return {k: {c for c in m if c != k and self.same(k, c)} for k, m in maybe.items()}
