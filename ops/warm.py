"""Read what a release needs into Postgres's memory, gently, before it starts.

    python -u ops/warm.py            2.5 minutes for 7 GB
    python -u ops/warm.py --dry-run  what it would read, and nothing else

For the hour of a release that builds the scores anew, once Postgres's memory
limit has been raised (8 GB; docs/handoffs/release-scores.md). The build reads
every mention and comment, and from a cold disk it and the visitors wait for
each other: half of the place pages failed for ten minutes in the rehearsal,
and none with all of it in memory.

Reads only, 32 MB at a time with a rest after each, so that visitors get the
disk in between; the small tables and all indexes come first, because the
pages of today ask for those most. It needs the extension pg_prewarm, which
comes with Postgres, and takes it away again if it was not there.
"""

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import db

# Vectors, which only a search reads, and tables no page reads. The build goes
# through extraction_state once, and a gigabyte and a half of it here would
# push out what the pages need.
SKIP = ("comment_embeddings", "extraction_state", "thread_embeddings", "extract_chunks", "extract_batches",
        "rss_comments", "rss_threads", "search_log", "users", "user_places",
        "collections", "collection_places", "collection_saves")
STEP = 4096      # blocks of 8 kB

PARTS = """
select c.oid, c.relname, pg_relation_size(c.oid) / 8192 as blocks
from pg_class c
left join pg_index i on i.indexrelid = c.oid
left join pg_class t on t.oid = i.indrelid
where c.relnamespace = 'public'::regnamespace and c.relkind in ('r', 'm', 'i')
  and pg_relation_size(c.oid) > 0
  and coalesce(t.relname, c.relname) <> all(%s)
  and c.relname <> 'comments_root_idx'
order by c.relkind = 'r' and c.relname in ('comments', 'mentions'), 3"""


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--rest", type=float, default=0.4, help="seconds between two reads (default 0.4)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    conn = db.connect()
    conn.autocommit = True
    began = time.time()
    with conn.cursor() as cur:
        cur.execute(PARTS, (list(SKIP),))
        parts = cur.fetchall()
        total = sum(blocks for _, _, blocks in parts) * 8192 / 1e9
        print(f"{len(parts)} tables and indexes, {total:.1f} GB")
        if args.dry_run:
            return
        cur.execute("select exists (select 1 from pg_extension where extname = 'pg_prewarm')")
        had = cur.fetchone()[0]
        cur.execute("create extension if not exists pg_prewarm")
        try:
            for oid, name, blocks in parts:
                for first in range(0, blocks, STEP):
                    cur.execute("select pg_prewarm(%s::oid::regclass, 'read', 'main', %s, %s)",
                                (oid, first, min(first + STEP, blocks) - 1))
                    time.sleep(args.rest)
                if blocks > STEP:
                    print(f"  {name} ({time.time() - began:.0f}s)")
        finally:
            if not had:
                cur.execute("drop extension pg_prewarm")
    print(f"read in {time.time() - began:.0f}s")


if __name__ == "__main__":
    main()
