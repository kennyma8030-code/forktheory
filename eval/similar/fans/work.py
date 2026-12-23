"""The round's chores: write a blind sheet, read it as short text, store the
labels typed against it, and score every version on every set.

    python work.py sheet NAME SET v1 v2 ...    pairs of SET still to label
    python work.py show NAME [from] [to]       the sheet as short text
    python work.py label NAME FILE             store labels, one line a seed
    python work.py score SET v1 v2 ...         every version on one set

A label line is "3: 2y 1y 0n dup", the block's number and one mark per match in
the order shown. The digit is the shared rubric; y or n answers the other
question, whether a fan of the seed would plausibly be glad of the suggestion.
"""

import json
import sys
from pathlib import Path

import fans  # noqa: F401  (sets the thread limits and the path to lab)
import judge
import lab

HERE = Path(__file__).resolve().parent
WORK = lab.DATA / "work" / "fans"
LABELS, GLAD = HERE / "labels.jsonl", HERE / "glad.jsonl"


def seedset(name):
    """core, or everything up to a round (r2 is core and round 2's seeds), or fresh."""
    if name == "fresh":
        return json.loads((HERE / "fresh.json").read_text(encoding="utf-8"))
    out = {s: list(v) for s, v in json.loads((HERE / "core.json").read_text(encoding="utf-8")).items()}
    if name != "core":
        for r in range(2, int(name[1:]) + 1):
            for s, v in json.loads((HERE / f"round{r}.json").read_text(encoding="utf-8")).items():
                out[s] += [k for k in v if k not in out[s]]
    for s, v in out.items():
        bad = set(v) - set(lab.dev_seeds(s).key)
        if bad:
            raise ValueError(f"not development seeds: {s} {bad}")
    return out


def line(c):
    """A card on one line, short enough to read hundreds of them."""
    first = lambda v, n: ", ".join(v.split(", ")[:n]).replace(" (1)", "")  # noqa: E731
    bits = [f"{c['key']} [{c['people']}] {c['cuisine']}", str(c["area"])[:24], first(c["said"], 7), "| " + first(c["dishes"], 4)]
    if c["summary"] and c["said"].count(",") < 5:
        bits.append("| " + c["summary"][:130])
    return "; ".join(b for b in bits if b)


def show(name, lo, hi):
    blocks = [json.loads(x) for x in (WORK / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()]
    for i, b in enumerate(blocks, 1):
        if lo <= i <= hi:
            print(f"\n#{i} {b['sub']} SEED {line(b['seed'])}")
            for j, m in enumerate(b["matches"], 1):
                print(f"  {j}. {line(m)}")


def label(name, path):
    blocks = [json.loads(x) for x in (WORK / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()]
    a, b = [], []
    for row in Path(path).read_text(encoding="utf-8").splitlines():
        if not row.strip():
            continue
        i, marks = row.split(":")
        block, marks = blocks[int(i) - 1], marks.split()
        if len(marks) != len(block["matches"]):
            raise ValueError(f"block {i}: {len(marks)} marks for {len(block['matches'])} matches")
        for m, mark in zip(block["matches"], marks):
            pair = {"sub": block["sub"], "seed": block["seed"]["key"], "match": m["key"], "sheet": name}
            lab_, glad = ("dup", None) if mark == "dup" else (mark[:-1], mark[-1])
            if lab_ not in judge.LABELS or glad not in ("y", "n", None):
                raise ValueError(f"block {i}: {mark}")
            a.append({**pair, "label": lab_})
            if glad:
                b.append({**pair, "glad": glad})
    for path, rows in ((LABELS, a), (GLAD, b)):
        with path.open("a", encoding="utf-8", newline="\n") as f:
            f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    print(len(a), "labels")


def glad_rate(run, seeds):
    """Share of the five slots a fan would be glad of, counted like good@5."""
    g = {(d["sub"], d["seed"], d["match"]): d["glad"] for d in map(json.loads, GLAD.read_text(encoding="utf-8").splitlines())}
    hit = n = 0
    for sub, ks in seeds.items():
        got = judge.answers(run, sub)
        for k in ks:
            n += judge.AT
            hit += sum(g.get((sub, k, m)) == "y" for m in got.get(k, []))
    return round(hit / n, 3)


def table(name, versions):
    seeds, labels = seedset(name), judge.read_labels(LABELS)
    print(f"{name}: {sum(map(len, seeds.values()))} seeds\nversion  good@5  popular known thin | precision answered wrong dup | glad@5")
    for v in versions:
        s = judge.score(("fans", v), seeds, labels)
        a = s["all"]
        print(f"{v:8} {a['good@5']:.3f}   " + " ".join(f"{s[t]['good@5']:.3f}" if t in s else "  -  " for t in ("popular", "known", "thin")),
              f"| {a['precision']} {a['answered']} {a['wrong']} {a['dup']} | {glad_rate(('fans', v), seeds)}")


if __name__ == "__main__":
    cmd, name, *rest = sys.argv[1:]
    if cmd == "sheet":
        print(judge.sheet([("fans", v) for v in rest[1:]], seedset(rest[0]), LABELS, WORK / f"{name}.jsonl"), "pairs")
    elif cmd == "show":
        show(name, *(map(int, rest) if rest else (1, 999)))
    elif cmd == "label":
        label(name, rest[0])
    elif cmd == "score":
        table(name, rest)
