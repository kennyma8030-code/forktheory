-- Before going back to code from before December 27, 2026: take away the scoring
-- tables and the triggers that feed them (changes.sql, scoring*.sql,
-- resolve.sql). Older code makes materialized views of the same names, and
-- its boot fails on a table that stands in their place. Nothing here is
-- evidence: all of it is rebuilt from the raw tables, by either version.
--
--   psql "$DATABASE_URL" -1 -v ON_ERROR_STOP=1 -f migrations/undo_incremental_scores.sql
--
-- then deploy the older code at once: the board is gone until its poller has
-- booted. Going forward again needs nothing by hand.
set local lock_timeout = '5s';
do $$
declare r record;
begin
  -- The triggers go with their functions. One left behind without its table
  -- would fail every write of a comment.
  for r in select oid::regprocedure as f from pg_proc
           where pronamespace = 'public'::regnamespace and proname like 'note\_%' and proname <> 'note_spend' loop
    execute format('drop function %s cascade', r.f);
  end loop;
  drop procedure if exists watch_table(text, text, text[]);
  drop table if exists score_changes;
  for r in select oid, oid::regclass as name, relkind from pg_class
           where relnamespace = 'public'::regnamespace and relkind in ('r', 'v')
             and obj_description(oid, 'pg_class') ~ '^nyceats (scoring|scoring_mentions|scoring_v2|resolve)\.sql ' loop
    if exists (select 1 from pg_class where oid = r.oid) then      -- a cascade may have taken it
      execute format('drop %s %s cascade', case r.relkind when 'r' then 'table' else 'view' end, r.name);
    end if;
  end loop;
end $$;
