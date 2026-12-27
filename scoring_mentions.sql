-- ===========================================================================
-- The mentions the scores are made of: one compact row each, under the place
-- they are about.
--
-- This is the only part of scoring that reads the raw tables, gigabytes of
-- them, so it is a file of its own: changing how a score is worked out
-- (scoring.sql, scoring_v2.sql) rebuilds from these rows and not from those.
-- They are ordinary tables kept up to date by the functions below, one city at
-- a time: a refresh weighs again only the mentions changes.sql noted, and the
-- others of the same places, whose discounts they move. Built from nothing the
-- same functions run with nothing left out, so both give the same rows
-- (tests/test_refresh_incremental.py).
--
-- refresh.apply_sql runs this file in an empty schema beside the live tables
-- and swaps the two when it is filled, so no reader waits for a rebuild.
--
--   places            every city's restaurant list, as one
--   entity_alias      which typed name is which place
--   mention_weights   one row per live mention: what it says and what it weighs
-- ===========================================================================


-- The clock every score is worked out by. now(), unless a refresh or a test
-- has set nyceats.now for its transaction, so that all of a city is as of
-- one moment. Read it as (select scoring_now()), which runs once a query.
create function scoring_now() returns timestamptz language sql stable as $$
  select coalesce(nullif(current_setting('nyceats.now', true), '')::timestamptz, now())
$$;


create view mention_params as
select
  -- Off. A hand review of the 2,547 names with 5+ mentions found about 1 in 6
  -- fuzzy merges wrong ("emp" -> EMPIRE, "angel" -> BLUE ANGEL), and no
  -- threshold separates them. Every merge worth having is now an
  -- alias_overrides row; word_similarity tops out at 1.0, so this never fires.
  1.01::float8  as alias_min_score;       -- TUNE  word_similarity to merge


-- ---------------------------------------------------------------------------
-- The cities' restaurant lists, as one list keyed by subreddit and name.
--
--    New York's is `restaurants` (restaurants.py), which has no subreddit
--    column because it was the only one; every other city's is in
--    city_restaurants (city_restaurants.py). The literal must match
--    subreddits.HOME, which this file cannot import
--    (tests/test_home_literal.py checks it).
--
--    The other cities' sources say what kind of premises a row is, not what
--    it serves, and list only what is open, so closed is false there and
--    cuisine comes from place_labels (place_labels.py), NULL for a place it
--    has no label for. `areas` is the boroughs in New York and the cities or
--    districts a place has locations in elsewhere.
-- ---------------------------------------------------------------------------
create view places as
select 'FoodNYC'::text as subreddit,
       name, name_key, cuisine, boroughs as areas, location_count, addresses,
       is_chain, closed, last_seen
from restaurants
union all
select c.subreddit,
       c.name, c.name_key, l.cuisine, c.areas, c.location_count, c.addresses,
       c.is_chain, false, c.last_seen
from city_restaurants c
left join place_labels l on l.subreddit = c.subreddit and l.name_key = c.name_key;


-- ---------------------------------------------------------------------------
-- Identity. Which typed names are the same restaurant.
--
--    Without this the board ranks SPELLINGS: "katz", "katzs" and "katzs deli"
--    are three rows sharing one delicatessen, and "los tacos" splits ten ways.
--    481 of 5,637 rows duplicate another row.
--
--    A table on purpose. This is the one place identity is DECIDED, so it
--    has to be something you can read, sort and correct. A lateral
--    word_similarity recomputed inside every query is none of those things.
--
--    resolved_key is a name_key, the same shape as entity_key, so downstream
--    joins against places(name_key) keep working untouched. A name that
--    matches nothing resolves to itself: this only ever merges, never drops.
--
--    Decided per city: a name is matched against its own city's list and its
--    own city's overrides, so one spelling can resolve differently in two
--    subreddits, and the key here is (subreddit, entity_key).
--
--    fuzzy_key is the nearest name on the list when none is exact, whether or
--    not it was near enough to merge: resolve.sql reports it.
-- ---------------------------------------------------------------------------
create table entity_alias (
  subreddit    text not null,
  entity_key   text not null,
  resolved_key text not null,
  method       text not null,
  score        numeric,
  fuzzy_key    text,
  constraint entity_alias_pk primary key (subreddit, entity_key)
);
create index entity_alias_resolved_idx on entity_alias(subreddit, resolved_key);

