"""Blind judging: pool what several runs suggest, label each pair once, score every run.

A sheet never says which run a pair came from, or how it ranked, and mixes the
runs' answers in one shuffled list, so a label cannot lean toward the version
being hoped for. Labels are kept by pair and reused, so the same pair always
counts the same in every run. A suggestion with no label stops the scoring
instead of counting as wrong: an unjudged answer is unknown, not bad.
"""

import hashlib
import json
from collections import Counter

import lab

LABELS = {"3", "2", "1", "0", "dup"}
GOOD = {"3", "2"}
AT = 5


def _terms(series, n):
    c = Counter()
    for v in series.dropna():
        c.update({t.lower() for t in json.loads(v) or [] if isinstance(t, str)})
    return ", ".join(f"{t} ({k})" for t, k in c.most_common(n))


def cards(sub, keys):
    """What a judge sees of each place: facts from the snapshot, the same for all."""
    p = lab.load("places", sub).set_index("key")
    m = lab.load("mentions", sub, ["key", "descriptors", "dishes", "is_negated"])
    m = m[m.key.isin(keys) & ~m.is_negated]
    by = dict(tuple(m.groupby("key")))
    out = {}
    for k in keys:
        r, g = p.loc[k], by.get(k)
        out[k] = {"key": k, "people": int(r.people), "cuisine": r.cuisine or "", "area": r.neighborhood or r.areas or "",
                  "said": _terms(g.descriptors, 14) if g is not None else "",
                  "dishes": _terms(g.dishes, 10) if g is not None else "",
                  "summary": (r.summary or "")[:450] if isinstance(r.summary, str) else ""}
        out[k] = {a: ("" if b != b else b) for a, b in out[k].items()}
    return out


def read_labels(path):
    """{(sub, seed, match): label}; a later line for a pair replaces an earlier one."""
    out = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                d = json.loads(line)
                if d["label"] not in LABELS:
                    raise ValueError(f"unknown label {d['label']!r} for {d['seed']} / {d['match']}")
                out[(d["sub"], d["seed"], d["match"])] = d["label"]
    return out


def answers(run, sub, at=AT):
    """{seed: [match, ...]} for the first `at` of a (method, version) run."""
    df = lab.load_run(*run, sub)
    df = df[df["rank"] <= at].sort_values(["seed", "rank"])
    return {s: list(g) for s, g in df.groupby("seed")["match"]}


def sheet(runs, seedset, labels_path, out_path, at=AT):
    """Write the pairs still to label, grouped by seed. seedset: {sub: [seed, ...]}."""
    have, blocks, n = read_labels(labels_path), [], 0
    for sub, seeds in seedset.items():
        got = [answers(r, sub, at) for r in runs]
        todo = {s: sorted({m for g in got for m in g.get(s, [])} - {m for m in lab.candidates(sub).key if (sub, s, m) in have},
                          key=lambda m: hashlib.md5(f"{s}|{m}".encode()).hexdigest()) for s in seeds}
        todo = {s: ms for s, ms in todo.items() if ms}
        c = cards(sub, {k for s, ms in todo.items() for k in (s, *ms)})
        for s, ms in todo.items():
            blocks.append({"sub": sub, "seed": c[s], "matches": [c[m] for m in ms]})
            n += len(ms)
    out_path.write_text("\n".join(json.dumps(b, ensure_ascii=False) for b in blocks), encoding="utf-8")
    return n


def score(run, seedset, labels, at=AT):
    """good@5 counts every seed and every empty slot, so saying nothing is not
    free; precision counts only what was suggested; answered is the share of
    seeds given at least three suggestions."""
    rows = []
    for sub, seeds in seedset.items():
        got, people = answers(run, sub, at), lab.load("places", sub).set_index("key").people
        for s in seeds:
            ms = got.get(s, [])
            missing = [m for m in ms if (sub, s, m) not in labels]
            if missing:
                raise ValueError(f"{len(missing)} unlabelled for {sub}/{s}, first {missing[0]!r}")
            ls = [labels[(sub, s, m)] for m in ms]
            rows.append({"sub": sub, "seed": s, "tier": lab.tier(people[s]), "n": len(ls),
                         "good": sum(x in GOOD for x in ls), "dup": ls.count("dup"), "bad": ls.count("0")})

    def fold(rs):
        shown = sum(r["n"] for r in rs)
        return {"seeds": len(rs), "good@5": round(sum(r["good"] for r in rs) / (at * len(rs)), 3),
                "precision": round(sum(r["good"] for r in rs) / shown, 3) if shown else None,
                "answered": round(sum(r["n"] >= 3 for r in rs) / len(rs), 3),
                "wrong": round(sum(r["bad"] for r in rs) / shown, 3) if shown else None,
                "dup": round(sum(r["dup"] for r in rs) / shown, 3) if shown else None}
    out = {"all": fold(rows)}
    for field in ("tier", "sub"):
        for v in sorted({r[field] for r in rows}):
            out[v] = fold([r for r in rows if r[field] == v])
    return out
