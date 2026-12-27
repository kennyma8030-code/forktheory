"""Places that stand in the data under two names: "ba noi" and "banoi",
"shamshiri" and "shamshiri grill", "victor benes" and "victor bene".

Who searches then sees one place in two rows. The real mend is to merge them
in the data; until somebody has, the smaller of the two is left off a list
that has the larger (search._find). Names alone cannot say it: Hop Kee and Hop
Lee are neighbours, Jin Ramen and Kin Ramen both sell ramen. So a pair counts
only when nothing speaks against it and what people write speaks for it:

- the names differ by a plural, a space, one letter or a word that only says
  what is sold ("pizza", "grill"). Never by a number or the name of an area:
  those are branches. Nor by "bakery", "cafe" or "bar", which is often a second
  business of the same people next door;
- the city does not know both by a licence of their own;
- people put them in the same area, and say the same things of both.

    python -m app.doubles FILE     writes every pair of all cities, those too
                                   that are not sure enough to hide
"""

import collections

import numpy as np

SOLD = frozenset("""restaurant restaurante ristorante trattoria pizza pizzeria sushi ramen taco tacos taqueria shop seafood bbq barbecue barbeque
    burger burgers steakhouse chophouse steak house noodle noodles dumpling dumplings mexican food thai chinese indian korean japanese vietnamese
    vegan vegetarian italian greek pho grill bagel bagels donuts bistro brasserie fried chicken hot dogs izakaya kitchen""".split())
WIDE = 0.12            # an area with more of the city's places than this says little of where one is  TUNE
MORE = 0.8             # "azuki" is "azuki sushi" only if that is what nearly all say who write more than "azuki"  TUNE


def _bare(key):
    words = key.replace(" and ", " ").split()
    return "".join(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in words)


def _slip(a, b):
    """Whether one letter more, less, other or two swapped is all between them."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    if len(a) == len(b):
        return a[i + 1:] == b[i + 1:] or a[i:i + 2] == b[i:i + 2][::-1] and a[i + 2:] == b[i + 2:]
    a, b = (a, b) if len(a) > len(b) else (b, a)
    return a[i + 1:] == b[i:]


def _slips(a, b):
    """_slip, in a word long enough to know again: "ues" and "uws" are two
    ends of the park, and "kin" and "jin" two families."""
    x, y = a.split(), b.split()
    if len(x) == len(y):
        return all(p == q or min(len(p), len(q)) >= 5 for p, q in zip(x, y)) and _slip(a, b)
    return _slip(a, b)


def _alike(people):
    """(larger, smaller, why) for the names that could be one place's."""
    out, order = {}, sorted(people, key=lambda k: (-people[k], k))

    def add(a, b, why):
        if a != b:
            out.setdefault((a, b) if (-people[a], a) < (-people[b], b) else (b, a), why)
    same, begins, holes = collections.defaultdict(list), collections.defaultdict(list), collections.defaultdict(list)
    for k in order:
        same[_bare(k)].append(k)
        begins[k.split()[0]].append(k)
    for keys in same.values():
        for k in keys[1:]:
            add(keys[0], k, "plural or spacing")
    for k in order:
        if len(k) < 7 or any(c.isdigit() for c in k):
            continue
        cuts = {k, *(k[:i] + k[i + 1:] for i in range(len(k)))}
        for other in {o for c in cuts for o in holes[c]}:
            if _slips(k, other):
                add(other, k, "one letter")
        for c in cuts:
            holes[c].append(k)
    for k in order:
        n, longer = len(k.split()), [o for o in begins[k.split()[0]] if o.startswith(k + " ")]
        best = max(longer, key=people.get, default=None)
        if best and set(best.split()[n:]) <= SOLD and people[best] >= MORE * sum(people[o] for o in longer):
            add(best, k, "short and long")
    return [(a, b, why) for (a, b), why in out.items()]


def pairs(meaning, licensed, terms_of):
    """[(larger, smaller, why, sure, what speaks for or against it)].
    `licensed`: {place: the name on its licence}. `terms_of(places)`: {place:
    the dishes and descriptors people used of it}."""
    m = meaning
    found = _alike({k: n for k, n in m.people.items() if n >= 2 and k not in m.gone})
    said = terms_of({k for a, b, _ in found for k in (a, b)})
    where, most = collections.defaultdict(set), WIDE * len(m.people)
    for area, keys in m.areas.items():
        if len(keys) <= most:
            for k in keys:
                where[k].add(area)
    out = []
    for a, b, why in found:
        both = where[a] & where[b]
        shared = said.get(a, frozenset()) & said.get(b, frozenset())
        ca, cb = m.official.get(a), m.official.get(b)
        if licensed.get(a) and licensed.get(b):
            sure, how = False, "each has a licence of its own"
        elif ca and cb and ca != cb:
            sure, how = False, f"{ca} and {cb}"
        elif a in m.chains or b in m.chains:
            sure, how = False, "a chain"
        elif not both:
            sure, how = False, "no area in common"
        elif len(shared) < (3 if why == "one letter" else 1):
            sure, how = False, "little said of both"
        else:
            sure, how = True, f"both in {min(both, key=lambda x: (len(m.areas[x]), x))}; of both: {', '.join(sorted(shared)[:4])}"
        out.append((a, b, why, sure, how))
    return out


def terms_of(city):
    """What people say of places, from the arrays of a city's pack."""
    def of(places):
        a, wanted = city.a, {city.index[k] for k in places if k in city.index}
        term = np.repeat(np.arange(len(a["term_p_at"]) - 1), np.diff(a["term_p_at"]))
        keep = np.isin(a["term_p"], np.fromiter(wanted, np.int64, len(wanted)))
        out, words = collections.defaultdict(set), {}
        for p, t in zip(a["term_p"][keep].tolist(), term[keep].tolist()):
            if t not in words:
                words[t] = bytes(a["term"][a["term_at"][t]:a["term_at"][t + 1]]).decode("utf-8", "replace").strip()
            out[city.keys[p]].add(words[t])
        return out
    return of


def main(path):
    """Every pair of every city as a table, for whoever merges them in the data."""
    import csv
    import db
    from . import search, searchpack
    searchpack.sync(db.connect())
    with open(path, "w", encoding="utf-8", newline="") as f:
        out = csv.writer(f)
        out.writerow(("city", "larger", "its people", "smaller", "people of the smaller", "names differ by", "hidden in search", "why"))
        for sub, city in searchpack._cities.items():
            rows, m = searchpack.vocab_rows(city), search.vocabulary(sub).reader.m
            licensed = {p["entity_key"]: p["official_name"] for p in rows["places"]}
            found = pairs(m, licensed, terms_of(city))
            for a, b, how, sure, why in sorted(found, key=lambda p: (not p[3], -m.people[p[1]], p[1])):
                out.writerow((sub, a, m.people[a], b, m.people[b], how, "yes" if sure else "no", why))


if __name__ == "__main__":
    import sys
    main(sys.argv[1])
