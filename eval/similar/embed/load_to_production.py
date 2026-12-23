"""Put the local vectors into Postgres, without paying for them again.

NOT RUN. Loading them is the owner's decision (RESULTS.md has the case).

    python load_to_production.py                 the plan: DDL, rows, disk; connects to nothing
    LOAD_DATABASE_URL=... python load_to_production.py --write
    LOAD_DATABASE_URL=... python load_to_production.py --write --index

It never reads .env or DATABASE_URL: the target is named by hand, so running
it by accident cannot reach production.

They go into tables of their own, one partition per city, and not into
comment_embeddings. The live r/FoodNYC search walks an index that is partial
on `model` alone, and takes its 500 nearest comments before it looks at the
city. Under the same model key, another city's rows would enter that index
the moment they were inserted. Here r/FoodNYC's table, index and queries are
untouched, and each city gets a small graph holding nothing but itself. A
query names its city as a literal so that only its partition is read:

    where subreddit = 'chicagofood' and model = '<MODEL_KEY>'
    order by embedding <=> ... limit ...

These tables are caches like the others: drop them and nothing is lost.
Resumable: rows already there are skipped, each batch is its own commit.
"""

import argparse
import io
import os
import re
import struct

import common as C
import store

import embedding as E

SCOPES = {"threads": ("city_thread_embeddings", "thread_id"),
          "comments": ("city_comment_embeddings", "comment_id")}
BATCH = 10000
# Measured on r/FoodNYC's tables on 2026-12-23: table with TOAST, primary key
# and HNSW index, over 214,943 comments and 44,657 threads.
BYTES_PER_ROW = {"comments": (636108800 + 26632192 + 585236480) / 214943,
                 "threads": (132186112 + 5226496 + 118251520) / 44657}


def partition(table, sub):
    return f"{table}_{re.sub(r'[^a-z0-9]+', '_', sub.lower())}"


def ddl(table, key, cities):
    """No foreign key to comments or threads, unlike the r/FoodNYC tables:
    adding one takes a lock that stops the poller's writes to them, and a
    vector whose comment is gone is dropped by the join every reader makes."""
    out = [f"""create table if not exists {table} (
  subreddit   text not null,
  {key}  text not null,
  model       text not null,
  input_hash  text not null,
  embedding   halfvec({E.DIMS}) not null,
  embedded_at timestamptz not null default now(),
  primary key (subreddit, {key}, model)
) partition by list (subreddit)"""]
    out += [f"create table if not exists {partition(table, c)} partition of {table} for values in ('{c}')"
            for c in cities]
    return out


def index_sql(table, sub):
    """Built after the load: a graph kept up through 300,000 inserts is far
    slower than one built once. Not CONCURRENTLY, because nothing reads
    these tables yet, and serial, because of Railway's small /dev/shm."""
    p = partition(table, sub)
    return (f"create index if not exists {p}_hnsw on {p} "
            f"using hnsw (embedding halfvec_cosine_ops) where model = '{E.MODEL_KEY}'")


def copy_rows(sub, ids, hashes, vecs):
    """Binary COPY of (subreddit, id, model, input_hash, embedding)."""
    f = io.BytesIO()
    f.write(b"PGCOPY\n\xff\r\n\0" + struct.pack(">ii", 0, 0))
    s, m = sub.encode(), E.MODEL_KEY.encode()
    head = struct.pack(">ihh", 4 + 2 * E.DIMS, E.DIMS, 0)
    for i, h, v in zip(ids, hashes, vecs.astype(">f2")):
        f.write(struct.pack(">h", 5))
        for part in (s, bytes(i), m, bytes(h)):
            f.write(struct.pack(">i", len(part)) + part)
        f.write(head + v.tobytes())
    f.write(struct.pack(">h", -1))
    f.seek(0)
    return f


def load(conn, table, key, sub, scope, root=C.ROOT, log=print):
    import numpy as np
    t = store.Table(root, sub, scope)
    man = store.read_json(t.path("manifest.json"))
    if man is None or man["model"] != E.MODEL_KEY or man["dims"] != E.DIMS:
        raise SystemExit(f"{sub} {scope}: not finished, or made with another model")
    ids, vecs = t.load()
    hashes = t.hashes()
    with conn.cursor() as cur:
        cur.execute(f"select {key} from {table} where subreddit = %s and model = %s", (sub, E.MODEL_KEY))
        have = np.array([r[0].encode() for r in cur.fetchall()], dtype=ids.dtype)
    conn.commit()
    todo = np.flatnonzero(~np.isin(ids, have))
    for at in range(0, len(todo), BATCH):
        rows = todo[at:at + BATCH]
        with conn.cursor() as cur:
            cur.copy_expert(f"copy {table} (subreddit, {key}, model, input_hash, embedding) "
                            f"from stdin (format binary)", copy_rows(sub, ids[rows], hashes[rows], vecs[rows]))
        conn.commit()
    log(f"{sub} {scope}: {len(todo):,} loaded, {len(have):,} were there")
    return len(todo)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--index", action="store_true", help="build the HNSW indexes after loading")
    ap.add_argument("--index-mem", default="1GB", help="maintenance_work_mem; the largest graph is about 850 MB")
    ap.add_argument("--city", action="append", choices=C.CITIES)
    a = ap.parse_args()
    cities = a.city or C.CITIES
    if not re.fullmatch(r"\d+(kB|MB|GB)", a.index_mem):
        raise SystemExit("--index-mem must look like 1GB")

    if not a.write:
        total = 0
        for scope, (table, key) in SCOPES.items():
            print(";\n".join(ddl(table, key, cities)) + ";")
            for c in cities:
                man = store.read_json(store.Table(C.ROOT, c, scope).path("manifest.json"))
                n = man["count"] if man else 0
                total += n * BYTES_PER_ROW[scope]
                print(f"-- {c} {scope}: {n:,} rows, about {n * BYTES_PER_ROW[scope] / 1e9:.2f} GB with its index")
                print(index_sql(table, c) + ";")
        print(f"-- about {total / 1e9:.1f} GB in all, and as much again in WAL while it runs")
        return

    url = os.environ.get("LOAD_DATABASE_URL")
    if not url:
        raise SystemExit("set LOAD_DATABASE_URL to the database to write to; .env is not read")
    import psycopg2
    conn = psycopg2.connect(url)
    with conn.cursor() as cur:
        cur.execute("set lock_timeout = '5s'")
        for table, key in SCOPES.values():
            for stmt in ddl(table, key, C.CITIES):
                cur.execute(stmt)
    conn.commit()
    for scope, (table, key) in SCOPES.items():
        for c in cities:
            load(conn, table, key, c, scope)
    if a.index:
        with conn.cursor() as cur:
            cur.execute(f"set maintenance_work_mem = '{a.index_mem}'")
            cur.execute("set max_parallel_maintenance_workers = 0")
            conn.commit()
            for scope, (table, _) in SCOPES.items():
                for c in cities:
                    cur.execute(index_sql(table, c))
                    conn.commit()
                    print(f"index on {partition(table, c)} built")


if __name__ == "__main__":
    main()
