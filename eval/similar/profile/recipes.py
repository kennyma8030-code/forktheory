"""Every version tried, by name, so any of them can be scored again on a larger set.

`tfidf` is the yardstick: plain term overlap, no embeddings. Each `r*` recipe is
the one before it with one thing changed, unless its note says otherwise.
"""

RECIPES = {
    "tfidf": {"kind": "tfidf"},
    "r1": {"terms": 12, "layout": "split"},
}
