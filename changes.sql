-- ===========================================================================
-- What the scores have not taken in yet.
--
-- A refresh used to rebuild everything because it could not tell what had
-- changed. These triggers write down what did, in the transaction that
-- changed it, so a refresh reads only that, and one with nothing written
-- down is over at once. Exact on purpose: Postgres's own counters are late
-- and are lost in a crash, and a newest-id check misses an edit or a delete.
--
-- Each trigger runs once per statement and leaves one small row per thing
-- changed. refresh.py takes the rows it can see and deletes those alone when
-- their work is stored, so a change made meanwhile waits for the next pass,
-- and a refresh that dies halfway is done again.
--
-- kind      key          what it asks of the refresh
--   mention  mentions.id   weigh these mentions again (added, edited, deleted)
--   item     comment id    the mentions of this comment (extracted again)
--   score    comment id    the same, but only its votes or its place in the
--                          thread moved: it waits for the city's next refresh
--   gone     comment id    deleted from Reddit: the serving tables must know
--   name     typed name    this name may stand for another place now
--   names    -             so may every name of the city (its list was loaded)
--   place    entity_key    this place's mentions changed (the refresh's own
--                          note, between its two halves), or it was excluded
--   detail   entity_key    its hours, summary or picture changed: no score
--   all      -             the board reads other mentions: start over
--
-- Applied by refresh.apply_sql when its text changes. Every trigger function
-- does as little as it can, because a failure in one would fail the write it
-- watches.
-- ===========================================================================
create table if not exists score_changes (
  id        bigint generated always as identity primary key,
  kind      text not null,
  subreddit text,
  key       text,
  at        timestamptz not null default now()
);

create or replace function note_mentions() returns trigger language plpgsql as $$
begin
  if tg_op in ('DELETE', 'UPDATE') then
    insert into score_changes (kind, key) select 'mention', id::text from old_rows;
  end if;
  if tg_op in ('INSERT', 'UPDATE') then
    insert into score_changes (kind, key) select 'mention', id::text from new_rows;
  end if;
  return null;
end $$;

-- live_mentions counts a mention only while extraction_state holds the prompt
-- that wrote it, so the state decides what is live as much as the mention.
create or replace function note_extraction() returns trigger language plpgsql as $$
begin
  if tg_op = 'INSERT' then
    insert into score_changes (kind, key)
    select 'item', n.item_id from new_rows n
    where n.version = 'v6' and exists (select 1 from mentions m where m.comment_id = n.item_id);
  elsif tg_op = 'UPDATE' then
    insert into score_changes (kind, key)
    select 'item', n.item_id from new_rows n join old_rows o on o.item_id = n.item_id and o.version = n.version
    where n.version = 'v6' and n.prompt_hash is distinct from o.prompt_hash
      and exists (select 1 from mentions m where m.comment_id = n.item_id);
  else
    insert into score_changes (kind, key)
    select 'item', o.item_id from old_rows o
    where o.version = 'v6' and exists (select 1 from mentions m where m.comment_id = o.item_id);
  end if;
  return null;
end $$;

create or replace function note_comments() returns trigger language plpgsql as $$
begin
  insert into score_changes (kind, subreddit, key)
  select case when n.author is distinct from o.author or n.created_utc <> o.created_utc
                or n.thread_id <> o.thread_id or n.subreddit <> o.subreddit then 'item'
              when n.was_deleted_later <> o.was_deleted_later then 'gone' else 'score' end,
         n.subreddit, n.id
  from new_rows n join old_rows o on o.id = n.id
  where (n.score, n.score_settled, n.root_comment_id, n.was_deleted_later, n.author, n.created_utc, n.thread_id, n.subreddit)
        is distinct from
        (o.score, o.score_settled, o.root_comment_id, o.was_deleted_later, o.author, o.created_utc, o.thread_id, o.subreddit)
    and exists (select 1 from mentions m where m.comment_id = n.id);
  -- Deleted later AND settled: both are asked for, the votes at leisure.
  insert into score_changes (kind, subreddit, key)
  select 'score', n.subreddit, n.id
  from new_rows n join old_rows o on o.id = n.id
  where n.was_deleted_later <> o.was_deleted_later
    and (n.score, n.score_settled, n.root_comment_id) is distinct from (o.score, o.score_settled, o.root_comment_id)
    and exists (select 1 from mentions m where m.comment_id = n.id);
  return null;
end $$;

-- A thread's words decide whether a mention in it was prompted.
create or replace function note_threads() returns trigger language plpgsql as $$
begin
  insert into score_changes (kind, subreddit, key)
  select 'item', n.subreddit, c.id
  from new_rows n join old_rows o on o.id = n.id join comments c on c.thread_id = n.id
  where (n.title, n.selftext) is distinct from (o.title, o.selftext)
    and exists (select 1 from mentions m where m.comment_id = c.id);
  return null;
end $$;

-- (kind) alias_overrides and excluded_entities, one row per name or place.
create or replace function note_keys() returns trigger language plpgsql as $$
begin
  if tg_op in ('DELETE', 'UPDATE') then
    insert into score_changes (kind, subreddit, key) select tg_argv[0], subreddit, entity_key from old_rows;
  end if;
  if tg_op in ('INSERT', 'UPDATE') then
    insert into score_changes (kind, subreddit, key) select tg_argv[0], subreddit, entity_key from new_rows;
  end if;
  return null;
