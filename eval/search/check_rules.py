"""The searches made by rule, read over every city's own words.

    DATABASE_URL=... python eval/search/check_rules.py [examples of each miss]

Reads the packed vocabularies (serving_search.py) and nothing else; no answer
is judged. It asks four things, of each city:

- Is the name of a place, as it is shown and as its key, that place, and the
  first in the list? For every place five people or more wrote about.
- Is "best <dish>" a wish and not the place called Best Pizza, and "<dish>
  under $20" that dish with a price?
- Is what is ruled out ruled out, for every cuisine and forty areas?
- Is a cuisine in an area read as both?
"""

import collections
import os
import sys
import tempfile

sys.path[:0] = [os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."), os.path.dirname(os.path.abspath(__file__))]

import db  # noqa: E402
import rules  # noqa: E402
from app import lexicon, reading, search, searchpack  # noqa: E402

NOW = (4, "20:00")
SURE = 20                        # people: these names have to be right 199 times in 200


def names(city, lx):
    for key in city.keys:
        n = lx.people(key)
        for q in dict.fromkeys((lx.vocab.labels.get(key, key), key)) if n >= 5 else ():
            r = reading.read(q, lx, NOW)
            shown = [keys for kind, _, keys in r.include if kind == "restaurant"]
            yield (f"name, {SURE} people or more" if n >= SURE else "name, 5 people or more", q,
                   key in (r.place, r.also) or bool(shown) and key in shown[0], r)


def foods(lx):
    dishes = sorted(lx.vocab.terms["dish"].values(), key=lambda t: -t.n)[:60]
    for q, food, priced in rules.wishes([t.label for t in dishes] + [c.lower() for c in lexicon.CUISINES if c.lower() in lx.m.cuisine_words]):
        r = reading.read(q, lx, NOW)
        food = reading.SAYS.get(food, food).replace("&", "and")
        there = search.fold(food) in search.fold(r.text) or any(k in ("cuisine", "diet") for k, _, _ in r.include)
        yield ("dish with a price" if priced else "best dish"), q, there and not r.place and not r.also and (
            not priced or any(k == "price" for k, _, _ in r.exclude)), r


def outs(lx):
    m = lx.m
    known = [c.lower() for c in lexicon.CUISINES if c.lower() in m.cuisine_words and len(m.cuisines[c]) >= 8 and c not in reading.LOOSE and c != "Sushi"]
    big = lambda a, n: len(m.areas[lx.areas[a]]) >= n
    areas = [a for a in lx.areas if m.area_label[lx.areas[a]] != a and big(a, 10)][:40] or [a for a in lx.areas if big(a, 60)][:40]
    has = lambda fs, kind, label: any(k == kind and x == label for k, x, _ in fs)
    for kind, q, what in rules.cases(known, areas):
        r = reading.read(q, lx, NOW)
        if kind == "not cuisine":
            c = m.cuisine_words[what]
            ok = has(r.exclude, "cuisine", c) and not has(r.include, "cuisine", c)
        elif kind == "not area":
            ok = has(r.exclude, "area", m.area_label[lx.areas[what]]) and not any(k == "area" for k, _, _ in r.include)
        else:
            ok = (has(r.include, "cuisine", m.cuisine_words[what[0]]) or "places are known here" in " ".join(r.notes)) and any(k == "area" for k, _, _ in r.include)
        yield kind, q, ok, r


def main():
    show = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    searchpack.DIR = os.environ.get("SEARCH_PACK_DIR") or tempfile.mkdtemp()
    searchpack.sync(db.connect())
    asked, right, missed = collections.Counter(), collections.Counter(), collections.defaultdict(list)
    for sub, city in searchpack._cities.items():
        lx = search.vocabulary(sub).reader
        for found in (names(city, lx), foods(lx), outs(lx)):
            for kind, q, ok, r in found:
                asked[kind] += 1
                right[kind] += bool(ok)
                if not ok:
                    missed[kind].append(f"{sub}: {q!r} place={r.place} also={r.also} +{[x[:2] for x in r.include]} -{[x[:2] for x in r.exclude]} {r.text!r}")
    for kind in asked:
        print(f"{kind:28}{right[kind]:>7} of {asked[kind]:<7}{right[kind] / asked[kind]:.2%}")
        for line in missed[kind][:show]:
            print("   ", line)


if __name__ == "__main__":
    main()
