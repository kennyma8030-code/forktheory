-- ===========================================================================
-- What the web process loads into memory to answer the lists, the map's pins,
-- the boards, the filters and the names without asking the database anything
-- (app/lists.py), and what makes it. Everything here is derived: dropping
-- every table in this file loses nothing but the time to build it again.
-- Applied and called by serving.py after a refresh. The site works without
-- these tables: it reads the scoring views, slower.
--
-- A list counts a city's mentions over a window that ends now, and used to
-- read them for every request: hundreds of megabytes from a cold disk. All
-- it needs of a mention is which place it is of and when it was written,
-- four bytes, so two years of it are a few megabytes and the site can hold
-- every city and count any window to the second.
-- ===========================================================================

-- One row a city, each column one value per place packed end to end in the
-- order of `keys`: a few hundred kilobytes read in one go, where the views
-- behind it are half a gigabyte. The bytea columns are big-endian int4 and
-- float8 (int4send, float8send), the *_json ones JSON.
create table if not exists list_packs (
  subreddit     text primary key,
  -- What the columns mean (app/pack.FORMAT). The site reads only the format
  -- it knows, so a poller and a site of different ages never misread each
  -- other. Change what a column means and change both.
  format        int not null,
  built_at      timestamptz not null,
  -- The places, in the database's own order of entity_key, which is what
  -- ties are broken by: a place's position here is its tie-breaker. The
  -- board's, and the ones left off it (excluded_entities), because those
  -- still count toward what the median place is talked about.
  keys_json     text not null,
  names_json    text not null,       -- official_name or null
  cuisines_json text not null,       -- {"values": [...], "of": [index or null, ...]}
  areas_json    text not null,       -- the same, each value a list
  flags         bytea not null,      -- int4 a place: app/pack.FLAGS
  mentions      bytea not null,      -- raw_mentions
  authors       bytea not null,      -- distinct_authors, -1 for null
  aspects       bytea not null,      -- float8 x 5 a place: food, value, service, atmosphere, wait; NaN for null
  -- Every mention of the last two years, which is what the longest window
  -- and the one before it reach: how many each place has, then their times
  -- (int4 seconds), place by place, oldest first.
  time_counts   bytea not null,
  times         bytea not null,
  -- entity_rating: six int4 a place (app/pack.RATING_INTS), lb (NaN for
  -- null), last_voice (0 for null). Zeros for a place with no rating.
  rating        bytea not null,
  lb            bytea not null,
  last_voice    bytea not null,
  -- entity_category_rating, a row a (place, category): five int4 (place,
  -- category + 8 if rankable, pos, neg, neutral) and lb.
  categories    bytea not null,
  category_lb   bytea not null,
  lines_json    text not null,       -- queries.rating_lines
  facets_json   text not null,       -- queries.place_facets
  aliases_json  text not null,       -- {place: [other spellings]}
  said_json     text not null        -- {place: the neighborhood its comments name most}
);

-- What a list kept to a topic ("omakase") needs besides: which mention each
-- of `times` is, and which thread it was made in, in the same order, and what
-- those threads are called. Apart from the row above because few lists are,
-- so the site reads it when one is asked for and does not hold it.
create table if not exists topic_packs (
  subreddit    text primary key,
  built_at     timestamptz not null, -- list_packs.built_at of the row it goes with
  mention_ids  bytea not null,       -- int4 a mention
  thread_of    bytea not null,       -- int4 a mention: its thread's place in titles_json
  titles_json  text not null         -- in lower case
);

-- What a place's mentions say that the lists need and the scoring tables do
-- not carry, a row a place: reading it from `mentions` again would be two
-- gigabytes a refresh. Lists and not a row a mention, because a row costs
-- more than what most of them hold.
create table if not exists list_places (
  subreddit  text   not null,
  entity_key text   not null,        -- resolved, as in mention_weights
  -- Which mentions the row was read from: a hash of their ids, and the highest.
  sig        bigint not null,
  read_to    bigint not null,
  -- The words a topic is looked for in: descriptors and dishes as they are
  -- written in JSON, in lower case, a line a mention, and whose each line is
  -- (int4). JSON writes a line break as \n, so none is inside a line.
  words      text   not null,
  ids        bytea  not null,
  hints      jsonb  not null,        -- {neighborhood: how many of them name it}
  -- The mentions whose tags match one of queries.GOODS, and which: bit n is
  -- the nth of them. Whether enough people did is asked at every refresh,
  -- because whose voice counts moves with the rating's window.
  good_ids   int[]  not null,
  good_bits  int[]  not null,
  primary key (subreddit, entity_key)
);


