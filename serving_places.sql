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
-- Written by serving_places() below, which serving.py calls after the scoring
-- views are refreshed (its docstring is the contract). A cache like every
-- score: drop all of it and the app answers from the live tables again,
-- slower, until the next build.
-- ===========================================================================

create table if not exists place_pages (
  subreddit   text   not null,
  entity_key  text   not null,          -- resolved, as on entity_leaderboard
  -- What the row was built from: a hash of the place's mentions with all that
  -- can change about them, and of the scoring rules the row depends on
  -- (serving_places()). A build rewrites only the rows whose hash moved.
  sig         bigint not null,
  -- The place's mentions, newest first and then by id, one value each per
  -- mention: its id, when its comment was posted (epoch seconds), the
  -- comment's score, and everything the page filters or sorts on packed into
  -- one integer (serving_places() says which bit is what, and
  -- app/placepages.py reads them). Lists and not a
  -- row per mention, because a row costs 28 bytes before it holds anything:
  -- 1.85 million mentions are 49 MB this way and 390 MB as rows.
  ids         int[]  not null,
  times       int[]  not null,
  scores      int[]  not null,
  bits        int[]  not null,
  -- The dish names of each mention that has any, as the extractor wrote them.
  -- Not counted here, because which names are one dish is decided by files of
  -- the app's (app/dishes.py), and a decision changed there should show with
  -- the deploy that brings it.
  dishes      jsonb  not null,
  -- Counted ahead, most first, as [name, mentions] pairs.
  descriptors jsonb  not null,
  hoods       jsonb  not null,
  -- The mentions behind a v2 flag, harshest first (queries.standout_negatives).
  -- All of them, so that when the first have grown too old to show, the next
  -- are here to take their place.
  standouts   int[],
  primary key (subreddit, entity_key)
) with (fillfactor = 90);

-- The text of the comments of the places with many, by place, for the search
-- inside one place's comments, which has to look at every one. In pieces of
-- 200 mentions, oldest first, so a new comment rewrites the
-- last piece and not the place. ids[i] is the mention bodies[i] belongs to.
create table if not exists place_texts (
  subreddit  text not null,
  entity_key text not null,
  part       int  not null,
  ids        int[]  not null,
  bodies     text[] not null,
  primary key (subreddit, entity_key, part)
);

-- One row: a number that goes up whenever a comment or a post is marked
-- deleted, or no longer is, so that the web app drops the pages it keeps that
-- may link to it (app/pagecache.py). Apart from data_version, which it reads as well, because
-- the lists and the search have no such links and need not be made again.
create table if not exists place_version (
  one     boolean primary key default true check (one),
  version bigint not null,
  at      timestamptz not null default now()
);
insert into place_version (version) values (1) on conflict do nothing;

-- Raised by the tables themselves and not by whoever writes to them, because a
-- comment is also marked by hand when somebody asks for it, and a link that
-- should be gone must not wait on that person knowing about a cache. Once a
-- transaction is enough, however many rows it marks. The check for the table
-- is there so that dropping the cache can never stop the poller.
create or replace function place_links_changed() returns trigger language plpgsql as $$
begin
  if to_regclass('place_version') is not null then
    update place_version set version = version + 1, at = now() where xmin <> pg_current_xact_id()::xid;
  end if;
  return null;
end $$;

-- Looked up in the catalog first: creating either takes a lock on comments that
-- waits for the poller's writes and makes them wait, and this file runs again
-- after every change to the scoring files. The index is small (one comment in
-- a hundred) and lets a build tell which mentions' comments are deleted
-- without reading them.
do $$
begin
  if not exists (select 1 from pg_trigger where tgname = 'comments_place_links' and tgrelid = 'comments'::regclass) then
    create trigger comments_place_links after update on comments for each row
      when (old.was_deleted_later is distinct from new.was_deleted_later) execute function place_links_changed();
  end if;
  if not exists (select 1 from pg_trigger where tgname = 'threads_place_links' and tgrelid = 'threads'::regclass) then
    create trigger threads_place_links after update on threads for each row
      when (old.was_deleted_later is distinct from new.was_deleted_later) execute function place_links_changed();
  end if;
  if to_regclass('comments_deleted_idx') is null then
    create index comments_deleted_idx on comments (id) where was_deleted_later;
  end if;
end $$;


