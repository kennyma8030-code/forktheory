"""Embed the other cities' comments and threads onto this machine's disk.

    python embed_local.py --check                 one tiny request: does the routing still work
    python embed_local.py --dry-run               plan the rows, price them; no API call
    python embed_local.py                         every city's threads, then every city's comments
    python embed_local.py --city FoodSanDiego --scope comments

The same rows, text, model and routing as embed.py (its Kind objects,
prepare and embed_items are used as they are), but production is only read:
the live search walks one vector index that knows nothing of cities, so
putting a million other-city vectors into it is a decision of its own
(RESULTS.md). Resumable: re-run the same command. The cap is across every
run (common.LedgerBudget).
"""

import argparse
import concurrent.futures as cf
import threading
import time

import psycopg2

import common as C
import store

import embed
import embedding as E

WORKERS = 8         # requests at once; the benchmark ran 8 on this model
SHARDS_AT_ONCE = 2  # also the number of database connections
PAGE = 20000

_tls = threading.local()


def query(sql, params):
    """One read on this thread's connection, reconnecting if it was dropped."""
    for attempt in range(5):
        try:
            conn = getattr(_tls, "conn", None)
            if conn is None or conn.closed:
                conn = _tls.conn = C.connect()
            with conn.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall()
            conn.rollback()     # never idle in a transaction on production
            return rows
        except (psycopg2.OperationalError, psycopg2.InterfaceError):
            _tls.conn = None
            if attempt == 4:
                raise
            time.sleep(2 ** attempt)


def plan(table, kind):
    """embed.py's own candidate query, with no page limit, fixed on disk."""
    ids = table.plan()
    if ids is None:
        rows = query(kind.candidates, {"after": "", "subs": [table.subreddit], "limit": None})
        ids = table.plan([r[0] for r in rows])
    return ids


def fetch(kind, ids):
    """(id, field a, field b, sql hash), as embed.select_todo reads them."""
    return query(f"""select src.id, src.a, src.b,
                            encode(sha256(convert_to(src.txt, 'UTF8')), 'hex')
                     from ({kind.source}) src order by src.id collate "C" """, {"ids": list(ids)})


def tables(cities, scope):
    """Threads of every city first: the similarity work needs those soonest."""
    kinds = {"both": (embed.THREADS, embed.COMMENTS), "threads": (embed.THREADS,),
             "comments": (embed.COMMENTS,)}[scope]
    return [(store.Table(C.ROOT, city, k.scope), k) for k in kinds for city in cities]


def dry_run(todo):
    total = left = 0.0
    print(f"{'':28} {'rows':>9} {'est tokens':>12} {'projected':>10}")
    for table, kind in todo:
        ids = plan(table, kind)
        nbytes = n = 0
        for i in range(0, len(ids), PAGE):
            [(c, b)] = query(f"""select count(*), coalesce(sum(octet_length(src.txt)), 0)
                                 from ({kind.source}) src""", {"ids": ids[i:i + PAGE]})
            n += c
            nbytes += float(b)
        usd = nbytes / E.BYTES_PER_TOKEN * E.PRICE_PER_TOKEN
        total += usd
        left += 0 if table.done() else usd
        print(f"{table.subreddit + ' ' + kind.scope:28} {n:9,} {nbytes / E.BYTES_PER_TOKEN:12,.0f} "
              f"${usd:9.4f}" + ("" if n == len(ids) else f"  ({len(ids):,} planned)"), flush=True)
    print(f"total ${total:.4f}, still to do ${left:.4f}, "
          f"spent so far ${C.replay(C.LEDGER)[0]:.4f}, cap ${C.CAP_USD:.2f}")


