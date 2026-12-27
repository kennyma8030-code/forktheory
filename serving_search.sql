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
-- from one to the other. `ids` is an int8 per comment (hashtextextended of its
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
-- `vocab` the rows its vocabulary is made of, and `facts` (for every city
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

-- Codes are noise to a compressor and packs are compressed already.
alter table search_codes alter column ids set storage external;
alter table search_codes alter column codes set storage external;
alter table search_packs alter column data set storage external;

-- The vectors of searches somebody made: what the embedding model answered
-- for each text, kept for good, so the same words never wait on it again.
create table if not exists search_vectors (
  model  text  not null,
  text   text  not null,
  vector bytea not null,                -- halfvec's own numbers, 2 bytes each
  primary key (model, text)
);
