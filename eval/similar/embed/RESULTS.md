# The other cities' vectors, on disk

2026-12-23. Every qualifying comment and thread of the six other cities now
has a vector made with r/FoodNYC's formula, in
`C:\Users\km\foodnyc-data\similar\vectors` (its README says how to load
them). Nothing was written to production.

| city | comments | threads | cost |
|---|---|---|---|
| FoodSanDiego | 84,302 | 5,605 | $0.0379 |
| FoodToronto | 124,862 | 22,830 | $0.0691 |
| denverfood | 129,441 | 11,019 | $0.0629 |
| austinfood | 178,390 | 15,074 | $0.0869 |
| FoodLosAngeles | 278,682 | 18,390 | $0.1352 |
| chicagofood | 311,704 | 23,047 | $0.1538 |
| **total** | **1,107,381** | **95,965** | **$0.5458** |
| FoodNYC (copied, not bought) | 214,943 | 44,657 | |

The dry run projected $0.5512. No row failed. Two requests were retried and
their first tries are counted as if billed. The checks below cost $0.00015
more: $0.5461 in all, by the ledger.

r/FoodNYC has 117,471 mentioned comments with no vector yet, about 5.42M
tokens or $0.054, and 456 threads. They were left alone.

## Checks

- **Same formula.** 100 r/FoodNYC comments and 100 threads embedded again
  and compared with production's vectors: cosine 1.000000 at worst, and 186 of the
  200 identical in every float16. All 200 hashes equal.
- **Rows.** In all twelve tables every id embed.py would pick is there
  once, with none extra, against production after the run.
- **Vectors.** No NaN or zero; norms 0.99975 to 1.00024.
- **Hashes.** 300 random rows a table, recomputed from production's text:
  all equal.
- **Neighbours read by eye** (14 comments, `verify.py --neighbours 14`, own
  thread left out). About ten are plainly right: Poppies finds Poppies,
  Coasterra finds Coasterra, Corvus finds Corvus, a restricted diet finds
  picky eaters and allergies. The poor ones are comments that say little
  ("Me hungry", a rat emoji), which match on mood.
- **What to know before using them.** The thread's title is part of a
  comment's text, so a comment's nearest are mostly its own thread: in 10 of
  the 14, at least 12 of the nearest 19, and in 4 all 19. Any similarity
  built on comment vectors should leave out pairs from one thread, or it
  will measure who was named in the same thread.

## What sharing one index would do to r/FoodNYC's search

`dilution.py`, exact search over all 1,322,324 comments, 16.3% of them
r/FoodNYC's. Depth is how far down the all-city list the 100th or 1,000th
r/FoodNYC comment is.

| queries | to 100: median / p90 / max | to 1,000: median / p90 / max | over 20,000 |
|---|---|---|---|
| 400 r/FoodNYC threads | 221 / 914 / 2,435 | 2,917 / 8,567 / 17,132 | none |
| the same, own comments left out | 224 / 921 / 2,728 | 2,917 / 8,567 / 17,317 | none |
| 40 typed searches, as the site sends them | 170 / 354 / 584 | 1,926 / 3,150 / 4,295 | none |

So the 20,000 limit is not what would break first. Two other things are:

1. **The site's search does not filter by city until after it has its 500
   nearest** (`queries.semantic_matches`: `near` has no subreddit). With
   every city in the index, a typed search would keep a median of 280 of
   those 500, 145 at the tenth percentile and 81 at worst. The rest would
   be thrown away and nothing would say so. No iterative scan helps there.
2. **The index's list is already thin long before 20,000.** On today's
   r/FoodNYC-only index (`scan_limit.py`, five queries), a scan run to its
   limit had seen 96 to 99% of the true nearest 1,000, 85 to 92% of the
   nearest 5,000, and 72 to 80% of the nearest 10,000. Ask's meaning search
   does filter by city in the scan, and would now be working at those
   depths, with its narrower filters on top.

The threads are Reddit titles, which often say NYC, and that keeps other
cities away; the typed searches carry an instruction that names New York
City. A query without either would do worse than these numbers.

## If they are to go into production

First, whether they should. Similar restaurants needs only what is computed
from the vectors (a table of neighbours), and that is a few megabytes. The
vectors themselves are needed only for meaning search in the other cities.

For that, use tables of their own, `city_comment_embeddings` and
`city_thread_embeddings`, partitioned by subreddit with one HNSW index per
partition. `load_to_production.py` does it, without paying again; it is
**not run**, prints its plan by default, and was tried only on a throwaway
local Postgres 16, 25 rows, where the vectors came back bit for bit and the
planner used the one city's index.

- r/FoodNYC's table, index, queries and `embed.py` do not change, so its
  search cannot get worse, except by sharing memory and disk.
- A city's query names its subreddit and model as literals and reads one
  small graph with nothing to filter out.
- Not a `subreddit` column and partial indexes on `comment_embeddings`: the
  existing index is partial on `model` alone, so it would take in every new
  row until it was rebuilt and every r/FoodNYC query changed.
- Do **not** set `EMBED_SUBREDDITS`, or run `embed.py --subreddit`, for
  another city: that writes into the shared table and index.

**Disk: about 7.0 GB** (6.4 comments, 0.55 threads), from r/FoodNYC's
measured 5.8 KB a row, table, key and index together. The database is 10 GB
today. The load and the index builds also write about as much again in WAL,
so have about 15 GB free on the volume; that part is an estimate. The
largest graph is about 850 MB, so give the build 1 GB of
`maintenance_work_mem`.

Still to be built if so: the new rows a day brings to those cities (`embed.py`
and the poller know only the shared tables), and search code that reads the
new tables. `embedding.QUERY_TASK` names New York City; every city's queries
would need a decision about that sentence.

## Running it

    python embed_local.py --dry-run     # any venv with numpy, psycopg2, requests
    python embed_local.py               # resumes; does nothing when all is done
    python export_nyc.py                # refresh r/FoodNYC's copy
    python verify.py
    python dilution.py

`TEST_DATABASE_URL=... python -m pytest tests/test_embed_local.py` runs the
tests; without numpy they are skipped.
