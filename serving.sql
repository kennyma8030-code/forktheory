-- ===========================================================================
-- What the serving tables share: which files are built, one version number,
-- and the merge that writes only what changed. See serving.py for the
-- contract the serving_<area>.sql files follow.
-- ===========================================================================

-- One row per serving_<area>.sql. `sha` is the file last applied, `built_sha`
-- the file whose function last filled its tables for every city: the web
-- process reads the tables only when that is the file it ships itself
-- (serving.ready), so a table that is new, or still empty, is never read.
-- `stale` asks the next pass to build every city whole (a changed file, or new
-- scoring tables under it).
create table if not exists serving_files (
  area       text primary key,
  sha        text not null,
  built_sha  text,
  stale      boolean not null default true,
  applied_at timestamptz not null default now(),
  built_at   timestamptz,
  seconds    real,
  error      text
);

-- The same per city. `scored_at` is the time of the scores its rows were made
-- from (scoring_clock.as_of): where the two differ, whoever moved the scores
-- did not bring these tables along. After a failure `stale` asks for the city
-- whole, and `distrusted` keeps the site off its rows until that has worked.
create table if not exists serving_cities (
  area         text not null,
  subreddit    text not null,
  sha          text not null,
  scored_at    timestamptz,
  stale        boolean not null default false,
  distrusted   boolean not null default false,
  failures     int not null default 0,
  failed_since timestamptz,
  built_at     timestamptz,
  seconds      real,
  error        text,
  primary key (area, subreddit)
);

-- What the web process polls: a number that moves when anything it reads has.
-- One row per city, and '' for every city together. Moved last, after every
-- table is in place, so whoever sees the new number reads the new rows.
create table if not exists data_version (
  subreddit  text primary key,
  version    bigint not null default 1,
  changed_at timestamptz not null default now()
);
insert into data_version (subreddit) values ('') on conflict do nothing;


-- Make `target` say what `fresh` says about one city, or about some places of
-- it, writing only the rows that differ. Returns how many it wrote.
--
-- Rewriting a city's rows whole would do the same, but leaves as many dead
-- rows behind and pushes that much out of a small page cache; most rebuilds
-- change a handful of places.
--
-- target needs a primary key and a `subreddit` column, and `entity_key` when
-- places are given. fresh has the target's columns under the same names, in
-- any order, and only rows of this city and these places.
create or replace function serving_merge(p_target regclass, p_fresh regclass,
                                         p_city text, p_places text[]) returns bigint
language plpgsql as $$
declare
  cols text; keys text; same text; news text; olds text; sets text;
  scope text := 'x.subreddit = $1';
  wrote bigint; n bigint;
begin
  if p_places is not null then
    if cardinality(p_places) = 0 then return 0; end if;
    scope := scope || ' and x.entity_key = any($2)';
  end if;
  select string_agg(quote_ident(a.attname), ', ' order by a.attnum) into cols
  from pg_attribute a where a.attrelid = p_target and a.attnum > 0 and not a.attisdropped and a.attgenerated = '';
  select string_agg(quote_ident(a.attname), ', '),
         string_agg(format('f.%1$I = x.%1$I', a.attname), ' and ')
    into keys, same
  from pg_index i join pg_attribute a on a.attrelid = i.indrelid and a.attnum = any(i.indkey)
  where i.indrelid = p_target and i.indisprimary;
  if keys is null then raise exception 'serving_merge: % has no primary key', p_target; end if;

  -- The first build of a city goes in as it comes, in fresh's own order.
  execute format('select 1 from %s x where %s limit 1', p_target, scope) into n using p_city, p_places;
  if n is null then
    execute format('insert into %1$s (%2$s) select %2$s from %3$s', p_target, cols, p_fresh);
    get diagnostics wrote = row_count;
    return wrote;
  end if;

  execute format('delete from %s x where %s and not exists (select 1 from %s f where %s)',
                 p_target, scope, p_fresh, same) using p_city, p_places;
  get diagnostics wrote = row_count;

  select string_agg(format('f.%I', a.attname), ', ' order by a.attnum),
         string_agg(format('x.%I', a.attname), ', ' order by a.attnum),
         string_agg(format('%1$I = excluded.%1$I', a.attname), ', ' order by a.attnum)
    into news, olds, sets
  from pg_attribute a
  where a.attrelid = p_target and a.attnum > 0 and not a.attisdropped and a.attgenerated = ''
    and not exists (select 1 from pg_index i where i.indrelid = p_target and i.indisprimary
                                               and a.attnum = any(i.indkey));
  if news is null then
    execute format('insert into %1$s (%2$s) select %2$s from %3$s on conflict do nothing', p_target, cols, p_fresh);
  else
    execute format('insert into %1$s (%2$s) select %2$s from %3$s f
                    where not exists (select 1 from %1$s x where %4$s and row(%5$s) is not distinct from row(%6$s))
                    on conflict (%7$s) do update set %8$s',
                   p_target, cols, p_fresh, same, olds, news, keys, sets);
  end if;
  get diagnostics n = row_count;
  return wrote + n;
end $$;
