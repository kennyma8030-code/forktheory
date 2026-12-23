"""How sure the gain is, and how strong an edge has to be before it is trusted.

    gain.py r1 r5      the later version against the earlier, on the same seeds,
                       with a paired bootstrap interval over seeds
"""

import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import judge  # noqa: E402
import lab  # noqa: E402
import rank  # noqa: E402
import rounds  # noqa: E402


def per_seed(version, seedset, labels):
    """[(tier, good, shown)] in the order of the seeds."""
    out = []
    for sub, seeds in seedset.items():
        got, people = judge.answers((rounds.METHOD, version), sub, 5), lab.load("places", sub).set_index("key").people
        for s in seeds:
            ls = [labels[sub, s, m] for m in got.get(s, [])]
            out.append((lab.tier(people[s]), sum(x in judge.GOOD for x in ls), len(ls)))
    return out


def interval(diffs, times=10000):
    """The mean of the per-seed differences and its middle 95% over seeds drawn again."""
    d = np.asarray(diffs, float)
    again = d[np.random.default_rng(7).integers(0, len(d), (times, len(d)))].mean(1)
    return d.mean(), *np.percentile(again, [2.5, 97.5])


def compare(old, new):
    labels, sets = judge.read_labels(rounds.LABELS), rounds.sets()
    fresh = [n for n in sets if n.startswith("fresh")]
    for name, use in [("core", ["core"]), ("all", [n for n in sets if n not in fresh]), *((n, [n]) for n in fresh)]:
        a, b = (per_seed(v, rounds.merged(use), labels) for v in (old, new))
        m, lo, hi = interval([(y[1] - x[1]) / 5 for x, y in zip(a, b)])
        print(f"{name:15} {len(a):4} seeds  {old} {np.mean([x[1] for x in a]) / 5:.3f}  {new} {np.mean([x[1] for x in b]) / 5:.3f}"
              f"  gain {m:+.3f} [{lo:+.3f}, {hi:+.3f}]")


def strength():
    """Share good among every labelled pair an edge joins, before the bar, by how
    many people drew it and how far the two places are of one kind."""
    labels, got = judge.read_labels(rounds.LABELS), defaultdict(list)
    for sub in lab.CITIES:
        for r in rank.r5(sub, lab.load("places", sub).set_index("key"), 0.0):
            v = labels.get((sub, r["seed"], r["match"]))
            if v:
                same = r["same"] or 0
                got[min(r["people"], 4), next(b for b in (0.35, 0.2, 0.1, 0.0) if same >= b)].append(v in judge.GOOD)
    print("people  " + "".join(f"kind {b:<14}" for b in (0.0, 0.1, 0.2, 0.35)))
    for n in (1, 2, 3, 4):
        print(f"{n}{'+' if n == 4 else ' '}      " + "".join(f"{np.mean(got[n, b]):.2f} of {len(got[n, b]):<11}" if got[n, b] else " " * 19 for b in (0.0, 0.1, 0.2, 0.35)))


if __name__ == "__main__":
    rounds.check()
    compare(*sys.argv[1:3])
    strength()
