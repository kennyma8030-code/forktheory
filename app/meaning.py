"""What the words of a search stand for in one city: which places are Sichuan,
in Astoria, halal, cheap or open at two in the morning.

Two halves. extra_rows reads the facts out of the database, once per refresh
in the job that writes search's rows ahead (it takes seconds). Meaning turns
those rows into sets of places in the web process, with no query of its own.

Where the facts come from, and how far they reach:

- Tags and dishes are the richest: nearly every place that five people named
  has some. A place is a cuisine when its official label says so or when
  enough of the people who described it did. The official labels alone leave
  out half the busy places and know no Vietnamese, Sichuan or Georgian in
  New York.
- Areas come from the neighborhoods commenters name, from where a place is
  pinned, and from the pins of the places others put in the same area.
- Prices are known for a third of the busy places and hours for about as
  many, so neither may decide alone: a search for somewhere cheap leaves out
  the places known to be dear, and keeps the ones nobody looked up. Only
  "open now" and a stated hour keep to known hours, because a list that says
  "open now" cannot hold places it knows nothing about (app/narrow.py).

Nothing here is evidence and nothing here ranks: these are sets that keep or
leave out places, all rebuilt from the comments and the lookups.
"""

import collections
import json
import math
import re

import neighborhoods
import subreddits

from . import geo, heard, hoods, lexicon
from .heard import ALL_NIGHT, UNTIL
from .narrow import DAYS, open_at

# A place belongs to a cuisine by its tags when at least this many people,
# and this share of everyone who tagged it with anything, said so. One voice
# is enough where it is half of all there are, so that a rare cuisine in a
# small city is not empty.                                                TUNE
TAG_PEOPLE = 2
# A place is taken for closed when three say so and they are a third of all
# who wrote since. Of 63 judged pairs with such a place one was a good answer. TUNE
GONE_PEOPLE, GONE_SHARE, GONE_SURE = 3, .3, .5
# Eight people in one thread can all be wrong together, or speak of one branch.
# What nearly all said in one week stands only while hardly anybody writes
# about the place afterwards without a word of it.                        TUNE
WEEK, GONE_AFTER = 7 * 86400, .25
TELLING = .67            # the middle place over all seven cities
LATE_SHARE = .04         # TUNE: few say "late night" even of a place open until four
TAG_SHARE = 0.10
ALONE_SHARE = 0.5
# A place is in an area when this share of the people who placed it anywhere
# put it there. A place mentioned once "near soho" is not in SoHo.          TUNE
AREA_SHARE = 0.2
AREA_PEOPLE = 5
# How far around a landmark counts as near it, in kilometres: a walk in the
# dense cities, a short drive in the others.                               TUNE
NEAR_KM = {"FoodNYC": 0.9, "chicagofood": 1.5, "FoodToronto": 1.2}
NEAR_KM_ELSEWHERE = 2.5


def fold(text):
    from .search import fold as f       # search imports this module
    return f(text)


# --- reading the facts (the refresh job) --------------------------------------

def extra_rows(conn, sub, said, fetch_all, fetch_value):
    """What Meaning needs beyond the vocabulary's rows and the tags and dishes
    of each place, as plain JSON:

    price    {entity_key: 1 to 4}, the researched tier
    hours    {entity_key: its week}, as load_details.py checked it
    pinned   {entity_key: neighborhood}, from place_labels
    closed   {entity_key: [people who call it closed, people who wrote since,
             those of the first outside the week most did so in, people who
             wrote after the last of them without a word of it]}
    """
    price, hours, pinned = {}, {}, {}
    if fetch_value(conn, "select to_regclass('restaurant_details') is not null", default=False):
        for r in fetch_all(conn, """
            select entity_key, field, value from restaurant_details
            where subreddit = %s and field in ('price_tier', 'hours')
        """, (sub,)):
            if r["field"] == "hours":
                hours[r["entity_key"]] = json.loads(r["value"])
            else:
                price[r["entity_key"]] = len(r["value"])
    if fetch_value(conn, "select to_regclass('place_labels') is not null", default=False):
        for r in fetch_all(conn, """
            select name_key, neighborhood from place_labels
            where subreddit = %s and neighborhood is not null
        """, (sub,)):
            pinned[r["name_key"]] = r["neighborhood"]
    return {"price": price, "hours": hours, "pinned": pinned, "closed": _closed(said) if said is not None else {}}


