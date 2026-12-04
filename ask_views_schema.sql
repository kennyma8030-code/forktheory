-- ===========================================================================
-- Ask mode's SQL tool (app/ask/sql.py): the only data it can read, and the
-- only role it reads it as.
--
-- The tool runs one SELECT a model wrote, and that model reads Reddit
-- comments, any of which may try to steer it. So what the query can touch is
-- decided here, by the database, not by inspecting its text:
--
--   * schema `ask` holds curated views and nothing else. Each one is one
--     city's rows (current_setting('ask.sub'), set by the tool per call from
--     the validated city), leaves out pipeline bookkeeping, costs, logs,
--     keys and embeddings, and nulls the permalink of a comment deleted from
--     Reddit (queries.permalink_sql's rule).
--   * role `nyceats_ask` logs in on a connection of its own (ASK_DATABASE_URL)
--     and can read that schema and nothing else: no grant on any table in
--     `public`, no membership in any role (so SET ROLE has nowhere to go),
--     read-only transactions, short timeouts and a temp-file cap by default.
--     The views run with their owner's rights, which is how the role reads
--     tables it has no grant on, and only through them.
--
-- What the role can still do that no grant controls: call the functions
-- PUBLIC may call. The tool's text check refuses the ones with effects
-- outside the query (advisory locks, set_config, sleeping, signalling); the
-- role's own limits bound the rest. Nothing is revoked from PUBLIC, which
-- would reach every role the pipeline might run as.
--
-- The role has no password here: a secret never goes in a file. After
-- applying this file, set one by hand and put the connection string in the
-- web service's ASK_DATABASE_URL (the tool reports itself unavailable
-- without it, and refuses a URL whose role is a superuser or can read
-- anything in `public`):
--   psql "$DATABASE_URL" -c '\password nyceats_ask'
--   ASK_DATABASE_URL=postgresql://nyceats_ask:<password>@<host>:<port>/<db>
--
-- Applied by refresh.apply_sql, last in refresh.SQL_FILES: scoring.sql and
-- resolve.sql drop their materialized views with CASCADE, which takes every
-- view here that reads them along, so this file runs again whenever they
-- do. Each view here carries refresh's marker, so a boot with nothing
-- changed skips it. Every statement is idempotent; by hand:
--   psql "$DATABASE_URL" -1 -f ask_views_schema.sql
-- Creating and altering the role needs a superuser (temp_file_limit is a
-- superuser setting). Without one the role is left as it is, with a notice,
-- and the views are still built: a laptop's boot must not fail for Ask.
--
-- app/ask/schema_doc.py describes these views to the model, column by
-- column; tests/test_ask_sql.py fails if the two disagree. Each output
-- column below is written `<expression> as <name>` at the end of its line,
-- which is what that test reads.
-- ===========================================================================

-- Waits are capped, as in schema.sql: the drops below need a brief exclusive
-- lock on each view, and must not queue the tool's reads behind them for
-- long. Transaction-local, and only if the caller set no cap of its own.
select set_config('lock_timeout', '5s', true) where current_setting('lock_timeout') = '0';

create schema if not exists ask;
comment on schema ask is
  'Curated, read-only views for Ask mode''s SQL tool (ask_views_schema.sql). Nothing else belongs here.';
revoke all on schema ask from public;

-- The role. NOINHERIT and no memberships: with nothing to switch to, a
-- `set role` or set_config('role', ...) smuggled into a query has no target.
-- The connection limit keeps a burst of tool calls from using the
-- database's connections up: two web processes run at most four tools at a
-- time each, one connection per call. Attributes are re-asserted on every
-- run, so an accidental grant of one is undone here.
--
-- The session defaults bound a connection made some other way with these
-- credentials too (psql, a misconfigured client), under the per-call
-- settings the tool makes itself:
--   read-only       a second line behind the missing write grants
--   timeouts        no statement past 8 s, no transaction past 12 s, no lock
--                   wait past 1 s (a refresh's drop must not stall it), no
--                   idle transaction past 10 s: whatever a session holds,
--                   an advisory lock included, is gone within seconds even
--                   if the web process dies mid-call
--   temp_file_limit a sort or hash that spills cannot fill the volume
--   search_path     the curated views first, the catalog only after them
-- transaction_timeout is Postgres 17's; production is 18.
do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'nyceats_ask') then
    create role nyceats_ask login;
  end if;
  alter role nyceats_ask login nosuperuser nocreatedb nocreaterole noinherit noreplication
    nobypassrls connection limit 8;
  alter role nyceats_ask set default_transaction_read_only = on;
  alter role nyceats_ask set statement_timeout = '8s';
  alter role nyceats_ask set lock_timeout = '1s';
  alter role nyceats_ask set idle_in_transaction_session_timeout = '10s';
  alter role nyceats_ask set temp_file_limit = '256MB';
  alter role nyceats_ask set work_mem = '32MB';
  alter role nyceats_ask set search_path = ask, pg_catalog;
  alter role nyceats_ask set standard_conforming_strings = on;
  if current_setting('server_version_num')::int >= 170000 then
    execute 'alter role nyceats_ask set transaction_timeout = ''12s''';
  end if;