end $$;

-- The same for the tables whose key column has another name (tg_argv[1]).
create or replace function note_named() returns trigger language plpgsql as $$
begin
  if tg_op in ('DELETE', 'UPDATE') then
    execute format('insert into score_changes (kind, subreddit, key) select distinct %L, subreddit, %I from old_rows',
                   tg_argv[0], tg_argv[1]);
  end if;
  if tg_op in ('INSERT', 'UPDATE') then
    execute format('insert into score_changes (kind, subreddit, key) select distinct %L, subreddit, %I from new_rows',
                   tg_argv[0], tg_argv[1]);
  end if;
  return null;
end $$;

-- A city's list, loaded whole. A new row can be the nearest match of any name.
create or replace function note_list() returns trigger language plpgsql as $$
begin
  if tg_table_name = 'restaurants' then
    insert into score_changes (kind, subreddit) values ('names', 'FoodNYC');
  elsif tg_op = 'DELETE' then
    insert into score_changes (kind, subreddit) select distinct 'names', subreddit from old_rows;
  else
    insert into score_changes (kind, subreddit) select distinct 'names', subreddit from new_rows;
  end if;
  return null;
end $$;

create or replace function note_all() returns trigger language plpgsql as $$
begin
  insert into score_changes (kind) values ('all');
  return null;
end $$;

-- `create or replace trigger` would take the lock on every boot; a trigger
-- that is there stays. A table that is not there yet gets its triggers on the
-- boot after it (refresh.apply_changes checks for them by name).
create or replace procedure watch_table(p_table text, p_function text, variadic p_args text[] default '{}')
language plpgsql as $$
declare
  op text; refs text; call text;
begin
  if to_regclass(p_table) is null or (select relkind from pg_class where oid = to_regclass(p_table)) <> 'r' then return; end if;
  select coalesce(string_agg(quote_literal(a), ', '), '') into call from unnest(p_args) a;
  foreach op in array array['insert', 'update', 'delete'] loop
    continue when exists (select 1 from pg_trigger where tgrelid = to_regclass(p_table)
                                                     and tgname = p_function || '_' || op);
    refs := case op when 'insert' then 'new table as new_rows'
                    when 'delete' then 'old table as old_rows'
                    else 'old table as old_rows new table as new_rows' end;
    execute format('create trigger %I after %s on %s referencing %s for each statement execute function %I(%s)',
                   p_function || '_' || op, op, p_table, refs, p_function, call);
  end loop;
end $$;

call watch_table('mentions', 'note_mentions');
call watch_table('extraction_state', 'note_extraction');
call watch_table('alias_overrides', 'note_keys', 'name');
call watch_table('excluded_entities', 'note_keys', 'place');
call watch_table('restaurants', 'note_list');
call watch_table('city_restaurants', 'note_list');
call watch_table('place_labels', 'note_named', 'name', 'name_key');
call watch_table('place_summaries', 'note_named', 'detail', 'resolved_key');
call watch_table('restaurant_details', 'note_named', 'detail', 'entity_key');
call watch_table('restaurant_images', 'note_named', 'detail', 'entity_key');
call watch_table('similar_places', 'note_named', 'detail', 'entity_key');

-- Comments arrive without a mention, so only an update can matter.
do $$
begin
  if not exists (select 1 from pg_trigger where tgrelid = 'comments'::regclass and tgname = 'note_comments_update') then
    create trigger note_comments_update after update on comments
      referencing old table as old_rows new table as new_rows for each statement execute function note_comments();
  end if;
  if not exists (select 1 from pg_trigger where tgrelid = 'threads'::regclass and tgname = 'note_threads_update') then
    create trigger note_threads_update after update on threads
      referencing old table as old_rows new table as new_rows for each statement execute function note_threads();
  end if;
  if to_regclass('extraction_settings') is not null
     and not exists (select 1 from pg_trigger where tgrelid = to_regclass('extraction_settings') and tgname = 'note_all_update') then
    create trigger note_all_update after update on extraction_settings
      for each statement execute function note_all();
  end if;
end $$;

-- The raw tables only grow, so "a fifth of it is dead" comes months apart, and
-- until then the pages new rows went to are not known to be all visible: a
-- scan that could answer from an index alone fetches every row as well, which
-- the count of a city's comments (score_board) does each day. A fiftieth
-- instead, and at some 40 MB a second, so the visitors keep the disk.
do $$
declare t text;
begin
  foreach t in array array['comments', 'mentions', 'extraction_state', 'extract_chunks'] loop
    continue when to_regclass(t) is null
      or (select coalesce(reloptions::text, '') like '%autovacuum_vacuum_scale_factor%' from pg_class where oid = to_regclass(t));
    execute format('alter table %I set (autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_insert_scale_factor = 0.02, '
                   'autovacuum_analyze_scale_factor = 0.02, autovacuum_vacuum_cost_delay = 20)', t);
  end loop;
end $$;
