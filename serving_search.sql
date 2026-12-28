-- code: serving_search.py app/hoods.py app/search.py app/meaning.py app/heard.py app/searchcodec.py app/arrays.py
-- ===========================================================================
-- What search reads, made ahead: two tables of packed arrays.
--
-- A search compares a query with every comment of a city, so nothing it reads
-- can come out of the database a row at a time. The web process keeps these
-- arrays in files of its own (app/searchpack.py) and asks the database only
-- for the text of the comments it shows.
--
-- Written by serving_search.py after the scoring views are refreshed. Caches
-- like every score: drop both and search answers from the live tables again,
-- by words instead of by meaning, until the next build.
--
-- Safe to run any time: it creates what is missing and touches no other table.
-- ===========================================================================

-- The comments' vectors as short codes (app/searchcodec.py), in runs of up to
-- serving_search.RUN comments. A comment's code never changes, so a full run
-- is written once; new comments go to the last one. `codec` says what the
-- codes mean, and codes of two codecs live side by side while a release moves
-- from one to the other. The comments that knock their place have runs of their
-- own under `<codec>.against`, which only Ask reads. `ids` is an int8 per comment (hashtextextended of its
-- id), `codes` CODE_BYTES each in the same order.
create table if not exists search_codes (
  subreddit text  not null,
  codec     text  not null,
  run       int   not null,
  version   text  not null,             -- hash of the two columns below
  n         int   not null,
  ids       bytea not null,
  codes     bytea not null,
  primary key (subreddit, codec, run)
);

-- One blob per city and part: `serve` is what a search looks things up in,
-- `vocab` the rows its vocabulary is made of, `against` what `serve` leaves out
-- (the mentions that knock their place, for Ask), and `facts` (for every city
-- together, under '') what serving_search.py remembers of each mention, so
-- that it reads a mention once and never again. `format` is the layout, so
-- that two versions of the site can each find theirs. `source` is what the
-- blob was made from: a build that would read the same thing skips it.
create table if not exists search_packs (
  subreddit text  not null,
  part      text  not null,
  format    int   not null,
  version   text  not null,             -- hash of data, unpacked
  source    text,
  data      bytea not null,
  made_at   timestamptz not null default now(),
  primary key (subreddit, part, format)
);

-- Codes are noise to a compressor and packs are compressed already. Only
-- where it is not so yet: to say it again takes the table from its readers.
do $$
declare c record;
begin
  for c in select a.attrelid::regclass as t, a.attname as n from pg_attribute a
           where a.attrelid in ('search_codes'::regclass, 'search_packs'::regclass)
             and a.attname in ('ids', 'codes', 'data') and a.attstorage <> 'e' and not a.attisdropped
  loop
    execute format('alter table %s alter column %I set storage external', c.t, c.n);
  end loop;
end $$;
