-- This file runs on every poller and backfill boot, inside one transaction
-- (db.init), while the web app reads the same tables. So nothing here may
-- wait long for a lock: an older worker sitting "idle in transaction" holds
-- one on comments, and DDL queued behind it would in turn queue every board
-- read behind itself. Waits are capped at 5 s (db.init sets the same before
-- it runs this, and retries the whole file). Transaction-local, so it never
-- outlives the boot, and only if the caller set no cap of its own. By hand,
-- run the file as one transaction too, or this line covers only itself:
--   psql "$DATABASE_URL" -1 -f schema.sql
select set_config('lock_timeout', '5s', true) where current_setting('lock_timeout') = '0';

-- Statements on comments, threads and mentions below are checked in the
-- catalog first. "add column if not exists" and "create index if not
-- exists" both take their lock before they notice there is nothing to do,
-- and ADD COLUMN's is ACCESS EXCLUSIVE, so unguarded they would block the
-- board on every boot. Guarded, a boot of a current database locks none of
-- them. (create table if not exists is checked before any lock is taken.)
create table if not exists threads (
  id            text primary key,          -- t3_1wi6dmw
  subreddit     text not null,
  title         text not null,
  selftext      text,
  author        text,
  created_utc   timestamptz not null,
  score         int,
  upvote_ratio  real,
  num_comments  int,
  retrieved_on  timestamptz,
  first_seen_at timestamptz not null default now()
);

create table if not exists comments (
  id                text primary key,      -- t1_pa811pu
  thread_id         text not null references threads(id),
  parent_id         text not null,         -- raw: t3_... or t1_...
  parent_comment_id text,                  -- null if top-level. no FK: parents arrive late
  root_comment_id   text,
  depth             int,
  author            text,
  body              text not null,
  permalink         text not null,
  created_utc       timestamptz not null,
  retrieved_on      timestamptz,
  score             int,
  controversiality  int,
  score_settled     boolean not null default false,
  was_deleted_later boolean not null default false,
  first_seen_at     timestamptz not null default now()
);

do $$
begin
  if to_regclass('comments_thread_idx') is null then
    create index comments_thread_idx on comments(thread_id);
  end if;
  if to_regclass('comments_parent_idx') is null then
    create index comments_parent_idx on comments(parent_comment_id);
  end if;
  if to_regclass('comments_created_idx') is null then
    create index comments_created_idx on comments(created_utc);
  end if;
  if to_regclass('comments_unsettled_idx') is null then
    create index comments_unsettled_idx on comments(created_utc) where not score_settled;
  end if;
end $$;

-- Backfilled comments were inserted unsettled, so scoring ignored their real
-- archive scores (avg 5.2) and weighed all 604k at 1.0. Anything first seen
-- db.SETTLE_HOURS after posting arrived with a final score (the threshold
-- db.init sets as nyceats.settle_hours; 40 when this file is applied by
-- hand). Idempotent. Looked for first, through the unsettled index, so a
-- boot with nothing to fix only reads comments and never takes the
-- row-exclusive lock an UPDATE does.
do $$
declare
  settled_after interval := make_interval(
    secs => coalesce(nullif(current_setting('nyceats.settle_hours', true), '')::float8, 40) * 3600);
begin
  if exists (select 1 from comments
             where not score_settled
               and first_seen_at > created_utc + settled_after) then
    update comments set score_settled = true
    where not score_settled
      and first_seen_at > created_utc + settled_after;
  end if;
end $$;

