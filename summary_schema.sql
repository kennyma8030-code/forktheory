-- Place summaries (summarize.py): a few sentences per restaurant on what
-- r/FoodNYC says about it, written by Claude Haiku 5.5 from its comments.
--
--   psql "$DATABASE_URL" -f summary_schema.sql
--
-- Apply it by hand once, or let the poller's next boot do it: schema.sql
-- carries the same block (tests/test_summary_schema.py keeps the two
-- identical). The tables are CREATE TABLE IF NOT EXISTS, which checks the
-- catalog before it takes any lock; a column added after a table's first
-- version is added behind a catalog check of its own, so re-applying the
-- file upgrades an older table, and a second run and every boot after the
-- first take no lock at all. Nothing here touches an existing table but
-- these. The lock_timeout caps the one ALTER's wait.
set lock_timeout = '5s';
--
-- These are caches and a ledger, never truth. Only `mentions` and the raw
-- tables are truth; every summary can be dropped and written again from the
-- comments. That is why they live in a table of their own, not as a column
-- on anything that holds evidence.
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