def _closed(said):
    """Who calls a place closed for good, and how many wrote about it since
    the first quarter of them did: a place that moved or came back is written
    about as ever. `said` is serving_search.Said; without it (a vocabulary
    built inside a request) nothing is taken for closed."""
    import numpy as np
    on = said.place >= 0
    place, person, at, shut = said.place[on], said.person[on], said.at[on], said.status[on] == 1
    out = {}
    order = np.argsort(place, kind="stable")
    place, person, at, shut = place[order], person[order], at[order], shut[order]
    for p in np.unique(place[shut]):
        a, b = np.searchsorted(place, p), np.searchsorted(place, p, side="right")
        who, when, says = person[a:b], at[a:b], shut[a:b]
        closers = len(np.unique(who[says]))
        if closers >= 2:
            # The first quarter, as percentile_disc has it.
            times = np.sort(when[says])
            since = times[max(0, -(-len(times) // 4) - 1)]
            week, last = times // WEEK, times[-1] + WEEK
            most = np.bincount(week - week[0]).argmax() + week[0]
            apart = closers - len(np.unique(who[says][when[says] // WEEK == most]))
            out[said.keys[p]] = [closers, int(len(np.unique(who[when >= since]))), int(apart),
                                 int(len(np.unique(who[(when > last) & ~says])))]
    return out


# --- areas --------------------------------------------------------------------

# What comes before a place's area in a hint: "on federal", "in the loop".
_LEAD = re.compile(r"^(?:in|on|at|the|over|out|up|down|around|by)\s+")
# What puts a place beside an area and not in it.
_BESIDE = re.compile(r"\b(?:near|nearby|close to|closer to|next to|outside|outside of|not in|walk|walking|minutes?|mins?|blocks?"
                     r"|away from|north of|south of|east of|west of|between)\b")


def km(a, b):
    """The distance between two (lat, lng) in kilometres, flat-earth: exact
    enough within one city."""
    x = math.radians(b[1] - a[1]) * math.cos(math.radians((a[0] + b[0]) / 2))
    return 6371 * math.hypot(x, math.radians(b[0] - a[0]))


def _hint_parts(hint):
    """A commenter's hint as the area names it may hold: "red hook, brooklyn"
    is both, "near union square" is neither."""
    out = []
    for part in re.split(r"[,/;()&]| and | or ", hint):
        f = fold(part)
        if not f or _BESIDE.search(f):
            continue
        out.append(f)
        g = _LEAD.sub("", f)
        if g != f:
            out.append(g)
    return out


class Meaning:
    """The sets behind one city's words. Built from rows, never changed.

    `term_places(kind, term)` gives (entity_key, people) for a tag or a dish
    as commenters wrote it. Without it only the official labels say what a
    place serves."""

    def __init__(self, sub, rows, term_places=None):
        places, extra = rows["places"], rows.get("extra") or {}
        self.sub = sub
        self.people = {p["entity_key"]: p["people"] or 0 for p in places}
        self.official = frozenset(p["entity_key"] for p in places if p.get("official_name"))
        self.chains = frozenset(p["entity_key"] for p in places if p.get("is_chain"))
        if term_places is None:
            # Without the city's search data (its first build has not run) the
            # cuisine tags the vocabulary counts itself are still known.
            tags = collections.defaultdict(list)
            for r in rows.get("tags") or []:
                tags[fold(r["term"])].append((r["entity_key"], r["n"]))
            term_places = lambda term: tags.get(term, ())
        self._term_places = term_places
        self.official = {p["entity_key"]: p["cuisine"] for p in places if p.get("cuisine")}
        self._cuisines(places)
        self._areas(places, rows["areas"], extra)
        self.price = {k: v for k, v in (extra.get("price") or {}).items() if k in self.people}
        self.hours = {k: v for k, v in (extra.get("hours") or {}).items() if k in self.people}
        # How a place is, by the notes on its mentions: {what: {place: people}}.
        self._spoiled = {}
        self._around_of = {}
        self.heard = {w: {k: n for k, n in said.items() if k in self.people} for w, said in (extra.get("heard") or {}).items()}
        self._lacks = {w.removeprefix(heard.LACKS): said for w, said in self.heard.items() if w.startswith(heard.LACKS)}
        self.diets = {name: self._tagged(tags) | self._labelled(places, labels)
                      for name, (_, tags, labels) in lexicon.DIETS.items()}
        self.gone = frozenset(k for k, said in (extra.get("closed") or {}).items() if _gone(*said))
        # Only one place in five has a known price or known hours. For the
        # rest what people call it says enough to leave it out of "cheap",
        # or to let it into "late".
        unpriced = self.people.keys() - self.price.keys()
        dear, cheap = self.counted(lexicon.DEAR_TAGS), self.counted(lexicon.CHEAP_TAGS)
        self.seems_dear = frozenset(k for k in unpriced if dear.get(k, 0) >= max(2, 4 * cheap.get(k, 0)))
        self.seems_cheap = frozenset(k for k in unpriced if cheap.get(k, 0) >= max(2, 2 * dear.get(k, 0)))
        self.said_late = self._tagged(lexicon.LATE_TAGS, LATE_SHARE)
        self.said_all_night = self._tagged(lexicon.ALL_NIGHT_TAGS, LATE_SHARE)

    # --- tags and dishes

    @staticmethod
    def _spellings(word):
        """A folded word as commenters type it: "tex mex" is mostly "tex-mex"."""
        parts = word.split()
        out = [word]
        if len(parts) > 1:
            out += [" ".join(parts[:i]) + "-" + " ".join(parts[i:]) for i in range(1, len(parts))]
            if len(parts) > 2:
                out.append("-".join(parts))
        return out + {"xian": ["xi'an"], "crepes": ["crêpes"], "doner": ["döner"]}.get(word, [])

    def counted(self, words):
        """{place: people} for the best-used of `words` at each place: one
        person saying both "thai" and "thai food" is one person, and which
        words are one person's is not known here, so the largest count is the
        safe one."""
        out = {}
        for w in words:
            for s in self._spellings(w):
                for key, n in self._term_places(s):
                    if n > out.get(key, 0) and key in self.people:
                        out[key] = n
        return out

    def _tagged(self, words, share=TAG_SHARE):
        """The places enough people described with one of `words`, as a share
        of the people who say what a place is: two in three of those who bring
        one up do."""
        out = set()
        for key, n in self.counted(words).items():
            of = max(TELLING * self.people[key], n)
            if (n >= TAG_PEOPLE and n >= share * of) or n >= ALONE_SHARE * of:
                out.add(key)
        return frozenset(out)

    def described(self, word):
        """The places described as `word`, in the singular or the plural: what
        is left out for somebody who asked for none of it."""
        from .search import _variants
        said = list(_variants(word))
        if word.endswith("ies"):
            said.append(word[:-3] + "y")
        return self._tagged(said)

    def spoiled(self, what):
        """The places that more people call `what` (lexicon.AGAINST) than the
        opposite, and enough of them to believe it."""
        if what not in self._spoiled:
            notes, tags, other_notes, other_tags, least, share, times = lexicon.AGAINST[what]
            def most(notes, tags):
                out = self.counted(tags)
                for w in notes:
                    for k, n in self.heard.get(w, {}).items():
                        if n > out.get(k, 0):
                            out[k] = n
                return out
            bad, good = most(notes, tags), most(other_notes, other_tags)
            # Of a place that few wrote of, one is enough to say it is a truck.
            keys = {k for k, n in bad.items() if (n >= max(least, share * self.people[k]) or what == "counter" and n >= .03 * self.people[k])
                    and n > times * good.get(k, 0)}
            if what == "counter":
                keys |= {k for k, label in self.official.items() if label in lexicon.COUNTER_LABELS and k in self.people
                         and good.get(k, 0) < max(2, .02 * self.people[k])}
            self._spoiled[what] = frozenset(keys)
        return self._spoiled[what]

    def lacking(self, dish):
        """The places that more people say do not have the dish, or no longer
        have it, than say that they do."""
        from .search import _variants
        said = collections.Counter()
        for w in _variants(dish):
            for phrase in (p for p in self._lacks if p == w or p.startswith(w + " ") and p[len(w) + 1:].split()[0] in _AFTER):
                for k, n in self._lacks[phrase].items():
                    said[k] = max(said[k], n)
        has = self.counted(_variants(dish)) if said else {}
        return frozenset(k for k, n in said.items() if n > has.get(k, 0))

    def meatless(self):
        """The places with no meat at all, as far as their commenters say."""
        if "meatless" not in self._spoiled:
            only = self.counted(("vegan", "vegetarian", "vegan restaurant", "vegetarian restaurant", "plant based"))
            self._spoiled["meatless"] = frozenset(k for k, n in only.items() if self.official.get(k) == "Vegetarian" or n >= max(3, .15 * self.people[k]))
        return self._spoiled["meatless"]

    def until(self, at):
        """The places somebody named with that hour of the night or a later
        one: "food until 2am", "went at 3am"."""
        hour = int(at[:2])
        return frozenset().union(*(self.heard.get(f"{UNTIL}{h}", ()) for h in range(hour, 5)), self.heard.get(ALL_NIGHT, ())) if hour < 5 else frozenset()

    def around(self, area, far=1.7):
        """The places a longer walk from an area than its own, by their pins:
        for what nobody there serves."""
        if area not in self._around_of:
            pins, at = geo.pins(self.sub), lexicon.LANDMARKS.get(self.sub, {}).get(area)
            reach = NEAR_KM.get(self.sub, NEAR_KM_ELSEWHERE)
            if at is None:
                own = [pins[k][0] for k in self.areas[area] if k in pins]
                if len(own) < 6:
                    return frozenset()
                at = (sorted(a[0] for a in own)[len(own) // 2], sorted(a[1] for a in own)[len(own) // 2])
                reach = min(reach, sorted(km(at, a) for a in own)[len(own) * 2 // 3])
            self._around_of[area] = frozenset(k for k, ps in pins.items() if k in self.people and km(at, ps[0]) <= far * reach)
        return self._around_of[area]

    def akin(self, place):
        """(what it is called, the places that are of one kind with `place`):
        its cuisine by its licence or, without one that says much, by its
        commenters. A vegetarian place is that before all else. None for a
        place that is of no kind in particular."""
        if place in self.diets["vegetarian"] and max(self.counted(w).get(place, 0) for w in (("vegan", "vegetarian"), ("plant based",))) >= .1 * self.people[place]:
            return "vegetarian", self.diets["vegetarian"]
        names = [n for n in self.cuisines if n not in lexicon.WIDE and place in self.cuisines[n]]
        held = [n for n in names if self.official.get(place) in lexicon.CUISINES[n][0]]
        if not held and names:
            count = {n: self.counted(lexicon.CUISINES[n][1] + lexicon.CUISINES[n][2]).get(place, 0) for n in names}
            held = [n for n in names if count[n] == max(count.values()) and count[n] >= .05 * self.people[place]]
        return (held[0], self.cuisines[held[0]]) if held else None

    # --- cuisines

    @staticmethod
    def _labelled(places, labels):
        return frozenset(p["entity_key"] for p in places if p["cuisine"] in labels) if labels else frozenset()

    def _cuisines(self, places):
        own = {name: self._labelled(places, labels) | self._tagged(said + tags)
               for name, (labels, said, tags, _) in lexicon.CUISINES.items()}
        self.cuisines, self.cuisine_words = {}, {}
        for name, (labels, said, tags, narrower) in lexicon.CUISINES.items():
            self.cuisines[name] = own[name].union(*(own[n] for n in narrower)) if narrower else own[name]
            for w in said:
                self.cuisine_words[w] = name

    # --- areas

    def _areas(self, places, hints, extra):
        sub, aliases, labels = self.sub, dict(lexicon.AREA_ALIASES.get(self.sub, {})), {}
        if sub == subreddits.HOME:
            for name, others in neighborhoods.NEIGHBORHOODS.items():
                labels[fold(name)] = name
                for o in others:
                    # A landmark with a point of its own keeps it.
                    if fold(o) not in lexicon.LANDMARKS[sub] and fold(o) != fold(name):
                        aliases.setdefault(fold(o), fold(name))
        votes, said = collections.defaultdict(collections.Counter), collections.Counter()
        for r in hints:
            key = r["entity_key"]
            if key in self.people:
                for f in {aliases.get(f, f) for f in _hint_parts(r["term"])}:
                    votes[key][f] += r["n"]
        for v in votes.values():
            said.update(v)
        pinned = hoods.lookup(None, sub, None) if sub == subreddits.HOME else extra.get("pinned") or {}
        areas = collections.defaultdict(set)
        shown, halves = {}, {}
        for key, name in pinned.items():
            f = aliases.get(fold(name), fold(name))
            if sub in hoods.SAID and " / " in name:
                # "Convoy / Kearny Mesa" holds two names, and people mean one
                # area by both. Where they do not (RiNo is a part of Five
                # Points), the two together are an area of their own.
                meant = {aliases.get(h, h) for h in map(fold, name.split(" / "))}
                if len(meant) == 1:
                    f = meant.pop()
                halves.update(dict.fromkeys(meant, f))
                labels.setdefault(f, name)
            elif f == fold(name):
                labels.setdefault(f, name)
            shown[fold(name)] = f
            if key in self.people:
                areas[f].add(key)
        for key, v in votes.items():
            enough = AREA_SHARE * sum(v.values())
            for f, n in v.items():
                if n >= enough and (said[f] >= AREA_PEOPLE or f in labels):
                    areas[f].add(key)
        pins = {k: rows for k, rows in geo.pins(sub).items() if rows}
        for f, keys in self._around(areas, pins, votes).items():
            areas[f] |= keys
        for p in places:
            for b in p["boroughs"] or []:
                if fold(b):
                    labels[fold(b)] = b
                    # The licence that matched a name can be another place's,
                    # so what commenters say of a place comes before it.
                    if sub != subreddits.HOME or not _elsewhere(votes.get(p["entity_key"]), fold(b)):
                        areas[fold(b)].add(p["entity_key"])
        if sub == subreddits.HOME:
            for borough, names in hoods.IN_BOROUGH.items():
                for name in names:
                    areas[fold(borough)] |= areas.get(fold(name), set())
        for whole, parts in lexicon.AREA_PARTS.get(sub, {}).items():
            areas[whole] = areas.get(whole, set()).union(*(areas.get(aliases.get(p, p), set()) for p in parts))
        reach = NEAR_KM.get(sub, NEAR_KM_ELSEWHERE)
        for name, at in lexicon.LANDMARKS.get(sub, {}).items():
            areas[name] = areas.get(name, set()) | {k for k, ps in pins.items()
                                                    if k in self.people and km(at, ps[0]) <= reach}
        one = {}                 # "soco" and "south congress" hold the same places: kept once
        self.areas = {f: one.setdefault(k, k) for f, keys in areas.items() if keys for k in (frozenset(keys),)}
        self.area_words = {f: f for f in self.areas}
        self.area_words.update({a: f for a, f in aliases.items() if f in self.areas})
        # A half that nobody's comments made an area of its own is the whole.
        for half, f in sorted(halves.items()):
            if f in self.areas:
                self.area_words.setdefault(half, f)
        # The neighborhoods as the cards write them, for who read one there.
        self.shown = {name: f for name, f in shown.items() if f in self.areas}
        self.area_label = {f: labels.get(f, f) for f in self.areas}

    @staticmethod
    def _around(areas, pins, votes):
        """The places nobody placed anywhere whose pin stands among the pins
        of an area's own: {area: keys}. An area is taken as the disc around
        the middle of its pins that holds two thirds of them, so one wrong pin
        moves nothing, and an area strewn over the city takes in nobody."""
        out, lost = {}, {k: ps[0] for k, ps in pins.items() if k not in votes}
        for f, keys in areas.items():
            at = [pins[k][0] for k in keys if k in pins]
            if len(at) < 6:
                continue
            mid = (sorted(a[0] for a in at)[len(at) // 2], sorted(a[1] for a in at)[len(at) // 2])
            reach = sorted(km(mid, a) for a in at)[len(at) * 2 // 3]
            if reach <= 2.5:
                out[f] = {k for k, a in lost.items() if km(mid, a) <= reach}
        return out

    # --- prices and hours

    def dearer(self, tier):
        """The places known to cost more than `tier`, and where no price is
        known, for the two lower tiers, the ones spoken of as dear."""
        known = frozenset(k for k, t in self.price.items() if t > tier)
        return known | self.seems_dear if tier <= 2 else known

    def below(self, tier):
        return frozenset(k for k, t in self.price.items() if t < tier) | self.seems_cheap

    def open_at(self, day, at):
        """The places known to be open then."""
        return frozenset(k for k, week in self.hours.items() if open_at(week, day, at))

    def shut_at(self, day, at):
        """The places whose hours are known and that are not open then."""
        return frozenset(self.hours) - self.open_at(day, at)

    def shut_on(self, day):
        return frozenset(k for k, week in self.hours.items() if not week.get(DAYS[day]))


# What may follow a dish in "they do not have oysters any more"; after "gluten
# free" comes the bread they do not have, and not all that is gluten free.
_AFTER = frozenset("recently yet anymore any now currently there here on at in during when for and or but last this a".split())


def _gone(shut, since, apart=2, after=0):
    """Whether what people say of a place's closing is enough to leave it out."""
    return (shut >= (GONE_PEOPLE if shut < GONE_SURE * since else 2) and shut >= GONE_SHARE * since
            and (apart > max(1, GONE_AFTER * shut) or after <= max(1, GONE_AFTER * shut)))


def _plain(text):
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.lower().replace("'", "")).split())


_BOROUGH = {_plain(name): _plain(b) for b, names in hoods.IN_BOROUGH.items() for name in (b, *names)}


def _elsewhere(votes, borough):
    """Whether commenters put a New York place firmly in other boroughs."""
    seen = collections.Counter()
    for f, n in (votes or {}).items():
        if f in _BOROUGH:
            seen[_BOROUGH[f]] += n
    total = sum(seen.values())
    return total >= 3 and seen[borough] < AREA_SHARE * total
