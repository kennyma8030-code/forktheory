"""The held-out exam: every method on the 84 reserved seeds, judged blind, once.

    python exam.py sheet      write the sheets the judges label
    python exam.py score      score every method under each judge, and both

Written down before any label existed (README.md here): what is compared, and
what result leads to which choice.
"""

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import judge  # noqa: E402
import lab  # noqa: E402

RUNS = [(m, "final") for m in ("terms", "profile", "fans", "questions", "comparisons", "combined")] + [("combined", "simple")]
WORK = lab.DATA / "exam"
JUDGES = ("a", "b")
SHEETS = 12


def seedset():
    return {s: sorted(lab.reserved(s)) for s in lab.CITIES}


def sheet():
    WORK.mkdir(parents=True, exist_ok=True)
    if any((WORK / f"labels_{j}.jsonl").exists() for j in JUDGES):
        raise SystemExit("labels exist; the exam is set once")
    n = judge.sheet(RUNS, seedset(), WORK / "none.jsonl", WORK / "all.jsonl")
    blocks = (WORK / "all.jsonl").read_text(encoding="utf-8").splitlines()
    for i in range(SHEETS):
        (WORK / f"sheet_{i + 1:02}.jsonl").write_text("\n".join(blocks[i::SHEETS]), encoding="utf-8")
    print(f"{len(blocks)} seeds, {n} pairs, in {SHEETS} sheets")


def per_seed(run, labels):
    """good@5 of each seed, in one fixed order, so two methods can be paired."""
    out = []
    for sub, seeds in seedset().items():
        got = judge.answers(run, sub)
        out += [sum(labels[(sub, s, m)] in judge.GOOD for m in got.get(s, [])) / judge.AT for s in seeds]
    return np.array(out)


def gap(a, b, n=10000):
    d = a - b
    draws = np.random.default_rng(0).choice(d, (n, len(d))).mean(axis=1)
    return f"{d.mean():+.3f} [{np.quantile(draws, .025):+.3f}, {np.quantile(draws, .975):+.3f}]"


def score():
    labels = {j: judge.read_labels(WORK / f"labels_{j}.jsonl") for j in JUDGES}
    a, b = (labels[j] for j in JUDGES)
    both = a.keys() & b.keys()
    print(f"judges: {len(a)} and {len(b)} labels; same good/bad on "
          f"{np.mean([(a[k] in judge.GOOD) == (b[k] in judge.GOOD) for k in both]):.3f}, same label on {np.mean([a[k] == b[k] for k in both]):.3f}")
    # The strict reading: good only where both judges say so.
    labels["both"] = {k: a[k] if a[k] in judge.GOOD and b[k] in judge.GOOD else "0" for k in both}
    for name, ls in labels.items():
        print(f"\n== judge {name}")
        base = per_seed(("profile", "final"), ls)
        for run in RUNS:
            r = judge.score(run, seedset(), ls)
            tiers = " / ".join(f"{r[t]['good@5']:.3f}" for t in ("popular", "known", "thin"))
            print(f"{'/'.join(run):18} good@5 {r['all']['good@5']:.3f} ({tiers})  precision {r['all']['precision']}  "
                  f"wrong {r['all']['wrong']}  dup {r['all']['dup']}  vs profile {gap(per_seed(run, ls), base)}")
        print("final vs simple", gap(per_seed(("combined", "final"), ls), per_seed(("combined", "simple"), ls)))
        print("by city, simple:", {s: judge.score(("combined", "simple"), seedset(), ls)[s]["good@5"] for s in lab.CITIES})


if __name__ == "__main__":
    {"sheet": sheet, "score": score}[sys.argv[1]]()
