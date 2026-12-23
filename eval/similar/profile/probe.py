"""Orders recipes by how well they rank the pairs already labelled, before any new label.

For each seed: of all pairs of labelled matches with different labels, the share
the recipe puts in the right order, counting only good against not good in the
first number. Duplicates are left out. It is a filter, not a
result: the labelled pairs are the ones earlier versions suggested, so it cannot
see what a new recipe would bring in. Whatever it picks still gets judged.

    python probe.py "kind3" "kind3 reach3"      (no names: all of them)
"""

import sys

import facts
import numpy as np

import devset
import judge
import rank
import recipes


def main(names):
    labels = judge.read_labels(devset.LABELS)
    by = {}
    for (sub, seed, match), v in labels.items():
        if v != "dup":
            by.setdefault(sub, {}).setdefault(seed, []).append((match, int(v)))
    recipes.RECIPES.update(recipes.PROBES)
    for name in names or [*recipes.RECIPES]:
        got = {"good": [], "any": [], "popular": [], "known": [], "thin": []}
        for sub, seeds in by.items():
            keys = list(seeds)
            # Only a recipe that moves every vector by the city's mean needs the whole
            # city; the others need the labelled places, a hundredth of the price.
            whole = {"center", "drop", "n"} & set(recipes.RECIPES[name])
            cands = list(facts.lab.candidates(sub).key) if whole else sorted({m for v in seeds.values() for m, _ in v})
            at = {k: i for i, k in enumerate(cands)}
            s = rank.scores(sub, name, keys, cands)
            people = facts.lab.load("places", sub, ["key", "people"]).set_index("key").people
            for i, seed in enumerate(keys):
                x = np.array([s[i, at[m]] for m, _ in seeds[seed]])
                y = np.array([v for _, v in seeds[seed]])
                d = np.sign(x[:, None] - x[None]) / 2 + .5
                tier = facts.lab.tier(people[seed])
                for name_, more in (("good", (y[:, None] >= 2) & (y[None] < 2)), ("any", y[:, None] > y[None])):
                    if more.any():
                        got[name_].append(d[more].mean())
                        if name_ == "any":
                            got[tier].append(d[more].mean())
        print(f"{name:<34} " + "  ".join(f"{k} {np.mean(v):.3f} ({len(v)})" for k, v in got.items() if v), flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