create function alias_rows(p_city text, p_names text[]) returns setof entity_alias
language sql stable as $$
  select p_city,
         k.name,
         -- The override wins outright. It is the only judgement here a person made.
         coalesce(o.resolved_key,
                  x.name_key,
                  case when fz.score >= p.alias_min_score then fz.name_key end,
                  k.name),
         case when o.resolved_key is not null          then 'manual'
              when x.name_key is not null              then 'exact'
              when fz.score >= p.alias_min_score       then 'fuzzy'
              else                                          'self' end,
         round(fz.score::numeric, 2),
         fz.name_key
  from (select distinct n as name from unnest(p_names) n) k
  cross join mention_params p
  left join alias_overrides o on o.subreddit = p_city and o.entity_key = k.name
  left join lateral (select l.name_key from places l
                     where l.subreddit = p_city and l.name_key = k.name) x on true
  left join lateral (
    -- word_similarity, not similarity: people shorten names, and plain trigram
    -- punishes the length difference. "katz" scores 0.20 against "katzs
    -- delicatessen" and 0.80 under word_similarity.
    select r.name_key, word_similarity(k.name, r.name_key) as score
    from places r
    where x.name_key is null
      and r.subreddit = p_city
      and k.name <% r.name_key
    -- Shortest wins ties: food halls are licensed under one combined name that
    -- contains -- and so perfectly matches -- every tenant inside it.
    order by score desc, length(r.name_key) asc, r.name_key
    limit 1
  ) fz on true
$$;


-- ---------------------------------------------------------------------------
-- One row per live mention.
--
--    volume    = correlation_discount * author_cap
--    sentiment = chain_discount * upvote_factor
--
--    Laid down in the order (subreddit, entity_key) when it is built, so the
--    rows of one place lie side by side and reading a place, or a city, is a
--    few pages in a row instead of one per mention. The numbers come first and
--    the texts last, which wastes no bytes between them.
--
--    The five aspects are the model's -1..1 numbers, NULL when it gave none:
--    a missing aspect and a JSON null must both stay ABSENT. Coercing them to
--    0 would make "nobody mentioned the service" indistinguishable from "the
--    service was mixed", which is the one thing the spec says must never
--    happen. opinion and what follows it are v6's own columns, which the
--    rating reads (scoring.sql, section 7).
-- ---------------------------------------------------------------------------
create table mention_weights (
  mention_id    bigint not null,
  created_utc   timestamptz not null,
  -- VOLUME. Prompted mentions collapse across the whole thread: 16 mentions of
  -- a place in a thread *about* that place is one attention event, however many
  -- chains it spread over. Volunteered mentions collapse only within their own
  -- chain: 16 top-level mentions in a thread about something else is 16 events.
  -- And one person repeating themselves is not more evidence.
  -- A negated mention ("do not go to X") still spends the subreddit's
  -- attention, so it keeps its volume weight; only its sentiment flips.
  w_volume      float8 not null generated always as (
                  (case when prompted then 1.0 / sqrt(in_thread::float8)
                        else               1.0 / sqrt(in_chain::float8) end)
                  * (case when author_nth = 1 then 1.0        -- TUNE author cap ladder
                          when author_nth = 2 then 0.5
                          else                    0.0 end)) stored,
  -- SENTIMENT. Deliberately NOT discounted for being prompted: a thread asking
  -- about one place still collects real, independent opinions about it.
  -- greatest(score, 1), not greatest(score, 0): score 1 means nobody voted,
  -- which is most of the corpus, and must weigh exactly 1.0 -- ln(1) = 0.
  -- Unsettled comments have not been re-fetched at 36h yet, so their score is
  -- still the posting default and carries no information.
  w_sentiment   float8 not null generated always as (
                  (1.0 / sqrt(in_chain::float8))
                  * (case when score_settled then 1.0 + ln(greatest(score, 1)::float8)
                          else                    1.0 end)) stored,
  food          float8,
  value         float8,
  service       float8,
  atmosphere    float8,
  wait          float8,
  score         int,
  in_chain      int not null,
  in_thread     int not null,
  author_nth    int not null,
  overall_level smallint,
  taste_level   smallint,
  value_level   smallint,
  service_level smallint,
  atmosphere_level smallint,
  wait_level    smallint,
  past_sign     smallint,
  is_negated    boolean not null,
  is_firsthand  boolean,
  prompted      boolean not null,
  score_settled boolean not null,
  avoid         boolean not null,
  shut          boolean not null,
  -- What a summary counts (summarize.py) and the scores do not: a report that
  -- the place moved, and whether the comment was deleted from Reddit since.
  moved         boolean not null,
  was_deleted_later boolean not null,
  opinion       text,
  -- The city the mention belongs to: its comment's subreddit. Half of every
  -- place's identity, beside entity_key.
  subreddit     text not null,
  -- The resolved key IS entity_key here, so every count and every reader
  -- merges with no further step: in_chain and author_nth especially must see
  -- "katz" and "katzs" as one restaurant or their discounts miss.
  entity_key    text not null,
  typed_key     text not null,
  comment_id    text not null,
  thread_id     text not null,
  chain_id      text not null,
  author        text,
  constraint mention_weights_pk primary key (mention_id)
) with (autovacuum_vacuum_scale_factor = 0.05, autovacuum_analyze_scale_factor = 0.05, autovacuum_vacuum_cost_delay = 20);
create index mention_weights_entity_idx on mention_weights(subreddit, entity_key);
create index mention_weights_time_idx   on mention_weights(created_utc);


