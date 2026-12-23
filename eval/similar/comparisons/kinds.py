"""What kind of place a place is, to tell a real comparison from "I'd rather eat
at McDonald's".

This is a check on an edge people drew, never a source of edges: two pizza
places nobody weighed against each other are the terms method's business.
"""

import json
from collections import Counter, defaultdict

import numpy as np

import lab

#: Words that describe a visit or an opinion and not a sort of place.
SKIP = frozenset(("closed takeout delivery lunch dinner casual authentic chain upscale spicy classic affordable budget birthday "
                             "walk-in walk-ins reservations reservation patio pop-up popup overrated overpriced cheap restaurant food "
                             "local fancy trendy romantic").split()) | {
    "take out", "date night", "solo dining", "group dinner", "group dining", "bar seating", "local spot", "private room", "private dining",
    "kid friendly", "family friendly", "outdoor seating", "vegetarian friendly", "gluten free", "old school", "special occasion",
    "neighborhood spot", "hole in the wall", "lunch special", "happy hour", "cheap eats", "restaurant week", "late night"}


def profiles(sub):
    """{key: unit vector as {term: weight}} from what people call each place, its
    dishes at half weight, and its cuisine label. Each person counts once a term."""
    m = lab.load("mentions", sub, ["key", "person", "descriptors", "dishes", "is_negated"])
    m = m[~m.is_negated]
    said = defaultdict(set)
    for col, tag in (("descriptors", ""), ("dishes", "dish ")):
        part = m[m[col].notna() & (m[col] != "[]")]
        for k, who, cell in zip(part.key, part.person, part[col]):
            for t in json.loads(cell) or []:
                if isinstance(t, str) and t.lower() not in SKIP:
                    said[k, tag + t.lower()].add(who)
    counts = defaultdict(dict)
    for (k, t), who in said.items():
        counts[k][t] = len(who)
    p = lab.load("places", sub, ["key", "cuisine", "people"])
    for k, c, n in zip(p.key, p.cuisine, p.people):
        if isinstance(c, str) and c != "Other":
            for part in c.split("/"):
                t = part.strip().lower()
                counts[k][t] = counts[k].get(t, 0) + max(1, 0.2 * n)
    df = Counter(t for c in counts.values() for t in c)
    n = len(counts)
    out = {}
    for k, c in counts.items():
        v = {t: (0.5 if t.startswith("dish ") else 1.0) * np.log1p(x) * np.log(n / df[t]) for t, x in c.items()}
        size = np.sqrt(sum(x * x for x in v.values())) or 1.0
        out[k] = {t: x / size for t, x in v.items()}
    return out


def alike(a, b):
    """Cosine of two profiles; None when one of them says nothing, which is not
    the same as being unlike."""
    if not a or not b:
        return None
    if len(a) > len(b):
        a, b = b, a
    return float(sum(x * b.get(t, 0.0) for t, x in a.items()))