-- Bring list_places up to date for one city. A mention is written once, so
-- its id is enough to tell which places have others than their row was read
-- from. Where the old ones are all still there only the new are read: the
-- busiest places are in every refresh, and their thousands of mentions lie all
-- over the table. A mention edited by hand is not seen: raise `build` then, and
-- also when a row would come out differently from the same mentions.
create or replace function lists_read_places(p_city text) returns void language plpgsql as $$
declare
  build  constant bigint := 1;
  -- queries.GOODS, which the query that answers without these tables uses;
  -- tests/test_app_lists.py holds the two to each other.
  drinks constant text := 'cocktail|wine bar|natural wine|\mbeers?\M|happy hour|speakeasy|day drinking|^((cheap|good|great|quick|after|pre|post)[ -]?(\w+ )?)?drinks?$';
  dates  constant text := '\mdate[ -](night|spot|place)|^(first |good |great )?date$|romantic|anniversary|special occasion|celebrat|birthday';
  few    bigint[];
begin
  drop table if exists pg_temp.list_todo, pg_temp.list_whose, pg_temp.list_read;
  -- since: what a row can be added to from, 0 for one to be made afresh.
  create temp table list_todo on commit drop as
  select w.entity_key, bit_xor(hashint8extended(w.mention_id, build)) as sig, max(w.mention_id) as read_to,
         case when bit_xor(hashint8extended(w.mention_id, build)) filter (where w.mention_id <= p.read_to) = p.sig
              then p.read_to else 0 end as since
  from mention_weights w
  left join list_places p on p.subreddit = p_city and p.entity_key = w.entity_key
  where w.subreddit = p_city
  group by w.entity_key, p.sig, p.read_to
  having bit_xor(hashint8extended(w.mention_id, build)) is distinct from p.sig;
  delete from list_places p
  where p.subreddit = p_city
    and not exists (select 1 from mention_weights w where w.subreddit = p_city and w.entity_key = p.entity_key);
  if not exists (select 1 from list_todo) then return; end if;
  analyze list_todo;

  create temp table list_whose on commit drop as
  select w.mention_id, w.entity_key
  from mention_weights w join list_todo d on d.entity_key = w.entity_key
  where w.subreddit = p_city and w.mention_id > d.since;
  create temp table list_read (mention_id bigint, words text, hint text, goods int) on commit drop;
  -- A few at a time and in the order of their ids, which is the order they
  -- lie in: a city's mentions were read in runs, so this goes over its own
  -- part of the table once, and never over the others'.
  for few in
    select array_agg(x.mention_id) from (
      select mention_id, (row_number() over (order by mention_id) - 1) / 10000 as part from list_whose) x
    group by x.part order by x.part
  loop
    insert into list_read
    select m.id,
           case when m.descriptors::text <> '[]' or m.dishes::text <> '[]'
                then lower(coalesce(nullif(m.descriptors::text, '[]'), '') || chr(31)
                           || coalesce(nullif(m.dishes::text, '[]'), '')) end,
           m.neighborhood_hint, coalesce(g.goods, 0)
    from mentions m
    left join lateral (
      select case when bool_or(x.tag ~* drinks) then 1 else 0 end | case when bool_or(x.tag ~* dates) then 2 else 0 end as goods
      from jsonb_array_elements_text(case when jsonb_typeof(m.tags) = 'array' then m.tags else '[]'::jsonb end) x(tag)
    ) g on m.tags is not null
    where m.id = any(few);
  end loop;
  analyze list_whose, list_read;

  insert into list_places as p (subreddit, entity_key, sig, read_to, words, ids, hints, good_ids, good_bits)
  select p_city, d.entity_key, d.sig, d.read_to,
         concat_ws(E'\n', nullif(o.words, ''), r.words), coalesce(o.ids, ''::bytea) || coalesce(r.ids, ''::bytea),
         coalesce(h.hints, '{}'),
         coalesce(o.good_ids, '{}') || coalesce(r.good_ids, '{}'), coalesce(o.good_bits, '{}') || coalesce(r.good_bits, '{}')
  from list_todo d
  left join list_places o on d.since > 0 and o.subreddit = p_city and o.entity_key = d.entity_key
  left join (
    select w.entity_key,
           string_agg(r.words, E'\n' order by r.mention_id)                                        as words,
           string_agg(int4send(r.mention_id::int), ''::bytea order by r.mention_id)
             filter (where r.words is not null)                                                    as ids,
           array_agg(r.mention_id::int order by r.mention_id) filter (where r.goods > 0)            as good_ids,
           array_agg(r.goods order by r.mention_id) filter (where r.goods > 0)                      as good_bits
    from list_whose w join list_read r on r.mention_id = w.mention_id
    group by 1) r on r.entity_key = d.entity_key
  left join (
    select x.entity_key, jsonb_object_agg(x.hint, x.n) as hints
    from (select y.entity_key, y.hint, sum(y.n) as n
          from (select w.entity_key, r.hint, 1 as n
                from list_whose w join list_read r on r.mention_id = w.mention_id where r.hint is not null
                union all
                select o.entity_key, k.key, k.value::int
                from list_todo t
                join list_places o on o.subreddit = p_city and o.entity_key = t.entity_key
                cross join lateral jsonb_each_text(o.hints) k
                where t.since > 0) y
          group by 1, 2) x
    group by 1) h on h.entity_key = d.entity_key
  order by d.entity_key
  on conflict (subreddit, entity_key) do update set
    sig = excluded.sig, read_to = excluded.read_to, words = excluded.words, ids = excluded.ids,
    hints = excluded.hints, good_ids = excluded.good_ids, good_bits = excluded.good_bits;
