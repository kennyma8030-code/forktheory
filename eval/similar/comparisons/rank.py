"""From evidence rows to answers, one function a version.

Old versions are kept as they were, because each round scores all of them again
on the enlarged set: a gain only counts against the old version on the same
seeds.
"""

import sys
from collections import defaultdict
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import lab  # noqa: E402
from evidence import WORK  # noqa: E402

METHOD = "comparisons"


def pairs(e):
    """{seed: {match: rows}} both ways round."""
    out = defaultdict(lambda: defaultdict(list))
    for r in e.itertuples():
        out[r.a][r.b].append(r)
        out[r.b][r.a].append(r)
    return out


def r1(sub, places):
    """Baseline: every place ranked against the seed, by how many people did it,
    then by how known the place is."""
    f = WORK / f"ranked_{sub}.parquet"
    if not f.exists():
        return
    for seed, others in pairs(pd.read_parquet(f)).items():
        for match, rows in others.items():
            n = len({r.person for r in rows})
            yield {"seed": seed, "match": match, "score": n + places.people.get(match, 0) / 1e6, "people": n,
                   "kind": "ranked", "evidence": [r.comment_id for r in rows],
                   "reasons": [f"weighed against it by {n} {'person' if n == 1 else 'people'}"]}


VERSIONS = {"r1": r1}


def answers(version, sub, top=lab.TOP):
    """A version's rows for one city, only for places that may be asked about and suggested."""
    places = lab.load("places", sub).set_index("key")
    seeds, cands = set(lab.seeds(sub).key), set(lab.candidates(sub).key)
    by = defaultdict(list)
    for r in VERSIONS[version](sub, places) or ():
        if r["seed"] in seeds and r["match"] in cands:
            by[r["seed"]].append(r)
    rows = []
    for seed, rs in by.items():
        rs.sort(key=lambda r: (-r["score"], r["match"]))
        rows += [{**r, "rank": i} for i, r in enumerate(rs[:top], 1)]
    return rows


def save(version, cities=lab.CITIES):
    for sub in cities:
        rows = answers(version, sub)
        lab.save_run(METHOD, version, sub, rows)
        print(version, sub, len({r["seed"] for r in rows}), "seeds", len(rows), "answers", flush=True)


if __name__ == "__main__":
    for v in sys.argv[1:]:
        save(v)
