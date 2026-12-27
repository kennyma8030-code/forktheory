-- ===========================================================================
-- NYCEats scoring.
--
-- Everything is worked out from mention_weights (scoring_mentions.sql), one
-- row per live mention: those of `live_mentions` (extract_v6_schema.sql),
-- which holds the one extraction the board counts, the old prompts' rows or
-- v6's, per extraction_settings. Both live in mentions side by side.
-- A score is a cache, and these files are how the cache is rebuilt.
--
-- Every city collected (subreddits.py) is scored here, each on its own: a
-- place is (subreddit, entity_key), never a name alone, so r/FoodNYC's "joes
-- pizza" and r/FoodLosAngeles's are two places, and everything a place is
-- measured against (the subreddit's activity, the city mean, the badge
-- lines) is its own subreddit's. A city appears once it has live mentions;
-- until then it costs nothing here. Every table carries `subreddit`, and every
-- reader filters on it.
--
-- The tables are filled a city at a time by the score_* functions, which
-- refresh.py calls in the order they stand in here, all of a city's in one
-- transaction and at one clock (scoring_now). Each writes only the rows that
-- came out different (serving_merge, serving.sql), so a quiet refresh leaves
-- the pages it did not change alone.
--
-- Layout:
--   scoring_params        tunable constants, in one place
--   scoring_clock         when each city was last scored
--   momentum_windows      subreddit activity per momentum window
--   city_aspects          each city's mean per aspect, which small places lean on
--   entity_momentum_all   momentum in sigma, one row per (entity, window)
--   aspect_scores         per (entity, aspect), shrunk toward the city mean
--   entity_leaderboard    one row per entity, every axis
--   rating_params         the rating's window, floors and badge percentiles
--   rating_mentions       what each in-window mention says, after the exclusions
--   place_voices          each person's latest stated opinion per place (rating)
--   place_recommenders    each person's latest stated-or-endorse word (volume)
--   place_category_voices each person's latest stated level per place and category
--   entity_rating         % positive, Wilson bound, recommenders, badge
--   entity_category_rating the same rating per category
--
-- Every constant worth arguing about is marked -- TUNE.
-- ===========================================================================


-- ---------------------------------------------------------------------------
-- 0. Tunables. One view so a change lands in one place instead of six.
-- ---------------------------------------------------------------------------
create view scoring_params as
select
  180.0::float8 as half_life_days,       -- TUNE  volume + aspect decay half-life
  365           as baseline_days,        -- TUNE  momentum baseline window
  1.0::float8   as momentum_pseudo,      -- TUNE  k in expected = share*N + k
  3.0::float8   as momentum_sigma,       -- TUNE  display threshold, in sigma
  3.0::float8   as aspect_pseudo,        -- TUNE  shrinkage toward the city mean
  3             as min_mentions,         -- TUNE  leaderboard floor
  array[14, 30, 90, 180] as momentum_days; -- TUNE  window ladder, shortest first: four


-- When each city was last scored. The scores fade with time, so a city nothing
-- was said about is scored again once a day all the same (refresh.DECAY_HOURS);
-- and the mentions that left the rating's window since are found from here.
create table scoring_clock (
  subreddit text primary key,
  as_of     timestamptz not null
);


-- ---------------------------------------------------------------------------
-- 1. Momentum, in standard deviations.
--
--    expected = baseline_share * recent_total_comments + k
--    momentum = (recent - expected) / sqrt(expected)
--
--    k = 1.0 is a pseudo-count, and it is REQUIRED: without it a restaurant with
--    a zero baseline divides by zero instead of being scorable. Measured at
--    k = 1.0:  0->2 = 1.0 (quiet)   0->3 = 2.0 (quiet)   0->5 = 4.0 (fires)
--              0->20 = 19.0         200->220 = 1.3 (quiet)  200->260 = 4.2 (fires)
--
--    Four windows, each against the same 365d baseline. A busy restaurant clears
--    3 sigma on 14 days; a quiet one needs 180 and gets a slower, honest answer.
--    The baseline window contains the recent window, which drags the estimate
--    toward "no change" -- conservative in the direction we want.
--
--    momentum_windows is a table because each row is a count over a city's
--    comments, up to a million of them, and every place is measured by it.
-- ---------------------------------------------------------------------------
create table momentum_windows (
  subreddit         text not null,
  window_days       int not null,
  recent_comments   bigint not null,
  baseline_comments bigint not null,
  primary key (subreddit, window_days)
);

