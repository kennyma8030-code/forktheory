"""Answers every seed in every city with one recipe, for the combined method to use.

    python final.py r5                  all seven cities, one at a time
    python final.py r5 FoodSanDiego     only this one

Writes, for each city:
    runs/profile/final/<city>.parquet        ten matches a seed, with reasons and comments
    runs/profile/final/wide/<city>.parquet   up to fifty a seed: seed, rank, match, score
    work/profile/final/<city>/               the vectors (see README.txt there)

The held-out seeds are answered with the rest and nothing about any single
answer is printed, so running this shows nobody what they got.
"""

import sys

import facts  # first: it caps the thread counts before numpy loads
import numpy as np
import pandas as pd

import cards
import lab
import rank
from recipes import RECIPES

WIDE = 50
PAIRS = 3       # reasons given for a match
CLOSE = 0.5     # two different words are a reason only this close: "strip club"
                # and "supper club" (.47) do add to a score, but explain nothing

NOTE = """The words of every place and their vectors, one folder per city.

terms.txt      one term per line; line i belongs to row i of terms.f16
terms.f16      float16, 1024 wide: each term's qwen3-embedding-8b vector, less the
               mean of all terms in the city, scaled to length 1
bags.parquet   key, term_row, weight: what each place is described with, heaviest first
places.txt     one place key per line; line i belongs to row i of places.f16
places.f16     float16, 1024 wide: each place's weighted mean term vector, length 1.
               A handy single vector, but not what the final ranking uses.

    import numpy as np
    terms = open("terms.txt", encoding="utf-8").read().split("\\n")
    v = np.fromfile("terms.f16", np.float16).reshape(len(terms), 1024).astype(np.float32)

text.f16       float16, 1024 wide, same rows as places.txt: the written profile's vector,
               less the city's mean and three strongest common directions, length 1

The final score compares two bags word by word; see soft_scores in
eval/similar/profile/rank.py.
"""


def pairs(a, b, t, terms, power, n=PAIRS, shown=lambda x, y: True):
    """The n word pairs that did most to match two bags, strongest first, as
    (term of a, term of b). A pair repeating words already given is skipped:
    'taco' after 'tacos' tells the reader nothing. shown: whether a comment
    stands behind both words; the kind of business counts in the score without one."""
    (ia, wa), (ib, wb) = a, b
    near = t[ia] @ t[ib].T
    part = np.where(near >= CLOSE, wa[:, None] * wb[None] * np.clip(near, 0, 1) ** power, 0)
    out, seen = [], set()
    for f in np.argsort(-part, axis=None, kind="stable")[:200]:
        i, j = np.unravel_index(f, part.shape)
        if len(out) == n or part[i, j] <= 0:
            break
        x, y = terms[ia[i]], terms[ib[j]]
        if cards.words(x) <= seen or cards.words(y) <= seen or not shown(x, y):
            continue
        seen |= cards.words(x) | cards.words(y)
        out.append((x, y))
    return out


def say(x, y):
    return f"both: {x}" if cards.words(x) == cards.words(y) else f"{x} there, {y} here"


def spoken(sub, bag, terms):
    """{(key, term): [comment ids, newest first]} for the words in the bags,
    without comments that are gone: their links must not be shown."""
    m = facts.mention_terms(sub)[["key", "term", "comment_id"]]
    at = {x: i for i, x in enumerate(terms)}
    m = m[m.term.isin(at.keys()) & m.key.isin(bag.keys())]
    c = lab.load("comments", sub, ["comment_id", "created_utc", "gone"])
    m = m.merge(c[~c.gone][["comment_id", "created_utc"]], on="comment_id")
    m = m.sort_values(["created_utc", "comment_id"], ascending=False).drop_duplicates(["key", "term", "comment_id"])
    m = m.groupby(["key", "term"], sort=False).head(2)
    out = {}
    for k, x, i in zip(m.key, m.term, m.comment_id):
        out.setdefault((k, x), []).append(i)
    return out