-- Posts settle like comments (poller.settle_once): re-read once at
-- db.SETTLE_HOURS for their final score, upvote_ratio and num_comments, which
-- were stuck at whatever the first capture said. The same re-read flags a
-- deleted post (was_deleted_later, so no permalink to it is shown).
--
-- score_settled defaults to true and stays so: db.insert_threads always says
-- which a new post is. Constant defaults, so the ALTER only touches the
-- catalog. migrations/live_extract.sql is the same ALTER, applied by hand
-- before the deploy, so the web app's feed finds was_deleted_later; code
-- older than this goes on inserting posts until the deploy, all settled by
-- the default.
--
-- Here, and only here (the new code's boot), the posts stored before are
-- marked to settle, once: those first seen less than SETTLE_HOURS after they
-- were posted, the poller's live ones, up to this boot's deploy (the
-- backfill's history arrived with its final numbers). The column's comment
-- records that it was done, so a later boot only reads the catalog here.
-- Its threshold is db.SETTLE_HOURS, which db.init sets as
-- nyceats.settle_hours for this transaction; applied by hand, it is 40.
do $$
begin
  if (select count(*) from pg_attribute
      where attrelid = 'threads'::regclass and not attisdropped
        and attname in ('score_settled', 'was_deleted_later')) < 2 then
    alter table threads
      add column if not exists score_settled     boolean not null default true,
      add column if not exists was_deleted_later boolean not null default false;
  end if;
  if position('(live-extract)' in coalesce(col_description('threads'::regclass,
       (select attnum from pg_attribute where attrelid = 'threads'::regclass and attname = 'score_settled')), ''))
     = 0 then
    update threads set score_settled = false
    where score_settled and first_seen_at < created_utc + make_interval(
      secs => coalesce(nullif(current_setting('nyceats.settle_hours', true), '')::float8, 40) * 3600);
    comment on column threads.score_settled is
      'Final score read by the settle re-read. Posts stored before it existed were marked once (live-extract).';
  end if;
  if to_regclass('threads_unsettled_idx') is null then
    create index threads_unsettled_idx on threads(created_utc) where not score_settled;
  end if;
end $$;

-- Several cities share these tables (see subreddits.py), so every reader
-- filters on subreddit first. threads always had it; comments gets a copy
-- because the corpus-wide counts in scoring.sql read comments with no join,
-- and a comment never changes thread, so the copy cannot drift.
--
-- The default is not a guess: every comment stored before this column
-- existed came from r/FoodNYC, and so does every comment written by code that
-- predates it -- which keeps an older poller sharing this database inserting
-- instead of failing NOT NULL. New code always passes it explicitly.
--
-- The column is catalog-only (a constant default), but ADD COLUMN still needs
-- ACCESS EXCLUSIVE once. The two indexes are built under a SHARE lock, which
-- blocks writes while they build; to avoid even that, create them by hand
-- first with CREATE INDEX CONCURRENTLY (docs/handoffs/subreddit-poller.md) and
-- this finds them and skips.
do $$
begin
  if not exists (select 1 from pg_attribute
                 where attrelid = 'comments'::regclass and attname = 'subreddit'
                   and not attisdropped) then
    alter table comments add column if not exists subreddit text not null default 'FoodNYC';
  end if;
  -- Replies whose parent has not arrived: one comment in 300, asked for by
  -- every boot, a city at a time (backfill.stale_thread_ids).
  if to_regclass('comments_orphans_idx') is null then
    create index comments_orphans_idx on comments(subreddit, thread_id) where depth is null;
  end if;
  if to_regclass('comments_sub_created_idx') is null then
    create index comments_sub_created_idx on comments(subreddit, created_utc);
  end if;
  if to_regclass('threads_sub_created_idx') is null then
    create index threads_sub_created_idx on threads(subreddit, created_utc);
  end if;
end $$;

create table if not exists backfill_progress (
  kind       text primary key,       -- 'posts' | 'comments'
  cursor_utc bigint not null,        -- last created_utc successfully stored
  updated_at timestamptz not null default now()
);

-- backfill_progress has one cursor per kind, which is one subreddit's worth.
-- This is the same thing keyed per subreddit. A new table rather than a new
-- primary key on the old one: older code sharing this database writes
-- `on conflict (kind)`, and changing that key under it would break its
-- every page. backfill_progress is now read once, below, and can be dropped
-- when nothing older is left running.
create table if not exists backfill_cursors (
  subreddit  text not null,
  kind       text not null,          -- 'posts' | 'comments'
  cursor_utc bigint not null,        -- last created_utc successfully stored
  updated_at timestamptz not null default now(),
  primary key (subreddit, kind)
);

-- Carry r/FoodNYC's progress over, so the first boot resumes where the old
-- cursor stopped instead of re-sweeping twelve years. Only fills a gap: once
-- the row exists, the new code owns it.
insert into backfill_cursors (subreddit, kind, cursor_utc, updated_at)
select 'FoodNYC', kind, cursor_utc, updated_at from backfill_progress
on conflict (subreddit, kind) do nothing;

-- extraction state on the raw corpus. A timestamp + prompt hash rather than a
-- boolean, so a prompt v2 re-run is a query rather than a migration.
do $$
begin
  if (select count(*) from pg_attribute
      where attrelid = 'comments'::regclass and not attisdropped
        and attname in ('extracted_at', 'extracted_with', 'extract_error')) < 3 then
    alter table comments
      add column if not exists extracted_at   timestamptz,
      add column if not exists extracted_with text,
      add column if not exists extract_error  text;
  end if;
end $$;
-- Partial on HOME as well, because these columns are the old extraction's
-- cursor (extract.py), which only ever reads HOME; v6 keeps its own in
-- extraction_state, for every city. The other cities' millions of comments
-- are never-extracted here forever and would otherwise fill an index meant
-- to hold only the backlog. The literal must match subreddits.HOME
-- (tests/test_home_literal.py checks it): a partial index needs one. A database
-- built before this has the old predicate under the same name, and "if not
-- exists" would keep it, so that one is dropped first -- once; after that the
-- check finds the new definition and does nothing.
do $$
begin
  if exists (select 1 from pg_indexes
             where indexname = 'comments_unextracted_idx'
               and indexdef not like '%subreddit = ''FoodNYC''%') then
    drop index comments_unextracted_idx;
  end if;
  if to_regclass('comments_unextracted_idx') is null then
    create index comments_unextracted_idx
      on comments(thread_id)
      where subreddit = 'FoodNYC' and extracted_at is null and extract_error is null;
  end if;
end $$;

-- append-only source of truth for everything downstream.
create table if not exists mentions (
  id             bigserial primary key,
  comment_id     text not null references comments(id),
  restaurant_raw text not null,           -- verbatim, never modified
  entity_key     text not null,           -- normalized placeholder until resolution
  entity_id      bigint,                  -- filled in later; no FK yet
  neighborhood_hint text,
  dishes         jsonb,
  descriptors    jsonb,
  aspects        jsonb,                   -- {food,value,service,atmosphere,wait} each -1..1 or null
  expensiveness  real,                    -- fact, no valence
  is_firsthand   boolean,
  is_negated     boolean not null default false,
  model_version  text not null,
  prompt_hash    text not null,
  created_at     timestamptz not null default now()
);

do $$
begin
  if to_regclass('mentions_entity_idx') is null then
    create index mentions_entity_idx on mentions(entity_key);
  end if;
  if to_regclass('mentions_comment_idx') is null then
    create index mentions_comment_idx on mentions(comment_id);
  end if;
  if to_regclass('mentions_desc_idx') is null then
    create index mentions_desc_idx on mentions using gin(descriptors);
  end if;
end $$;

-- Extraction commits mentions and then marks the comment done; a crash between
-- the two would duplicate on re-run. Making the pair unique lets the retry be
-- idempotent, same as every other writer in this codebase.
-- Keyed on entity_key, not restaurant_raw: the model emits the same place
-- several times in one comment with different apostrophes ("l'industrie",
-- "l’industrie", "L'industrie"), and those are distinct raw strings. The
-- normalized key is what makes them one mention.
do $$
begin
  if to_regclass('mentions_unique_idx') is null then
    create unique index mentions_unique_idx on mentions(comment_id, entity_key, prompt_hash);
  end if;
end $$;

-- Trigram matching for the restaurant list. Needed before its index; a fresh
-- Railway database has no extensions enabled.
create extension if not exists pg_trgm;

-- Real NYC restaurants, from the health department's inspection data.
-- One row per NAME, not per licence: locations collapse, so a place with
-- three branches is one restaurant with three addresses.
create table if not exists restaurants (
  id             bigserial primary key,
  name           text not null,          -- display form, as the city lists it
  name_key       text not null unique,   -- normalized, matches mentions.entity_key
  cuisine        text,
  boroughs       text[],
  location_count int not null default 1,
  addresses      jsonb,
  is_chain       boolean not null default false,
  closed         boolean not null default false,
  last_seen      date                    -- most recent inspection on record
);

create index if not exists restaurants_key_idx  on restaurants(name_key);
create index if not exists restaurants_trgm_idx on restaurants using gin (name_key gin_trgm_ops);

-- The same list for every other city, from its own health department
-- (city_restaurants.py), keyed by subreddit and name: another city's "Joe's
-- Pizza" must not answer for New York's. Scoring reads both tables as one
-- list through the `places` view (scoring.sql), where `restaurants` is
-- r/FoodNYC's rows. New York's stays a table of its own because it carries
-- what the other sources do not (cuisine, closed) and its loader replaces it
-- whole.
create table if not exists city_restaurants (
  subreddit      text not null,
  name           text not null,          -- display form, as the source lists it
  name_key       text not null,          -- normalized, matches mentions.entity_key
  category       text,                   -- the source's facility type, where it has one
  areas          text[],                 -- cities or districts its locations are in
  location_count int not null default 1,
  addresses      jsonb,
  is_chain       boolean not null default false,
  last_seen      date,                   -- most recent inspection on record
  source         text not null,
  loaded_at      timestamptz not null default now(),
  primary key (subreddit, name_key)
);
-- Subreddit and name in one index: a name is matched within its own city, and
-- with the name alone every probe read all four cities' candidates before
-- throwing three away -- 24 times slower on a list this size. btree_gin is
-- what lets a plain text column sit in a GIN index beside the trigrams. The
-- name-only index this replaces is dropped where it was built.
create extension if not exists btree_gin;
drop index if exists city_restaurants_trgm_idx;
create index if not exists city_restaurants_sub_trgm_idx
  on city_restaurants using gin (subreddit, name_key gin_trgm_ops);

-- What the other cities' sources do not say about a place: its cuisine and
-- the neighborhood it is in (place_labels.py). A table of its own, not columns
-- on city_restaurants, because that table's loader deletes and reloads a city
-- whole and would take these with it. The cuisine is a judgment from the name
-- and what commenters ordered, not a record, so it can be wrong; the
-- neighborhood is the one the place's pin falls in.
create table if not exists place_labels (
  subreddit      text not null,
  name_key       text not null,          -- matches city_restaurants.name_key
  cuisine        text,
  neighborhood   text,
  labeled_at     timestamptz not null default now(),
  primary key (subreddit, name_key)
);


-- ---------------------------------------------------------------------------
-- Manual identity decisions. entity_alias PROPOSES a merge; this DECIDES it.
--
-- A materialized view cannot be edited, so corrections need somewhere real to
-- live. Set resolved_key equal to entity_key to mean "never merge this one":
-- word_similarity scores "cote" against "cote wine bar" at a confident 1.00
-- and is simply wrong, and no threshold distinguishes that from "katzs"
-- against "katzs delicatessen", which is right for the same reason.
-- ---------------------------------------------------------------------------
create table if not exists alias_overrides (
  entity_key   text not null,
  resolved_key text not null,
  note         text,
  created_at   timestamptz not null default now(),
  subreddit    text not null default 'FoodNYC',
  primary key (subreddit, entity_key)
);

-- A merge belongs to one city's board: "emp" is Empire in New York and nothing in Chicago. Rows from before
-- the column are New York's, which is what the default says, and what a
-- writer that does not know about cities yet still means. The literal must
-- match subreddits.HOME (tests/test_home_literal.py).
do $$
begin
  if not exists (select 1 from information_schema.columns
                 where table_schema = current_schema() and table_name = 'alias_overrides'
                   and column_name = 'subreddit') then
    alter table alias_overrides add column subreddit text not null default 'FoodNYC';
    alter table alias_overrides drop constraint alias_overrides_pkey;
    alter table alias_overrides add primary key (subreddit, entity_key);
  end if;
end $$;


-- ---------------------------------------------------------------------------
-- A refresh somebody asked for (POST /api/admin/refresh): one row, looked at by
-- the poller between its polls (poller.asked). What is to be taken in is in
-- score_changes; this only says not to wait for the next pass.
-- ---------------------------------------------------------------------------
create table if not exists refresh_request (
  one      boolean primary key default true check (one),
  asked_at timestamptz not null default now(),
  taken_at timestamptz
);


-- ---------------------------------------------------------------------------
-- Names that are not restaurants: Whole Foods, Zabar's, Chelsea Market, and
-- junk keys like "it" and "this place". Their mentions still exist; they are
-- only kept off the leaderboard. Keyed on the RESOLVED name, which is why each
-- also has an alias_overrides row pinning it to itself.
-- ---------------------------------------------------------------------------
create table if not exists excluded_entities (
  entity_key   text not null,
  note         text,
  created_at   timestamptz not null default now(),
  subreddit    text not null default 'FoodNYC',
  primary key (subreddit, entity_key)
);

-- A exclusion belongs to one city's board: a market in one city can share its name with a restaurant in another. Rows from before
-- the column are New York's, which is what the default says, and what a
-- writer that does not know about cities yet still means. The literal must
-- match subreddits.HOME (tests/test_home_literal.py).
do $$
begin
  if not exists (select 1 from information_schema.columns
                 where table_schema = current_schema() and table_name = 'excluded_entities'
                   and column_name = 'subreddit') then
    alter table excluded_entities add column subreddit text not null default 'FoodNYC';
    alter table excluded_entities drop constraint excluded_entities_pkey;
    alter table excluded_entities add primary key (subreddit, entity_key);
  end if;
end $$;


-- ---------------------------------------------------------------------------
-- Cached restaurant imagery.
--
-- The row is the cache, not an in-process dict: uvicorn forks a process per
-- worker, so an in-memory cache would be resolved N times, expire at N
-- different moments, and answer differently depending on which process took
-- the request.
--
-- `source_ref` keeps the match auditable -- a Wikidata QID, so a wrong photo
-- can be traced to the entity that produced it rather than just replaced.
-- `locked` is the same idea as alias_overrides: once a person says a picture
-- is right, no later sweep gets to overwrite it.
--
-- status: 'found' (url is set) | 'none' (looked, found nothing -- cached so a
-- miss is not re-fetched on every page load).
-- ---------------------------------------------------------------------------
create table if not exists restaurant_images (
  entity_key   text not null,
  status       text not null default 'none',
  source       text,
  source_ref   text,
  url          text,
  attribution  text,
  license      text,
  source_url   text,
  locked       boolean not null default false,
  fetched_at   timestamptz not null default now(),
  subreddit    text not null default 'FoodNYC',
  primary key (subreddit, entity_key)
);

-- A picture belongs to one city's board: two cities' places of one name are different rooms. Rows from before
-- the column are New York's, which is what the default says, and what a
-- writer that does not know about cities yet still means. The literal must
-- match subreddits.HOME (tests/test_home_literal.py).
do $$
begin
  if not exists (select 1 from information_schema.columns
                 where table_schema = current_schema() and table_name = 'restaurant_images'
                   and column_name = 'subreddit') then
    alter table restaurant_images add column subreddit text not null default 'FoodNYC';
    alter table restaurant_images drop constraint restaurant_images_pkey;
    alter table restaurant_images add primary key (subreddit, entity_key);
  end if;
end $$;

create index if not exists restaurant_images_stale_idx
  on restaurant_images(fetched_at) where not locked;


-- ---------------------------------------------------------------------------
-- Researched details: a place's website, phone, hours, price tier and dishes,
-- looked up on its own site and loaded from a file (load_details.py, which
-- checks every value; SPEC.md says how to read them).
--
-- One row per detail, not one per place, because each was read on its own
-- page on its own day, and a later file may have the phone and not the hours.
-- entity_key is the board's key when the row was loaded, so a reader joins
-- the board and loses any that has since been merged away. Nothing here comes
-- from a comment, and no refresh can rebuild it.
--
-- value is text whatever the field, and other websites' text at that: escape
-- it. Hours stay the JSON they came as, never a time type: a day can close at
-- 24:00 or after midnight. branch_address is the one location the phone and
-- hours are for, null where the place has no branches to tell apart.
-- ---------------------------------------------------------------------------
create table if not exists restaurant_details (
  subreddit      text not null,
  entity_key     text not null,
  field          text not null,        -- website | phone | hours | price_tier | dishes
  value          text not null,
  source_url     text not null,        -- the page it was read on
  confidence     text not null,        -- high | medium, the research's own word
  checked_at     timestamptz not null, -- when it was read, which readers show
  branch_address text,
  primary key (subreddit, entity_key, field)
);


-- ---------------------------------------------------------------------------
-- Embedding caches for semantic search (embed.py, embed_schema.sql).
--
-- Same tables as embed_schema.sql, which explains them; that file is the
-- migration to apply by hand. They are repeated here so a fresh database
-- gets them like everything else, and guarded because this file runs on
-- every poller and backfill boot: a Postgres without pgvector (a laptop,
-- the stale local copy) must still boot, and simply has no embeddings.
-- tests/test_embed_schema.py keeps the two copies identical.
-- mentions_created_idx is the embedding window's (embed_schema.sql says
-- why); a lock timeout on it skips only the index, not the tables. On the
-- boot that first builds it, its SHARE lock on mentions (no writes) lasts
-- until this whole file's transaction commits, not just the build.
-- The HNSW index is deliberately absent: it is built after the backlog
-- (`python embed.py --build-index`).
-- ---------------------------------------------------------------------------
-- Any failure inside is caught, not just a missing extension: no privilege,
-- a pgvector older than 0.7 (no halfvec), a name clash. The block's work is
-- rolled back as one, the notice says why, and the rest of this file and
-- the boot carry on. embed.py then reports the tables as missing. A lock
-- timeout is the exception: it is a busy moment, not a broken setup, so it
-- goes up to db.init, which retries the whole file, rather than leaving
-- semantic search off until some later boot.
do $$
begin
  if not exists (select 1 from pg_available_extensions where name = 'vector') then
    raise notice 'pgvector is not installed on this server; skipping embedding tables';
    return;
  end if;

  create extension if not exists vector;

  create table if not exists comment_embeddings (
    comment_id  text not null references comments(id),
    model       text not null,
    input_hash  text not null,
    embedding   halfvec(1024) not null,
    embedded_at timestamptz not null default now(),
    primary key (comment_id, model)
  );

  create table if not exists thread_embeddings (
    thread_id   text not null references threads(id),
    model       text not null,
    input_hash  text not null,
    embedding   halfvec(1024) not null,
    embedded_at timestamptz not null default now(),
    primary key (thread_id, model)
  );

  create table if not exists embedding_errors (
    kind       text not null,
    item_id    text not null,
    model      text not null,
    input_hash text not null,
    error      text not null,
    failures   int not null default 1,
    failed_at  timestamptz not null default now(),
    primary key (kind, item_id, model)
  );

  if to_regclass('mentions_created_idx') is null then
    declare
      lt text := current_setting('lock_timeout');
    begin
      perform set_config('lock_timeout', '5s', true);
      create index mentions_created_idx on mentions (created_at);
      perform set_config('lock_timeout', lt, true);
    exception when lock_not_available then
      raise notice 'mentions_created_idx skipped (lock wait over 5s): the embed window scans mentions until a later boot builds it';
    end;
  end if;
exception
  when lock_not_available then
    raise;
  when others then
    raise notice 'embedding tables skipped (% %): semantic search is off until this is fixed',
      sqlstate, sqlerrm;
end $$;


-- ---------------------------------------------------------------------------
-- Search (app/search.py): what a model made of a typed query, and what
-- people searched for.
--
-- Neither is evidence and neither feeds a score. search_parses is a cache:
-- the model's reading of one query, kept so the same words never pay for a
-- second call. It stores what the model said, not the places that resolved
-- to, because keys move with every refresh and the words do not. A row is
-- only reused under the same model and prompt (prompt_hash covers the
-- instructions and the city's cuisine labels), so changing either starts a
-- clean cache rather than serving answers to a question no longer asked.
-- search_log is the record of what was asked, for seeing what the parse and
-- the cutoff get wrong. It holds the query text and nothing about who sent
-- it. Two new tables: CREATE TABLE IF NOT EXISTS checks the catalog before
-- it takes a lock, and the index is behind a catalog check, so no boot after
-- the first waits on anything for them. The web app works without them: it
-- parses again and logs nothing (app/search.py).
-- ---------------------------------------------------------------------------
create table if not exists search_parses (
  subreddit   text not null,
  query       text not null,              -- normalised: search.normalize()
  model       text not null,
  prompt_hash text not null,
  parse       jsonb not null,             -- the model's answer, unresolved
  created_at  timestamptz not null default now(),
  primary key (subreddit, query, model, prompt_hash)
);

create table if not exists search_log (
  id         bigserial primary key,
  at         timestamptz not null default now(),
  subreddit  text not null,
  query      text not null,
  mode       text not null,               -- fast | full
  source     text not null,               -- vocabulary | unparsed | model | cache | fallback
  parse      jsonb,
  results    int,
  ms         int
);

do $$
begin
  if to_regclass('search_log_at_idx') is null then
    create index search_log_at_idx on search_log(at);
  end if;
end $$;


-- ---------------------------------------------------------------------------
-- Place summaries (summarize.py, summary_schema.sql).
--
-- Same block as summary_schema.sql, which explains it; that file is the
-- migration to apply by hand. Repeated here so a fresh database, or the
-- next poller boot, gets the tables too. Three new tables and nothing else:
-- CREATE TABLE IF NOT EXISTS checks the catalog before it takes a lock, and
-- the one later column is added behind a catalog check, so no boot after
-- the first waits on anything for them. tests/test_summary_schema.py keeps
-- the two copies identical.
-- ---------------------------------------------------------------------------
-- place-summaries-schema:begin
-- One row per place, keyed by its subreddit and its RESOLVED name
-- (entity_alias.resolved_key), so every spelling of a place shares one
-- summary and two cities' places of one name do not. A row is written when a
-- place first qualifies, and again when it has collected enough new
-- discussion or the prompt or model changed. A place that qualifies with
-- nothing to send gets a row with no summary, so it waits for new comments
-- like any other. A failed attempt keeps the last good summary and counts
-- attempts; a place that keeps failing (summarize.MAX_ATTEMPTS) is parked
-- for SUMMARY_PARK_HOURS after its last failure (failed_at), or until
-- `summarize.py --retry-errors`.
--   mention_count    qualifying comments in the window when it was written
--   last_mention_at  when the newest of those comments was written
--   seen_comment_ids the ids of all of them (not only the ones sent): a
--                    qualifying comment not in it is new to the summary
--                    (summarize.py says why ids and not a time)
--   input_comments   comments the model was given, and their characters
--   written_at       when it was last written, with a summary or with
--                    nothing to send; null until then
--   summary_v1       the shorter summary, which the site shows in place of
--                    `summary` where there is one (queries.SHOWN_SUMMARY).
--                    summarize.py writes the same text to both; where they
--                    differ it was loaded by hand (Dec 24, 2026) over an
--                    older one, and only new comments replace it
create table if not exists place_summaries (
  resolved_key     text not null,
  summary          text,
  model            text,
  prompt_hash      text,
  mention_count    int,
  last_mention_at  timestamptz,
  seen_comment_ids text[],
  input_comments   int,
  input_chars      int,
  written_at       timestamptz,
  cost_usd         numeric(12, 8),
  usage            jsonb,
  attempts         int not null default 0,   -- failures since the last summary was written
  error            text,
  failed_at        timestamptz,
  updated_at       timestamptz not null default now(),
  subreddit        text not null default 'FoodNYC',
  summary_v1       text,
  primary key (subreddit, resolved_key)
);
-- Columns that came after the table's first version. Nullable with no
-- default, so the ALTER only touches the catalog; checked there first, so a
-- table that has them takes no lock. A row from a first-version table has
-- no seen set, so every qualifying comment reads as new to it and it is
-- written once more, which is all it needs.
do $$
begin
  perform set_config('lock_timeout', '5s', true);
  if not exists (select 1 from information_schema.columns
                 where table_schema = current_schema() and table_name = 'place_summaries'
                   and column_name = 'seen_comment_ids') then
    alter table place_summaries add column if not exists seen_comment_ids text[];
  end if;
  -- The city, for a table from before summaries were written for more than
  -- r/FoodNYC: its rows are New York's, which is what the default says (it
  -- must match subreddits.HOME), and the key takes the subreddit in. A
  -- constant default only touches the catalog; the key is rebuilt once,
  -- over a few thousand rows at most.
  --
  -- place_summaries_old_key_idx is for the code this upgrade overtakes: a
  -- poller or a summarize.py run still going from before it writes with
  -- ON CONFLICT (resolved_key), which needs a unique index on that column
  -- alone and would otherwise fail after its paid call. With the index its
  -- writes land as r/FoodNYC's, as they always were. While it exists two
  -- cities cannot both have a place of one name, so summarize.py writes
  -- only r/FoodNYC (summarize.one_city_only) and says so. Drop it by hand
  -- once nothing from before the upgrade is running:
  --   drop index place_summaries_old_key_idx;
  -- A table created with the city in its key never gets it.
  if not exists (select 1 from information_schema.columns
                 where table_schema = current_schema() and table_name = 'place_summaries'
                   and column_name = 'subreddit') then
    alter table place_summaries add column if not exists subreddit text not null default 'FoodNYC';
    create unique index if not exists place_summaries_old_key_idx on place_summaries (resolved_key);
    alter table place_summaries drop constraint place_summaries_pkey;
    alter table place_summaries add primary key (subreddit, resolved_key);
  end if;
  if not exists (select 1 from information_schema.columns
                 where table_schema = current_schema() and table_name = 'place_summaries'
                   and column_name = 'summary_v1') then
    alter table place_summaries add column if not exists summary_v1 text;
  end if;
end $$;
-- Every paid call, kept apart from the summaries so that rewriting or
-- dropping a summary never forgets what it cost: the per-pass cap and the
-- lifetime ceiling (SUMMARY_RUN_USD, SUMMARY_CEILING_USD) are checked
-- against the sum of this table. outcome is 'written', the code of an
-- answer that could not be used (charged all the same), or 'unseen' for an
-- attempt that may have been billed with no answer (a timeout), charged its
-- worst case, or 'unstored' for an answer paid for that a pass which failed
-- part way could not store. A call's row is committed before its summary is.
create table if not exists summary_calls (
  id           bigserial primary key,
  resolved_key text not null,
  model        text not null,
  prompt_hash  text not null,
  outcome      text not null,
  cost_usd     numeric(12, 8) not null,
  usage        jsonb,
  called_at    timestamptz not null default now(),
  subreddit    text not null default 'FoodNYC'    -- whose place the call was for
);
do $$
begin
  perform set_config('lock_timeout', '5s', true);
  if not exists (select 1 from information_schema.columns
                 where table_schema = current_schema() and table_name = 'summary_calls'
                   and column_name = 'subreddit') then
    alter table summary_calls add column if not exists subreddit text not null default 'FoodNYC';
  end if;
end $$;
-- When the poller's summary step last ran, so it runs at most once every
-- SUMMARY_EVERY_HOURS across restarts. One row, written by the step, which
-- takes every city it summarizes in the one run.
create table if not exists summary_state (
  only_row     boolean primary key default true check (only_row),
  last_pass_at timestamptz
);
-- place-summaries-schema:end

-- similar-places-schema:begin
-- What similar.py worked out: for each place, up to ten places people describe
-- the same way, best first. A cache like every score: drop it and rebuild it.
-- entity_key and match_key are resolved keys as they were when it ran, so a
-- reader joins the board and loses any that has since been merged away.
-- `reasons` is why, strongest first, and never empty: for each, the word said
-- of this place, the word said of the match (often the same one), and a comment
-- saying each: [{"here": "pastrami", "there": "pastrami", "here_comment": "t1_a",
-- "there_comment": "t1_b"}]. The words of the comments are not kept here, so a
-- comment deleted later is never shown from this table.
create table if not exists similar_places (
  subreddit  text not null,
  entity_key text not null,
  rank       smallint not null,
  match_key  text not null,
  score      real not null,
  reasons    jsonb not null,
  primary key (subreddit, entity_key, rank)
);
-- When each city was last worked out, and what it cost.
create table if not exists similar_builds (
  subreddit text primary key,
  built_at  timestamptz not null default now(),
  places    integer not null,
  matches   integer not null,
  cost_usd  numeric(12, 8) not null
);
-- similar-places-schema:end


-- ---------------------------------------------------------------------------
-- Accounts and the places a person keeps (app/mine.py, app/routers/me.py).
--
-- The only tables here that are about a reader and not about Reddit. They are
-- raw and are truth in the same sense mentions are: nothing can rebuild them.
-- They never feed a score: no view in scoring.sql reads them, and what a
-- person rates is shown to that person alone.
--
-- A user is a Google address that has signed in (app/auth.py) and saved at
-- least one place or collection; reading the site writes nothing here.
-- Deleting the user deletes their places and collections with it.
--
-- user_places holds one row per person, city and place:
--   entity_key  the place's key as it was when the row was written. Identity
--               is still being decided (entity_alias, alias_overrides), so it
--               is resolved again on every read and the row follows the place
--               through a later merge.
--   name        the place's name when the row was written, so a row whose
--               place has since left the board can still be listed.
--   status      'been' or 'want' (to go).
--   visited_on  when they went. Only with 'been'.
--   overall to wait  their own rating on the extraction's scale, -2 (bad) to
--               2 (great), null where they did not say. Only with 'been'.
--   note        a few words of their own about the visit, for themselves.
--               Only with 'been', which the API sees to (app/routers/me.py).
-- New tables only: CREATE TABLE IF NOT EXISTS checks the catalog before it
-- takes a lock, so a boot after the first waits on nothing for them.
-- ---------------------------------------------------------------------------
create table if not exists users (
  id         bigint generated always as identity primary key,
  email      text not null unique,          -- lowercased, as the session carries it
  created_at timestamptz not null default now()
);

create table if not exists user_places (
  user_id    bigint not null references users(id) on delete cascade,
  subreddit  text not null,
  entity_key text not null,
  name       text not null,
  status     text not null check (status in ('been', 'want')),
  visited_on date,
  overall    smallint check (overall between -2 and 2),
  taste      smallint check (taste between -2 and 2),
  value      smallint check (value between -2 and 2),
  service    smallint check (service between -2 and 2),
  atmosphere smallint check (atmosphere between -2 and 2),
  wait       smallint check (wait between -2 and 2),
  note       text check (char_length(note) <= 500),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (user_id, subreddit, entity_key),
  -- A place someone has not been to has no visit and no rating.
  check (status = 'been' or (visited_on is null and overall is null and taste is null
                             and value is null and service is null
                             and atmosphere is null and wait is null))
);

-- The note came after the table. Checked in the catalog first, like the
-- columns above, so a boot of a current database takes no lock for it.
do $$
begin
  if not exists (select 1 from pg_attribute
                 where attrelid = 'user_places'::regclass and not attisdropped and attname = 'note') then
    alter table user_places add column note text check (char_length(note) <= 500);
  end if;
end $$;

-- Collections: restaurants a person puts together under a name, to send to
-- somebody (app/collection_store.py, app/routers/collections.py). As raw as
-- user_places, and as far from any score.
--
-- collections holds one row per collection:
--   id          22 random characters, which are also its link. Whoever has
--               the link can read the collection, and nobody can guess one,
--               so sharing it is only copying it.
--   subreddit   the one city its restaurants are in.
-- collection_places holds what is in it, in the order it was put there, each
-- with a word of the owner's on why. entity_key and name are as user_places'.
-- collection_saves holds who keeps somebody else's among their own.
--
-- The indexes a person's list and a deletion need are constraints, because a
-- create index, even one that finds its index there, locks the table on
-- every boot.
create table if not exists collections (
  id         text primary key check (id ~ '^[A-Za-z0-9_-]{22}$'),
  user_id    bigint not null references users(id) on delete cascade,
  subreddit  text not null,
  name       text not null default '' check (char_length(name) <= 60),
  about      text not null default '' check (char_length(about) <= 200),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (user_id, id)
);

create table if not exists collection_places (
  collection_id text not null references collections(id) on delete cascade,
  entity_key    text not null,
  name          text not null,
  note          text not null default '' check (char_length(note) <= 200),
  position      smallint not null,
  primary key (collection_id, entity_key)
);

create table if not exists collection_saves (
  user_id       bigint not null references users(id) on delete cascade,
  collection_id text not null references collections(id) on delete cascade,
  saved_at      timestamptz not null default now(),
  primary key (user_id, collection_id),
  unique (collection_id, user_id)
);

-- ---------------------------------------------------------------------------
-- v6 extraction storage (extract_v6.py, extract_v6_schema.sql).
--
-- Same block as extract_v6_schema.sql, which explains it; that file is the
-- migration to apply by hand before the code that reads it is deployed. It
-- is repeated here so a fresh database gets it on boot, and every statement
-- is guarded so the boots after the first take no lock on mentions.
-- tests/test_extract_v6_schema.py keeps the two copies identical.
-- ---------------------------------------------------------------------------
-- v6-extraction-schema:begin
do $$
begin
  -- Transaction-local, so on the poller's boot (where this block runs inside
  -- db.init's one transaction, last) it ends with the boot's commit and never
  -- leaks into the poller's session. A timeout there rolls the whole file
  -- back, and db.init retries it after a pause (db.with_lock_retry).
  perform set_config('lock_timeout', '5s', true);
  if not exists (select 1 from information_schema.columns
                 where table_schema = current_schema() and table_name = 'mentions'
                   and column_name = 'schema_version') then
    -- One statement, so the columns arrive together or not at all. Nullable
    -- with no default, so it only touches the catalog.
    alter table mentions
      add column if not exists schema_version   smallint,  -- 6 for rows the v6 prompt wrote
      add column if not exists raw              jsonb,     -- this mention exactly as the model returned it
      add column if not exists kind             text,      -- restaurant, bar, ... grocery, brand, venue, company, other
      add column if not exists named_in         text,      -- 'comment' | 'context' (name copied from the thread)
      add column if not exists experience       text,      -- 'firsthand' | 'secondhand' | 'none'
      add column if not exists opinion          text,      -- 'none' | 'endorse' | 'stated'
      add column if not exists overall_level    smallint,
      add column if not exists taste_level      smallint,
      add column if not exists value_level      smallint,
      add column if not exists service_level    smallint,
      add column if not exists atmosphere_level smallint,
      add column if not exists wait_level       smallint,
      add column if not exists avoid            boolean,   -- "skip it", told to readers
      add column if not exists dish_opinions    jsonb,     -- [{dish, level -2..2 or null, avoid}]
      add column if not exists notes            jsonb,     -- [{about, text}]
      add column if not exists tags             jsonb,     -- ["sichuan", "date night", ...]
      add column if not exists price_level      smallint,  -- a price word only, never a dollar figure
      add column if not exists timeframe        text,      -- 'current' | 'past'
      add column if not exists trend            text,      -- 'declined' | 'improved'
      add column if not exists status           text,      -- 'closed' | 'moved' | 'opened'
      -- chains.txt at write time. v6 keeps chain mentions instead of
      -- deleting them, and this says which ones the old writer would have
      -- dropped, so the board can keep leaving them out.
      add column if not exists is_chain         boolean,
      -- Mentions from an original post (v6 post mode) name the post here
      -- and leave comment_id null. Comment mentions leave this null.
      add column if not exists thread_id        text references threads(id);
  end if;

  if exists (select 1 from pg_attribute
             where attrelid = 'mentions'::regclass and attname = 'comment_id' and attnotnull) then
    alter table mentions alter column comment_id drop not null;
  end if;

  -- The comparison lists came after the first v6 columns, so they are checked
  -- on their own. Names as the comment gives them, not resolved keys: ["B"] on
  -- A for "A beats B". Null means the prompt did not ask (every row before
  -- 2026-12, and comment and post mode); [] means it asked and found none.
  if not exists (select 1 from information_schema.columns
                 where table_schema = current_schema() and table_name = 'mentions'
                   and column_name = 'worse_than') then
    alter table mentions
      add column if not exists better_than jsonb,
      add column if not exists worse_than  jsonb;
  end if;

  -- NOT VALID: every existing row is null and passes anyway, and this skips
  -- a full-table scan under lock. They are still enforced on every new row.
  if not exists (select 1 from pg_constraint
                 where conrelid = 'mentions'::regclass and conname = 'mentions_v6_chk') then
    alter table mentions add constraint mentions_v6_chk check (
          named_in   in ('comment', 'context')
      and experience in ('firsthand', 'secondhand', 'none')
      and opinion    in ('none', 'endorse', 'stated')
      and timeframe  in ('current', 'past')
      and trend      in ('declined', 'improved')
      and status     in ('closed', 'moved', 'opened')
      and overall_level    between -2 and 2 and taste_level      between -2 and 2
      and value_level      between -2 and 2 and service_level    between -2 and 2
      and atmosphere_level between -2 and 2 and wait_level       between -2 and 2
      and price_level      between -2 and 2) not valid;
  end if;
  -- Exactly one of comment_id and thread_id names where the mention came from.
  if not exists (select 1 from pg_constraint
                 where conrelid = 'mentions'::regclass and conname = 'mentions_source_chk') then
    alter table mentions add constraint mentions_source_chk
      check ((comment_id is null) <> (thread_id is null)) not valid;
  end if;
end $$;

-- Post mentions need the idempotence key mentions_unique_idx gives comments
-- (its comment_id is null for them, and nulls never conflict). The partial
-- index is empty until post mode runs, but building it reads mentions once,
-- under a SHARE lock. Checked in the catalog first, because CREATE INDEX IF
-- NOT EXISTS takes that lock before it notices the index is there.
do $$
begin
  perform set_config('lock_timeout', '5s', true);
  if to_regclass('mentions_post_unique_idx') is null then
    create unique index mentions_post_unique_idx
      on mentions(thread_id, entity_key, prompt_hash) where comment_id is null;
  end if;
end $$;

-- The v6 cursor, one row per item (a t1_ comment or a t3_ post) and version.
-- Its own table rather than comments.extracted_at: that column is the old
-- extractor's cursor, and both run side by side until the switch, so neither
-- may skip what the other has done. A row with nothing set is queued (a retry
-- owed); batch_id set means it is in a submitted batch; extracted_at set means
-- done; extract_error set means it failed twice and waits for --retry-errors.
create table if not exists extraction_state (
  item_id       text not null,          -- t1_... or t3_...
  version       text not null,          -- 'v6'
  kind          text not null check (kind in ('comment', 'post')),
  prompt_hash   text,
  model         text,
  batch_id      text,
  attempts      int  not null default 0,
  extracted_at  timestamptz,
  extract_error text,
  output        jsonb,                  -- the model's whole answer: {"mentions": [...]}
  usage         jsonb,                  -- token counts as Anthropic reported them
  cost_usd      numeric(12, 8),
  updated_at    timestamptz not null default now(),
  primary key (item_id, version)
);
-- Checked in the catalog first, like the other indexes: CREATE INDEX IF NOT
-- EXISTS takes a SHARE lock on extraction_state before it notices the index is
-- there, and behind a run's open write that wait hits lock_timeout and fails
-- the poller's boot.
do $$
begin
  perform set_config('lock_timeout', '5s', true);
  if to_regclass('extraction_state_batch_idx') is null then
    create index extraction_state_batch_idx
      on extraction_state(batch_id) where batch_id is not null;
  end if;
end $$;

-- The poller's v6 window is on first_seen_at, when a comment reached this
-- database, so a comment that arrives days after it was written (a backfill,
-- a re-read thread) is still extracted. This index serves that window, which
-- would otherwise read every comment on every pass. Building it reads
-- comments once under a SHARE lock (seconds), which holds up the poller's
-- inserts but no reads; checked in the catalog first, so it happens once. On
-- first_seen_at alone, so this file does not need comments.subreddit, which
-- the deploy adds. It is only an optimisation: a lock timeout skips it with a
-- notice (the window scans comments until a later run or boot builds it)
-- instead of failing the boot. On a boot its SHARE lock lasts until the whole
-- schema transaction commits.
do $$
begin
  perform set_config('lock_timeout', '5s', true);
  if to_regclass('comments_first_seen_idx') is null then
    begin
      create index comments_first_seen_idx on comments(first_seen_at);
    exception when lock_not_available then
      raise notice 'comments_first_seen_idx skipped (lock wait over 5s): the poller''s v6 window scans comments until a later boot builds it';
    end;
  end if;
end $$;

-- Every Message Batch extract_v6.py submits, so a re-run re-attaches to the
-- ones in flight instead of paying for them twice. hold_usd is the batch's
-- worst case, counted against the spend cap until the batch is collected.
-- An id starting 'pending-' means a submission whose outcome is unknown (the
-- process died, or the API timed out or answered 5xx after it may have
-- accepted the batch); the next run matches it against the API's batch list,
-- or see extract_v6.py --resolve-pending. 'lost' is a batch the API answers
-- 404 for (past retention, or another key): no longer re-attached, its items
-- held back until --drop-batch.
create table if not exists extract_batches (
  id           text primary key,
  version      text not null,
  requests     int  not null,
  hold_usd     numeric(12, 6) not null,
  cost_usd     numeric(12, 8),
  status       text not null default 'pending'
               check (status in ('pending', 'submitted', 'collected', 'lost')),
  created_at   timestamptz not null default now(),
  submitted_at timestamptz,
  collected_at timestamptz
);

-- The switch: which extraction the board reads. One row. 'legacy' is every
-- row the old prompts wrote (schema_version null), which is the board as it
-- is today; 'v6' is the v6 rows. Flipping it is `extract_v6.py --read v6`,
-- which updates this row and refreshes the scoring views in one go.
create table if not exists extraction_settings (
  only_row     boolean primary key default true check (only_row),
  read_version text not null default 'legacy' check (read_version in ('legacy', 'v6')),
  updated_at   timestamptz not null default now()
);
insert into extraction_settings default values on conflict do nothing;

-- The other switch: which API key extraction spends on, 'main'
-- (EXTRACT_ANTHROPIC_API_KEY) or 'backup' (EXTRACT_ANTHROPIC_BACKUP). One
-- row. Extraction flips it itself when the key in use is refused as out of
-- spend (anthropic_v6.Keys), in either direction, and every run starts on
-- the key it names. A table of its own, not a column on extraction_settings:
-- creating it takes no lock on a table the board reads.
create table if not exists extraction_key (
  only_row   boolean primary key default true check (only_row),
  active     text not null default 'main' check (active in ('main', 'backup')),
  updated_at timestamptz not null default now()
);
insert into extraction_key default values on conflict do nothing;

-- What scoring.sql, resolve.sql and the API read instead of mentions. In v6
-- mode it leaves out what the old board never had: kinds the counts exclude
-- (groceries, brands, venues, companies, other), chains.txt names, and post
-- mentions, which scoring cannot place yet (it joins every mention to a
-- comment for its author and date). Those rows are still in mentions.
-- A v6 row is live only while its comment's extraction_state row carries the
-- same prompt hash: after a prompt fix, rows of the old hash can never be
-- counted beside the new ones, even before `extract_v6.py --reset-hash`
-- deletes them. The legacy branch is unchanged.
-- Created when missing, and replaced once where the first version (without
-- the hash check) is in place; a definition that already checks the hash is
-- left alone. Replacing a view takes an exclusive lock on it, which every
-- board read would queue behind on every boot, hence the check and the
-- lock_timeout. To change its definition later, change the check with it,
-- then `python refresh.py`.
do $$
begin
  perform set_config('lock_timeout', '5s', true);
  if to_regclass('live_mentions') is null
     or position('extraction_state' in pg_get_viewdef(to_regclass('live_mentions'))) = 0 then
    create or replace view live_mentions as
    select m.*
    from mentions m
    where case (select read_version from extraction_settings)
            when 'v6' then m.schema_version = 6
                       and m.comment_id is not null
                       and coalesce(m.kind, '') not in ('grocery', 'brand', 'venue', 'company', 'other')
                       and not coalesce(m.is_chain, false)
                       and exists (select 1 from extraction_state s
                                   where s.item_id = m.comment_id and s.version = 'v6'
                                     and s.prompt_hash = m.prompt_hash)
            else m.schema_version is null
          end;
  end if;
end $$;
-- Thread mode (extract_v6.py --mode thread) sends a post and up to about 25
-- of its comments as one request. Every item still gets its own
-- extraction_state row; this table keeps what the request itself was: which
-- items it numbered, which comments it quoted as context, the model's whole
-- answer (so a mention's attribution can be checked against it later), the
-- usage, the cost and the batch it went in. members is in bracket order: the
-- thread id first when the post was item [0] (post_item), then the comments
-- as numbered. It is also the retry queue: a chunk that fails is split in
-- half and the halves wait here as 'queued' until a run sends them; a half
-- that fails too is 'failed' with fallback set, and its items go out one at a
-- time in comment and post mode instead: `alone` lists them, and routes each
-- one there while it is due (a reset takes it off). A chunk
-- a batch did not answer for another reason (expired, an API error) is
-- 'queued' again as it was. A queued chunk with nothing left due is retired as
-- 'dropped'. A new table, so creating it takes no lock anything else waits on.
create table if not exists extract_chunks (
  id           text primary key,          -- 'ch-' + 32 hex digits; the batch request's custom_id
  version      text not null,
  thread_id    text not null,
  prompt_hash  text not null,
  effort       text not null,
  post_item    boolean not null default false,
  members      text[] not null,
  context_ids  text[] not null default '{}',
  generation   smallint not null default 0,   -- 0 as chunked, 1 a half of a chunk that failed
  split_from   text,
  status       text not null default 'queued'
               check (status in ('queued', 'batched', 'done', 'failed', 'dropped')),
  fallback     boolean not null default false,  -- its failure sent its items out alone
  alone        text[] not null default '{}',     -- the items it sends alone while they are due
  attempts     int  not null default 0,          -- times the API took it
  batch_id     text,
  error        text,
  bad_ids      int,                        -- mentions dropped because their id names no item
  output       jsonb,                      -- the model's whole answer
  usage        jsonb,
  cost_usd     numeric(12, 8),
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now(),
  finished_at  timestamptz
);
-- alone came after the table's first version on this branch: a database
-- whose extract_chunks predates it gets the column here. A constant default,
-- so the ALTER only touches the catalog; checked there first, so a database
-- that has it takes no lock at all.
do $$
begin
  perform set_config('lock_timeout', '5s', true);
  if not exists (select 1 from information_schema.columns
                 where table_schema = current_schema() and table_name = 'extract_chunks'
                   and column_name = 'alone') then
    alter table extract_chunks add column if not exists alone text[] not null default '{}';
  end if;
end $$;
-- Checked in the catalog first, like every index in this file: CREATE INDEX
-- IF NOT EXISTS takes its SHARE lock before it notices the index is there.
do $$
begin
  perform set_config('lock_timeout', '5s', true);
  if to_regclass('extract_chunks_batch_idx') is null then
    create index extract_chunks_batch_idx on extract_chunks(batch_id) where batch_id is not null;
  end if;
  if to_regclass('extract_chunks_open_idx') is null then
    create index extract_chunks_open_idx on extract_chunks(thread_id) where status = 'queued';
  end if;
  -- A thread-mode run reads its threads' failed halves to know which items
  -- were handed over to go out alone.
  if to_regclass('extract_chunks_fallback_idx') is null then
    create index extract_chunks_fallback_idx on extract_chunks(thread_id) where fallback;
  end if;
end $$;

-- What the items of each version have cost in all, kept as they are stored.
-- The spend ceiling asks before every request, and adding up a cost column
-- that lies among gigabytes of answers read 800 MB each time. A row per
-- statement that changed a cost, so two writers never wait for one another;
-- extract_v6.keep_spend folds them into one. The row with `whole` set is
-- everything from before the triggers, and until it is there the total is
-- not known here and extraction_state is added up instead.
create table if not exists extraction_spend (
  version text not null,
  usd     numeric not null,
  whole   boolean not null default false
);
create or replace function note_spend() returns trigger language plpgsql as $$
begin
  if tg_op = 'INSERT' then
    insert into extraction_spend (version, usd)
    select version, sum(cost_usd) from new_rows group by 1 having sum(cost_usd) <> 0;
  elsif tg_op = 'DELETE' then
    insert into extraction_spend (version, usd)
    select version, -sum(cost_usd) from old_rows group by 1 having sum(cost_usd) <> 0;
  else
    insert into extraction_spend (version, usd)
    select version, sum(usd)
    from (select version, cost_usd as usd from new_rows union all select version, -cost_usd from old_rows) x
    group by 1 having sum(usd) <> 0;
  end if;
  return null;
end $$;
do $$
begin
  perform set_config('lock_timeout', '5s', true);
  if not exists (select 1 from pg_trigger where tgrelid = 'extraction_state'::regclass and tgname = 'note_spend_insert') then
    create trigger note_spend_insert after insert on extraction_state
      referencing new table as new_rows for each statement execute function note_spend();
    create trigger note_spend_update after update on extraction_state
      referencing old table as old_rows new table as new_rows for each statement execute function note_spend();
    create trigger note_spend_delete after delete on extraction_state
      referencing old table as old_rows for each statement execute function note_spend();
  end if;
end $$;
-- v6-extraction-schema:end
