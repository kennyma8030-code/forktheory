"""The development set: which seeds, which labels, and how the versions compare.

    python devset.py sheet r1 tfidf     write the pairs still to label, and print them
    python devset.py label < answers    store labels, one line per seed: "12: 3 2 1 0 dup"
    python devset.py score r1 tfidf     score each on the core and on the whole set
    python devset.py fresh r1           the same sheet for the fresh check (rank.py --fresh first)
    python devset.py "score fresh" r1   and its score
"""

import json
import sys

import facts
import numpy as np

import judge
import lab

SETS, LABELS = facts.HERE / "sets.json", facts.HERE / "labels.jsonl"
SHEET = facts.WORK / "sheet.jsonl"


def load():
    return json.loads(SETS.read_text(encoding="utf-8"))


def seedset(rounds=None):
    """{sub: [seed]} for the named rounds, or for every round but the fresh check."""
    out = {}
    for name, sets in load().items():
        if name in rounds if rounds else name != "fresh":
            for sub, keys in sets.items():
                bad = set(keys) - set(lab.dev_seeds(sub).key)
                if bad:
                    raise ValueError(f"not development seeds in {sub}: {bad}")
                out.setdefault(sub, []).extend(k for k in keys if k not in out.get(sub, []))
    return out


def short(c, summary=90):
    head = f"{c['key']} ({c['people']}{', ' + c['cuisine'] if c['cuisine'] else ''})"
    said = ", ".join(c["said"].split(", ")[:8])
    dishes = ", ".join(c["dishes"].split(", ")[:5])
    return f"{head} | {said} | {dishes}" + (f" | {c['summary'][:summary]}" if c["summary"] else "")


def show():
    for i, line in enumerate(SHEET.read_text(encoding="utf-8").splitlines(), 1):
        b = json.loads(line)
        print(f"\n#{i} {b['sub']} SEED {short(b['seed'], 220)}")
        for j, m in enumerate(b["matches"], 1):
            print(f"  {j}. {short(m)}")


def store_labels(text, rnd):
    blocks = [json.loads(x) for x in SHEET.read_text(encoding="utf-8").splitlines()]
    out = []
    for line in text.splitlines():
        if not line.strip():
            continue
        i, given = line.split(":")
        b, given = blocks[int(i) - 1], given.split()
        if len(given) != len(b["matches"]) or not set(given) <= judge.LABELS:
            raise ValueError(f"#{i}: {len(given)} labels for {len(b['matches'])} matches, or an unknown one")
        out += [{"sub": b["sub"], "seed": b["seed"]["key"], "match": m["key"], "label": g, "round": rnd}
                for m, g in zip(b["matches"], given)]
    with open(LABELS, "a", encoding="utf-8", newline="\n") as f:
        f.write("".join(json.dumps(o, ensure_ascii=False) + "\n" for o in out))
    print(len(out), "labels stored")


def per_seed(version, seeds, labels):
    """{(sub, seed): good answers out of five}, in a fixed order."""
    out = {}
    for sub, keys in seeds.items():
        got = judge.answers(("profile", version), sub)
        for s in keys:
            out[(sub, s)] = sum(labels[(sub, s, m)] in judge.GOOD for m in got.get(s, [])) / judge.AT
    return out


def paired(a, b, seeds, labels, draws=10000):
    """Mean good@5 of a minus b over the same seeds, with a 95% bootstrap interval."""
    x, y = per_seed(a, seeds, labels), per_seed(b, seeds, labels)
    d = np.array([x[k] - y[k] for k in x])
    boot = np.random.default_rng(0).choice(d, (draws, len(d))).mean(1)
    lo, hi = np.percentile(boot, [2.5, 97.5])
    return round(float(d.mean()), 3), round(float(lo), 3), round(float(hi), 3)


def table(versions, sets):
    labels = judge.read_labels(LABELS)
    for title, seeds in sets.items():
        n = sum(map(len, seeds.values()))
        print(f"\n{title} ({n} seeds)\n{'version':<14} good@5  prec  wrong   dup | popular known  thin")
        for v in versions:
            s = judge.score(("profile", v), seeds, labels)
            a = s["all"]
            print(f"{v:<14} {a['good@5']:.3f}  {a['precision']:.3f} {a['wrong']:.3f} {a['dup']:.3f} |  "
                  + "  ".join(f"{s[t]['good@5']:.3f}" if t in s else "  -  " for t in ("popular", "known", "thin")))


if __name__ == "__main__":
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "sheet":
        n = judge.sheet([("profile", v) for v in args], seedset(), LABELS, SHEET)
        print(n, "pairs to label")
        show()
    elif cmd == "fresh":
        n = judge.sheet([("profile", f"fresh {v}") for v in args], seedset(["fresh"]), LABELS, SHEET)
        print(n, "pairs to label")
        show()
    elif cmd == "score fresh":
        table([f"fresh {v}" for v in args], {"fresh check": seedset(["fresh"])})
    elif cmd == "show":
        show()
    elif cmd == "label":
        store_labels(sys.stdin.read(), args[0])
    elif cmd == "score":
        table(args, {"core": seedset(["core"]), "whole set": seedset()})
