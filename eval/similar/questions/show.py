"""The answers a version gives for the development seeds, with their labels.

    python show.py v3 [round]
"""

import sys

from label import LABELS, judge, sets


def main():
    v, rounds = sys.argv[1], sys.argv[2:]
    labels = judge.read_labels(LABELS)
    for sub, seeds in sets.seedset(*rounds).items():
        got = judge.answers(("questions", v), sub)
        for s in seeds:
            ms = got.get(s, [])
            print(f"{sum(labels.get((sub, s, m)) in judge.GOOD for m in ms)} {sub[:12]:12} {s[:30]:30} " +
                  "; ".join(f"{m[:24]}={labels.get((sub, s, m), '?')}" for m in ms))


if __name__ == "__main__":
    main()
