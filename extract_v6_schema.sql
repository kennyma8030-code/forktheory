-- v6 extraction storage: the v6 columns on mentions, post mentions, the v6
-- cursor, the batch ledger, the one switch that says which mentions the
-- board reads, and thread mode's chunk record (extract_chunks, last).
--
--   psql "$DATABASE_URL" -f extract_v6_schema.sql
--
-- Apply it by hand, once, before deploying the code that reads it. schema.sql
-- carries the same block (tests/test_extract_v6_schema.py keeps the two
-- identical), so a fresh database gets it on boot like everything else, and a
-- deploy that skipped this step would apply it on the poller's first boot.
-- It is idempotent: each change is guarded by a catalog check, so a second
-- run, and every boot after the first, alters nothing and takes no lock on
-- mentions, comments, extraction_state or live_mentions (only catalog reads
-- and the one-row insert into extraction_settings).
--
-- The first run does take locks: an ACCESS EXCLUSIVE lock on mentions for the
-- ALTERs (catalog-only, so brief once granted), a SHARE lock on mentions while
-- the partial index is built and one on comments while comments_first_seen_idx
-- is. Waiting for them behind a long query would stall
-- the app's reads queued behind it, so the waits are capped by
-- lock_timeout = 5s: if it fires, the whole step rolls back (the ALTERs are
-- one statement), nothing is half-applied, and you simply run it again,
-- ideally at a quiet moment.
set lock_timeout = '5s';
--
-- What changes for the live site: nothing. Old rows keep every new column
-- null, extraction_settings starts at 'legacy', and live_mentions in legacy
-- mode is exactly the rows the board counts today.
--
-- Why columns AND raw: the columns are what scoring and the API read, so they
-- are typed and checked. `raw` keeps each mention exactly as the model
-- returned it, and extraction_state.output keeps the model's whole answer for
-- every item, mentions or not, so a field nobody has a column for yet is never
-- lost and a column can be re-derived without paying for a re-run.
--
-- Levels are small integers so they sort and count directly:
--   -2 extreme_knock, -1 knock, 0 mixed, 1 praise, 2 superlative_praise.
-- NULL means the text said nothing; 0 means it gave a middling verdict.
-- price_level uses the same range: -2 very_cheap .. 2 very_expensive.
--
-- A v6 row also fills the legacy columns (aspects, expensiveness,
-- is_firsthand, is_negated, dishes, descriptors, restaurant_raw = name,
-- neighborhood_hint = location) through prompts_v6/v6_adapter.py, so
-- scoring.sql and the app read v6 rows without being rewritten.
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