def do_shard(table, kind, k, ids, budget, pool, stop, guard):
    if stop.is_set():
        return 0
    rows = fetch(kind, ids)
    items, drift = embed.prepare(kind, rows)
    failed = [(i, msg) for i, _, msg in drift]
    seen = {r[0] for r in rows}
    failed += [(i, "gone from the database since the plan") for i in ids if i not in seen]
    futures = [pool.submit(embed.embed_items, items[i:i + E.DOC_BATCH], budget, stop, guard,
                           E.ATTEMPTS, E.TIMEOUT)
               for i in range(0, len(items), E.DOC_BATCH)]
    got, why = [], None
    for f in futures:           # in order, so the shard stays sorted by id
        results, reason = f.result()
        got += results
        why = why or reason
    if why is not None:
        raise why
    if len(got) != len(items):  # another shard stopped the run part-way through this one
        return 0
    good = [(i, h, v) for i, h, v, _ in got if v is not None]
    failed += [(i, err) for i, _, v, err in got if v is None]
    table.write_shard(k, [g[0] for g in good], [g[1] for g in good],
                      store.to_half([g[2] for g in good]).reshape(-1, E.DIMS), failed)
    return len(good)


def run_table(table, kind, budget, workers):
    if table.done():
        print(f"{table.subreddit} {kind.scope}: already done", flush=True)
        return
    ids = plan(table, kind)
    pending = table.pending()
    began, before, n = time.time(), budget.spent, 0
    print(f"{table.subreddit} {kind.scope}: {len(ids):,} rows, {len(pending)} shard(s) to do", flush=True)
    stop, guard = threading.Event(), embed.RejectGuard()
    with cf.ThreadPoolExecutor(workers) as pool, cf.ThreadPoolExecutor(SHARDS_AT_ONCE) as shards:
        futures = [shards.submit(do_shard, table, kind, k, part, budget, pool, stop, guard)
                   for k, part in pending]
        try:
            for i, f in enumerate(cf.as_completed(futures), 1):
                n += f.result()
                if i % 10 == 0 or i == len(futures):
                    print(f"  {n:,} embedded, ${budget.spent:.4f} spent in all, "
                          f"{n / (time.time() - began):.0f}/s, "
                          f"{budget.possibly_billed} attempt(s) charged at estimate", flush=True)
        except BaseException:
            stop.set()
            shards.shutdown(wait=True, cancel_futures=True)
            raise
        finally:
            # For the manifest, and for reading. The ledger is the money: a
            # process killed outright never gets here, but its requests are there.
            spend = store.read_json(table.path("spend.json"), 0.0) + budget.spent - before
            store.write_json(table.path("spend.json"), spend)
    count, failed = table.consolidate({
        "model": E.MODEL_KEY, "dims": E.DIMS, "dtype": "<f2", "subreddit": table.subreddit,
        "table": kind.scope, "spend_usd": round(spend, 6), "source": "embed_local.py"})
    table.drop_shards()
    print(f"{table.subreddit} {kind.scope}: done, {count:,} vectors, {len(failed)} failed, "
          f"${spend:.4f}, {(time.time() - began) / 60:.1f} min", flush=True)


def check():
    with C.LedgerBudget() as budget:
        [(vec, err)] = E.embed_batch(["NYCEats routing check"], budget)
        print(f"routing ok: {len(vec) if vec else err} dims from {E.ENDPOINT}, "
              f"${budget.spent - budget.before:.8f}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--city", action="append", choices=C.CITIES)
    ap.add_argument("--scope", choices=("both", "threads", "comments"), default="both")
    ap.add_argument("--workers", type=int, default=WORKERS)
    a = ap.parse_args()
    C.load_env()
    if a.check:
        return check()
    todo = tables(a.city or C.CITIES, a.scope)
    if a.dry_run:
        return dry_run(todo)
    with C.LedgerBudget() as budget:
        for table, kind in todo:
            run_table(table, kind, budget, a.workers)
        print(f"spent ${budget.spent - budget.before:.4f} this run, ${budget.spent:.4f} in all")


if __name__ == "__main__":
    main()
