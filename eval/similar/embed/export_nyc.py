"""Copy r/FoodNYC's stored vectors out of production into the local layout.

    python export_nyc.py              threads, then comments
    python export_nyc.py --count-missing   mentioned comments with no vector, and their price

Read-only and free: these were paid for once. Binary COPY, because a halfvec
is 2 KB in binary and about 11 KB as text.
"""

import argparse
import os
import struct

import numpy as np

import common as C
import store

import embed
import embedding as E

SQL = """copy (select e.{key}, e.input_hash, e.embedding
               from {table} e join {parent} p on p.id = e.{key}
               where e.model = '{model}' and p.subreddit = '{sub}') to stdout (format binary)"""
SIGNATURE = b"PGCOPY\n\xff\r\n\0"


def parse_copy(buf, dims):
    """Rows of a binary COPY of (text, text, halfvec): ids, hashes, vectors.

    A halfvec on the wire is int16 dims, int16 unused, then the values as
    big-endian halves; they are flipped to little-endian here and nothing
    else about them changes.
    """
    if buf[:11] != SIGNATURE:
        raise ValueError("not a binary COPY")
    at = 19 + struct.unpack_from(">i", buf, 15)[0]
    ids, hashes, offs = [], [], []
    while True:
        n, = struct.unpack_from(">h", buf, at)
        at += 2
        if n == -1:
            break
        if n != 3:
            raise ValueError(f"{n} columns, expected 3")
        parts = []
        for _ in range(3):
            size, = struct.unpack_from(">i", buf, at)
            parts.append((at + 4, size))
            at += 4 + size
        (a, la), (b, lb), (c, lc) = parts
        if lc != 4 + 2 * dims or struct.unpack_from(">h", buf, c)[0] != dims:
            raise ValueError(f"vector of {lc} bytes, expected {dims} dims")
        ids.append(bytes(buf[a:a + la]))
        hashes.append(bytes(buf[b:b + lb]))
        offs.append(c + 4)
    if at != len(buf):
        raise ValueError("bytes after the COPY trailer")
    return ids, hashes, offs


def export(conn, kind):
    t = store.Table(C.ROOT, C.HOME, kind.scope)
    os.makedirs(t.dir, exist_ok=True)
    raw = t.path("copy.bin")
    sql = SQL.format(key=kind.key, table=kind.table, parent=kind.scope,
                     model=E.MODEL_KEY, sub=C.HOME)
    with conn.cursor() as cur, open(raw + ".tmp", "wb") as f:
        cur.copy_expert(sql, f, size=1 << 20)
    conn.rollback()
    os.replace(raw + ".tmp", raw)
    buf = np.memmap(raw, dtype=np.uint8, mode="r")
    ids, hashes, offs = parse_copy(memoryview(buf), E.DIMS)
    ids = np.array(ids, dtype="S")
    order = np.argsort(ids)
    ids = ids[order]
    if len(np.unique(ids)) != len(ids):
        raise RuntimeError("an id came back twice")
    tmp = t.path(f"{kind.scope}.npy.tmp")
    out = np.lib.format.open_memmap(tmp, mode="w+", dtype=store.DTYPE, shape=(len(ids), E.DIMS))
    for row, j in enumerate(order):
        out[row] = buf[offs[j]:offs[j] + 2 * E.DIMS].view(">f2")
    out.flush()
    out._mmap.close()
    del out
    store._replace(tmp, t.path(f"{kind.scope}.npy"))
    store.write_npy(t.path(f"{kind.scope}_ids.npy"), ids)
    store.write_npy(t.path(f"{kind.scope}_hash.npy"), np.array(hashes, dtype="S64")[order])
    store.write_json(t.path("manifest.json"), {
        "model": E.MODEL_KEY, "dims": E.DIMS, "dtype": "<f2", "subreddit": C.HOME,
        "table": kind.scope, "count": len(ids), "failed": [], "spend_usd": 0.0,
        "source": "copied from production, not re-embedded",
        "finished_at": store.time.strftime("%Y-%m-%dT%H:%M:%SZ", store.time.gmtime())})
    buf._mmap.close()
    del buf
    os.remove(raw)
    print(f"{C.HOME} {kind.scope}: {len(ids):,} vectors", flush=True)


def count_missing(conn):
    """Mentioned r/FoodNYC comments with no vector: counted, never embedded here."""
    with conn.cursor() as cur:
        cur.execute("""
            select count(*), coalesce(sum(octet_length(coalesce(t.title, '')) + 2
                                          + octet_length(c.body)), 0)
            from comments c join threads t on t.id = c.thread_id
            where c.subreddit = %s and c.body not in ('[deleted]', '[removed]')
              and exists (select 1 from mentions m where m.comment_id = c.id)
              and not exists (select 1 from comment_embeddings e
                              where e.comment_id = c.id and e.model = %s)""",
                    (C.HOME, E.MODEL_KEY))
        n, nbytes = cur.fetchone()
        cur.execute("""select count(*) from threads t where t.subreddit = %s
                       and not exists (select 1 from thread_embeddings e
                                       where e.thread_id = t.id and e.model = %s)""",
                    (C.HOME, E.MODEL_KEY))
        th = cur.fetchone()[0]
    conn.rollback()
    tok = float(nbytes) / E.BYTES_PER_TOKEN
    print(f"{C.HOME}: {n:,} mentioned comments without a vector, about {tok / 1e6:.2f}M tokens, "
          f"${tok * E.PRICE_PER_TOKEN:.4f}; {th:,} threads without one")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--count-missing", action="store_true")
    a = ap.parse_args()
    conn = C.connect()
    if a.count_missing:
        count_missing(conn)
    else:
        for kind in (embed.THREADS, embed.COMMENTS):
            export(conn, kind)