def written(sub, name, seeds, cands):
    """The written profile's vectors, kept too, and seed by candidate cosines."""
    r = RECIPES[name]
    s, c = rank.spread(*rank.vectors(sub, r, seeds, cands, f"final {sub}"), r["drop"])
    v = {**dict(zip(cands, c)), **dict(zip(seeds, s))}
    keys = (facts.WORK / "final" / sub / "places.txt").read_text(encoding="utf-8").split("\n")
    np.stack([v[k] for k in keys]).astype(np.float16).tofile(facts.WORK / "final" / sub / "text.f16")
    return s @ c.T


def keep_vectors(sub, bag, t, terms):
    out = facts.WORK / "final" / sub
    out.mkdir(parents=True, exist_ok=True)
    (out.parent / "README.txt").write_text(NOTE, encoding="utf-8")
    (out / "terms.txt").write_text("\n".join(terms), encoding="utf-8", newline="\n")
    t.astype(np.float16).tofile(out / "terms.f16")
    keys = sorted(bag)
    pd.DataFrame({"key": np.repeat(keys, [len(bag[k][0]) for k in keys]),
                  "term_row": np.concatenate([bag[k][0] for k in keys]),
                  "weight": np.concatenate([bag[k][1] for k in keys])}).to_parquet(out / "bags.parquet", index=False)
    v = np.stack([bag[k][1] @ t[bag[k][0]] for k in keys])
    (v / np.linalg.norm(v, axis=1, keepdims=True)).astype(np.float16).tofile(out / "places.f16")
    (out / "places.txt").write_text("\n".join(keys), encoding="utf-8", newline="\n")


def answer(sub, name):
    recipe = RECIPES[name]
    seeds, cands = list(lab.seeds(sub).key), list(lab.candidates(sub).key)
    bag, t, terms = rank.bags(sub, recipe, [*seeds, *cands], f"final {sub}")
    keep_vectors(sub, bag, t, terms)
    rank._held.update(sub=None, at={}, v=None)      # its copy of the same vectors, no longer needed
    s = rank.soft_scores(sub, recipe, seeds, cands, None, (bag, t))
    if recipe.get("text"):
        s = rank.blend(s, written(sub, recipe["text"][0], seeds, cands), recipe["text"][1])
    wide = {k: rank.top(s[i], cands, k, WIDE, recipe.get("floor_score", 1e-6), recipe.get("once", False))
            for i, k in enumerate(seeds)}
    del s
    ids, rows = spoken(sub, bag, terms), []
    for k in seeds:
        for r, (m, v) in enumerate(wide[k][:lab.TOP], 1):
            why = pairs(bag[k], bag[m], t, terms, recipe["power"], shown=lambda x, y: (k, x) in ids and (m, y) in ids)
            # The match's comments first: they are what a reader of the match wants.
            seen = [i for x, y in why for i in ids.get((m, y), [])[:1]] + [i for x, y in why for i in ids.get((k, x), [])[:1]]
            rows.append({"seed": k, "rank": r, "match": m, "score": v, "reasons": [say(x, y) for x, y in why],
                         "evidence": list(dict.fromkeys(seen))})
    out = lab.save_run("profile", "final", sub, rows)
    (out.parent / "wide").mkdir(exist_ok=True)
    pd.DataFrame([(k, r, m, v) for k in seeds for r, (m, v) in enumerate(wide[k], 1)],
                 columns=["seed", "rank", "match", "score"]).to_parquet(out.parent / "wide" / f"{sub}.parquet", index=False)
    got = sum(bool(wide[k]) for k in seeds)
    print(f"{sub}: {len(seeds)} seeds, {got} answered, {sum(map(len, wide.values())) / len(seeds):.1f} wide matches a seed, "
          f"{np.mean([bool(x['evidence']) for x in rows]):.3f} of matches with a comment behind them", flush=True)


if __name__ == "__main__":
    for sub in sys.argv[2:] or lab.CITIES:
        answer(sub, sys.argv[1])
