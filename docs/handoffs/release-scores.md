# Runbook: a release that builds the scores anew

For the first release of the scores kept up to date from a list of changes,
and of the tables made from them (lists, places, search). Every step writes to
production or changes Railway, so each needs the owner's go-ahead. Rehearsed
four times on December 27, 2026 on a copy of production with three people
browsing. From the end of the warming on, one page of one place failed to load
in all four together; without the memory every second place page failed.

What makes it unnoticed is memory. The build reads 8 GB, and at 1.5 GB it
pushes out what the pages need and shares a slow disk with them. 8 GB is the
size to use; 6 GB held for the pages but not for the old search, and at 4 GB
place pages failed again. Going slower does not help, because what the
visitors need is pushed out either way.

Pick a quiet hour that is not 09:00 UTC (the daily extraction). Run the
scripts from a checkout of what is being released, with production's
`DATABASE_URL`.

1. Postgres's memory limit in Railway: 8 GB. No restart. Check that the
   volume has 3 GB free.
2. `python -u ops/warm.py` (2.5 minutes at 80 MB/s, longer on a slower
   disk). The pages get faster while it runs.
3. The index the poller's boot would otherwise make while comments cannot be
   written:

       create index concurrently if not exists comments_orphans_idx
         on comments (subreddit, thread_id) where depth is null;

4. The website's settings in Railway, which reads neither the Procfile nor
   railway.web.json: start command
   `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1 --timeout-keep-alive 120`,
   memory limit 1 GB, `DB_POOL_MAX` unset or 20. One process with everything
   joined holds about 400 MB of its own under 200 visitors; two need more
   than the gigabyte.
5. At once, before the memory is used for something else: push. The site and
   the poller deploy together. The new site answers from the old tables until
   the new ones are there, a kind of page at a time; search goes by words
   alone, and slowly for its first minute, until its arrays are made.
6. Watch the poller's log: `committed 4 scoring file(s)` (3 minutes),
   `serving_lists`, `serving_places`, `search: 7 of 7 cities changed`, then
   `polling r/...` (5 to 6 minutes in all). After `build of the scores
   failed` the old tables stay and it tries again in an hour.
7. `select area, subreddit, failures, error from serving_cities where failures > 0;`
   must return nothing.
8. What the other six cities are searched by, once, from the computer that
   has their vectors (half a minute; until it has run they are searched by
   words alone). It needs what step 6 built:

       pip install -r requirements.txt        # numpy is new
       python load_codes.py --folder ../foodnyc-data/similar/vectors

9. Postgres's memory limit back to what it was.
10. extract-runner must have redeployed too; paste `ops/pipeline_alerts.ts`
   into its function. Do not leave that for later: the old one fails a fifth of
   the requests of 50 visitors for the 50 seconds it runs, every hour.
11. Whenever it suits, one at a time: `vacuum (analyze) comments;`, the same
   for `extraction_state`, `extract_chunks` and `mentions`, and
   `drop index concurrently if exists comments_root_idx;`. No `vacuum full`:
   there is next to nothing to win.

If only the site misbehaves, put the older site back and leave the poller and
the database alone: the older code reads the new tables as well (it was run on
them), so nothing goes dark. Going back with the poller too: rollback.md, which
costs about a quarter of an hour without the board.

A later change to a scoring file needs none of this. The site then reads only
small tables, which the build leaves alone.