-- One place's whole ladder, for its page. The board works out the same from
-- one pass over the city (score_board).
create view entity_momentum_all as
with baseline as (
  select w.subreddit,
         w.entity_key,
         sum(w.w_volume) as baseline_volume
  from mention_weights w cross join scoring_params p
  where w.created_utc > (select scoring_now()) - make_interval(days => p.baseline_days)
  group by w.subreddit, w.entity_key
),
recent as (
  select w.subreddit,
         w.entity_key,
         mw.window_days,
         sum(w.w_volume) filter (
           where w.created_utc > (select scoring_now()) - make_interval(days => mw.window_days)
         ) as recent_volume
  from mention_weights w
  join momentum_windows mw on mw.subreddit = w.subreddit
  group by w.subreddit, w.entity_key, mw.window_days
)
select r.subreddit,
       r.entity_key,
       r.window_days,
       coalesce(r.recent_volume, 0)   as recent_volume,
       coalesce(b.baseline_volume, 0) as baseline_volume,
       mw.recent_comments,
       -- baseline rate, re-expressed at the recent window's subreddit activity
       (coalesce(b.baseline_volume, 0) / nullif(mw.baseline_comments, 0))
         * mw.recent_comments + p.momentum_pseudo as expected,
       (coalesce(r.recent_volume, 0)
        - ((coalesce(b.baseline_volume, 0) / nullif(mw.baseline_comments, 0))
           * mw.recent_comments + p.momentum_pseudo))
       / sqrt((coalesce(b.baseline_volume, 0) / nullif(mw.baseline_comments, 0))
              * mw.recent_comments + p.momentum_pseudo) as sigma
from recent r
join momentum_windows mw on mw.subreddit = r.subreddit and mw.window_days = r.window_days
left join baseline b on b.subreddit = r.subreddit and b.entity_key = r.entity_key
cross join scoring_params p
-- A window with no subreddit activity at all has nothing to say; saying nothing
-- beats fabricating a sigma out of an empty denominator.
where mw.recent_comments > 0;


-- ---------------------------------------------------------------------------
-- 2. Aspect scores, per (subreddit, entity_key, aspect).
--
--    A negated mention is negative regardless of the sign the model wrote;
--    -abs() is idempotent, so a model that already encoded the negation is not
--    flipped back to positive.
--
--    Each is shrunk toward the city mean with pseudo-count 3: two glowing
--    comments should not outrank a place with thirty. One prior per city and
--    aspect: NYC rates food higher than it rates wait times, and another
--    city's commenters may be harder to please than NYC's. The means are kept
--    from the last refresh of the city, so one place's page need not read
--    every mention of its city, and agrees with the board.
-- ---------------------------------------------------------------------------
create table city_aspects (
  subreddit text not null,
  algo      text not null,       -- v1 | v2 (scoring_v2.sql weighs opinions its own way)
  aspect    text not null,
  city_mean float8,
  primary key (subreddit, algo, aspect)
);

create view aspect_scores as
with per_entity as (
  select w.subreddit, w.entity_key, a.aspect,
         sum(d.w * case when w.is_negated then -abs(a.v) else a.v end) as s,
         sum(d.w)                                                      as w,
         count(*)                                                      as n_obs
  from mention_weights w
  cross join scoring_params p
  cross join lateral (values ('food', w.food), ('value', w.value), ('service', w.service),
                             ('atmosphere', w.atmosphere), ('wait', w.wait)) as a(aspect, v)   -- TUNE aspect set
  cross join lateral (select w.w_sentiment
       * power(2.0, -extract(epoch from ((select scoring_now()) - w.created_utc))::float8 / 86400.0 / p.half_life_days) as w) d
  where a.v is not null
  group by 1, 2, 3
)
select e.subreddit, e.entity_key, e.aspect, e.n_obs,
       e.w as aspect_weight,
       e.s / nullif(e.w, 0) as raw_mean,
       c.city_mean,
       (e.s + p.aspect_pseudo * c.city_mean) / (e.w + p.aspect_pseudo) as aspect_score
from per_entity e
join city_aspects c on c.subreddit = e.subreddit and c.algo = 'v1' and c.aspect = e.aspect
cross join scoring_params p;


-- ---------------------------------------------------------------------------
-- 3. Leaderboard.
--
--    Rank by whichever column the caller wants; there is deliberately no single
--    composite score. Aspect columns are NULL when the aspect was never
--    observed -- absent and neutral (0.0) are different answers.
--
--    decayed_volume is attention, fading by half every half_life_days.
--    volume_share divides it by the subreddit's own decayed activity:
--    r/FoodNYC went from 4,828 comments in 2019 to 222,590 in 2025, and
--    undivided every restaurant on earth "is rising". The denominator carries
--    the same decay as the numerator, so the ratio is a share of attention,
--    not a mix of two different time windows, and it is the city's own:
--    Chicago's chatter must not thin New York's shares.
--
--    months_active and longest_gap_months are undecayed and weight-free on
--    purpose: that axis asks whether a place has been *present* for years, not
--    how loudly it was discussed. distinct_authors is the confidence: volume
--    cannot tell one enthusiast from a consensus; this can.
--
--    It cannot be response-cached instead: a leaderboard is (sort x filters),
--    and search x cuisine x borough x status x five aspect thresholds x
--    thirteen sorts has no meaningful hit rate. So the SUBSTRATE is cached --
--    one row per place, a few thousand rows a city -- and any filter and sort
--    over it is then a scan of something tiny.
-- ---------------------------------------------------------------------------
create table entity_leaderboard (
  subreddit            text not null,
  entity_key           text not null,
  raw_mentions         bigint,
  decayed_volume       float8,
  volume_share         float8,
  distinct_authors     bigint,
  firsthand_mentions   bigint,
  negated_mentions     bigint,
  momentum_sigma       float8,
  momentum_window_days int,
  momentum_fired       boolean,
  first_seen           timestamptz,
  last_seen            timestamptz,
  months_active        bigint,
  longest_gap_months   int,
  food                 float8,
  value                float8,
  service              float8,
  atmosphere           float8,
  wait                 float8,
  -- The official record, folded in so filtering by cuisine or borough is
  -- a column test rather than a join per request. NULL when the typed
  -- name never matched the city's list, which is not evidence the place
  -- is fake -- see resolve.sql. `boroughs` is the parts of its city a
  -- place has locations in (places.areas): boroughs in New York, cities
  -- or districts elsewhere. It keeps the name the API reads it by.
  official_name        text,
  cuisine              text,
  boroughs             text[],
  is_chain             boolean,
  closed               boolean,
  location_count       int,
  constraint entity_leaderboard_pk primary key (subreddit, entity_key)
  -- Every refresh rewrites a whole city's rows and clears up after itself
  -- (refresh._vacuum); autovacuum would do the same once more on top.
) with (autovacuum_vacuum_scale_factor = 2, autovacuum_analyze_scale_factor = 2);
create index entity_leaderboard_mentions_idx
  on entity_leaderboard(subreddit, raw_mentions desc nulls last);