-- live_mentions (schema.sql), for a reader of every one of them. The same rows,
-- written as the two cases apart, of which one runs: that lets Postgres look
-- all the hashes up at once, where the CASE has it ask for them one by one. A
-- reader of a few mentions is worse off with this one: it reads the whole
-- table for a place found by its name. Its columns are named, those mention_base
-- needs: live_mentions keeps the columns mentions had on the day it was made,
-- and in production that was before the last two were added. A change to
-- live_mentions belongs here as well (tests/test_refresh_incremental.py
-- compares the two).
create view live_mentions_whole as
  select m.id, m.comment_id, m.entity_key, m.aspects, m.is_negated, m.is_firsthand, m.overall_level, m.taste_level,
         m.value_level, m.service_level, m.atmosphere_level, m.wait_level, m.timeframe, m.trend, m.avoid, m.status, m.opinion
  from mentions m
  where (select read_version from extraction_settings) = 'v6'
    and m.schema_version = 6
    and m.comment_id is not null
    and coalesce(m.kind, '') not in ('grocery', 'brand', 'venue', 'company', 'other')
    and not coalesce(m.is_chain, false)
    and exists (select 1 from extraction_state s
                where s.item_id = m.comment_id and s.version = 'v6' and s.prompt_hash = m.prompt_hash)
  union all
  select m.id, m.comment_id, m.entity_key, m.aspects, m.is_negated, m.is_firsthand, m.overall_level, m.taste_level,
         m.value_level, m.service_level, m.atmosphere_level, m.wait_level, m.timeframe, m.trend, m.avoid, m.status, m.opinion
  from mentions m
  where (select read_version from extraction_settings) is distinct from 'v6'
    and m.schema_version is null;


-- What the raw tables say of some mentions (p_ids) of one city, or with NULLs
-- of all of them: mention_weights without the place and the counts, which the
-- functions after it add.
create function mention_base(p_city text, p_ids bigint[]) returns table (
  mention_id bigint, created_utc timestamptz, food float8, value float8, service float8, atmosphere float8, wait float8,
  score int, overall_level smallint, taste_level smallint, value_level smallint, service_level smallint,
  atmosphere_level smallint, wait_level smallint, past_sign smallint, is_negated boolean, is_firsthand boolean,
  prompted boolean, score_settled boolean, avoid boolean, shut boolean, moved boolean, was_deleted_later boolean, opinion text, subreddit text, typed_key text,
  comment_id text, thread_id text, chain_id text, author text)
