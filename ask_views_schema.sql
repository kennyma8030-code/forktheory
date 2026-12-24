-- ===========================================================================
-- Ask mode's SQL tool (app/ask/sql.py), step two: the curated views, the
-- only data it can read. Step one, ask_role_schema.sql, makes schema `ask`
-- and role `nyceats_ask`; it is applied by hand, and this file needs it.
--
-- Each view is one city's rows (current_setting('ask.sub'), set by the tool
-- per call from the validated city), leaves out pipeline bookkeeping, costs,
-- logs, keys and embeddings, and nulls the permalink of a comment deleted
-- from Reddit (queries.permalink_sql's rule).
--
-- Rebuilt by the poller's boot (refresh.apply_ask_views), but only once
-- schema `ask` exists: a database where the owner has not applied step one
-- is left exactly as it is. scoring.sql and resolve.sql drop their
-- materialized views with CASCADE, which takes these along, so the boot
-- rebuilds them after the scoring files have committed, in a transaction of
-- its own: a failure here is logged and leaves the scoring rebuild and the
-- boot alone. Each view carries refresh's marker, so a boot with nothing
-- changed skips it. Every statement is idempotent; by hand:
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -1 -f ask_views_schema.sql
-- It creates no schema and no role, and touches nothing outside `ask`
-- except to grant the role select on these views when the role exists.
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
-- been written: the one the site shows (queries.SHOWN_SUMMARY). Costs, usage,
-- prompt and retry bookkeeping are left out.
create view ask.place_summaries with (security_barrier) as
select s.resolved_key as entity_key,
       coalesce(s.summary_v1, s.summary) as summary,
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
-- Skipped where the role does not exist (ask_role_schema.sql not applied):
-- this file never makes it.
-- ---------------------------------------------------------------------------
do $$
begin
  if exists (select 1 from pg_roles where rolname = 'nyceats_ask') then
    grant usage on schema ask to nyceats_ask;
    grant select on all tables in schema ask to nyceats_ask;
  end if;
end $$;
