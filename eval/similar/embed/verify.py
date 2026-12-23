"""Check the local vectors, and print the numbers RESULTS.md quotes.

    python verify.py --formula             re-embed 200 stored r/FoodNYC documents and compare (paid, ~$0.0001)
    python verify.py [--city X]            ids, norms, NaNs and hashes of every finished table
    python verify.py --neighbours 10       nearest comments of a few, for a person to read
"""

import argparse
import random

import numpy as np

import common as C
import store

import embed
import embedding as E
from embed_local import fetch, query

KINDS = (embed.THREADS, embed.COMMENTS)
SEED = 20261223


def formula(n=200):
    """The proof that a vector made here is one r/FoodNYC would have had: the
    same documents, through the same call, against what production stores."""
    rng = random.Random(SEED)
    with C.LedgerBudget() as budget:
        for kind in KINDS:
            t = store.Table(C.ROOT, C.HOME, kind.scope)
            ids, vecs = t.load()
            hashes = t.hashes()
            pick = sorted(rng.sample(range(len(ids)), n // 2))
            rows = {r[0]: r for r in fetch(kind, [ids[i].decode() for i in pick])}
            items = [(i, *embed.prepare(kind, [rows[ids[i].decode()]])[0][0]) for i in pick]
            same = sum(h == hashes[i].decode() for i, _, _, h in items)
            got = E.embed_batch([txt for _, _, txt, _ in items], budget)
            new = store.to_half([v for v, _ in got]).astype(np.float64)
            old = np.stack([vecs[i] for i in pick]).astype(np.float64)
            cos = (new * old).sum(1) / np.linalg.norm(new, axis=1) / np.linalg.norm(old, axis=1)
            print(f"formula {kind.scope}: {len(items)} re-embedded, hashes equal {same}/{len(items)}, "
                  f"cosine min {cos.min():.6f} median {np.median(cos):.6f} mean {cos.mean():.6f}, "
                  f"identical float16 vectors {int((new == old).all(1).sum())}")
            low = np.argsort(cos)[:3]
            print("  lowest:", [(items[j][1], round(float(cos[j]), 6)) for j in low])
        print(f"  ${budget.spent - budget.before:.6f}")


def table(sub, kind, sample=300):
    t = store.Table(C.ROOT, sub, kind.scope)
    if not t.done():
        print(f"{sub} {kind.scope}: not finished")
        return
    ids, vecs = t.load()
    hashes = t.hashes()
    sids = ids.astype(str)
    uniq = len(np.unique(ids))
    # Against production now, not the saved plan: rows collected since the
    # plan show up as missing, and that is worth seeing.
    now = {r[0] for r in query(kind.candidates, {"after": "", "subs": [sub], "limit": None})}
    have = set(sids)
    bad, lo, hi, over = 0, 9.0, 0.0, 0
    for i in range(0, len(ids), 20000):
        b = vecs[i:i + 20000].astype(np.float32)
        norm = np.sqrt((b.astype(np.float64) ** 2).sum(1))
        bad += int((~np.isfinite(norm) | (norm == 0)).sum())
        lo, hi = min(lo, norm.min()), max(hi, norm.max())
        over += int((np.abs(norm - 1) > 1e-3).sum())
    pick = sorted(random.Random(SEED).sample(range(len(ids)), min(sample, len(ids))))
    rows = fetch(kind, [sids[i] for i in pick])
    fresh = {r[0]: E.input_hash(kind.fmt(r[1], r[2])) for r in rows}
    ok = sum(fresh.get(sids[i]) == hashes[i].decode() for i in pick)
    print(f"{sub + ' ' + kind.scope:24} rows {len(ids):8,} unique {uniq:8,} sorted {bool((ids[1:] > ids[:-1]).all())} "
          f"failed {len(store.read_json(t.path('manifest.json'))['failed'])} "
          f"missing vs prod now {len(now - have)} extra {len(have - now)} "
          f"NaN/zero {bad} norm {lo:.5f}..{hi:.5f} (off by >0.001: {over}) hashes {ok}/{len(pick)}", flush=True)


def text_of(cid):
    [(title, body)] = query("""select t.title, c.body from comments c join threads t on t.id = c.thread_id
                               where c.id = %s""", (cid,))
    return f"[{title[:70]}] {' '.join(body.split())[:160]}"


def neighbours(n):
    """Within its own city, from another thread: a comment's nearest are
    otherwise its thread-mates, which share its title and prove little."""
    rng = random.Random(SEED)
    cities = [c for c in (*C.CITIES, C.HOME) if store.Table(C.ROOT, c, "comments").done()]
    for j in range(n):
        sub = cities[j % len(cities)]
        ids, vecs = store.Table(C.ROOT, sub, "comments").load()
        while True:
            i = rng.randrange(len(ids))
            if len(query("select body from comments where id = %s", (ids[i].decode(),))[0][0]) > 60:
                break
        q = vecs[i].astype(np.float32)
        cos = np.concatenate([vecs[k:k + 20000].astype(np.float32) @ q for k in range(0, len(ids), 20000)])
        top = np.argsort(-cos)[:200]
        cids = [ids[t].decode() for t in top]
        thread = dict(query("select id, thread_id from comments where id = any(%s)", (cids,)))
        own = thread[ids[i].decode()]
        print(f"\n{sub} {ids[i].decode()}: {text_of(ids[i].decode())}")
        near = [(t, c) for t, c in zip(top, cids) if thread[c] != own][:3]
        print(f"   ({sum(1 for c in cids[:20] if thread[c] == own) - 1} of the nearest 19 are from its own thread)")
        for t, c in near:
            print(f"   {cos[t]:.3f} {text_of(c)}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--formula", action="store_true")
    ap.add_argument("--neighbours", type=int)
    ap.add_argument("--city", action="append")
    a = ap.parse_args()
    C.load_env()
    if a.formula:
        formula()
    elif a.neighbours:
        neighbours(a.neighbours)
    else:
        for sub in a.city or (*C.CITIES, C.HOME):
            for kind in KINDS:
                table(sub, kind)