language sql stable as $$
  select m.id, c.created_utc,
         case when jsonb_typeof(m.aspects -> 'food')       = 'number' then (m.aspects ->> 'food')::float8 end,
         case when jsonb_typeof(m.aspects -> 'value')      = 'number' then (m.aspects ->> 'value')::float8 end,
         case when jsonb_typeof(m.aspects -> 'service')    = 'number' then (m.aspects ->> 'service')::float8 end,
         case when jsonb_typeof(m.aspects -> 'atmosphere') = 'number' then (m.aspects ->> 'atmosphere')::float8 end,
         case when jsonb_typeof(m.aspects -> 'wait')       = 'number' then (m.aspects ->> 'wait')::float8 end,
         c.score,
         m.overall_level, m.taste_level, m.value_level, m.service_level, m.atmosphere_level, m.wait_level,
         -- Which way a mention of the past says the place moved (scoring.sql, 7).
         (case when m.timeframe is distinct from 'past' then null
               when m.trend = 'declined'                then -1
               when m.trend = 'improved'                then  1
               else                                           0 end)::smallint,
         m.is_negated, m.is_firsthand,
         -- Did the thread itself name the place? Both sides are flattened to
         -- lowercase alphanumerics because entity_key is normalized and the title
         -- is not -- and because entity_key is data, so it must never reach a regex.
         strpos(' ' || regexp_replace(lower(t.title || ' ' || coalesce(t.selftext, '')),
                                      '[^a-z0-9]+', ' ', 'g') || ' ',
                ' ' || m.entity_key || ' ') > 0,
         c.score_settled,
         coalesce(m.avoid, false),
         m.status is not distinct from 'closed',
         m.status is not distinct from 'moved',
         coalesce(c.was_deleted_later, false),
         m.opinion,
         c.subreddit, m.entity_key, m.comment_id, c.thread_id,
         -- A top-level comment starts its own chain; fill_tree leaves
         -- root_comment_id null until a late parent lands, and null must not merge
         -- every orphan in the subreddit into one giant pseudo-chain.
         coalesce(c.root_comment_id, c.id),
         c.author
  -- One of the two is struck out when the statement is planned.
  from (select m.id, m.comment_id, m.entity_key, m.aspects, m.is_negated, m.is_firsthand, m.overall_level, m.taste_level,
               m.value_level, m.service_level, m.atmosphere_level, m.wait_level, m.timeframe, m.trend, m.avoid, m.status, m.opinion
        from live_mentions m where p_ids is not null
        union all
        select m.id, m.comment_id, m.entity_key, m.aspects, m.is_negated, m.is_firsthand, m.overall_level, m.taste_level,
               m.value_level, m.service_level, m.atmosphere_level, m.wait_level, m.timeframe, m.trend, m.avoid, m.status, m.opinion
        from live_mentions_whole m where p_ids is null) m
  join comments c on c.id = m.comment_id
  join threads  t on t.id = c.thread_id
  where (p_city is null or c.subreddit = p_city)
    and (p_ids  is null or m.id = any(p_ids))
$$;


-- Build one city from nothing, out of `all_said`, a temporary table that holds
-- mention_base(null, null): the raw tables are read once for every city.
create function build_mentions(p_city text) returns bigint
language plpgsql as $$
declare n bigint;
begin
  insert into entity_alias
  select * from alias_rows(p_city, array(select distinct typed_key from all_said where subreddit = p_city));

  insert into mention_weights (
    mention_id, created_utc, food, value, service, atmosphere, wait, score, in_chain, in_thread, author_nth,
    overall_level, taste_level, value_level, service_level, atmosphere_level, wait_level, past_sign,
    is_negated, is_firsthand, prompted, score_settled, avoid, shut, moved, was_deleted_later, opinion,
    subreddit, entity_key, typed_key, comment_id, thread_id, chain_id, author)
  select s.mention_id, s.created_utc, s.food, s.value, s.service, s.atmosphere, s.wait, s.score,
         count(*) over (partition by a.resolved_key, s.chain_id),
         count(*) over (partition by a.resolved_key, s.thread_id),
         row_number() over (partition by a.resolved_key, coalesce(nullif(s.author, '[deleted]'), s.comment_id)
                            order by s.created_utc, s.mention_id),
         s.overall_level, s.taste_level, s.value_level, s.service_level, s.atmosphere_level, s.wait_level, s.past_sign,
         s.is_negated, s.is_firsthand, s.prompted, s.score_settled, s.avoid, s.shut, s.moved, s.was_deleted_later, s.opinion,
         s.subreddit, a.resolved_key, s.typed_key, s.comment_id, s.thread_id, s.chain_id, s.author
  from all_said s
  join entity_alias a on a.subreddit = p_city and a.entity_key = s.typed_key
  where s.subreddit = p_city
  order by a.resolved_key, s.created_utc, s.mention_id;
  get diagnostics n = row_count;
  return n;
