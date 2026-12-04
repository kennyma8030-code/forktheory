-- Keyword search for Ask mode's `search` tool (app/ask/search.py).
--
-- Not applied by any boot or deploy. Apply by hand, once, when the owner
-- says so, with psql in its default autocommit mode (CREATE INDEX
-- CONCURRENTLY cannot run inside a transaction, so never with -1):
--
--   psql "$DATABASE_URL" -f ask_search_schema.sql
--
-- Until it exists the tool still works: keyword queries run inside a narrow
-- scope (a list of restaurants or a saved set, at most 20,000 comments) and
-- say that a whole-city keyword search needs this index. The tool looks the
-- index up by name in pg_index and uses it only once it is valid, so the
-- build can run while the site serves.
--
-- Why an index: without one, matching r/FoodNYC's 789k comments takes
-- 13.7 s (measured 2026-12-03), past the app's 10 s statement timeout.
--
-- Two columns, the city and the words, because the table holds every city's
-- comments (2.9M) and a word like "pizza" is in 79k of them, of which 25k
-- are New York's: with the city in the index, GIN intersects the two lists
-- and only the city's matches are read from the heap. btree_gin lets a GIN
-- index carry the plain text column; it is installed on production (1.3,
-- checked 2026-12-03), and the `create extension` below is then a no-op.
--
-- The expression must stay exactly to_tsvector('english', body): the query
-- writes the same one (search.TS_CONFIG), and the planner only uses an
-- expression index for an identical expression.
--
-- Serial, like the HNSW builds (embed.py index_statements): Railway's small
-- /dev/shm kills a parallel build. CONCURRENTLY, so the poller keeps
-- inserting comments meanwhile; it waits for transactions already open on
-- comments to finish first, so an idle-in-transaction session stalls it.
-- Expected size roughly 100-200 MB (2.9M comments, about 12 distinct words
-- each); an estimate, not a measurement. The build parses every comment
-- (about 15 us each, so under a minute of CPU per pass, two passes).
--
-- A concurrent build that fails leaves an INVALID index that `if not
-- exists` then skips forever. The tool treats an invalid one as missing.
-- To retry, drop it first:
--   drop index concurrently if exists comments_body_fts_idx;

create extension if not exists btree_gin;

set maintenance_work_mem = '256MB';
set max_parallel_maintenance_workers = 0;

create index concurrently if not exists comments_body_fts_idx
  on comments using gin (subreddit, to_tsvector('english', body));

-- Check it is valid (expect t):
--   select indisvalid from pg_index where indexrelid = 'comments_body_fts_idx'::regclass;