-- Score one city: its activity, its means and its board, in one pass over its
-- comments' dates and one over its mentions. Every number is worked out for
-- every place, because every one moves with the clock.
create function score_board(p_city text) returns bigint language plpgsql as $$
declare
  p scoring_params;
  t timestamptz := scoring_now();
  v_total float8; v_baseline bigint; v_recent bigint[];
begin
  select * into p from scoring_params;
  drop table if exists pg_temp.facts, pg_temp.fresh;

  -- The rows of a place come together and in order of its people from the
  -- index and one small sort, so nothing here outgrows its memory.
  create temp table facts on commit drop as
  select w.entity_key,
         count(*)                                                             as raw_mentions,
         sum(w.w_volume * w.fade)                                             as decayed_volume,
         count(distinct w.author) filter (where w.author <> '[deleted]')      as distinct_authors,
         count(*) filter (where w.is_firsthand)                               as firsthand_mentions,
         count(*) filter (where w.is_negated)                                 as negated_mentions,
         min(w.created_utc)                                                   as first_seen,
         max(w.created_utc)                                                   as last_seen,
         array_agg(distinct w.month_idx)                                      as months,
         coalesce(sum(w.w_volume) filter (where w.created_utc > t - make_interval(days => p.baseline_days)), 0) as baseline,
         coalesce(sum(w.w_volume) filter (where w.created_utc > t - make_interval(days => p.momentum_days[1])), 0) as recent_1,
         coalesce(sum(w.w_volume) filter (where w.created_utc > t - make_interval(days => p.momentum_days[2])), 0) as recent_2,
         coalesce(sum(w.w_volume) filter (where w.created_utc > t - make_interval(days => p.momentum_days[3])), 0) as recent_3,
         coalesce(sum(w.w_volume) filter (where w.created_utc > t - make_interval(days => p.momentum_days[4])), 0) as recent_4,
         sum(w.ws * w.sign * w.food)                          as food_s,
         sum(w.ws) filter (where w.food is not null)          as food_w,
         sum(w.ws * w.sign * w.value)                         as value_s,
         sum(w.ws) filter (where w.value is not null)         as value_w,
         sum(w.ws * w.sign * w.service)                       as service_s,
         sum(w.ws) filter (where w.service is not null)       as service_w,
         sum(w.ws * w.sign * w.atmosphere)                    as atmosphere_s,
         sum(w.ws) filter (where w.atmosphere is not null)    as atmosphere_w,
         sum(w.ws * w.sign * w.wait)                          as wait_s,
         sum(w.ws) filter (where w.wait is not null)          as wait_w
  from (
    select m.entity_key, m.author, m.is_firsthand, m.is_negated, m.created_utc, m.w_volume, f.fade,
           m.w_sentiment * f.fade as ws,
           case when m.is_negated then -1.0 else 1.0 end as sign,
           case when m.is_negated then abs(m.food)       else m.food end       as food,
           case when m.is_negated then abs(m.value)      else m.value end      as value,
           case when m.is_negated then abs(m.service)    else m.service end    as service,
           case when m.is_negated then abs(m.atmosphere) else m.atmosphere end as atmosphere,
           case when m.is_negated then abs(m.wait)       else m.wait end       as wait,
           extract(year from m.created_utc)::int * 12 + extract(month from m.created_utc)::int as month_idx
    from mention_weights m
    cross join lateral (select power(2.0, -extract(epoch from (t - m.created_utc))::float8 / 86400.0 / p.half_life_days) as fade) f
    where m.subreddit = p_city
    offset 0      -- each number worked out once, not once per sum that uses it
  ) w
  group by w.entity_key;

  if not exists (select 1 from facts) then
    delete from momentum_windows   where subreddit = p_city;
    delete from city_aspects       where subreddit = p_city and algo = 'v1';
    delete from scoring_clock      where subreddit = p_city;
    delete from entity_leaderboard where subreddit = p_city;
    return 0;
  end if;

  select coalesce(sum(power(2.0, -extract(epoch from (t - c.created_utc))::float8 / 86400.0 / p.half_life_days)), 0),
         count(*) filter (where c.created_utc > t - make_interval(days => p.baseline_days)),
         array[count(*) filter (where c.created_utc > t - make_interval(days => p.momentum_days[1])),
               count(*) filter (where c.created_utc > t - make_interval(days => p.momentum_days[2])),
               count(*) filter (where c.created_utc > t - make_interval(days => p.momentum_days[3])),
               count(*) filter (where c.created_utc > t - make_interval(days => p.momentum_days[4]))]
    into v_total, v_baseline, v_recent
  from comments c where c.subreddit = p_city;
  delete from momentum_windows m where m.subreddit = p_city and m.window_days <> all(p.momentum_days);
  insert into momentum_windows
  select p_city, d, n, v_baseline from unnest(p.momentum_days, v_recent) as x(d, n)
  on conflict (subreddit, window_days) do update
    set recent_comments = excluded.recent_comments, baseline_comments = excluded.baseline_comments;

  delete from city_aspects where subreddit = p_city and algo = 'v1';
  insert into city_aspects
  select p_city, 'v1', a.aspect, sum(a.s) / nullif(sum(a.w), 0)
  from facts f cross join lateral (values ('food', f.food_s, f.food_w), ('value', f.value_s, f.value_w),
         ('service', f.service_s, f.service_w), ('atmosphere', f.atmosphere_s, f.atmosphere_w),
         ('wait', f.wait_s, f.wait_w)) as a(aspect, s, w)
  where a.w is not null
  group by a.aspect;

  create temp table fresh on commit drop as
  with means as materialized (
    select max(city_mean) filter (where aspect = 'food')       as food,
           max(city_mean) filter (where aspect = 'value')      as value,
           max(city_mean) filter (where aspect = 'service')    as service,
           max(city_mean) filter (where aspect = 'atmosphere') as atmosphere,
           max(city_mean) filter (where aspect = 'wait')       as wait
    from city_aspects where subreddit = p_city and algo = 'v1'
  )
  select p_city as subreddit, f.entity_key, f.raw_mentions, f.decayed_volume,
         f.decayed_volume / nullif(v_total, 0) as volume_share,
         f.distinct_authors, f.firsthand_mentions, f.negated_mentions,
         mo.sigma as momentum_sigma, mo.window_days as momentum_window_days, mo.fired as momentum_fired,
         f.first_seen, f.last_seen,
         cardinality(f.months)::bigint as months_active,
         -- Consecutive months are one apart, so silence is the step less one. A
         -- place seen in one month has no gap at all.
         coalesce((select max(x.m - x.before) - 1
                   from (select m, lag(m) over (order by m) as before from unnest(f.months) m) x), 0) as longest_gap_months,
         (f.food_s       + p.aspect_pseudo * c.food)       / (f.food_w       + p.aspect_pseudo) as food,
         (f.value_s      + p.aspect_pseudo * c.value)      / (f.value_w      + p.aspect_pseudo) as value,
         (f.service_s    + p.aspect_pseudo * c.service)    / (f.service_w    + p.aspect_pseudo) as service,
         (f.atmosphere_s + p.aspect_pseudo * c.atmosphere) / (f.atmosphere_w + p.aspect_pseudo) as atmosphere,
         (f.wait_s       + p.aspect_pseudo * c.wait)       / (f.wait_w       + p.aspect_pseudo) as wait,
         r.name as official_name, r.cuisine, r.areas as boroughs, r.is_chain, r.closed, r.location_count
  from facts f
  cross join means c
  left join places r on r.subreddit = p_city and r.name_key = f.entity_key
  -- The reported momentum: the shortest window that clears the threshold. If
  -- nothing clears, fall back to the widest window -- the most data, the least
  -- noise -- and let momentum_fired say it did not fire. A window with no
  -- subreddit activity at all has nothing to say; saying nothing beats
  -- fabricating a sigma out of an empty denominator.
  left join lateral (
    select y.window_days, y.sigma, y.sigma >= p.momentum_sigma as fired
    from (select w.window_days, (w.recent - e.expected) / sqrt(e.expected) as sigma
          from unnest(p.momentum_days, array[f.recent_1, f.recent_2, f.recent_3, f.recent_4], v_recent)
                 as w(window_days, recent, comments)
          cross join lateral (select (f.baseline / nullif(v_baseline, 0)) * w.comments + p.momentum_pseudo as expected) e
          where w.comments > 0) y
    order by (y.sigma >= p.momentum_sigma) desc,
             case when y.sigma >= p.momentum_sigma then y.window_days else -y.window_days end
    limit 1
  ) mo on true
  -- Grocery stores, markets and pronouns the model extracted as places.
  where not exists (select 1 from excluded_entities x where x.subreddit = p_city and x.entity_key = f.entity_key)
  order by f.entity_key;

  insert into scoring_clock values (p_city, t) on conflict (subreddit) do update set as_of = excluded.as_of;
  return serving_merge('entity_leaderboard', 'pg_temp.fresh', p_city, null);
