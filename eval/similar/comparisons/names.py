"""Turning a name a commenter typed into the place key the board uses.

`better_than` holds names as typed, so an edge is only as good as this step: a
wrong name is a wrong edge. The order is from the surest evidence to the least,
and the last steps refuse rather than guess, because a name nobody can place
costs one edge and a name put on the wrong place costs a wrong suggestion.
"""

import json
import re
import unicodedata

from rapidfuzz import fuzz, process

import lab

_PUNCT = re.compile(r"[^a-z0-9]+")


def normalize(raw):
    """extract.latin_key, copied because importing extract needs the pipeline's
    environment. Names in other scripts key to '' here and stay unresolved;
    test_comparisons checks the copy against the snapshot's own typed keys."""
    s = (raw or "").lower().replace("'", "").replace("’", "")
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = " ".join(w for w in _PUNCT.sub(" ", s).split() if w != "and")
    if s.startswith("the "):
        s = s[4:]
    for suffix in (" restaurant", " nyc"):
        if s.endswith(suffix):
            s = s[:-len(suffix)]
    return s.strip()


#: Words that say what a place is and not which one: a match resting on these
#: alone ("pizza place", "ramen shop") is no match.
GENERIC = frozenset("""pizza pizzeria ramen sushi bbq barbecue bar grill cafe coffee bakery bagel bagels burger burgers
deli diner house kitchen shop spot place co company food foods noodle noodles steakhouse steak restaurant tacos taco
taqueria thai chinese korean japanese italian mexican indian the of in on at st street ave avenue new york city chicago
los angeles la downtown original old little one ones place places market room hot dog dogs chicken wings
sandwich sandwiches donuts donut ice cream tavern pub bistro brasserie trattoria osteria north south east west side
village brooklyn queens manhattan""".split())


def squash(k):
    return k.replace(" ", "")


class Resolver:
    """Resolves names for one city. `people` breaks ties, and a place almost
    nobody named never beats a well known one of nearly the same name."""

    def __init__(self, sub):
        self.sub = sub
        p = lab.load("places", sub, ["key", "people", "official_name"])
        self.people = dict(zip(p.key, p.people))
        a = lab.load("alias", sub)
        self.alias = {t: k for t, k in zip(a.typed_key, a.key) if k in self.people}
        for k in self.people:
            self.alias.setdefault(k, k)
        # Every spelling of a place at least three people named, for the fuzzy step.
        self.known = [t for t, k in self.alias.items() if self.people[k] >= 3 and len(t) >= 4]
        self.squashed = {}
        for t in sorted(self.known, key=lambda t: self.people[self.alias[t]]):
            self.squashed[squash(t)] = self.alias[t]
        self.cache = {}

    def near(self, k, options, floor):
        """The option closest to k, or None. options: {spelling: key}."""
        hit = process.extractOne(k, list(options), scorer=fuzz.ratio, score_cutoff=floor)
        return options[hit[0]] if hit else None

    def resolve(self, raw, beside=()):
        """(key, how) or (None, why). beside: (typed_key, key) of the other
        places named in the same comment, which is where the name nearly always is."""
        k = normalize(raw)
        if not k:
            return None, "other script or empty"
        spoken = {}
        for t, key in beside:
            if isinstance(t, str) and t:
                spoken[t] = key
            spoken.setdefault(key, key)
        if k in spoken:
            return spoken[k], "beside"
        words = set(k.split())
        if words <= GENERIC and k not in self.alias:
            return None, "generic"
        # The rest of the comment names it a little differently: one is a run of
        # whole words inside the other, or a misspelling of it. Extraction can cut
        # a name short ("Leeuwen"), so a better known place of exactly this name wins.
        own = self.people.get(self.alias.get(k), 0)
        inside = {key for t, key in spoken.items()
                  if (f" {k} " in f" {t} " or f" {t} " in f" {k} ") and not (words <= GENERIC or set(t.split()) <= GENERIC)}
        if len(inside) == 1 and self.people.get(next(iter(inside)), 0) > own:
            return inside.pop(), "beside, part"
        if len(k) >= 5:
            key = self.near(k, spoken, 86)
            if key and self.people.get(key, 0) > own:
                return key, "beside, near"
        if k not in self.cache:
            self.cache[k] = self._city(k)
        return self.cache[k]

    def _city(self, k):
        own = self.alias.get(k)
        n = self.people.get(own, 0)
        # A spelling only one or two people used is often a slip for a known
        # place that production never joined ("via carotta").
        if own and n >= 3:
            return own, "alias"
        if squash(k) in self.squashed:
            return self.squashed[squash(k)], "spacing"
        if len(k) >= 9 and not set(k.split()) <= GENERIC:
            hits = process.extract(k, self.known, scorer=fuzz.ratio, score_cutoff=90, limit=5)
            keys = {self.alias[t] for t, *_ in hits}
            if len(keys) == 1 or (len(keys) > 1 and self._clear(keys)):
                return max(keys, key=self.people.get), "near"
        return (own, "alias, rare") if own else (None, "unknown")

    def _clear(self, keys):
        a, b = sorted((self.people[k] for k in keys), reverse=True)[:2]
        return a >= 5 * b


def names(cell):
    """A better_than cell as a list: null (never asked) and [] both give none."""
    if not isinstance(cell, str):
        return []
    return [n for n in json.loads(cell) or [] if isinstance(n, str) and n.strip()]
