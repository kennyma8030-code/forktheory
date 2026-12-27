"""Split the written queries into a dev half and a held-out half.

    python split.py all_queries.json all_paraphrases.json

The unsplit files stay out of this folder, because whoever tunes the search
may read everything here except queries_heldout.json.

Each type is cut exactly in half. Inside a type every city is cut in half
too, and where a city has an odd number the spare query goes to whichever
half keeps the city's own total even, so neither half leans to one city.
What goes where is otherwise chance, from a fixed seed.
"""
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

SEED = 20261227
HERE = Path(__file__).resolve().parent


def halve(rows, kind, rng):
    """Return the ids of the dev half, balanced over (kind, city) cells."""
    cells = defaultdict(list)
    for row in rows:
        cells[kind(row), row["sub"]].append(row["id"])
    for ids in cells.values():
        rng.shuffle(ids)
    kinds = sorted({k for k, _ in cells})
    subs = sorted({s for _, s in cells})
    odd = {k: [s for s in subs if len(cells.get((k, s), [])) % 2] for k in kinds}

    # Hand out the spare queries: half of each type's to dev, drawn again
    # until every city is as even as its total allows.
    while True:
        extra = {k: set(rng.sample(odd[k], (len(odd[k]) + rng.randint(0, 1)) // 2))
                 for k in kinds}
        lean = Counter()
        for k in kinds:
            for s in odd[k]:
                lean[s] += 1 if s in extra[k] else -1
        if all(abs(lean[s]) <= 1 for s in subs) and abs(sum(lean.values())) <= 1:
            break

    dev = set()
    for (k, s), ids in cells.items():
        dev.update(ids[: len(ids) // 2 + (s in extra[k])])
    return dev


def write(path, rows):
    lines = ",\n".join(json.dumps(r, ensure_ascii=False) for r in rows)
    path.write_text(f"[\n{lines}\n]\n", encoding="utf-8", newline="\n")


def main(queries_path, paraphrases_path):
    rng = random.Random(SEED)
    queries = json.loads(Path(queries_path).read_text(encoding="utf-8"))
    dev = halve(queries, lambda r: r["type"], rng)
    write(HERE / "queries_dev.json", [r for r in queries if r["id"] in dev])
    write(HERE / "queries_heldout.json", [r for r in queries if r["id"] not in dev])

    groups = json.loads(Path(paraphrases_path).read_text(encoding="utf-8"))
    dev = halve(groups, lambda r: "paraphrase", rng)
    write(HERE / "paraphrases.json",
          [{**g, "split": "dev" if g["id"] in dev else "heldout"} for g in groups])


if __name__ == "__main__":
    main(*sys.argv[1:3])
