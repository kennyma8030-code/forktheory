"""The hand work around judge.py: the sets, the blind sheets, the labels and the scores.

    sheets.py sheet SET v1 v2 ...    pairs still to label on one set, from these versions and all five methods
    sheets.py take FILE              one line a seed: "<number>: 3 2 0 dup ..."
    sheets.py score [v1 v2 ...]      every version and method on each set and on all
"""

import json
import sys
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import judge  # noqa: E402
import lab  # noqa: E402

LABELS, SETS = HERE / "labels.jsonl", HERE / "sets.json"
SHEET = lab.DATA / "work" / "combined" / "sheet.jsonl"
SINGLES = [(m, "final") for m in ("terms", "profile", "fans", "questions", "comparisons")]
judge.answers = lru_cache(None)(judge.answers)


def names():
    return [n for n in json.loads(SETS.read_text(encoding="utf-8"))]


def sets(use=None):
    """{city: [seed, ...]} for the named sets together, held to development seeds."""
    out = {}
    for name, by in json.loads(SETS.read_text(encoding="utf-8")).items():
        if use is None or name in use:
            for sub, seeds in by.items():
                out.setdefault(sub, []).extend(s for s in seeds if s not in out.get(sub, []))
    for sub, seeds in out.items():
        stray = set(seeds) - set(lab.dev_seeds(sub).key)
        if stray:
            raise ValueError(f"not development seeds in {sub}: {stray}")
    return out


def show(v, said, dishes, summary):
    s = v["summary"][:summary]
    return f"{v['key']} |{v['people']}|{v['cuisine']}|{v['area'][:20]}| {v['said'][:said]} || {v['dishes'][:dishes]}" + (f" || {s}" if s else "")


def sheet(use, versions):
    n = judge.sheet([("combined", v) for v in versions] + SINGLES, sets(use), LABELS, SHEET)
    print(n, "pairs")
    for i, line in enumerate(SHEET.read_text(encoding="utf-8").splitlines(), 1):
        b = json.loads(line)
        print(f"\n[{i}] {b['sub']}: {show(b['seed'], 240, 160, 330)}")
        for j, m in enumerate(b["matches"], 1):
            print(f"  {j}. {show(m, 125, 75, 90)}")


def take(path):
    blocks, new = [json.loads(x) for x in SHEET.read_text(encoding="utf-8").splitlines()], []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            i, said = line.split(":")
            b, said = blocks[int(i) - 1], said.split()
            if len(said) != len(b["matches"]) or set(said) - judge.LABELS:
                raise ValueError(f"line {i}: {len(said)} labels for {len(b['matches'])} pairs, or an unknown one")
            new += [{"sub": b["sub"], "seed": b["seed"]["key"], "match": m["key"], "label": x} for m, x in zip(b["matches"], said)]
    with LABELS.open("a", encoding="utf-8", newline="\n") as f:
        f.writelines(json.dumps(d, ensure_ascii=False) + "\n" for d in new)
    print(len(new), "labels added")


def goods(run, use, labels):
    """Good answers a seed, in a fixed order, for the paired comparison."""
    out = []
    for sub, seeds in sets(use).items():
        got = judge.answers(run, sub)
        out += [sum(labels[(sub, s, m)] in judge.GOOD for m in got.get(s, [])) / judge.AT for s in seeds]
    return np.array(out)


def gain(old, new, use, labels, times=10000):
    """How much good@5 rose from old to new, and the middle 95% when the seeds
    are drawn again: the same seeds for both, since they share what is hard."""
    d = goods(new, use, labels) - goods(old, use, labels)
    draws = np.random.default_rng(0).choice(d, (times, len(d))).mean(1)
    return d.mean(), *np.quantile(draws, (0.025, 0.975))


def clear(run, use, labels):
    """The share of the five slots holding a clear stand-in (3)."""
    n = [labels[(sub, s, m)] == "3" for sub, seeds in sets(use).items() for s in seeds for m in judge.answers(run, sub).get(s, [])]
    return sum(n) / (judge.AT * sum(map(len, sets(use).values())))


def table(versions, use, against=None):
    labels, rows = judge.read_labels(LABELS), []
    runs = [("combined", v) for v in versions] + SINGLES
    against = against or ("profile", "final")
    for run in runs:
        r = judge.score(run, sets(use), labels)
        a = r["all"]
        rows.append({"run": run[1] if run[0] == "combined" else run[0], "n": a["seeds"], "good@5": a["good@5"], "clear@5": round(clear(run, use, labels), 3),
                     **{t: r[t]["good@5"] for t in ("popular", "known", "thin") if t in r}, "precision": a["precision"], "answered": a["answered"],
                     "wrong": a["wrong"], "dup": a["dup"], f"vs {against[0]}": "%+.3f [%+.3f, %+.3f]" % gain(against, run, use, labels) if run != against else ""})
    return pd.DataFrame(rows)


if __name__ == "__main__":
    what, *rest = sys.argv[1:]
    if what == "sheet":
        sheet(None if rest[0] == "all" else [rest[0]], rest[1:])
    elif what == "take":
        take(*rest)
    else:
        import combine
        vs = rest or list(combine.VERSIONS)
        for label, use in [("core", ["core"]), ("all", [n for n in names() if n != "fresh"])] + [(n, [n]) for n in names() if n != "core"]:
            print("\n" + label)
            print(table(vs, use).to_string(index=False))