end $$;


-- Pack one city. Always all of it, whichever places changed: scores fade, so
-- every number may have moved, and it is a second or two. The one row is
-- replaced in one transaction, so the site never sees half a refresh.
create or replace function serving_lists(p_city text, p_places text[]) returns bigint language plpgsql as $$
begin
  perform lists_read_places(p_city);
  -- A city that lost its board has nothing to list.
  delete from list_packs p where not exists (select 1 from entity_leaderboard l where l.subreddit = p.subreddit);
  delete from topic_packs t where not exists (select 1 from list_packs p where p.subreddit = t.subreddit);
  if not exists (select 1 from entity_leaderboard where subreddit = p_city) then return 0; end if;

  drop table if exists pg_temp.pack_places, pg_temp.pack_times, pg_temp.pack_threads, pg_temp.pack_mentions;
  create temp table pack_places on commit drop as
  with good as (
    -- As queries.good_for: enough different people (queries.GOOD_PEOPLE), none
    -- of them counted for speaking against it.
    select r.entity_key, g.bit
    from list_places n
    cross join lateral unnest(n.good_ids, n.good_bits) t(id, goods)
    join rating_mentions r on r.mention_id = t.id and r.subreddit = p_city
    join unnest('{1,2}'::int[]) g(bit) on t.goods & g.bit > 0
    where n.subreddit = p_city and n.good_ids <> '{}' and r.voice is distinct from 'neg'
    group by 1, 2
    having count(distinct r.person) >= 2
  ), goods as (
    select entity_key, sum(bit)::int as bits from good group by 1
  ), off_list as materialized (
    -- Read once and first: asked place by place, `places` is scanned whole
    -- for each of them, which took eleven seconds.
    select name_key, cuisine from places
    where subreddit = p_city and name_key in (select entity_key from excluded_entities where subreddit = p_city)
  ), every as (
    select entity_key, official_name, cuisine, boroughs, raw_mentions, distinct_authors,
           is_chain, closed, food, value, service, atmosphere, wait, true as listed
    from entity_leaderboard where subreddit = p_city
    union all
    select distinct x.entity_key, null, r.cuisine, null::text[], 0, null::bigint, null::boolean, null::boolean,
           null::float8, null::float8, null::float8, null::float8, null::float8, false
    from excluded_entities x
    left join off_list r on r.name_key = x.entity_key
    where x.subreddit = p_city
      and not exists (select 1 from entity_leaderboard l where l.subreddit = p_city and l.entity_key = x.entity_key)
  )
  select e.*, (row_number() over (order by e.entity_key) - 1)::int as i,
         r.pos, r.neg, r.neutral, r.endorse, r.superlative, r.recommenders, r.lb, r.last_voice,
         -- app/pack.FLAGS, BADGE_SHIFT and GOODS_SHIFT
         case when e.is_chain then 1 else 0 end | case when e.closed then 2 else 0 end
         | case when e.listed then 4 else 0 end | case when r.entity_key is not null then 8 else 0 end
         | case when r.rankable then 16 else 0 end | case when r.busy then 32 else 0 end
         | (coalesce(array_position('{consensus,overhyped_mixed,hidden_gem}'::text[], r.badge), 0) << 6)
         | (coalesce(g.bits, 0) << 8) as flags
  from every e
  left join entity_rating r on r.subreddit = p_city and r.entity_key = e.entity_key
  left join goods g on g.entity_key = e.entity_key;
  create unique index on pack_places (entity_key);
  analyze pack_places;

  -- Two of the longest window (app/routers/ledger.WINDOWS), and a day over.
  create temp table pack_times on commit drop as
  select p.i, extract(epoch from w.created_utc)::int as t, w.mention_id::int as mention_id, w.thread_id
  from mention_weights w
  join pack_places p on p.entity_key = w.entity_key
  where w.subreddit = p_city and w.created_utc > now() - interval '731 days';
  create temp table pack_threads on commit drop as
  select x.thread_id, lower(t.title) as title, (row_number() over (order by x.thread_id) - 1)::int as n
  from (select distinct thread_id from pack_times) x
  left join threads t on t.id = x.thread_id;
  analyze pack_threads;
  create temp table pack_mentions on commit drop as
  with per_place as (
    select m.i, count(*)::int as n,
           string_agg(int4send(m.t), ''::bytea order by m.t, m.mention_id)          as times,
           string_agg(int4send(m.mention_id), ''::bytea order by m.t, m.mention_id) as mention_ids,
           string_agg(int4send(h.n), ''::bytea order by m.t, m.mention_id)          as thread_of
    from pack_times m
    join pack_threads h on h.thread_id = m.thread_id
    group by m.i
  )
  select string_agg(int4send(coalesce(s.n, 0)), ''::bytea order by p.i)          as time_counts,
         coalesce(string_agg(s.times, ''::bytea order by p.i), ''::bytea)       as times,
         coalesce(string_agg(s.mention_ids, ''::bytea order by p.i), ''::bytea) as mention_ids,
         coalesce(string_agg(s.thread_of, ''::bytea order by p.i), ''::bytea)   as thread_of
  from pack_places p left join per_place s on s.i = p.i;

  insert into list_packs (subreddit, format, built_at, keys_json, names_json, cuisines_json, areas_json,
                          flags, mentions, authors, aspects, time_counts, times, rating, lb, last_voice,
                          categories, category_lb, lines_json, facets_json, aliases_json, said_json)
  select p_city, 1, now(), p.keys_json, p.names_json,
         (with coded as (select value, (row_number() over (order by value) - 1)::int as n
                         from (select distinct cuisine as value from pack_places where cuisine is not null) v)
          select json_build_object('values', coalesce((select json_agg(value order by n) from coded), '[]'),
                                   'of', (select json_agg(o.n order by x.i) from pack_places x
                                          left join coded o on o.value = x.cuisine))::text),
         (with coded as (select value, (row_number() over (order by value) - 1)::int as n
                         from (select distinct boroughs as value from pack_places where boroughs is not null) v)
          select json_build_object('values', coalesce((select json_agg(value order by n) from coded), '[]'),
                                   'of', (select json_agg(o.n order by x.i) from pack_places x
                                          left join coded o on o.value = x.boroughs))::text),
         p.flags, p.mentions, p.authors, p.aspects, m.time_counts, m.times, p.rating, p.lb, p.last_voice,
         coalesce(c.categories, ''::bytea), coalesce(c.category_lb, ''::bytea),
         (select row_to_json(x)::text from (
            select q.window_days, q.z, q.min_rated, q.min_category_rated, q.busy_pct, q.share_pct, q.gem_pct,
                   er.busy_line, er.share_line, er.gem_line
            from rating_params q
            left join lateral (select busy_line, share_line, gem_line from entity_rating
                               where subreddit = p_city limit 1) er on true) x),
         -- As queries.place_facets, whose ties are broken by the database's own order of names.
         json_build_object(
           'cuisines', coalesce((select json_agg(x) from (
              select cuisine as name, count(*) as n from pack_places where listed and cuisine is not null
              group by 1 order by 2 desc, 1 limit 40) x), '[]'),
           'boroughs', coalesce((select json_agg(x) from (
              select b as name, count(*) as n from pack_places l, unnest(l.boroughs) b where l.listed
              group by 1 order by 2 desc, 1 limit 40) x), '[]'))::text,
         coalesce((select json_object_agg(x.i, x.names)::text from (
            select l.i, json_agg(a.entity_key order by a.entity_key) as names
            from entity_alias a
            join pack_places l on l.entity_key = a.resolved_key
            where a.subreddit = p_city and a.entity_key <> a.resolved_key and l.listed
            group by 1) x), '{}'),
         -- As queries.top_neighborhoods, for every place at once.
         coalesce((select json_object_agg(x.i, x.hint)::text from (
            select distinct on (l.i) l.i, h.key as hint
            from list_places n join pack_places l on l.entity_key = n.entity_key
            cross join lateral jsonb_each_text(n.hints) h
            where n.subreddit = p_city and n.hints <> '{}'
            order by l.i, h.value::int desc, h.key) x), '{}')
  from (
    select json_agg(entity_key order by i)::text    as keys_json,
           json_agg(official_name order by i)::text as names_json,
           string_agg(int4send(flags), ''::bytea order by i)                                 as flags,
           string_agg(int4send(coalesce(raw_mentions, 0)::int), ''::bytea order by i)        as mentions,
           string_agg(int4send(coalesce(distinct_authors, -1)::int), ''::bytea order by i)   as authors,
           string_agg(float8send(coalesce(food, 'NaN')) || float8send(coalesce(value, 'NaN'))
                      || float8send(coalesce(service, 'NaN')) || float8send(coalesce(atmosphere, 'NaN'))
                      || float8send(coalesce(wait, 'NaN')), ''::bytea order by i)            as aspects,
           string_agg(int4send(coalesce(pos, 0)::int) || int4send(coalesce(neg, 0)::int)
                      || int4send(coalesce(neutral, 0)::int) || int4send(coalesce(endorse, 0)::int)
                      || int4send(coalesce(superlative, 0)::int) || int4send(coalesce(recommenders, 0)::int),
                      ''::bytea order by i)                                                  as rating,
           string_agg(float8send(coalesce(lb, 'NaN')), ''::bytea order by i)                 as lb,
           string_agg(int4send(coalesce(extract(epoch from last_voice)::int, 0)), ''::bytea order by i) as last_voice
    from pack_places
  ) p
  cross join pack_mentions m
  cross join (
    select string_agg(int4send(l.i)
                      || int4send(array_position('{taste,value,service,atmosphere,wait}'::text[], r.category) - 1
                                  + case when r.rankable then 8 else 0 end)
                      || int4send(r.pos::int) || int4send(r.neg::int) || int4send(r.neutral::int),
                      ''::bytea order by l.i, r.category)                                       as categories,
           string_agg(float8send(coalesce(r.lb, 'NaN')), ''::bytea order by l.i, r.category)    as category_lb
    from entity_category_rating r
    join pack_places l on l.entity_key = r.entity_key
    where r.subreddit = p_city
  ) c
  on conflict (subreddit) do update set
    format = excluded.format, built_at = excluded.built_at,
    keys_json = excluded.keys_json, names_json = excluded.names_json,
    cuisines_json = excluded.cuisines_json, areas_json = excluded.areas_json, flags = excluded.flags,
    mentions = excluded.mentions, authors = excluded.authors, aspects = excluded.aspects,
    time_counts = excluded.time_counts, times = excluded.times, rating = excluded.rating, lb = excluded.lb,
    last_voice = excluded.last_voice, categories = excluded.categories, category_lb = excluded.category_lb,
    lines_json = excluded.lines_json, facets_json = excluded.facets_json,
    aliases_json = excluded.aliases_json, said_json = excluded.said_json;
  insert into topic_packs (subreddit, built_at, mention_ids, thread_of, titles_json)
  select p_city, now(), m.mention_ids, m.thread_of,
         coalesce((select json_agg(title order by n) from pack_threads), '[]')::text
  from pack_mentions m
  on conflict (subreddit) do update set built_at = excluded.built_at, mention_ids = excluded.mention_ids,
    thread_of = excluded.thread_of, titles_json = excluded.titles_json;
  return 1;
end $$;
