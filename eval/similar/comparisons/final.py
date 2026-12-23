"""Write the answers this method hands over: the ten best a place in the shared
shape, and a wider list for whoever combines the methods.

The wider list goes below the bar too, down to any edge at all. Its score is the
chance the pair is a good one, so 0.6 is the bar the ten best had to clear.

Evidence ids are not checked for comments deleted since: the snapshot marks every
comment as gone (it asks whether a true or false column is null), so whoever
shows one has to look at was_deleted_later first.
"""

import json
import sys
from collections import defaultdict
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import lab  # noqa: E402
import rank  # noqa: E402

WIDE = 50


def shown(r):
    """One answer as a reader could be given it: each comment once, and never an
    answer with no reason beside it."""
    return {**r, "evidence": list(dict.fromkeys(r["evidence"])), "reasons": r["reasons"] or [rank.reason(r["kind"], r["people"])]}


def main():
    out = lab.RUNS / rank.METHOD / "final" / "wide"
    out.mkdir(parents=True, exist_ok=True)
    for sub in lab.CITIES:
        rows = [shown(r) for r in rank.answers("r5", sub)]
        lab.save_run(rank.METHOD, "final", sub, rows)

        places = lab.load("places", sub).set_index("key")
        seeds, cands, by = set(lab.seeds(sub).key), set(lab.candidates(sub).key), defaultdict(list)
        for r in rank.r5(sub, places, 0.0):
            if r["seed"] in seeds and r["match"] in cands:
                by[r["seed"]].append(r)
        wide = [{"seed": s, "rank": i, **{k: r[k] for k in ("match", "score", "people", "kind")}}
                for s, rs in by.items() for i, r in enumerate(sorted(rs, key=lambda r: (-r["score"], r["match"]))[:WIDE], 1)]
        pd.DataFrame(wide).to_parquet(out / f"{sub}.parquet", index=False)
        print(sub, len({r["seed"] for r in rows}), "seeds", len(rows), "answers,", sum(not r["evidence"] for r in rows), "resting on a post alone; wide", len(wide),
              "over", len(by), "seeds; mostly", json.dumps(pd.Series([r["kind"] for r in rows]).value_counts(normalize=True).round(2).to_dict()), flush=True)


if __name__ == "__main__":
    main()
