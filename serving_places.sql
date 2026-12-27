-- ===========================================================================
-- What a restaurant's own page reads, laid out by place.
--
-- A page about one place used to gather its evidence from tables laid out by
-- when things were written: Katz's 3,900 mentions are spread over a 2 GB
-- table and their comments over another, so opening it cold read thousands
-- of pages from all over the disk. Nothing here is new information. Each row
-- of place_pages is one place, with what its page counts already counted and
-- its mentions as four short lists, so any order, filter or page of its
-- comments is picked from one row and only the comments shown are then read
-- from the live tables.
--
-- That last part is a rule, not only a saving: the text, the score and above
-- all was_deleted_later of a comment on the page are always read live
-- (queries.permalink_sql), so no copy here can bring back a link to a
-- comment that is gone.
--
-- Written by serving_places.py, after the scoring views are refreshed. A
-- cache like every score: drop all of it and the app answers from the live
-- tables again, slower, until the next build.
--
-- Safe to run any time: it creates what is missing and touches no other table.
-- ===========================================================================

create table if not exists place_pages (
  subreddit   text   not null,
  entity_key  text   not null,          -- resolved, as on entity_leaderboard
  -- What the row was built from: `sig` hashes the place's mention ids with
  -- their scores, `dish_sig` its entry in the dish groups file and the
  -- version of the code that built it. A build rewrites only the rows whose
  -- signatures moved (serving_places.py).
  sig         bigint not null,
  dish_sig    bigint not null,
  -- The place's mentions, newest first and then by id, one value each per
  -- mention: its id, when its comment was posted (epoch seconds), the
  -- comment's score, and everything the page filters or sorts on packed into
  -- one integer (serving_places.BITS says which bit is what). Lists and not a
  -- row per mention, because a row costs 28 bytes before it holds anything:
  -- 1.85 million mentions are 49 MB this way and 390 MB as rows.
  ids         int[]  not null,
  times       int[]  not null,
  scores      int[]  not null,
  bits        int[]  not null,
  -- Counted ahead, most first, as [name, mentions] pairs.
  dishes      jsonb  not null,
  descriptors jsonb  not null,
  hoods       jsonb  not null,
  -- The mentions behind a v2 flag, harshest first (queries.standout_negatives).
  standouts   int[],
  primary key (subreddit, entity_key)
) with (fillfactor = 90);

-- The text of the comments of the places with many, by place, for the search
-- inside one place's comments, which has to look at every one. In pieces of
-- serving_places.PART mentions, oldest first, so a new comment rewrites the
-- last piece and not the place. ids[i] is the mention bodies[i] belongs to.
create table if not exists place_texts (
  subreddit  text not null,
  entity_key text not null,
  part       int  not null,
  ids        int[]  not null,
  bodies     text[] not null,
  primary key (subreddit, entity_key, part)
);

-- One row: a number that goes up whenever a page about a place may read
-- differently, so the web app knows when to drop the pages it keeps
-- (app/pagecache.py). A build raises it, and so does db.settle_items when it
-- finds comments deleted.
create table if not exists place_version (
  one     boolean primary key default true check (one),
  version bigint not null,
  at      timestamptz not null default now()
);
insert into place_version (version) values (1) on conflict do nothing;
