"""Known-item searches made by rule: the name of a place, as a person would
type it, has to be read as that place.

For each city a seeded draw of places at least ten people brought up, each
name typed four ways: as it is, without its last word, with one slip of the
keys, and inside a phrase ("is X good"). A shortened or slipped name that is
some other known place's own name is left out: there is no right answer to it.
"""

import random

SEED, PER_CITY, PEOPLE = 20261227, 45, 10


def slip(word, rng):
    """One mistake of the kind fingers make, never in the first letter."""
    i = rng.randrange(1, len(word) - 1)
    kind = rng.choice(("swap", "drop", "double", "vowel"))
    if kind == "swap" and word[i] != word[i + 1]:
        return word[:i] + word[i + 1] + word[i] + word[i + 2:]
    if kind == "drop":
        return word[:i] + word[i + 1:]
    if kind == "vowel":
        at = [j for j in range(1, len(word)) if word[j] in "aeiou"]
        if at:
            j = rng.choice(at)
            return word[:j] + rng.choice([v for v in "aeiou" if v != word[j]]) + word[j + 1:]
    return word[:i] + word[i] + word[i:]


def cases(places, names, sub):
    """[(way, typed, entity key)] for one city. `places` as vocabulary_rows
    has them, `names` the vocabulary's spelling -> key."""
    rng = random.Random(f"{SEED}{sub}")
    pool = sorted(p["entity_key"] for p in places if (p["people"] or 0) >= PEOPLE and len(p["entity_key"]) >= 5)
    out = []
    for key in rng.sample(pool, min(PER_CITY, len(pool))):
        words = key.split()
        out += [("exact", key, key), ("asked", f"is {key} any good", key)]
        if len(words) > 1 and len(words[-1]) > 2 and " ".join(words[:-1]) not in names and len(" ".join(words[:-1])) >= 6:
            out.append(("short", " ".join(words[:-1]), key))
        long = [i for i, w in enumerate(words) if len(w) >= 5 and w.isalpha()]
        if long:
            i = rng.choice(long)
            typed = " ".join(words[:i] + [slip(words[i], rng)] + words[i + 1:])
            if typed not in names:
                out.append(("slip", typed, key))
    return out
