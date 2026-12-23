"""How many neighbours does production's index hand back before it gives up?

    python scan_limit.py

Read-only, five queries. hnsw.max_scan_tuples (20,000) is one limit; the
other is memory, work_mem * hnsw.scan_mem_multiplier, and whichever comes
first ends the search. After either one the scan only empties what it has
already looked at, so the rows returned are the elements it saw. Compared
with the exact answer from the local copy, this says how deep the list is
still right.
"""

import random
import time

import numpy as np

import common as C
import store

import embedding as E

if __name__ == "__main__":
    conn = C.connect()
    ids, vecs = store.Table(C.ROOT, C.HOME, "comments").load()
    _, tvecs = store.Table(C.ROOT, C.HOME, "threads").load()
    with conn.cursor() as cur:
        for name in ("work_mem", "hnsw.scan_mem_multiplier", "hnsw.max_scan_tuples", "hnsw.ef_search"):
            cur.execute("select '[1]'::halfvec(1)")     # loads the extension, and its settings
            cur.execute("select current_setting(%s)", (name,))
            print(name, cur.fetchone()[0])
        cur.execute("set local hnsw.iterative_scan = relaxed_order")
        cur.execute("set local enable_seqscan = off")
        cur.execute("set local enable_sort = off")
        cur.execute("set local statement_timeout = '30s'")
        for i in random.Random(7).sample(range(len(tvecs)), 5):
            q = tvecs[i].astype(np.float32)
            began = time.time()
            cur.execute(f"""select comment_id from comment_embeddings where model = '{E.MODEL_KEY}'
                            order by embedding <=> %s::halfvec({E.DIMS}) limit 100000""", (E.to_pgvector(q),))
            got = [r[0].encode() for r in cur.fetchall()]
            took = time.time() - began
            cos = np.concatenate([vecs[k:k + 20000].astype(np.float32) @ q for k in range(0, len(ids), 20000)])
            order = ids[np.argsort(-cos)[:20000]]
            seen = set(got)
            recall = {k: round(sum(x in seen for x in order[:k]) / k, 3) for k in (100, 1000, 3000, 5000, 10000, 20000)}
            print(f"{len(got):,} rows in {took:.1f}s; share of the true nearest k among them: {recall}")
    conn.rollback()