exception when insufficient_privilege then
  raise notice 'nyceats_ask not created or updated (%): the ask views are built, the sql tool has no role to run as', sqlerrm;
end $$;


-- ---------------------------------------------------------------------------
-- The views. Dropped and recreated rather than replaced, so a column can be
-- renamed or reordered; nothing depends on them.
--
-- Column names follow the other Ask tools' sets, so a join is `using (...)`:
-- entity_key (the resolved place, as on every board view), person (the
-- commenter as the ratings count them: the username, or the comment's id
-- for a deleted account, so each deleted comment is its own person) and
-- upvotes (Reddit's score).
--
-- security_barrier where it costs nothing measurable: a predicate the model
-- writes is then never run on another city's rows, so an error it raises
-- cannot carry their text. comments and mentions go without: a barrier
-- view is never flattened, so a join from a saved set cannot reach their
-- indexes, and joining 3,000 comment ids took 13 s through mentions (over
-- the time limit) and 1.2 s through comments, against 26 ms and a few ms
-- without. What those two would hide is other cities' comments and the
-- extraction rows the board does not count, all public Reddit text; the
-- tool also strips quoted values out of the data errors it passes on.
-- ---------------------------------------------------------------------------
drop view if exists ask.threads;
drop view if exists ask.comments;
drop view if exists ask.mentions;
drop view if exists ask.places;
drop view if exists ask.place_summaries;
drop view if exists ask.place_category_ratings;
drop view if exists ask.place_voices;
drop view if exists ask.place_category_voices;
drop view if exists ask.official_records;

-- One row per Reddit post. Deleted posts keep their text here as on the
-- site; there is no thread permalink to suppress.
create view ask.threads with (security_barrier) as
select t.id as thread_id,
       t.title as title,
       t.selftext as body,
       coalesce(nullif(t.author, '[deleted]'), t.id) as person,
       t.created_utc as posted_at,
       t.score as upvotes,
       t.num_comments as comment_count,
       t.was_deleted_later as deleted_later
from public.threads t
where t.subreddit = current_setting('ask.sub');

-- One row per comment. Bookkeeping (retrieval times, extraction cursors,
-- settle flags) is left out.
create view ask.comments as
select c.id as comment_id,
       c.thread_id as thread_id,
       c.parent_comment_id as parent_comment_id,
       c.depth as depth,
       coalesce(nullif(c.author, '[deleted]'), c.id) as person,
       c.body as body,
       c.created_utc as posted_at,
       c.score as upvotes,
       case when c.was_deleted_later then null else c.permalink end as permalink,
       c.was_deleted_later as deleted_later
from public.comments c
where c.subreddit = current_setting('ask.sub');

-- One row per place named in a comment: what the v6 extraction read in it
-- (the fields queries.EXTRACTION_COLUMN shows, under the same names), with
-- the comment it came from. The mentions the board counts (live_mentions),
-- keyed by the RESOLVED place as every board view is, so a count here
-- matches the site. Inner join on entity_alias, as queries.PLACE_MENTIONS
-- does: a filter on entity_key then walks entity_alias_resolved_idx instead
-- of every mention. The typed key, model and prompt bookkeeping and the raw
-- model output are left out.
create view ask.mentions as
select m.id as mention_id,
       m.comment_id as comment_id,
       c.thread_id as thread_id,
       al.resolved_key as entity_key,
       m.restaurant_raw as name_as_written,
       coalesce(nullif(c.author, '[deleted]'), c.id) as person,
       c.created_utc as posted_at,
       c.score as upvotes,
       m.kind as kind,
       m.named_in as named_in,
       m.experience as experience,
       m.opinion as opinion,
       m.overall_level as overall_level,
       m.taste_level as taste_level,
       m.value_level as value_level,
       m.service_level as service_level,
       m.atmosphere_level as atmosphere_level,
       m.wait_level as wait_level,
       m.price_level as price_level,
       coalesce(m.avoid, false) as avoid,
       m.timeframe as timeframe,
       m.trend as trend,
       m.status as status,
       m.neighborhood_hint as location,
       case when jsonb_typeof(m.dish_opinions) = 'array' then m.dish_opinions end as dish_opinions,
       case when jsonb_typeof(m.notes) = 'array' then m.notes end as notes,
       case when jsonb_typeof(m.tags) = 'array' then array(select jsonb_array_elements_text(m.tags)) end as tags,
       c.body as body,
       case when c.was_deleted_later then null else c.permalink end as permalink
from public.live_mentions m
join public.comments c on c.id = m.comment_id
join public.entity_alias al on al.subreddit = c.subreddit and al.entity_key = m.entity_key
where c.subreddit = current_setting('ask.sub');

-- One row per place on the city's board: its attention (all time) and its
-- rating (the last 365 days), side by side and never combined. The legacy
-- aspect scores and the volume internals are left out: the category
-- ratings below are what the site shows.
create view ask.places with (security_barrier) as
select l.entity_key as entity_key,
       coalesce(l.official_name, l.entity_key) as name,
       l.cuisine as cuisine,
       l.boroughs as areas,
       pl.neighborhood as neighborhood,
       coalesce(l.is_chain, false) as is_chain,
       coalesce(l.closed, false) as closed,
       l.raw_mentions as mention_count,
       l.distinct_authors as people,
       l.first_seen as first_mentioned_at,
       l.last_seen as last_mentioned_at,
       coalesce(l.momentum_fired, false) as trending,
       r.recommenders as recommenders,
       r.pos as rated_pos,
       r.neg as rated_neg,
       r.neutral as rated_neutral,
       r.superlative as rated_best,
       r.pct_pos as pct_positive,
       r.lb as rating_lower_bound,
       coalesce(r.rankable, false) as rankable,
       r.badge as badge,
       r.last_voice as last_voice_at
from public.entity_leaderboard l
left join public.entity_rating r on r.subreddit = l.subreddit and r.entity_key = l.entity_key
left join public.place_labels pl on pl.subreddit = l.subreddit and pl.name_key = l.entity_key
where l.subreddit = current_setting('ask.sub');

-- The written summary of what commenters say about a place, where one has
-- been written. Costs, usage, prompt and retry bookkeeping are left out.
create view ask.place_summaries with (security_barrier) as
select s.resolved_key as entity_key,
       s.summary as summary,
       s.mention_count as comments_read,
       s.last_mention_at as newest_comment_at,
       s.written_at as written_at
from public.place_summaries s
where s.subreddit = current_setting('ask.sub')
  and s.summary is not null;

-- The rating per category (taste, value, service, atmosphere, wait).
create view ask.place_category_ratings with (security_barrier) as
select r.entity_key as entity_key,
       r.category as category,
       r.pos as rated_pos,
       r.neg as rated_neg,
       r.neutral as rated_neutral,
       r.pct_pos as pct_positive,
       r.lb as rating_lower_bound,
       r.rankable as rankable
from public.entity_category_rating r
where r.subreddit = current_setting('ask.sub');

-- The people behind a rating: each person's latest stated opinion of a
-- place in the window, the exact mention the count was made from.
create view ask.place_voices with (security_barrier) as
select v.entity_key as entity_key,
       v.person as person,
       v.voice as voice,
       v.level as level,
       v.comment_id as comment_id,
       v.mention_id as mention_id,
       v.created_utc as posted_at
from public.place_voices v
where v.subreddit = current_setting('ask.sub');

-- The same per category.
create view ask.place_category_voices with (security_barrier) as
select v.entity_key as entity_key,
       v.category as category,
       v.person as person,
       v.voice as voice,
       v.level as level,
       v.comment_id as comment_id,
       v.mention_id as mention_id,
       v.created_utc as posted_at
from public.place_category_voices v
where v.subreddit = current_setting('ask.sub');

-- The city's official list (its health department's inspections), whether
-- or not anyone has mentioned a place: addresses, the listed cuisine,
-- whether it is a chain or closed. Read through scoring.sql's `places`, the
-- one place that knows New York's list is a table of its own.
create view ask.official_records with (security_barrier) as
select p.name_key as entity_key,
       p.name as official_name,
       p.cuisine as cuisine,
       p.areas as areas,
       pl.neighborhood as neighborhood,
       p.location_count as location_count,
       p.addresses as addresses,
       p.is_chain as is_chain,
       p.closed as closed,
       p.last_seen as last_inspected
from public.places p
left join public.place_labels pl on pl.subreddit = p.subreddit and pl.name_key = p.name_key
where p.subreddit = current_setting('ask.sub');


-- ---------------------------------------------------------------------------
-- Grants. Re-made on every run: dropping a view drops its grants with it.
-- The default privilege covers a view added here later by the same owner.
-- Skipped, like the role, where the role could not be made.
-- ---------------------------------------------------------------------------
do $$
begin
  if exists (select 1 from pg_roles where rolname = 'nyceats_ask') then
    grant usage on schema ask to nyceats_ask;
    grant select on all tables in schema ask to nyceats_ask;
    alter default privileges in schema ask grant select on tables to nyceats_ask;
  end if;
end $$;