end $$;


-- ---------------------------------------------------------------------------
-- 4. The rating: how much of the sub likes a place, kept apart from how many
--    people bring it up.
--
--    Read off v6's columns (opinion, overall_level, avoid, timeframe, trend,
--    status, the category levels), so it needs live_mentions in v6 mode;
--    under 'legacy' those are null and nothing is rankable.
--
--    The audit behind it: 44.5% of v6's positive mentions are bare
--    recommendations, a name dropped in answer to a question with no judgment
--    (opinion = 'endorse'). Counted as praise they put the median place at
--    90% positive and 361 places at 100%. Over stated opinions only the board
--    is about 74.5% positive. So a bare endorse is volume, never rating: it
--    counts toward recommenders and cannot touch the rating, not even by
--    being someone's latest word.
--
--    One voice per person per place, their latest in the window, so a regular
--    who posts about a place weekly is still one person. Two passes pick it,
--    because the two axes ask different things: the rating takes each
--    person's latest STATED opinion (place_voices), the volume each person's
--    latest stated-or-endorse word (place_recommenders). A rating is a share,
--    and a share needs a floor (min_rated) and a lower bound (Wilson) before
--    it can be ranked: 3 for 3 is not better than 290 of 300.
--
--    Badges are cut at percentiles of the rankable places rather than fixed
--    numbers, so they keep meaning "the busiest tenth" and "the better half"
--    as the corpus grows. Of the place's own city: the busiest tenth of
--    r/FoodSanDiego is far quieter than New York's, and is still its tenth.
--    There is no composite score: each board ranks by one of these and
--    filters on the rest (queries.RATING_BOARDS).
--
--    The web app reads these views but does not build them. Apply this file
--    (refresh.py --apply, or the poller's boot) before deploying a web app
--    that serves /api/boards; until then the app reports rating: null.
-- ---------------------------------------------------------------------------
create view rating_params as
select
  0              as window_days,         -- TUNE  voices this recent count; 0 is all of them
  1.28::float8   as z,                   -- TUNE  Wilson z (one-sided ~90%)
  10             as min_rated,           -- TUNE  rankable: stated non-neutral people
  8              as min_category_rated,  -- TUNE  the same, per category
  0.10::float8   as busy_pct,            -- TUNE  busy = recommenders in this top share
  0.50::float8   as share_pct,           -- TUNE  share_line = this percentile of lb
  0.85::float8   as gem_pct;             -- TUNE  gem_line = this percentile of lb, non-busy


-- The moment after which a voice counts, for a rating made at `at`. Every
-- voice does while window_days is 0: with a year's window a third of the
-- places with 30 comments had no score, and one that nobody had written about
-- lately lost its score as the days went by (December 27, 2026). Each person
-- still counts once, by the last thing they said.
create function rating_from(at timestamptz) returns timestamptz language sql stable as $$
  select case when window_days > 0 then at - make_interval(days => window_days)
              else '-infinity'::timestamptz end
  from rating_params
$$;


-- The lower bound of the Wilson score interval for pos successes in n. NULL
-- for n = 0: no opinion is not a 0% rating.
create function wilson_lower(pos float8, n float8, z float8)
returns float8 language sql immutable as $$
  select case when n > 0 then
    (pos / n + z * z / (2 * n)
     - z * sqrt((pos / n) * (1 - pos / n) / n + z * z / (4 * n * n)))
    / (1 + z * z / n)
  end
$$;


-- Every mention the rating may count, with what it says, one row each.
-- A view: everything it needs is in mention_weights already.
-- One place for the exclusions, so the rating, the volume and the categories
-- cannot drift apart:
--
--   * the window, if there is one (rating_from), and AutoModerator, who is
--     not a person. '[deleted]' is a
--     shared tombstone, so each deleted comment is its own person, as in
--     mention_weights.
--   * status 'closed': "RIP Florent" is nostalgia for a shut place, and those
--     comments were ranking it.
--
-- voice, tested in this order:
--   neg       avoid ("skip it"), whatever else the mention says. First, so a
--             warning never counts as a recommendation. Its level is made
--             negative (-1 unless the model said -2): an avoid on an endorse
--             or a 'none' mention can carry a positive or no level, and a
--             neg must never show one.
--   endorse   a bare recommendation (opinion = 'endorse'), whatever level
--             the model attached to it. Volume only.
--   pos       stated, overall level 1 or 2
--   neg       stated, overall level -1 or -2
--   neutral   stated, overall level 0
--   NULL      anything else: a fact, a question, a remark about the wait
--             alone. Not a voice, so it never hides an earlier one that was.
--
-- timeframe 'past' mostly marks a verdict on how a place used to be: in a
-- read of 60 production mentions with a level, 52 were historical ("I used
-- to love it", "it was great back in the day") and 8 were the commenter's
-- view now. The prompt's rule 9 says levels are what the commenter thinks
-- now, and where the text says the place changed, trend says which way. So
-- a past mention's level counts only when it points the way the place moved:
-- `past_sign` is -1 for trend 'declined' ("it was better before, now it's
-- mid"), +1 for 'improved', 0 for a past mention with no trend (nothing it
-- says counts), and NULL for a mention that is not past. The overall voice
-- and every category level are kept only when sign * past_sign is 1, or
-- past_sign is NULL: the one rule, applied to each level in turn. An avoid
-- is a neg whatever its timeframe: "used to be my spot, skip it now" warns
-- readers off today. The 8 in 60 present-day views tagged past without a
-- trend are lost: a known limit, with the prompt (GitHub issue #3).
create view rating_mentions as
select v.*,
       -- A voice, after the past test (see above). An endorse reads as +1.
       case when v.avoid then v.said
            when coalesce(v.past_sign * case v.said when 'neg'     then -1
                                                    when 'neutral' then  0
                                                    else                 1 end, 1) = 1
            then v.said end                                 as voice
from (
  select w.subreddit,
         w.entity_key,
         coalesce(nullif(w.author, '[deleted]'), w.comment_id) as person,
         w.mention_id,
         w.comment_id,
         w.created_utc,
         w.opinion,
         w.avoid,
         w.past_sign::int                                     as past_sign,
         case when w.avoid                                      then 'neg'
              when w.opinion = 'endorse'                        then 'endorse'
              when w.opinion = 'stated' and w.overall_level > 0 then 'pos'
              when w.opinion = 'stated' and w.overall_level < 0 then 'neg'
              when w.opinion = 'stated' and w.overall_level = 0 then 'neutral'
         end                                                  as said,
         case when w.avoid then least(coalesce(w.overall_level, -1), -1)
              else w.overall_level end                        as level,
         w.taste_level, w.value_level, w.service_level, w.atmosphere_level, w.wait_level
  from mention_weights w
  where w.created_utc > (select rating_from(scoring_now()))
    and w.author is distinct from 'AutoModerator'
    and not w.shut
    and not exists (select 1 from excluded_entities x
                    where x.subreddit = w.subreddit and x.entity_key = w.entity_key)
) v;


-- The rating's voices: one row per (place, person), their latest STATED
-- opinion (pos, neg, neutral). A bare endorse is not a candidate, so a
-- person who praised a place and later only named it still counts as
-- praise. mention_id is kept so every count clicks through to exactly the
-- comments it counted (/api/restaurants/{key}/voices).
create table place_voices (
  subreddit   text not null,
  entity_key  text not null,
  person      text not null,
  mention_id  bigint not null,
  comment_id  text not null,
  created_utc timestamptz not null,
  voice       text,
  level       int,
  constraint place_voices_pk primary key (subreddit, entity_key, person)
);
create view place_voices_now as
select distinct on (subreddit, entity_key, person)
       subreddit, entity_key, person, mention_id, comment_id, created_utc, voice, level
from rating_mentions
where voice in ('pos', 'neg', 'neutral')
order by subreddit, entity_key, person, created_utc desc, mention_id desc;


-- The volume's voices: one row per (place, person), their latest word that
-- is any voice at all, stated or endorse. Two mentions of one place in the
-- same comment (two spellings that resolve together) share created_utc; the
-- stated one wins there, because it says more than the name-drop beside it.
--
-- recommends: the latest word is a stated pos, or a bare endorse from
-- someone whose latest stated opinion is not a knock. A detractor who later
-- only names the place has not changed their mind, so is not a recommender;
-- a latest word that is an avoid is a neg, so never is. The latest stated
-- opinion is read from place_voices, which score_voices brings up to date first.
create table place_recommenders (
  subreddit   text not null,
  entity_key  text not null,
  person      text not null,
  mention_id  bigint not null,
  comment_id  text not null,
  created_utc timestamptz not null,
  voice       text,
  level       int,
  recommends  boolean,
  constraint place_recommenders_pk primary key (subreddit, entity_key, person)
);
create view place_recommenders_now as
with latest as (
  select distinct on (subreddit, entity_key, person)
         subreddit, entity_key, person, mention_id, comment_id, created_utc, voice, level
  from rating_mentions
  where voice is not null
  order by subreddit, entity_key, person, created_utc desc, (voice = 'endorse'), mention_id desc
)
select l.subreddit, l.entity_key, l.person, l.mention_id, l.comment_id, l.created_utc,
       l.voice, l.level,
       l.voice = 'pos'
         or (l.voice = 'endorse' and s.voice is distinct from 'neg') as recommends
from latest l
left join place_voices s on s.subreddit = l.subreddit and s.entity_key = l.entity_key
                        and s.person = l.person;


-- One row per (place, category, person): their latest STATED level for that
-- category, by sign. A level on a bare endorse ("go for the dumplings") is
-- the same name-drop the overall rating leaves out, so it is left out here.
-- A past mention counts only when this level points the way the trend says
-- the place moved (see rating_mentions). The categories are v6's: taste (the
-- food), value, service, atmosphere, wait. A high wait rating means people
-- found the wait fine or worth it.
create table place_category_voices (
  subreddit   text not null,
  entity_key  text not null,
  category    text not null,
  person      text not null,
  mention_id  bigint not null,
  comment_id  text not null,
  created_utc timestamptz not null,
  level       smallint,
  voice       text,
  constraint place_category_voices_pk primary key (subreddit, entity_key, category, person)
);
create view place_category_voices_now as
-- Qualified throughout: rating_mentions has a `level` of its own (overall).
select distinct on (r.subreddit, r.entity_key, x.category, r.person)
       r.subreddit, r.entity_key, x.category, r.person, r.mention_id, r.comment_id, r.created_utc,
       x.level,
       case when x.level > 0 then 'pos' when x.level < 0 then 'neg' else 'neutral' end as voice
from rating_mentions r
cross join lateral (values ('taste',      r.taste_level),
                           ('value',      r.value_level),
                           ('service',    r.service_level),
                           ('atmosphere', r.atmosphere_level),
                           ('wait',       r.wait_level)) as x(category, level)
where r.opinion = 'stated'
  and x.level is not null
  and coalesce(r.past_sign * sign(x.level), 1) = 1   -- the past test (rating_mentions)
order by r.subreddit, r.entity_key, x.category, r.person, r.created_utc desc, r.mention_id desc;


-- Pick the voices of these places again (NULL: every place of the city), and
-- of the places a mention has left the window of since the city was last
-- scored. Reads only their own mentions: every key above starts with the
-- place, so the test on it reaches the index under the view.
create function score_voices(p_city text, p_places text[]) returns bigint language plpgsql as $$
declare
  n bigint := 0;
  -- Where the window starts now, and where it did. Looked up first, so that
  -- the days between are a few pages of the index on created_utc. Without a
  -- window both are the beginning of time, and nothing lies between.
  now_from timestamptz := rating_from(scoring_now());
  was_from timestamptz := (select rating_from(k.as_of) from scoring_clock k where k.subreddit = p_city);
begin
  if p_places is not null then
    p_places := array(
      select unnest(p_places)
      union
      select w.entity_key from mention_weights w
      where w.subreddit = p_city and w.created_utc > was_from and w.created_utc <= now_from);
  end if;
  drop table if exists pg_temp.fresh;
  create temp table fresh on commit drop as select * from place_voices_now
    where subreddit = p_city and (p_places is null or entity_key = any(p_places));
  n := n + serving_merge('place_voices', 'pg_temp.fresh', p_city, p_places);
  drop table fresh;
  create temp table fresh on commit drop as select * from place_recommenders_now
    where subreddit = p_city and (p_places is null or entity_key = any(p_places));
  n := n + serving_merge('place_recommenders', 'pg_temp.fresh', p_city, p_places);
  drop table fresh;
  create temp table fresh on commit drop as select * from place_category_voices_now
    where subreddit = p_city and (p_places is null or entity_key = any(p_places));
  n := n + serving_merge('place_category_voices', 'pg_temp.fresh', p_city, p_places);
  drop table fresh;
  return n;
end $$;


-- One row per place with any voice in the window.
--
--   pos, neg, neutral, superlative    from place_voices (latest stated)
--   pct_pos       pos / (pos + neg)
--   lb            Wilson lower bound of pct_pos at rating_params.z
--   (neg_share, 1 - pct_pos, is worked out by the API, not stored)
--   superlative   people whose latest stated level was 2: called it the best
--   recommenders  place_recommenders.recommends: the volume axis. Not
--                 pos + endorse: someone who praised it and later only named
--                 it is one pos and one recommender.
--   endorse       the recommenders whose latest word is a bare endorse
--   rankable      pos + neg >= min_rated
--
-- last_voice is the latest word from the volume pass, which every voice is a
-- candidate for. Built from a full join of the two passes all the same: a
-- refresh that stops between them must not cost a rated place its row.
--
-- The lines are worked out per city, over rankable places the boards can
-- show (not on the city's chain list, not closed), and every rankable place
-- is then badged against its own city's, so a chain opened by name still
-- says where it stands. A city with no rankable place yet has no lines.
--   busy_line     recommenders at the top busy_pct; busy = at or above it
--   share_line    lb at share_pct (the median)
--   gem_line      lb at gem_pct among rankable places that are not busy
--   badge         consensus        busy, lb >= share_line
--                 overhyped_mixed  busy, lb <  share_line
--                 hidden_gem       not busy, lb >= gem_line
--                 NULL             otherwise, and for every unrankable place
-- The lines repeat on every row so a card can say what its badge was cut at.
create table entity_rating (
  subreddit    text not null,
  entity_key   text not null,
  pos          bigint,
  neg          bigint,
  neutral      bigint,
  endorse      bigint,
  superlative  bigint,
  recommenders bigint,
  pct_pos      float8,
  lb           float8,
  rankable     boolean,
  busy         boolean,
  badge        text,
  last_voice   timestamptz,
  busy_line    bigint,
  share_line   float8,
  gem_line     float8,
  constraint entity_rating_pk primary key (subreddit, entity_key)
);
create index entity_rating_lb_idx
  on entity_rating(subreddit, lb desc nulls last);
create index entity_rating_recommenders_idx
  on entity_rating(subreddit, recommenders desc);

create function rating_rows(p_city text) returns setof entity_rating language sql stable as $$
with rated as (
  select subreddit,
         entity_key,
         count(*) filter (where voice = 'pos')                as pos,
         count(*) filter (where voice = 'neg')                as neg,
         count(*) filter (where voice = 'neutral')            as neutral,
         count(*) filter (where voice = 'pos' and level = 2)  as superlative
  from place_voices
  where subreddit = p_city
  group by subreddit, entity_key
),
volume as (
  select subreddit,
         entity_key,
         count(*) filter (where recommends and voice = 'endorse') as endorse,
         count(*) filter (where recommends)                   as recommenders,
         max(created_utc)                                     as last_word
  from place_recommenders
  where subreddit = p_city
  group by subreddit, entity_key
),
counts as (
  select coalesce(r.subreddit, v.subreddit)       as subreddit,
         coalesce(r.entity_key, v.entity_key)     as entity_key,
         coalesce(r.pos, 0)          as pos,
         coalesce(r.neg, 0)          as neg,
         coalesce(r.neutral, 0)      as neutral,
         coalesce(r.superlative, 0)  as superlative,
         coalesce(v.endorse, 0)      as endorse,
         coalesce(v.recommenders, 0) as recommenders,
         v.last_word                 as last_voice
  from rated r
  full join volume v on v.subreddit = r.subreddit and v.entity_key = r.entity_key
),
scored as (
  select c.*,
         c.pos::float8 / nullif(c.pos + c.neg, 0)             as pct_pos,
         wilson_lower(c.pos, c.pos + c.neg, p.z)              as lb,
         c.pos + c.neg >= p.min_rated                         as rankable,
         coalesce(r.is_chain, false) or coalesce(r.closed, false) as off_board
  from counts c
  cross join rating_params p
  left join places r on r.subreddit = p_city and r.name_key = c.entity_key
),
lines as (
  -- percentile_disc, so busy_line is a count some place really has.
  select subreddit,
         percentile_disc(1 - (select busy_pct from rating_params))
           within group (order by recommenders)               as busy_line,
         percentile_cont((select share_pct from rating_params))
           within group (order by lb)                         as share_line
  from scored
  where rankable and not off_board
  group by subreddit
),
gem as (
  select s.subreddit,
         percentile_cont((select gem_pct from rating_params))
           within group (order by s.lb)                       as gem_line
  from scored s
  join lines l on l.subreddit = s.subreddit
  where s.rankable and not s.off_board and s.recommenders < l.busy_line
  group by s.subreddit
)
select s.subreddit,
       s.entity_key,
       s.pos, s.neg, s.neutral, s.endorse, s.superlative,
       s.recommenders, s.pct_pos, s.lb,
       s.rankable,
       -- coalesce: with no rankable place at all the lines are NULL.
       coalesce(s.rankable and s.recommenders >= l.busy_line, false) as busy,
       case when not s.rankable                                then null
            when s.recommenders >= l.busy_line
                 and s.lb >= l.share_line                      then 'consensus'
            when s.recommenders >= l.busy_line                 then 'overhyped_mixed'
            when s.lb >= g.gem_line                            then 'hidden_gem'
       end                                                    as badge,
       s.last_voice,
       l.busy_line, l.share_line, g.gem_line
from scored s
left join lines l on l.subreddit = s.subreddit
left join gem   g on g.subreddit = s.subreddit
$$;


-- The same rating per (place, category), from place_category_voices. Ranked
-- only once min_category_rated people said something non-neutral about that
-- category: the categories are sparser than the overall verdict.
create table entity_category_rating (
  subreddit    text not null,
  entity_key   text not null,
  category     text not null,
  pos          bigint,
  neg          bigint,
  neutral      bigint,
  pct_pos      float8,
  lb           float8,
  rankable     boolean,
  constraint entity_category_rating_pk primary key (subreddit, entity_key, category)
);
create index entity_category_rating_lb_idx
  on entity_category_rating(subreddit, category, lb desc nulls last) where rankable;

create view entity_category_rating_now as
with counts as (
  select subreddit, entity_key, category,
         count(*) filter (where voice = 'pos')     as pos,
         count(*) filter (where voice = 'neg')     as neg,
         count(*) filter (where voice = 'neutral') as neutral
  from place_category_voices
  group by subreddit, entity_key, category
)
select c.subreddit, c.entity_key, c.category, c.pos, c.neg, c.neutral,
       c.pos::float8 / nullif(c.pos + c.neg, 0)  as pct_pos,
       wilson_lower(c.pos, c.pos + c.neg, p.z)   as lb,
       c.pos + c.neg >= p.min_category_rated     as rankable
from counts c
cross join rating_params p;


-- The ratings of one city, from its voices. The lines a badge is cut at are
-- the city's, so one new voice can move any place's badge and every row is
-- worked out.
create function score_ratings(p_city text) returns bigint language plpgsql as $$
declare n bigint;
begin
  drop table if exists pg_temp.fresh;
  create temp table fresh on commit drop as select * from rating_rows(p_city);
  n := serving_merge('entity_rating', 'pg_temp.fresh', p_city, null);
  drop table fresh;
  create temp table fresh on commit drop as select * from entity_category_rating_now where subreddit = p_city;
  n := n + serving_merge('entity_category_rating', 'pg_temp.fresh', p_city, null);
  drop table fresh;
  return n;
end $$;
