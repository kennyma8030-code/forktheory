"""Score versions on the core, on every seed so far, and round by round.

    python scores.py v1 v2 ...
"""

import sys

import numpy as np

from label import LABELS, judge, sets


def per_seed(version, seedset, labels):
    """{(city, seed): good answers in the first five}"""
    out = {}
    for sub, seeds in seedset.items():
        got = judge.answers(("questions", version), sub)
        for s in seeds:
            out[sub, s] = sum(labels[sub, s, m] in judge.GOOD for m in got.get(s, []))
    return out


def interval(a, b, seedset, labels, draws=10000):
    """How much better version b is than a in good@5, with a 95% bootstrap range,
    the two always compared on the same resampled seeds."""
    x, y = per_seed(a, seedset, labels), per_seed(b, seedset, labels)
    d = np.array([y[k] - x[k] for k in x]) / judge.AT
    means = np.random.default_rng(0).choice(d, (draws, len(d))).mean(1)
    return round(float(d.mean()), 3), [round(float(q), 3) for q in np.percentile(means, [2.5, 97.5])]


def main():
    labels = judge.read_labels(LABELS)
    versions = sys.argv[1:]
    groups = {"core": sets.seedset("core"), "all": sets.seedset()}
    for name, group in groups.items():
        for v in versions:
            s = judge.score(("questions", v), group, labels)
            parts = [f"{t} {s[t]['good@5']:.3f}" for t in ("popular", "known", "thin") if t in s]
            a = s["all"]
            print(f"{name:5} {v:12} n={a['seeds']} good@5 {a['good@5']:.3f} precision {a['precision']} answered {a['answered']} "
                  f"wrong {a['wrong']} dup {a['dup']} | {', '.join(parts)}")
        for v in versions[1:]:
            print(f"      {versions[0]} -> {v}: {interval(versions[0], v, group, labels)}")
    if len(sets.rounds()) > 1:
        for v in versions:
            print(v, {r: judge.score(("questions", v), sets.seedset(r), labels)["all"]["good@5"] for r in sets.rounds()})


if __name__ == "__main__":
    main()
