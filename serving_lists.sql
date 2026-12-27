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
  -- facets_version when it was built (app/queries.py): the newest mention
  -- the scoring layer had weighed.
  scored_to     bigint,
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

-- What a mention says that the lists need and the scoring views do not
-- carry: the place it was put in, and which of queries.GOODS its tags match. A mention does not change once written, so each is read once, when
-- it is new, and not two gigabytes of them at every refresh. A row whose
-- mention is gone is harmless: it is only read through mention_weights.
create table if not exists mention_notes (
  mention_id bigint primary key,
  hint       text,
  goods      int not null default 0   -- bit n: the nth of GOODS
);

-- The words of a mention a topic is looked for in: its descriptors and its
-- dishes as they are written in JSON, in lower case, a line each. Read with
-- the notes, and in a table apart because a refresh has no use for them.
-- Trigrams, because a topic may be any part of a word. The rows lie in the
-- order of their ids, so a block range index finds the newest.
create table if not exists mention_words (
  mention_id bigint not null,
  words      text not null
);
create index if not exists mention_words_id_idx on mention_words using brin (mention_id) with (pages_per_range = 32);
create index if not exists mention_words_trgm_idx on mention_words using gin (words gin_trgm_ops);

create table if not exists mention_notes_state (
  one      boolean primary key default true check (one),
  rule     text not null,             -- what the notes were read by; another rule reads them all again
  read_to  bigint not null            -- the highest mentions.id read
);


-- Bring mention_notes and mention_words up to the newest mention.
create or replace function lists_read_notes() returns void language plpgsql as $$
declare
  -- queries.GOODS, which the query that answers without these tables uses;
  -- tests/test_app_lists.py holds the two to each other.
  drinks constant text := 'cocktail|wine bar|natural wine|\mbeers?\M|happy hour|speakeasy|day drinking|^((cheap|good|great|quick|after|pre|post)[ -]?(\w+ )?)?drinks?$';
  dates  constant text := '\mdate[ -](night|spot|place)|^(first |good |great )?date$|romantic|anniversary|special occasion|celebrat|birthday';
  read_by constant text := md5('1' || drinks || dates);
  since bigint; upto bigint;
begin
  -- One at a time: the poller and an extraction both refresh.
  perform pg_advisory_xact_lock(hashtext('lists_read_notes'));
  select coalesce(max(id), 0) into upto from mentions;
  select s.read_to into since from mention_notes_state s where s.rule = read_by;
  if since = upto then return; end if;
  if since is null then
    truncate mention_notes, mention_words;
    since := -1;
  else
    -- Ids are handed out before their rows are committed, so a slow writer's
    -- can appear behind ones already read. An extraction commits far fewer
    -- than this at once.
    since := since - 20000;
  end if;
  insert into mention_notes (mention_id, hint, goods)
  select m.id, m.neighborhood_hint, coalesce(g.goods, 0)
  from mentions m
  left join lateral (
    select case when bool_or(x.tag ~* drinks) then 1 else 0 end | case when bool_or(x.tag ~* dates) then 2 else 0 end as goods
    from jsonb_array_elements_text(case when jsonb_typeof(m.tags) = 'array' then m.tags else '[]'::jsonb end) x(tag)
  ) g on m.tags is not null
  where m.id > since and m.id <= upto and (m.neighborhood_hint is not null or g.goods > 0)
  on conflict (mention_id) do update set hint = excluded.hint, goods = excluded.goods
  where (mention_notes.hint, mention_notes.goods) is distinct from (excluded.hint, excluded.goods);
  delete from mention_words where mention_id > since;
  insert into mention_words (mention_id, words)
  select id, lower(coalesce(nullif(descriptors::text, '[]'), '') || E'\n' || coalesce(nullif(dishes::text, '[]'), ''))
  from mentions
  where id > since and id <= upto and (descriptors::text <> '[]' or dishes::text <> '[]')
  order by id;
  insert into mention_notes_state (one, rule, read_to) values (true, read_by, upto)
  on conflict (one) do update set rule = excluded.rule, read_to = excluded.read_to;
end $$;


-- Pack one city. Always all of it, whichever places changed: scores fade, so
-- every number may have moved, and it is a second or two. The one row is
-- replaced in one transaction, so the site never sees half a refresh.
create or replace function serving_lists(p_city text, p_places text[]) returns bigint language plpgsql as $$
begin
  perform lists_read_notes();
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
    from mention_notes n
    join rating_mentions r on r.mention_id = n.mention_id
    join unnest('{1,2}'::int[]) g(bit) on n.goods & g.bit > 0
    where n.goods > 0 and r.subreddit = p_city and r.voice is distinct from 'neg'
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

  insert into list_packs (subreddit, format, built_at, scored_to, keys_json, names_json, cuisines_json, areas_json,
                          flags, mentions, authors, aspects, time_counts, times, rating, lb, last_voice,
                          categories, category_lb, lines_json, facets_json, aliases_json, said_json)
  select p_city, 1, now(), (select max(mention_id) from mention_weights), p.keys_json, p.names_json,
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
            select distinct on (l.i) l.i, n.hint
            from mention_notes n
            join mention_weights w on w.mention_id = n.mention_id
            join pack_places l on l.entity_key = w.entity_key
            where n.hint is not null and w.subreddit = p_city
            group by l.i, n.hint
            order by l.i, count(*) desc, n.hint) x), '{}')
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
    format = excluded.format, built_at = excluded.built_at, scored_to = excluded.scored_to,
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
