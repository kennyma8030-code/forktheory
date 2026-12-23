"""How sure a gain is. Seeds are drawn again with replacement, the same seeds
for both versions, and the middle 95% of the differences in good@5 is shown.

    python interval.py SET OLD NEW [OLD NEW ...]
"""

import sys

import numpy as np

import work  # first, it sets the path to judge
import judge


def good(version, seeds, labels):
    """good slots out of five for every seed, in one fixed order"""
    out = []
    for sub, ks in seeds.items():
        got = judge.answers(("fans", version), sub)
        out += [sum(labels[(sub, k, m)] in ("2", "3") for m in got.get(k, [])) / judge.AT for k in ks]
    return np.array(out)


def gain(old, new, draws=10000):
    d = new - old
    at = np.random.default_rng(0).integers(0, len(d), (draws, len(d)))
    return d.mean(), *np.percentile(d[at].mean(1), [2.5, 97.5])


if __name__ == "__main__":
    name, *vs = sys.argv[1:]
    seeds, labels = work.seedset(name), judge.read_labels(work.LABELS)
    for a, b in zip(vs[::2], vs[1::2]):
        m, lo, hi = gain(good(a, seeds, labels), good(b, seeds, labels))
        print(f"{name} {a} to {b}: {m:+.3f} (95% {lo:+.3f} to {hi:+.3f})")
