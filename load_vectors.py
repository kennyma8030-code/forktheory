"""Copy comment vectors made on this computer into comment_embeddings, once.

    python load_vectors.py --folder C:/Users/km/foodnyc-data/similar/vectors
    python load_vectors.py --folder ... --only FoodToronto
    python load_vectors.py --folder ... --status      counts only, writes nothing

The vectors of the cities besides New York were made for "similar places"
(eval/similar/embed) with the same model, provider and text as embed.py, and
never left that folder. Search needs them in the database, where the codes it
reads are made (serving_search.py) and where embed.py sees that these comments
are done. Buying them again would cost about a dollar and most of a night.

Safe to stop and start again: a block of comments is one transaction, and
those that already have a vector are passed over, never overwritten. A vector
is stored with the hash of the text it was made from, so a comment whose text
or title differs in the database is simply found changed, and embedded again,
by the next embed.py run.

The nearest-neighbour index on comment_embeddings must be gone first: adding a
million vectors to it takes hours and most of its memory, and nothing reads it
once search has its own codes. This refuses to start while it is there.
"""

import argparse
import json
import os
import time

import numpy as np

import db
import embedding
import subreddits

BLOCK = 4000             # about 8 MB each


def _field(name, dtype):
    return [(f"_{name}", ">i4"), (name, dtype)]


ROW = np.dtype([("fields", ">i2")] + _field("n", ">i4") + _field("vector", np.dtype(
    [("dims", ">i2"), ("zero", ">i2"), ("v", ">f2", (embedding.DIMS,))])))


class _Bytes:
    """What copy_expert reads from: a binary COPY file in memory."""

    def __init__(self, rows):
        self.data, self.at = memoryview(b"PGCOPY\n\xff\r\n\0" + b"\0" * 8 + rows.tobytes() + b"\xff\xff"), 0

    def read(self, size=-1):
        out = self.data[self.at:self.at + size if size >= 0 else None]
        self.at += len(out)
        return bytes(out)


def store(conn, ids, hashes, vectors):
    """One block, in one transaction. Returns how many rows were new."""
    with conn.cursor() as cur:
        cur.execute("select comment_id from comment_embeddings where model = %s and comment_id = any(%s)",
                    (embedding.MODEL_KEY, ids))
        have = {r[0] for r in cur.fetchall()}
        new = [i for i, c in enumerate(ids) if c not in have]
        if new:
            rows = np.zeros(len(new), ROW)
            rows["fields"], rows["_n"], rows["n"] = 2, 4, np.arange(1, len(new) + 1)
            rows["_vector"] = ROW["vector"].itemsize
            rows["vector"]["dims"], rows["vector"]["v"] = embedding.DIMS, vectors[new]
            cur.execute("create temp table if not exists arriving (n int, v halfvec) on commit delete rows")
            cur.copy_expert("copy arriving from stdin (format binary)", _Bytes(rows))
            # Ids and hashes travel as arrays beside the vectors, which COPY
            # carries at two bytes a number instead of eight or so as text.
            cur.execute("""
                insert into comment_embeddings (comment_id, model, input_hash, embedding)
                select x.id, %s, x.hash, a.v
                from unnest(%s::text[], %s::text[]) with ordinality x(id, hash, n) join arriving a on a.n = x.n
                on conflict (comment_id, model) do nothing
            """, (embedding.MODEL_KEY, [ids[i] for i in new], [hashes[i] for i in new]))
    conn.commit()
    return len(new)


def load(conn, folder, sub, say=print):
    at = os.path.join(folder, sub, "comments")
    with open(os.path.join(at, "manifest.json"), encoding="utf-8") as f:
        made = json.load(f)
    if made["model"] != embedding.MODEL_KEY or made["dims"] != embedding.DIMS:
        raise SystemExit(f"{at} holds vectors of {made['model']}, not {embedding.MODEL_KEY}")
    ids, hashes, vectors = (np.load(os.path.join(at, f"comments{x}.npy"), mmap_mode="r")
                            for x in ("_ids", "_hash", ""))
    if not len(ids) == len(hashes) == len(vectors):
        raise SystemExit(f"{at}: ids, hashes and vectors differ in number")
    began, new = time.time(), 0
    for a in range(0, len(ids), BLOCK):
        block = np.asarray(vectors[a:a + BLOCK])
        size = np.linalg.norm(block.astype(np.float32), axis=1)
        if not np.isfinite(size).all() or (np.abs(size - 1) > .01).any():
            raise SystemExit(f"{at}: a vector near row {a} is not of unit length")
        new += store(conn, [i.decode() for i in ids[a:a + BLOCK]], [_text(h) for h in hashes[a:a + BLOCK]], block)
        if a // BLOCK % 10 == 9 or a + BLOCK >= len(ids):
            say(f"  {sub}: {min(a + BLOCK, len(ids)):,} of {len(ids):,}, {new:,} new ({time.time() - began:.0f}s)")
    return new


def _text(h):
    return h.decode() if isinstance(h, bytes) else str(h)


def indexes(conn):
    """The nearest-neighbour indexes comment_embeddings has."""
    return [r[0] for r in db._read(conn, """
        select i.indexrelid::regclass::text from pg_index i
        join pg_class c on c.oid = i.indexrelid join pg_am m on m.oid = c.relam
        where i.indrelid = 'comment_embeddings'::regclass and m.amname in ('hnsw', 'ivfflat')""", ())]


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
        print("folder:", {s: len(np.load(os.path.join(args.folder, s, "comments", "comments_ids.npy"), mmap_mode="r"))
                          for s in subs})
        print("database:", dict(db._read(conn, "select model, count(*) from comment_embeddings group by 1", ())))
        print("indexes to drop first:", indexes(conn) or "none")
        return
    found = indexes(conn)
    if found:
        raise SystemExit("Drop the nearest-neighbour index first, once search no longer reads it:\n"
                         + "\n".join(f"  drop index concurrently {i};" for i in found))
    for sub in subs:
        load(conn, args.folder, sub)


if __name__ == "__main__":
    main()