end $$;


-- The counts behind the discounts, for whole places. A chain and a thread
-- belong to one subreddit and every partition is inside one place, so
-- counting a place's own rows is counting everything that matters to it.
create function count_mentions(p_city text, p_places text[]) returns void
language sql as $$
  update mention_weights w
  set in_chain = n.in_chain, in_thread = n.in_thread, author_nth = n.author_nth
  from (select mention_id,
               count(*) over (partition by entity_key, chain_id)  as in_chain,
               count(*) over (partition by entity_key, thread_id) as in_thread,
               -- '[deleted]' is a tombstone shared by ~9,700 comments, not a person.
               -- Partitioning on it literally would zero the weight of all but two
               -- deleted mentions across the whole corpus, so each gets its own bucket.
               row_number() over (partition by entity_key, coalesce(nullif(author, '[deleted]'), comment_id)
                                  order by created_utc, mention_id) as author_nth
        from mention_weights
        where subreddit = p_city and entity_key = any(p_places)) n
  where w.mention_id = n.mention_id
    and w.subreddit = p_city and w.entity_key = any(p_places)
    and (w.in_chain, w.in_thread, w.author_nth) is distinct from (n.in_chain, n.in_thread, n.author_nth)
$$;


-- Mentions whose comment was deleted from Reddit, or is back. No score reads
-- that, so it costs nobody a refresh.
create function mark_deleted(p_ids bigint[]) returns void
language sql as $$
  update mention_weights w set was_deleted_later = c.was_deleted_later
  from comments c
  where w.mention_id = any(p_ids) and c.id = w.comment_id and w.was_deleted_later <> c.was_deleted_later
$$;


