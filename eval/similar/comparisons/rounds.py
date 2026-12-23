"""The development set, and the two things done with it: write a blind sheet of
the pairs still to label, and score versions on the core and the enlarged set.

    rounds.py sheet r1 r2 ...     pairs any of these versions suggests, unlabelled
    rounds.py score r1 r2 ...
"""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import judge  # noqa: E402
import lab  # noqa: E402
from evidence import WORK  # noqa: E402

LABELS = HERE / "labels.jsonl"
METHOD = "comparisons"


def sets():
    """{round: {sub: [seed]}} as written in seeds.json. 'core' is round 1's."""
    return json.loads((HERE / "seeds.json").read_text(encoding="utf-8"))


def merged(names):
    out = {}
    for n in names:
        for sub, keys in sets()[n].items():
            out.setdefault(sub, []).extend(k for k in keys if k not in out.get(sub, []))
    return out


def check():
    for name, by in sets().items():
        for sub, keys in by.items():
            bad = set(keys) - set(lab.dev_seeds(sub).key)
            if bad:
                raise ValueError(f"{name}/{sub}: not development seeds: {sorted(bad)}")


def show(sheet):
    """The sheet as text, a line a place, numbered so labels can be given by number."""
    n, key = 0, []
    for line in sheet.read_text(encoding="utf-8").splitlines():
        b = json.loads(line)
        card = lambda c: (f"{c['key']} ({c['people']}p; {c['cuisine'] or '?'}; {str(c['area'])[:28]}) {c['said'][:130]}"
                          f" || {c['dishes'][:90]}")
        print(f"\n### {b['sub']} SEED {card(b['seed'])}\n    {b['seed']['summary'][:170]}")
        for m in b["matches"]:
            n += 1
            key.append((b["sub"], b["seed"]["key"], m["key"]))
            print(f" {n}. {card(m)}")
    (WORK / "sheet_key.json").write_text(json.dumps(key), encoding="utf-8")


def label(text):
    """Append labels typed as '1:3 2:0 3:dup' against the last sheet's numbers."""
    key, got = json.loads((WORK / "sheet_key.json").read_text(encoding="utf-8")), {}
    for part in text.split():
        n, v = part.split(":")
        got[int(n)] = v
    if set(got) != set(range(1, len(key) + 1)) or not set(got.values()) <= judge.LABELS:
        raise ValueError(f"labels do not cover the sheet: {len(got)} for {len(key)}")
    with LABELS.open("a", encoding="utf-8", newline="\n") as f:
        for n, (sub, seed, match) in enumerate(key, 1):
            f.write(json.dumps({"sub": sub, "seed": seed, "match": match, "label": got[n]}, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    what, *versions = sys.argv[1:]
    check()
    fresh = what.startswith("fresh ")       # the last check: drawn by hash, labelled and scored once
    what = what.removeprefix("fresh ")
    dev = [n for n in sets() if n.startswith("fresh") == fresh]
    if what == "sheet":
        out = WORK / "sheet.jsonl"
        print(judge.sheet([(METHOD, v) for v in versions], merged(dev), LABELS, out), "to label")
        show(out)
    elif what == "label":
        label(" ".join(versions))
    elif what == "score":
        labels = judge.read_labels(LABELS)
        for name, use in [(n, [n]) for n in dev] if fresh else (("core", ["core"]), ("all", dev)):
            for v in versions:
                s = judge.score((METHOD, v), merged(use), labels)
                print(name, v, s["all"], {t: (s[t]["good@5"], s[t]["precision"], s[t]["answered"]) for t in ("popular", "known", "thin")})
