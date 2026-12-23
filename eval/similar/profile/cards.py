"""Turns a place's counted terms into the short text that is embedded.

The restaurant's name never goes in, or places would match because their names
look alike. Neither do neighborhood or ratings: those are filters on the site.
"""

import facts


def merged(c):
    """One row per (key, term): the field most people used it in, and its count."""
    return (c.sort_values(["key", "term", "n", "field"], ascending=[True, True, False, False])
            .drop_duplicates(["key", "term"]))


def strongest(c, n_terms):
    """The n_terms heaviest terms of each place, heaviest first. Ties go to the
    term more people said, then to the alphabet, so a rerun writes the same text."""
    s = merged(c).sort_values(["key", "w", "n", "term"], ascending=[True, False, False, True])
    return s.groupby("key", sort=False).head(n_terms)


def split_text(said, dishes):
    """'Jewish deli. Described as: old school, counter service. Dishes: pastrami.'"""
    parts = []
    if said:
        parts.append(said[0][:1].upper() + said[0][1:] + ".")
    if said[1:]:
        parts.append("Described as: " + ", ".join(said[1:]) + ".")
    if dishes:
        parts.append("Dishes: " + ", ".join(dishes) + ".")
    return " ".join(parts)


def texts(sub, recipe):
    """{key: text} for every seed people said at least one thing about."""
    c = facts.weigh(facts.counts(sub), len(facts.lab.seeds(sub)))
    out = {}
    for key, g in strongest(c, recipe["terms"]).groupby("key", sort=False):
        out[key] = split_text(list(g.term[g.field == "said"]), list(g.term[g.field == "dish"]))
    return out
