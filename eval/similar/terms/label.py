"""The hand work around judge.py: print the pairs still to label in a form that
can be read, take the labels back, and score every version on every set.

    label.py sheet v1 v2 ...            pairs no version's label covers yet
    label.py take FILE                  one line a seed: "<number>: 3 2 0 dup ..."
    label.py fresh                      draw the last set by hash, once
    label.py only SET v1 v2 ...         a sheet for one set alone
    label.py score v1 v2 ...            each set alone, and all of them together
"""

import hashlib
import json
import sys
from functools import lru_cache
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import judge  # noqa: E402
import lab  # noqa: E402

LABELS, SETS = HERE / "labels.jsonl", HERE / "sets.json"
SHEET = lab.DATA / "work" / "terms" / "sheet.jsonl"


def sets(names=None):
    """{city: [seed, ...]} for the named sets together, held to dev seeds."""
    out = {}
    for name, by in json.loads(SETS.read_text(encoding="utf-8")).items():
        if names is None or name in names:
            for sub, seeds in by.items():
                out.setdefault(sub, []).extend(s for s in seeds if s not in out.get(sub, []))
    for sub, seeds in out.items():
        if set(seeds) - set(lab.dev_seeds(sub).key):
            raise ValueError(f"not development seeds in {sub}: {set(seeds) - set(lab.dev_seeds(sub).key)}")
    return out


def fresh():
    """The last check on overfitting: seeds nobody chose, the lowest hashes in
    each city and tier among development seeds no set has used."""
    d, take = json.loads(SETS.read_text(encoding="utf-8")), {"popular": 1, "known": 2, "thin": 2}
    if "fresh" in d:
        raise ValueError("drawn already, and it is only drawn once")
    used, d["fresh"] = sets(), {}
    for sub in lab.CITIES:
        p = lab.dev_seeds(sub)
        p = p[~p.key.isin(used.get(sub, []))]
        p = p.assign(tier=p.people.map(lab.tier), h=[hashlib.sha256(f"terms fresh/{sub}/{k}".encode()).hexdigest() for k in p.key]).sort_values("h")
        d["fresh"][sub] = [k for t, n in take.items() for k in p.key[p.tier == t][:n]]
    SETS.write_text(json.dumps(d, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def show(v, full):
    s = v["summary"][:220 if full else 120]
    return f"{v['key']} |{v['people']}|{v['cuisine']}|{v['area'][:24]}| {v['said'][:170 if full else 120]} || {v['dishes'][:130 if full else 80]}" + (f" || {s}" if s else "")


def sheet(versions, names=None):
    n = judge.sheet([("terms", v) for v in versions], sets(names), LABELS, SHEET)
    print(n, "pairs")
    for i, line in enumerate(SHEET.read_text(encoding="utf-8").splitlines(), 1):
        b = json.loads(line)
        print(f"\n[{i}] {b['sub']}: {show(b['seed'], True)}")
        for j, m in enumerate(b["matches"], 1):
            print(f"  {j}. {show(m, False)}")


def take(path):
    blocks = [json.loads(x) for x in SHEET.read_text(encoding="utf-8").splitlines()]
    new = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        i, said = line.split(":")
        b, said = blocks[int(i) - 1], said.split()
        if len(said) != len(b["matches"]) or set(said) - judge.LABELS:
            raise ValueError(f"line {i}: {len(said)} labels for {len(b['matches'])} pairs, or an unknown one")
        new += [{"sub": b["sub"], "seed": b["seed"]["key"], "match": m["key"], "label": x} for m, x in zip(b["matches"], said)]
    with LABELS.open("a", encoding="utf-8", newline="\n") as f:
        f.writelines(json.dumps(d, ensure_ascii=False) + "\n" for d in new)
    print(len(new), "labels added")


# Each set asks for the same files again, and there are seven a version.
judge.answers = lru_cache(None)(judge.answers)


def goods(version, names, labels):
    """Good answers a seed, in a fixed order, for the paired comparison."""
    out = []
    for sub, seeds in sets(names).items():
        got = judge.answers(("terms", version), sub)
        out += [sum(labels[(sub, s, m)] in judge.GOOD for m in got.get(s, [])) / judge.AT for s in seeds]
    return np.array(out)


def gain(old, new, names, labels, times=10000):
    """How much good@5 rose from old to new, and the middle 95% when the seeds
    are drawn again: the same seeds for both, since they share what is hard."""
    d = goods(new, names, labels) - goods(old, names, labels)
    draws = np.random.default_rng(0).choice(d, (times, len(d))).mean(1)
    return d.mean(), *np.quantile(draws, (0.025, 0.975))


def peek(versions, names=None):
    """A first look before labelling: good answers among the pairs already
    labelled, and how many are still unlabelled. Never a result."""
    labels = judge.read_labels(LABELS)
    for v in versions:
        good = new = slots = 0
        for sub, seeds in sets(names).items():
            got = judge.answers(("terms", v), sub)
            for s in seeds:
                ls = [labels.get((sub, s, m)) for m in got.get(s, [])]
                good, new, slots = good + sum(x in judge.GOOD for x in ls), new + ls.count(None), slots + judge.AT
        print(f"{v:8} good {good / slots:.3f} to {(good + new) / slots:.3f}, {new} unlabelled")


def table(versions, against=None):
    labels = judge.read_labels(LABELS)
    every = list(json.loads(SETS.read_text(encoding="utf-8")))
    # ALL is the sets chosen by hand. Only two versions are labelled on the fresh one.
    for name, use in [*((n, [n]) for n in every), ("ALL", [n for n in every if n != "fresh"])]:
        for v in versions:
            r = judge.score(("terms", v), sets(use), labels)
            a = r["all"]
            t = " ".join(f"{k[:3]} {r[k]['good@5']:.2f}" for k in ("popular", "known", "thin") if k in r)
            g = "  vs %s %+.3f [%+.3f, %+.3f]" % (against, *gain(against, v, use, labels)) if against and v != against else ""
            print(f"{name:8} {v:8} n={a['seeds']:<4} good@5 {a['good@5']:.3f} prec {a['precision']:.3f} answ {a['answered']:.2f} wrong {a['wrong']:.3f} dup {a['dup']:.3f} | {t}{g}")


if __name__ == "__main__":
    what, *rest = sys.argv[1:]
    {"fresh": fresh, "only": lambda: sheet(rest[1:], [rest[0]]), "sheet": lambda: sheet(rest), "take": lambda: take(*rest), "peek": lambda: peek(rest), "score": lambda: table(rest, rest[0])}[what]()
