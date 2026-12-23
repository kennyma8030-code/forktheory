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
    # Words are compared pair by pair before anything is averaged, and only close
    # ones count (their cosine cubed). `once`: no place under two spellings.
    "r4": {"kind": "soft", "n": 40, "power": 3, "once": True},
    # The yardstick given the same name filter, so that r4 on is not credited
    # for something plain overlap could have too.
    "tfidf once": {"kind": "tfidf", "once": True},
    # What most people say counts for more: the square root of the people in place
    # of the log, rarity tempered to its square root, a dish at half a descriptor.
    # One person's rare dish used to outweigh the word everyone used.
    "r5": {"kind": "soft", "n": 40, "power": 3, "once": True, "tf": "sqrt", "idf": 0.5, "dish": 0.5},
    # The yardstick with r5's weights and name filter: all that is left between
    # the two is whether close words may match.
    "tfidf r5": {"kind": "tfidf", "once": True, "tf": "sqrt", "idf": 0.5, "dish": 0.5},
}
R5 = RECIPES["r5"]
# Words a little further apart may match (cosine squared), and what kind of
# business people took it for ("bakery", "food truck") counts as one more word.
RECIPES["r6"] = {**R5, "power": 2, "formats": True}
# r6 and a fifth of the cosine of a written profile, which reads a combination whole.
RECIPES["r6 text"] = {**RECIPES["r6"], "text": ("text prefix drop3", 0.2)}
# Three in ten of the people who took it for a "cafe" are counted, or that drowns
# "french" in a French cafe; and the log is back, so that a word hundreds said of
# a famous place leaves room for its others.
RECIPES["r7"] = {**RECIPES["r6 text"], "formats": 0.3, "tf": "log"}
# A place known by one word matches that word perfectly, so short ones crowd in;
# a small unknown added to every length holds them back a little.
RECIPES["r8"] = {**RECIPES["r7"], "doubt": 0.2}
ASK = ("Instruct: Given a restaurant's profile, retrieve profiles of restaurants a person who likes it could go to "
       "instead: the same kind of place, for the same dishes or occasion\nQuery:")