-- Bring one city's rows up to date, or those of the places given.
--
-- Only the places something happened to are rewritten, which the hash tells. A
-- mention's own row and its comment's text are written once, so what it covers
-- is the rest of what a row is made from:
--   * which mentions the place has: one that moves to another place, or is no
--     longer counted, changes the ids of both;
--   * its comment's score, whether that is settled, and whether it is deleted;
--   * how many mentions share its chain of replies, which a parent that arrives
--     late changes, and which weighs in the order of the standouts;
--   * the rules a standout is chosen by: the numbers in scoring_v2_params, and
--     the scoring_v2.sql that is applied, by the marker refresh.py leaves.
-- What it cannot see is a mentions row edited by hand: raise `build` then, or
-- delete the place's row.
-- `build` is also what to raise when a row would come out differently from
-- the same mentions.
--
-- Not through serving_merge, which would have to be given every place's row
-- made afresh to find the few that differ.
create or replace function serving_places(p_city text, p_places text[]) returns bigint
language plpgsql as $$
declare
  build    constant bigint := 1;
  text_min constant int := 100;    -- placepages.TEXT_MIN; below it a search reads the comments themselves
  per_part constant int := 200;    -- mentions in one piece of text, about 20 KB compressed
  rules bigint;
  wrote bigint := 0; n bigint;
