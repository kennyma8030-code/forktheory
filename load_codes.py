"""Make the search codes of comments whose vectors are on this computer, once.

    python serving_search.py                   first: it says which comments count
    python load_codes.py --folder C:/Users/km/foodnyc-data/similar/vectors
    python load_codes.py --folder ... --only FoodToronto
    python load_codes.py --folder ... --status     counts only, writes nothing

The vectors of the cities besides New York were made for "similar places"
(eval/similar/embed) with the same model, provider and text as embed.py, and
never left that folder. Search reads a comment's vector as a code of 320 bytes
(app/searchcodec.py), so only the codes go to the database: 290 MB for the six
cities, where the vectors would be 2.5 GB. It also leaves comment_embeddings
to r/FoodNYC. Ask still walks that table's index, which knows nothing of
cities, and a million rows more would slow it and spoil what it finds.

Safe to stop and start again: a comment that has a code is passed over. A new
codec needs this run again, and so the folder kept: buying the vectors anew
would cost about a dollar and most of a night.
"""

import argparse
import json
import os
import time

from app import searchcodec          # before numpy: see app/__init__.py

import numpy as np

import db
import embedding
import serving_search
import subreddits

BLOCK = 4 * serving_search.RUN       # comments coded and written at once: 130 MB read


def _open(folder, sub):
    """(comment ids, vectors) of one city's folder."""
    at = os.path.join(folder, sub, "comments")
    with open(os.path.join(at, "manifest.json"), encoding="utf-8") as f:
        made = json.load(f)
    if made["model"] != embedding.MODEL_KEY or made["dims"] != embedding.DIMS:
        raise SystemExit(f"{at} holds vectors of {made['model']}, not {embedding.MODEL_KEY}")
    ids, vectors = (np.load(os.path.join(at, f"comments{x}.npy"), mmap_mode="r") for x in ("_ids", ""))
    if len(ids) != len(vectors):
        raise SystemExit(f"{at}: ids and vectors differ in number")
    return ids, vectors


def _hashes(conn, ids):
    """What the packs know the comments as: hashtextextended of each id."""
    return np.array([h for a in range(0, len(ids), 50_000) for (h,) in db._read(conn, """
        select hashtextextended(id, 0) from unnest(%s::text[]) with ordinality x(id, n) order by n""",
        ([i.decode() for i in ids[a:a + 50_000]],))], np.int64)


def load(conn, folder, sub, say=print, part="serve"):
    """Code and store what one of the city's packs counts and has no code of:
    "serve" is what the search box reads, "against" the comments that knock a
    place, for Ask. Returns how many comments that was."""
    want, codec, began = serving_search._comments(conn, sub, part), searchcodec.codec(), time.time()
    if want is None:
        raise SystemExit(f"{sub} has no pack yet: run serving_search.py first")
    ids, vectors = _open(folder, sub)
    hashes = _hashes(conn, ids)
    todo = np.flatnonzero(np.isin(hashes, want[0]) & ~np.isin(hashes, serving_search.coded(conn, sub, codec, part)))
    todo = todo[np.unique(hashes[todo], return_index=True)[1]]
    todo.sort()
    for a in range(0, len(todo), BLOCK):
        rows = todo[a:a + BLOCK]
        codes = []
        for b in range(0, len(rows), 4000):
            v = np.asarray(vectors[rows[b:b + 4000]], np.float32)
            if not (np.abs(np.linalg.norm(v, axis=1) - 1) < .01).all():
                raise SystemExit(f"{sub}: a vector near row {rows[b]} is not of unit length")
            codes.append(codec.encode(v))
        serving_search._append(conn, sub, codec, hashes[rows], np.vstack(codes), part)
        say(f"  {sub} {part}: {min(a + BLOCK, len(todo)):,} of {len(todo):,} ({time.time() - began:.0f}s)")
    return len(todo)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--folder", required=True)
    ap.add_argument("--only", help="comma-separated subreddits (default: every one but New York with a finished folder)")
    ap.add_argument("--status", action="store_true", help="say what there is and stop")
    args = ap.parse_args()
    there = [s for s in subreddits.SUBREDDITS
             if os.path.exists(os.path.join(args.folder, s, "comments", "manifest.json"))]
    subs = subreddits.parse(args.only, there) if args.only else [s for s in there if s != subreddits.HOME]
    conn = db.connect()
    if args.status:
        for sub, part in ((s, p) for s in subs for p in serving_search.PARTS):
            want = serving_search._comments(conn, sub, part)
            print(f"  {sub} {part}: {len(_open(args.folder, sub)[0]):,} vectors, "
                  f"{'no pack' if want is None else format(len(want[0]), ',') + ' comments count'}, "
                  f"{len(serving_search.coded(conn, sub, searchcodec.codec(), part)):,} have a code")
        return
    for sub, part in ((s, p) for s in subs for p in serving_search.PARTS):
        print(f"  {sub} {part}: {load(conn, args.folder, sub, part=part):,} comments coded", flush=True)


if __name__ == "__main__":
    main()