SAME = "Instruct: Identify the kind of restaurant and what people go there for\nQuery:"
R1, R3 = RECIPES["r1"], RECIPES["r3"]
# Not a version of its own: the written profile that "r6 text" leans on.
RECIPES["text prefix drop3"] = {"terms": 20, "prefix": SAME, "center": True, "drop": 3}
R6T = RECIPES["r6 text"]
S3 = {"kind": "soft", "n": 40, "power": 3}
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
    "a40 n20": {**R3, "n": 20},
    "a40 n80": {**R3, "n": 80},
    "a40 sqrt": {**R3, "tf": "sqrt"},
    "a40 p75": {**R3, "tf": "p75"},
    "a40 idf.5": {**R3, "idf": 0.5},
    "a40 sqrt idf.5": {**R3, "tf": "sqrt", "idf": 0.5},
    "a40 sqrt idf1.5": {**R3, "tf": "sqrt", "idf": 1.5},
    "a40 center": {**R3, "center": True},
    "a40 shed2": {**R3, "center": True, "shed": 2},
    "a40 drop3": {**R3, "drop": 3},
    "a40 drop10": {**R3, "drop": 10},
    "a40 formats": {**R3, "formats": True},
    "a40 sqrt formats": {**R3, "tf": "sqrt", "formats": True},
    "soft 40 p2": {"kind": "soft", "n": 40, "power": 2},
    "soft 40 p2 sqrt": {"kind": "soft", "n": 40, "power": 2, "tf": "sqrt"},
    "soft 40 p3 sqrt": {"kind": "soft", "n": 40, "power": 3, "tf": "sqrt"},
    "s3 idf.5": {**S3, "idf": 0.5},
    "s3 idf.7": {**S3, "idf": 0.7},
    "s3 p75 idf.5": {**S3, "tf": "p75", "idf": 0.5},
    "s3 sqrt idf.5": {**S3, "tf": "sqrt", "idf": 0.5},
    "s3 formats": {**S3, "formats": True},
    "s3 drop3": {**S3, "drop": 3},
    "s3 n80": {**S3, "n": 80},
    "s3 n20": {**S3, "n": 20},
    "s2 idf.5": {**S3, "power": 2, "idf": 0.5},
    "s2 drop3": {**S3, "power": 2, "drop": 3},
    "s2 formats": {**S3, "power": 2, "formats": True},
    "tfidf sqrt idf.5": {"kind": "tfidf", "tf": "sqrt", "idf": 0.5},
    "tfidf sqrt": {"kind": "tfidf", "tf": "sqrt"},
    "tfidf sqrt idf.5 dish.5": {"kind": "tfidf", "tf": "sqrt", "idf": 0.5, "dish": 0.5},
    "s3 dish.5": {**S3, "dish": 0.5},
    "s3 dish.7": {**S3, "dish": 0.7},
    "s3 sqrt idf.7": {**S3, "tf": "sqrt", "idf": 0.7},
    "s3 sqrt idf.5 dish.7": {**S3, "tf": "sqrt", "idf": 0.5, "dish": 0.7},
    "s3 sqrt idf.5 dish.5": {**S3, "tf": "sqrt", "idf": 0.5, "dish": 0.5},
    "s3 sqrt idf.5 dish.3": {**S3, "tf": "sqrt", "idf": 0.5, "dish": 0.3},
    "s4 sqrt idf.5 dish.5": {**S3, "power": 4, "tf": "sqrt", "idf": 0.5, "dish": 0.5},
    "s2 sqrt idf.5 dish.5": {**S3, "power": 2, "tf": "sqrt", "idf": 0.5, "dish": 0.5},
    "r5 p2": {**R5, "power": 2},
    "r5 p1.5": {**R5, "power": 1.5},
    "r5 idf.75": {**R5, "idf": 0.75},
    "r5 idf1": {**R5, "idf": 1.0},
    "r5 log": {**R5, "tf": "log"},
    "r5 cover.3": {**R5, "cover": 0.3},
    "r5 cover.5": {**R5, "cover": 0.5},
    "r5 cover.7": {**R5, "cover": 0.7},
    "r5 cover1": {**R5, "cover": 1.0},
    "r5 p2 cover.5": {**R5, "power": 2, "cover": 0.5},
    "r5 idf.75 cover.5": {**R5, "idf": 0.75, "cover": 0.5},
    "r5 log cover.5": {**R5, "tf": "log", "cover": 0.5},
    "r5 n20 cover.5": {**R5, "n": 20, "cover": 0.5},
    "p2 log": {**R5, "power": 2, "tf": "log"},
    "p2 idf.75": {**R5, "power": 2, "idf": 0.75},
    "p2 idf.25": {**R5, "power": 2, "idf": 0.25},
    "p2 dish.3": {**R5, "power": 2, "dish": 0.3},
    "p2 drop3": {**R5, "power": 2, "drop": 3},
    "p2 formats": {**R5, "power": 2, "formats": True},
    "p2 text.2": {**R5, "power": 2, "text": ("text prefix drop3", 0.2)},
    "p2 text.5": {**R5, "power": 2, "text": ("text prefix drop3", 0.5)},
    "p2 text1": {**R5, "power": 2, "text": ("text prefix drop3", 1.0)},
    "r6 kind.5": {**R6T, "formats": 0.5},
    "r6 kind.3": {**R6T, "formats": 0.3},
    "r6 kind.1": {**R6T, "formats": 0.1},
    "r6 kind0": {**R6T, "formats": False},
    "r6 kind.3 text.3": {**R6T, "formats": 0.3, "text": ("text prefix drop3", 0.3)},
    "r6 kind.3 text.1": {**R6T, "formats": 0.3, "text": ("text prefix drop3", 0.1)},
    "r6 kind.3 log": {**R6T, "formats": 0.3, "tf": "log"},
    "r6 kind.3 drop3": {**R6T, "formats": 0.3, "drop": 3},
    "r6 kind.3 n80": {**R6T, "formats": 0.3, "n": 80},
    "r6t doubt.2": {**R6T, "doubt": 0.2},
    "r6t doubt.4": {**R6T, "doubt": 0.4},
    "r6t doubt.7": {**R6T, "doubt": 0.7},
    "r6t doubt1": {**R6T, "doubt": 1.0},
    "r7 doubt.2": {**RECIPES["r7"], "doubt": 0.2},
    "r7 doubt.4": {**RECIPES["r7"], "doubt": 0.4},
    "r7 doubt.7": {**RECIPES["r7"], "doubt": 0.7},
    "r7 sqrt": {**RECIPES["r7"], "tf": "sqrt"},
    "r7 log1": {**RECIPES["r7"], "formats": True},
    "soft 40 p5": {"kind": "soft", "n": 40, "power": 5},
}
