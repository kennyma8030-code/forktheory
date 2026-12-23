"""Turns a place's counted terms into the short text that is embedded.

The restaurant's name never goes in, or places would match because their names
look alike. Neither do neighborhood or ratings: those are filters on the site.
"""

import functools
import re

import pandas as pd

import facts

# Said of a place's fortunes, not of what it is.
STATUS = {"closed", "permanently closed", "temporarily closed", "closing", "reopened", "new", "opened", "opening soon",
          "coming soon", "moved", "relocated", "new location", "new opening"}


def merged(c):
    """One row per (key, term): the field most people used it in, and its count."""
    return (c.sort_values(["key", "term", "n", "field"], ascending=[True, True, False, False])
            .drop_duplicates(["key", "term"]))


@functools.lru_cache(maxsize=None)
def words(term):
    """The words of a term, singular, so 'asada tacos' and 'asada taco' are the same two."""
    return frozenset(w if len(w) < 4 or w.endswith("ss") else re.sub(r"(?<=[^aeiou])ies$", "y", w).rstrip("s")
                     for w in re.findall(r"[^\W_]+", term))


@functools.lru_cache(maxsize=1)
def reach():
    """How many places, over all seven cities, each term is used for."""
    return pd.concat([facts.counts(s).drop_duplicates(["key", "term"]).term for s in facts.lab.CITIES]).value_counts()


def pick(terms, n, seen=()):
    """The first n terms that each add a word not already there: 'carne asada
    taco' leaves nothing for 'asada tacos' to say."""
    seen, out = set(seen), []
    for t in terms:
        if len(out) == n:
            break
        if words(t) - seen or not words(t):
            seen |= words(t)
            out.append(t)
    return out


def choose(g, recipe):
    """(kind, said, dishes) for one place. g: its merged, weighed terms, heaviest first."""
    if recipe.get("clean"):
        g = g[~g.term.isin(STATUS)]
    if recipe.get("min_reach"):
        g = g[g.reach >= recipe["min_reach"]]
    kind = []
    if recipe.get("kind"):
        # What most people call it, common words and all: weighing by rarity
        # is what pushed "steakhouse" out of a famous steakhouse's profile.
        said = g[g.field == "said"].sort_values(["n", "w", "term"], ascending=[False, False, True], kind="stable")
        kind = pick(said.term, recipe["kind"]) if recipe.get("distinct") else list(said.term[:recipe["kind"]])
    rest = g[~g.term.isin(kind)]
    n = recipe["terms"] - len(kind)
    if recipe.get("distinct"):
        keep = set(pick(rest.term, n, {w for t in kind for w in words(t)}))
        rest = rest[rest.term.isin(keep)]
    else:
        rest = rest[:n]
    return kind, list(rest.term[rest.field == "said"]), list(rest.term[rest.field == "dish"])


def write(kind, said, dishes):
    """'Jewish deli. Described as: old school, counter service. Dishes: pastrami.'"""
    if not kind:
        kind, said = said[:1], said[1:]
    parts = [", ".join(kind)] if kind else []
    if parts:
        parts = [parts[0][:1].upper() + parts[0][1:] + "."]
    if said:
        parts.append("Described as: " + ", ".join(said) + ".")
    if dishes:
        parts.append("Dishes: " + ", ".join(dishes) + ".")
    return " ".join(parts)


@functools.lru_cache(maxsize=2)
def weighed(sub, tf="log", idf=1.0, formats=False, dish=1.0):
    c = facts.counts(sub)
    if formats:
        kind = facts.formats(sub)       # True counts those people in full, 0.3 three in ten of them
        c = pd.concat([c, kind.assign(n=kind.n * float(formats))])
    c = merged(facts.weigh(c, len(facts.lab.seeds(sub)), tf, idf))
    if dish != 1:   # a dish says less about the kind of place than what people call it
        c = c.assign(w=c.w.where(c.field != "dish", c.w * dish))
    c = c.assign(reach=c.term.map(reach()))
    # Ties go to the term more people said, then to the alphabet, so a rerun
    # writes the same text.
    return c.sort_values(["key", "w", "n", "term"], ascending=[True, False, False, True])


def texts(sub, recipe, keys=None):
    """{key: text} for the places people said at least one thing about."""
    c = weighed(sub)
    if keys is not None:
        c = c[c.key.isin(set(keys))]
    if recipe.get("cuisine"):
        label = facts.lab.load("places", sub, ["key", "cuisine"]).set_index("key").cuisine.dropna()
        label = label[~label.isin(["Other", "Fusion"])].to_dict()
    out = {}
    for key, g in c.groupby("key", sort=False):
        t = write(*choose(g, recipe))
        if recipe.get("cuisine") and key in label:
            t = f"{label[key]}. {t}"
        if t:
            out[key] = recipe.get("prefix", "") + t
    return out