-- Take in what changed in one city: the mentions p_ids, wherever they are now
-- (added, edited, moved or gone), and the typed names p_names, which may stand
-- for other places than they did (NULL: every name of the city). Returns the
-- places whose mentions are not what they were.
create function change_mentions(p_city text, p_ids bigint[], p_names text[]) returns text[]
language plpgsql as $$
declare places text[];
begin
  drop table if exists pg_temp.said, pg_temp.was, pg_temp.named, pg_temp.moved;
  create temp table said on commit drop as select * from mention_base(p_city, p_ids);
  create temp table was on commit drop as
    select mention_id, entity_key, typed_key from mention_weights
    where mention_id = any(p_ids) and subreddit = p_city;

  create temp table named on commit drop as
    select * from alias_rows(p_city, array(
      select a.entity_key from entity_alias a
      where a.subreddit = p_city and (p_names is null or a.entity_key = any(p_names))
      union
      select s.typed_key from said s
      where not exists (select 1 from entity_alias a where a.subreddit = p_city and a.entity_key = s.typed_key)));
  create temp table moved on commit drop as
    select n.entity_key as typed_key, a.resolved_key as old_key, n.resolved_key as new_key
    from named n join entity_alias a on a.subreddit = p_city and a.entity_key = n.entity_key
    where a.resolved_key <> n.resolved_key;
  insert into entity_alias as a select * from named
  on conflict (subreddit, entity_key) do update
    set resolved_key = excluded.resolved_key, method = excluded.method, score = excluded.score,
        fuzzy_key = excluded.fuzzy_key
    where (a.resolved_key, a.method, a.score, a.fuzzy_key) is distinct from
          (excluded.resolved_key, excluded.method, excluded.score, excluded.fuzzy_key);
  update mention_weights w set entity_key = m.new_key
  from moved m
  where w.subreddit = p_city and w.entity_key = m.old_key and w.typed_key = m.typed_key;

  delete from mention_weights w using was x
  where w.mention_id = x.mention_id and not exists (select 1 from said s where s.mention_id = x.mention_id);
  insert into mention_weights as w (
    mention_id, created_utc, food, value, service, atmosphere, wait, score, in_chain, in_thread, author_nth,
    overall_level, taste_level, value_level, service_level, atmosphere_level, wait_level, past_sign,
    is_negated, is_firsthand, prompted, score_settled, avoid, shut, moved, was_deleted_later, opinion,
    subreddit, entity_key, typed_key, comment_id, thread_id, chain_id, author)
  select s.mention_id, s.created_utc, s.food, s.value, s.service, s.atmosphere, s.wait, s.score, 1, 1, 1,
         s.overall_level, s.taste_level, s.value_level, s.service_level, s.atmosphere_level, s.wait_level, s.past_sign,
         s.is_negated, s.is_firsthand, s.prompted, s.score_settled, s.avoid, s.shut, s.moved, s.was_deleted_later, s.opinion,
         s.subreddit, a.resolved_key, s.typed_key, s.comment_id, s.thread_id, s.chain_id, s.author
  from said s
  join entity_alias a on a.subreddit = p_city and a.entity_key = s.typed_key
  on conflict (mention_id) do update
    set created_utc = excluded.created_utc, food = excluded.food, value = excluded.value, service = excluded.service,
        atmosphere = excluded.atmosphere, wait = excluded.wait, score = excluded.score,
        overall_level = excluded.overall_level, taste_level = excluded.taste_level, value_level = excluded.value_level,
        service_level = excluded.service_level, atmosphere_level = excluded.atmosphere_level,
        wait_level = excluded.wait_level, past_sign = excluded.past_sign, is_negated = excluded.is_negated,
        is_firsthand = excluded.is_firsthand, prompted = excluded.prompted, score_settled = excluded.score_settled,
        avoid = excluded.avoid, shut = excluded.shut, moved = excluded.moved,
        was_deleted_later = excluded.was_deleted_later, opinion = excluded.opinion, subreddit = excluded.subreddit,
        entity_key = excluded.entity_key, typed_key = excluded.typed_key, comment_id = excluded.comment_id,
        thread_id = excluded.thread_id, chain_id = excluded.chain_id, author = excluded.author
    where (w.created_utc, w.food, w.value, w.service, w.atmosphere, w.wait, w.score, w.overall_level, w.taste_level,
           w.value_level, w.service_level, w.atmosphere_level, w.wait_level, w.past_sign, w.is_negated, w.is_firsthand,
           w.prompted, w.score_settled, w.avoid, w.shut, w.moved, w.was_deleted_later, w.opinion, w.subreddit, w.entity_key, w.typed_key,
           w.comment_id, w.thread_id, w.chain_id, w.author) is distinct from
          (excluded.created_utc, excluded.food, excluded.value, excluded.service, excluded.atmosphere, excluded.wait,
           excluded.score, excluded.overall_level, excluded.taste_level, excluded.value_level, excluded.service_level,
           excluded.atmosphere_level, excluded.wait_level, excluded.past_sign, excluded.is_negated,
           excluded.is_firsthand, excluded.prompted, excluded.score_settled, excluded.avoid, excluded.shut, excluded.moved, excluded.was_deleted_later,
           excluded.opinion, excluded.subreddit, excluded.entity_key, excluded.typed_key, excluded.comment_id,
           excluded.thread_id, excluded.chain_id, excluded.author);

  -- A name nobody's live mention uses any more is not a name of the city.
  delete from entity_alias a
  where a.subreddit = p_city and a.entity_key in (select typed_key from was)
    and not exists (select 1 from mention_weights w
                    where w.subreddit = p_city and w.entity_key = a.resolved_key and w.typed_key = a.entity_key);

  places := array(
    select entity_key from was
    union select old_key from moved
    union select new_key from moved
    union select a.resolved_key from entity_alias a
          where a.subreddit = p_city and a.entity_key in (select typed_key from said)
    union select n.resolved_key from named n where p_names is not null and n.entity_key = any(p_names));
  perform count_mentions(p_city, places);
  return places;
end $$;