begin
  if cardinality(p_places) = 0 then return 0; end if;

  delete from place_texts t
  where t.subreddit = p_city and (p_places is null or t.entity_key = any(p_places))
    and not exists (select 1 from entity_leaderboard l
                    where l.subreddit = t.subreddit and l.entity_key = t.entity_key);
  delete from place_pages p
  where p.subreddit = p_city and (p_places is null or p.entity_key = any(p_places))
    and not exists (select 1 from entity_leaderboard l
                    where l.subreddit = p.subreddit and l.entity_key = p.entity_key);
  get diagnostics wrote = row_count;

  select hashtextextended(concat(
           (select p::text from scoring_v2_params p),
           (select string_agg(distinct d.description, ',') from pg_description d
            where d.description like 'nyceats scoring_v2.sql sha256:%')), build) into rules;

  drop table if exists pg_temp.place_todo, pg_temp.place_rows;
  create temp table place_todo on commit drop as
    select x.entity_key, x.n, x.sig
    from (select w.entity_key, count(*)::int as n,
                 bit_xor(hashint8extended(w.mention_id, hashint8extended(
                   w.in_chain, coalesce(w.score, 0)::bigint * 4 + w.score_settled::int * 2 + (g.id is not null)::int)))
                   # rules as sig
          from mention_weights w
          left join (select id from comments where was_deleted_later) g on g.id = w.comment_id
          where w.subreddit = p_city and (p_places is null or w.entity_key = any(p_places))
          group by 1) x
    join entity_leaderboard l on l.subreddit = p_city and l.entity_key = x.entity_key
    left join place_pages p on p.subreddit = p_city and p.entity_key = x.entity_key
    where p.sig is distinct from x.sig;
  if not exists (select 1 from place_todo) then return wrote; end if;
  analyze place_todo;

  -- What the rows are made of, in one statement: for a few places Postgres
  -- looks their mentions up, for all of them it reads each table through once.
  create temp table place_rows on commit drop as
    select d.n, w.entity_key, w.mention_id::int as id, extract(epoch from w.created_utc)::int as at,
           coalesce(w.score, 0) as score,
           -- `bits`, lowest first: negated, firsthand, not firsthand (neither:
           -- not known); a number given for food, value, service, atmosphere,
           -- wait; three bits for each level the page sorts by and the price,
           -- holding level + 3 so that 0 is "said nothing"; deleted.
           case when m.is_negated then 1 else 0 end
           + case when m.is_firsthand then 2 when not m.is_firsthand then 4 else 0 end
           + case when c.was_deleted_later then 536870912 else 0 end
           + case when jsonb_typeof(m.aspects -> 'food') = 'number' then 8 else 0 end
           + case when jsonb_typeof(m.aspects -> 'value') = 'number' then 16 else 0 end
           + case when jsonb_typeof(m.aspects -> 'service') = 'number' then 32 else 0 end
           + case when jsonb_typeof(m.aspects -> 'atmosphere') = 'number' then 64 else 0 end
           + case when jsonb_typeof(m.aspects -> 'wait') = 'number' then 128 else 0 end
           + coalesce(m.overall_level + 3, 0) * 256
           + coalesce(m.taste_level + 3, 0) * 2048
           + coalesce(m.value_level + 3, 0) * 16384
           + coalesce(m.service_level + 3, 0) * 131072
           + coalesce(m.atmosphere_level + 3, 0) * 1048576
           + coalesce(m.wait_level + 3, 0) * 8388608
           + coalesce(m.price_level + 3, 0) * 67108864 as bits,
           case when jsonb_typeof(m.dishes) = 'array' and m.dishes <> '[]' then m.dishes end as dishes,
           case when jsonb_typeof(m.descriptors) = 'array' then m.descriptors end as descriptors,
           m.neighborhood_hint as hood,
           case when v.is_firsthand and v.worst <= p.strong_neg and v.age_days <= p.recent_days
                then v.worst * v.w_agree end as harsh,
           case when d.n >= text_min then c.body end as body
    from place_todo d
    join mention_weights w on w.subreddit = p_city and w.entity_key = d.entity_key
    join mentions m on m.id = w.mention_id
    join comments c on c.id = w.comment_id
    left join mention_v2 v on v.mention_id = w.mention_id
    cross join scoring_v2_params p;
  analyze place_rows;

  insert into place_pages (subreddit, entity_key, sig, ids, times, scores, bits, dishes, descriptors, hoods, standouts)
  select p_city, d.entity_key, d.sig, l.ids, l.times, l.scores, l.bits, l.dishes,
         coalesce(e.top, '[]'), coalesce(h.top, '[]'), l.standouts
  from place_todo d
  join (select r.entity_key,
               array_agg(r.id order by r.at desc, r.id) as ids, array_agg(r.at order by r.at desc, r.id) as times,
               array_agg(r.score order by r.at desc, r.id) as scores, array_agg(r.bits order by r.at desc, r.id) as bits,
               coalesce(jsonb_agg(r.dishes order by r.id) filter (where r.dishes is not null), '[]') as dishes,
               array_agg(r.id order by r.harsh, r.at desc, r.id) filter (where r.harsh is not null) as standouts
        from place_rows r group by 1) l using (entity_key)
  -- A mention counts once per time it lists a word, as queries._jsonb_top counts.
  left join (select entity_key, jsonb_agg(jsonb_build_array(name, k) order by k desc, name) as top
             from (select r.entity_key, x.name, count(*) as k,
                          row_number() over (partition by r.entity_key order by count(*) desc, x.name) as nth
                   from place_rows r cross join lateral jsonb_array_elements_text(r.descriptors) x(name)
                   group by 1, 2) counted
             where nth <= 15 group by 1) e using (entity_key)
  left join (select entity_key, jsonb_agg(jsonb_build_array(hood, k) order by k desc, hood) as top
             from (select r.entity_key, r.hood, count(*) as k,
                          row_number() over (partition by r.entity_key order by count(*) desc, r.hood) as nth
                   from place_rows r where r.hood is not null group by 1, 2) counted
             where nth <= 10 group by 1) h using (entity_key)
  order by d.entity_key
  on conflict (subreddit, entity_key) do update
    set sig = excluded.sig, ids = excluded.ids, times = excluded.times, scores = excluded.scores,
        bits = excluded.bits, dishes = excluded.dishes, descriptors = excluded.descriptors,
        hoods = excluded.hoods, standouts = excluded.standouts;
  get diagnostics n = row_count;
  wrote := wrote + n;

  -- Only the pieces whose mentions changed: a comment's text never does.
  insert into place_texts (subreddit, entity_key, part, ids, bodies)
  select p_city, x.entity_key, x.piece, x.ids, x.bodies
  from (select entity_key, piece, array_agg(id order by id) as ids, array_agg(body order by id) as bodies
        from (select r.entity_key, r.id, r.body,
                     ((row_number() over (partition by r.entity_key order by r.at, r.id) - 1) / per_part)::int as piece
              from place_rows r where r.n >= text_min) numbered
        group by 1, 2) x
  left join place_texts old on old.subreddit = p_city and old.entity_key = x.entity_key and old.part = x.piece
  where old.ids is distinct from x.ids
  order by x.entity_key, x.piece
  on conflict (subreddit, entity_key, part) do update set ids = excluded.ids, bodies = excluded.bodies;

  -- Pieces past the end of a place that shrank, or of one now too small to keep.
  delete from place_texts t using place_todo d
  where t.subreddit = p_city and t.entity_key = d.entity_key
    and (d.n < text_min or t.part > (d.n - 1) / per_part);
  return wrote;
end $$;
