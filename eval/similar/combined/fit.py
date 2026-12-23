"""Fits the weights of the blends on the labels the five methods made.

Those are five judges, some stricter than others, so each has a starting point
of its own and only the weights are shared; the start kept is their average.
Every seed counts the same however many of its pairs were labelled. How good a
weighing is gets read with whole seeds left out.

    python fit.py        rewrites weights.json and prints the check
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import combine  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from sklearn.linear_model import LogisticRegression  # noqa: E402
from sklearn.metrics import roc_auc_score  # noqa: E402
from sklearn.model_selection import GroupKFold  # noqa: E402

import judge  # noqa: E402
import lab  # noqa: E402
import signals  # noqa: E402

ALL = ["profile", "words", "topics", "together", "questions", "compared"]
FIRST = ["profile", "words", "topics", "together", "questions"]
BLENDS = {
    "blend": FIRST,
    "no topics": [k for k in FIRST if k != "topics"],
    # Each method taken away in turn; terms gives two of the signals.
    "no profile": [k for k in FIRST if k != "profile"],
    "no terms": [k for k in FIRST if k not in ("words", "topics")],
    "no fans": [k for k in FIRST if k != "together"],
    "no questions": [k for k in FIRST if k != "questions"],
    "with comparisons": ALL,
    # Round 3: how little will do.
    "three": ["profile", "words", "questions"],
    "two": ["profile", "words"],
    # Round 4.
    "broad": ["profile", "words", "questions", "narrow"],
    # Round 6: the final four signals, less one or more one, each fitted afresh.
    "final less profile": ["words", "questions", "narrow"],
    "final less terms": ["profile", "questions", "narrow"],
    "final less questions": ["profile", "words", "narrow"],
    "final plus fans": ["profile", "words", "questions", "narrow", "together"],
    "final plus comparisons": ["profile", "words", "questions", "narrow", "compared"],
}


def others():
    """The five folders' labels beside the signals, without the repeats (a
    question of names, not of likeness)."""
    rows = [(m, *k, v) for m in signals.METHODS for k, v in judge.read_labels(combine.HERE.parent / m / "labels.jsonl").items()]
    d = pd.DataFrame(rows, columns=["judge", "sub", "seed", "match", "label"])
    d = d[d.label != "dup"].assign(good=d.label.isin(judge.GOOD).astype(int))
    p = pd.concat([pd.read_parquet(signals.WORK / f"pairs_{s}.parquet", filters=[("seed", "in", sorted(set(g.seed)))]) for s, g in d.groupby("sub")])
    return d.merge(p, on=["sub", "seed", "match"]).reset_index(drop=True)


def fit(d, names):
    x = np.c_[combine.features(d)[names].to_numpy(float), pd.get_dummies(d.judge).to_numpy(float)]
    per = d.groupby(["sub", "seed"]).good.transform("size").to_numpy()
    m = LogisticRegression(C=1.0, max_iter=2000, fit_intercept=False).fit(x, d.good, sample_weight=1 / per * per.mean())
    w = m.coef_[0]
    return {"start": round(float(w[len(names):].mean()), 3), "weights": {k: round(float(v), 3) for k, v in zip(names, w)}}


def main():
    d, out = others(), {}
    for name, use in BLENDS.items():
        out[name] = fit(d, use)
        s = np.zeros(len(d))
        for tr, te in GroupKFold(10).split(d, groups=d["sub"] + d.seed):
            w = fit(d.iloc[tr], use)
            s[te] = w["start"] + sum(v * combine.features(d.iloc[te])[k] for k, v in w["weights"].items())
        print(name, out[name], "area under the curve, seeds left out: %.3f" % roc_auc_score(d.good, s))
    (combine.HERE / "weights.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
