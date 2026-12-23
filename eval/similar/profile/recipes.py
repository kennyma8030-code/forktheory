"""Every version tried, by name, so any of them can be scored again on a larger set.

`tfidf` is the yardstick: plain term overlap, no embeddings.
"""

RECIPES = {
    "tfidf": {"kind": "tfidf"},
    "r1": {"terms": 12},
    # Opens with the two things most people call the place, however common the words.
    "r2": {"terms": 12, "kind": 2},
    # No text: each of the 40 strongest terms has its own vector, and the place
    # is their weighted mean. The model no longer has to guess which words matter.
    "r3": {"kind": "average", "n": 40},
}
ASK = ("Instruct: Given a restaurant's profile, retrieve profiles of restaurants a person who likes it could go to "
       "instead: the same kind of place, for the same dishes or occasion\nQuery:")
SAME = "Instruct: Identify the kind of restaurant and what people go there for\nQuery:"
R1 = RECIPES["r1"]
# Tried without labels of their own first (see probe.py), to choose what to judge.
PROBES = {
    "center": {**R1, "center": True},
    "drop1": {**R1, "center": True, "drop": 1},
    "drop3": {**R1, "center": True, "drop": 3},
    "kind1": {**R1, "kind": 1},
    "kind2": {**R1, "kind": 2},
    "kind3": {**R1, "kind": 3},
    "kind4": {**R1, "kind": 4},
    "kind3 reach3": {**R1, "kind": 3, "min_reach": 3},
    "kind3 distinct": {**R1, "kind": 3, "distinct": True},
    "kind3 clean distinct reach3": {**R1, "kind": 3, "distinct": True, "min_reach": 3, "clean": True},
    "kind2 cuisine": {**R1, "kind": 2, "cuisine": True},
    "kind3 cuisine": {**R1, "kind": 3, "cuisine": True},
    "kind2 8": {"terms": 8, "kind": 2},
    "kind2 20": {"terms": 20, "kind": 2},
    "kind2 5": {"terms": 5, "kind": 2},
    "kind2 center": {**R1, "kind": 2, "center": True},
    "kind2 drop3": {**R1, "kind": 2, "center": True, "drop": 3},
    "kind2 ask": {**R1, "kind": 2, "ask": ASK},
    "kind2 prefix": {**R1, "kind": 2, "prefix": SAME},
    "average 15": {"kind": "average", "n": 15},
    "average 40": {"kind": "average", "n": 40},
    "average 15 drop3": {"kind": "average", "n": 15, "drop": 3},
    "soft 15 p2": {"kind": "soft", "n": 15, "power": 2},
    "soft 15 p3": {"kind": "soft", "n": 15, "power": 3},
    "soft 15 p5": {"kind": "soft", "n": 15, "power": 5},
    "soft 15 p10": {"kind": "soft", "n": 15, "power": 10},
    "soft 40 p3": {"kind": "soft", "n": 40, "power": 3},
    "soft 40 p5": {"kind": "soft", "n": 40, "power": 5},
}
