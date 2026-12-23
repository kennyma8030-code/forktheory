"""Print a blind sheet to read, and store the labels typed for it.

    python label.py sheet v1 v2 ...     write the unlabelled pairs, print them
    python label.py store FILE          one line a seed: its number, then a label
                                        for each match in the order printed

A label may carry what the likeness rests on, after the number: f the food, o the
occasion or mood, l only the location ("3fo", "2l"). That goes to basis.jsonl.
"""

import json
import re
import sys

from data import lab, WORK
import judge
import sets

LABELS, BASIS, SHEET = sets.HERE / "labels.jsonl", sets.HERE / "basis.jsonl", WORK / "sheet.jsonl"

BOILER = re.compile(r"^(Most )?[Cc]ommenters (on r/\w+ )?(\w+ly |most |often )*(praise|recommend|call|describe|say|report)\w* ")


def short(c):
    said = ", ".join(c["said"].split(", ")[:8])
    dishes = ", ".join(c["dishes"].split(", ")[:4])
    return f"{c['key']} [{c['people']}] {c['cuisine']} | {said} | {dishes} | {BOILER.sub('', c['summary'])[:120]}"


def main():
    if sys.argv[1] == "sheet":
        n = judge.sheet([("questions", v) for v in sys.argv[2:]], sets.seedset(), LABELS, SHEET)
        print(n, "pairs")
        for i, line in enumerate(SHEET.read_text(encoding="utf-8").splitlines()):
            b = json.loads(line)
            print(f"\n## {i} {b['sub']}: {short(b['seed'])}")
            for j, m in enumerate(b["matches"], 1):
                print(f"{j}. {short(m)}")
        return
    blocks = [json.loads(x) for x in SHEET.read_text(encoding="utf-8").splitlines()]
    typed = [x.split() for x in open(sys.argv[2], encoding="utf-8").read().splitlines() if x.strip()]
    rows, basis = [], []
    for i, *labels in typed:
        b = blocks[int(i)]
        if len(labels) != len(b["matches"]):
            raise SystemExit(f"seed {i} has {len(b['matches'])} matches, {len(labels)} labels")
        for m, x in zip(b["matches"], labels):
            label, why = (x, "") if x == "dup" else (x[0], x[1:])
            if label not in judge.LABELS and label != "dup" or set(why) - set("fol"):
                raise SystemExit(f"seed {i}: {x!r}")
            pair = {"sub": b["sub"], "seed": b["seed"]["key"], "match": m["key"]}
            rows.append(pair | {"label": label})
            if why:
                basis.append(pair | {"basis": why})
    if len(typed) != len(blocks):
        print(f"only {len(typed)} of {len(blocks)} seeds")
    for path, new in ((LABELS, rows), (BASIS, basis)):
        with path.open("a", encoding="utf-8") as f:
            f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in new)
    print(len(rows), "labels")


if __name__ == "__main__":
    main()
