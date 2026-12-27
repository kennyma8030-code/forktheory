-- ===========================================================================
-- Scoring v2: ranked the way the subreddit is actually used.
--
-- You search a category, read the last year or two of threads, and shortlist
-- places that many different people mention recently -- then drop any of them
-- with a few standout bad experiences, because one "got sick" outweighs five
-- "great"s. v1 (scoring.sql) is untouched and stays selectable: the API takes
-- ?algo=v1|v2 and reads entity_leaderboard or entity_leaderboard_v2.
--
-- Differences from v1:
--   recency    full weight for a year, fading to nothing at three. v1's 180-day
--              half-life never actually lets a 2019 thread go.
--   volume     distinct PEOPLE in the last two years, not decayed mentions.
--   sentiment  negatives weigh 2x; a bare name in a list (food 0.3 and
--              nothing else) counts as volume but carries no opinion.
--   upvotes    1 + ln(score) as in v1, but a downvoted comment gets half weight.
--   flag       a large share of recent opinion is a strongly bad firsthand
--              experience. A share, not a count: every busy place collects a
--              few, and flagging on a count flagged 36% of them.
--   rank       recent reach x sentiment, halved when flagged.
--
-- Per city, like scoring.sql: every view here carries `subreddit`, a place is
-- (subreddit, entity_key), and the city mean a score is shrunk toward is the
-- place's own city's.
--
-- Reads mention_weights (scoring_mentions.sql) and entity_leaderboard
-- (scoring.sql), so it is built and filled after them (refresh.SQL_FILES).
-- ===========================================================================

create view scoring_v2_params as
select
  365            as full_weight_days,    -- TUNE  mentions this recent count fully
  1095           as zero_weight_days,    -- TUNE  ...fading linearly to 0 here
  730            as recent_days,         -- TUNE  "recent" for people + flags
  180            as trend_days,          -- TUNE  trend = this window vs the one before
  2.0::float8    as neg_weight,          -- TUNE  a negative opinion counts this many times
  3.0::float8    as aspect_pseudo,       -- TUNE  shrinkage toward the city mean
  0.5::float8    as downvoted_weight,    -- TUNE  score <= 0: the sub disagreed
  -0.6::float8   as strong_neg,          -- TUNE  this or worse is a standout negative
  2              as flag_min_people,     -- TUNE  at least this many people with one...
  0.25::float8   as flag_min_share,      -- TUNE  ...making up this share of recent opinion
  0.5::float8    as flag_penalty;        -- TUNE  rank multiplier when flagged


-- ---------------------------------------------------------------------------
-- 1. Per mention: recency, agreement, and one opinion number.
--
--    A view over mention_weights, and cheap as one: its rows are found by that
--    table's indexes, and what it adds is a few sums on the row itself. Stored,
--    every row of it changed with every refresh, because w_recency and
--    age_days move with the clock: 900 MB written and read again each time.
-- ---------------------------------------------------------------------------
create view mention_v2 as
select
  w.mention_id,
  w.comment_id,
  w.subreddit,
  w.entity_key,
  w.thread_id,
  w.created_utc,
  w.score,
  w.is_firsthand,
  w.is_negated,
  -- '[deleted]' is a shared tombstone, not one person; see mention_weights.
  coalesce(nullif(w.author, '[deleted]'), w.comment_id) as person,

  greatest(0.0, least(1.0,
    (p.zero_weight_days - extract(epoch from ((select scoring_now()) - w.created_utc)) / 86400.0)
    / (p.zero_weight_days - p.full_weight_days)))      as w_recency,
  extract(epoch from ((select scoring_now()) - w.created_utc)) / 86400.0 as age_days,

  (1.0 / sqrt(w.in_chain::float8))
  * (case when not w.score_settled then 1.0
          when w.score <= 0        then p.downvoted_weight
          else                          1.0 + ln(w.score::float8) end) as w_agree,

  -- A name dropped in a list with nothing said about it. It is evidence the
  -- place is talked about, not of what anyone thinks of it.
  (not w.is_negated and num_nonnulls(w.food, w.value, w.service, w.atmosphere, w.wait) = 1
     and coalesce(abs(w.food - 0.3) < 1e-9, false))               as bare,

  -- The mention's opinion: the mean of the aspects it scored. An avoid
  -- instruction with no aspect attached is still a clear negative.
  -- Added up in the order the aspects had as JSON: 0.1 + 0.2 - 0.3 is nothing
  -- in one order and a hair below it in another, and below counts double.
  case when num_nonnulls(w.food, w.value, w.service, w.atmosphere, w.wait) = 0
       then case when w.is_negated then p.strong_neg end
       when w.is_negated
       then -(coalesce(abs(w.food), 0) + coalesce(abs(w.wait), 0) + coalesce(abs(w.value), 0)
              + coalesce(abs(w.service), 0) + coalesce(abs(w.atmosphere), 0))
            / num_nonnulls(w.food, w.value, w.service, w.atmosphere, w.wait)
       else (coalesce(w.food, 0) + coalesce(w.wait, 0) + coalesce(w.value, 0)
             + coalesce(w.service, 0) + coalesce(w.atmosphere, 0))
            / num_nonnulls(w.food, w.value, w.service, w.atmosphere, w.wait) end as opinion,
  case when num_nonnulls(w.food, w.value, w.service, w.atmosphere, w.wait) = 0
       then case when w.is_negated then p.strong_neg end
       when w.is_negated
       then -greatest(abs(w.food), abs(w.value), abs(w.service), abs(w.atmosphere), abs(w.wait))
       else least(w.food, w.value, w.service, w.atmosphere, w.wait) end as worst,
  -- As the model gave them, for the aspects below, which would otherwise read
  -- every row of mention_weights a second time to get at them.
  w.food, w.value, w.service, w.atmosphere, w.wait
from mention_weights w
cross join scoring_v2_params p;


-- ---------------------------------------------------------------------------
-- 2. Aspect scores. Same shape as v1's aspect_scores, so a detail page can
--    show either; different weights, and v2's own city means (city_aspects).
-- ---------------------------------------------------------------------------
create view aspect_scores_v2 as
with per_entity as (
  select m.subreddit, m.entity_key, a.aspect,
         sum(m.w_agree * m.w_recency * (case when a.v < 0 then p.neg_weight else 1.0 end) * a.v) as s,
         sum(m.w_agree * m.w_recency * (case when a.v < 0 then p.neg_weight else 1.0 end))       as w,
         count(*) as n_obs
  from mention_v2 m
  cross join scoring_v2_params p
  cross join lateral (values ('food', m.food), ('value', m.value), ('service', m.service),
                             ('atmosphere', m.atmosphere), ('wait', m.wait)) as x(aspect, v)
  cross join lateral (select x.aspect, case when m.is_negated then -abs(x.v) else x.v end as v) a
  where not m.bare and m.w_recency > 0 and a.v is not null
  group by 1, 2, 3
)
select e.subreddit, e.entity_key, e.aspect, e.n_obs,
       e.w as aspect_weight,
       e.s / nullif(e.w, 0) as raw_mean,
       c.city_mean,
       (e.s + p.aspect_pseudo * c.city_mean) / (e.w + p.aspect_pseudo) as aspect_score
from per_entity e
join city_aspects c on c.subreddit = e.subreddit and c.algo = 'v2' and c.aspect = e.aspect
cross join scoring_v2_params p;


-- ---------------------------------------------------------------------------
-- 3. The leaderboard. Every v1 column under the same name (aspects replaced
--    by v2's), so the API reads either table with one column list, plus the
--    v2 columns after them.
-- ---------------------------------------------------------------------------
create table entity_leaderboard_v2 (
  like entity_leaderboard,
  recent_people     bigint,
  recent_reach      numeric,
  opinion_people    bigint,
  strong_neg_people bigint,
  strong_neg_share  float8,
  top_neg_score     int,
  flagged           boolean,
  sentiment         float8,
  trend_pct         int,
  rank_score        float8,
  constraint entity_leaderboard_v2_pk primary key (subreddit, entity_key)
) with (autovacuum_vacuum_scale_factor = 2, autovacuum_analyze_scale_factor = 2);

-- Score one city, after score_board has. One pass over the city's mentions:
-- first one row per (place, person), then one per place.
create function score_board_v2(p_city text) returns bigint language plpgsql as $$
declare
  p scoring_v2_params;
  t timestamptz := scoring_now();
begin
  select * into p from scoring_v2_params;
  drop table if exists pg_temp.facts_v2, pg_temp.fresh;

  create temp table facts_v2 on commit drop as
  with said as (
    select w.entity_key, w.person, w.is_firsthand, w.score, w.agree, w.age, w.recency, w.bare, w.opinion, w.worst,
           w.agree * w.recency as weight,
           w.food, w.value, w.service, w.atmosphere, w.wait
    from (
      -- mention_v2's numbers, in floats: numerics are ten times slower to add up.
      select m.entity_key, m.person, m.is_firsthand, m.score, m.w_agree as agree, m.bare, m.opinion, m.worst,
             x.age,
             greatest(0.0, least(1.0, (p.zero_weight_days - x.age) / (p.zero_weight_days - p.full_weight_days))) as recency,
             case when m.is_negated then -abs(m.food)       else m.food end       as food,
             case when m.is_negated then -abs(m.value)      else m.value end      as value,
             case when m.is_negated then -abs(m.service)    else m.service end    as service,
             case when m.is_negated then -abs(m.atmosphere) else m.atmosphere end as atmosphere,
             case when m.is_negated then -abs(m.wait)       else m.wait end       as wait
      from mention_v2 m
      cross join lateral (select extract(epoch from (t - m.created_utc))::float8 / 86400.0 as age) x
      where m.subreddit = p_city
        and m.created_utc > t - make_interval(days => greatest(p.zero_weight_days, p.recent_days))
      offset 0
    ) w
  ),
  people as (
    -- One row per (place, person): their most recent mention decides how
    -- recent their voice is, and any strong negative of theirs counts once.
    select entity_key, person,
           count(*) filter (where age <= p.recent_days) > 0                  as recent,
           max(recency) filter (where age <= p.recent_days)                  as recency,
           min(age)                                                          as newest_age,
           bool_or(not bare and opinion is not null) filter (where age <= p.recent_days) as has_opinion,
           bool_or(is_firsthand and worst <= p.strong_neg) filter (where age <= p.recent_days) as strong_neg,
           max(score) filter (where age <= p.recent_days and is_firsthand and worst <= p.strong_neg) as neg_score,
           -- How much this person's voice counts, for the flag's share: their
           -- loudest (most upvoted) opinion, and their loudest strong negative.
           max(agree) filter (where age <= p.recent_days and not bare and opinion is not null) as op_w,
           max(agree) filter (where age <= p.recent_days and is_firsthand and worst <= p.strong_neg) as neg_w,
           -- v2 weighs a negative neg_weight times, in the sum and in its weight.
           sum(weight * opinion * case when opinion < 0 then p.neg_weight else 1 end) filter (where not bare) as opinion_s,
           sum(weight * case when opinion < 0 then p.neg_weight else 1 end) filter (where not bare and opinion is not null) as opinion_w,
           sum(weight * food * case when food < 0 then p.neg_weight else 1 end) filter (where not bare)       as food_s,
           sum(weight * case when food < 0 then p.neg_weight else 1 end) filter (where not bare and food is not null and recency > 0) as food_w,
           sum(weight * value * case when value < 0 then p.neg_weight else 1 end) filter (where not bare)     as value_s,
           sum(weight * case when value < 0 then p.neg_weight else 1 end) filter (where not bare and value is not null and recency > 0) as value_w,
           sum(weight * service * case when service < 0 then p.neg_weight else 1 end) filter (where not bare) as service_s,
           sum(weight * case when service < 0 then p.neg_weight else 1 end) filter (where not bare and service is not null and recency > 0) as service_w,
           sum(weight * atmosphere * case when atmosphere < 0 then p.neg_weight else 1 end) filter (where not bare) as atmosphere_s,
           sum(weight * case when atmosphere < 0 then p.neg_weight else 1 end) filter (where not bare and atmosphere is not null and recency > 0) as atmosphere_w,
           sum(weight * wait * case when wait < 0 then p.neg_weight else 1 end) filter (where not bare)       as wait_s,
           sum(weight * case when wait < 0 then p.neg_weight else 1 end) filter (where not bare and wait is not null and recency > 0) as wait_w
    from said
    group by entity_key, person
  )
  select entity_key,
         count(*) filter (where recent)                       as recent_people,
         sum(recency)                                         as recent_reach,
         count(*) filter (where has_opinion)                  as opinion_people,
         count(*) filter (where strong_neg)                   as strong_neg_people,
         max(neg_score)                                       as top_neg_score,
         sum(neg_w) / nullif(sum(op_w), 0)                    as strong_neg_share,
         count(*) filter (where recent and newest_age <= p.trend_days) as trend_now,
         count(*) filter (where recent and newest_age >  p.trend_days
                            and newest_age <= 2 * p.trend_days) as trend_before,
         sum(opinion_s) as opinion_s,       sum(opinion_w) as opinion_w,
         sum(food_s) as food_s,             sum(food_w) as food_w,
         sum(value_s) as value_s,           sum(value_w) as value_w,
         sum(service_s) as service_s,       sum(service_w) as service_w,
         sum(atmosphere_s) as atmosphere_s, sum(atmosphere_w) as atmosphere_w,
         sum(wait_s) as wait_s,             sum(wait_w) as wait_w
  from people
  group by entity_key;

  delete from city_aspects where subreddit = p_city and algo = 'v2';
  insert into city_aspects
  select p_city, 'v2', a.aspect, sum(a.s) / nullif(sum(a.w), 0)
  from facts_v2 f cross join lateral (values ('food', f.food_s, f.food_w), ('value', f.value_s, f.value_w),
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
    from city_aspects where subreddit = p_city and algo = 'v2'
  ),
  -- A city with no opinion at all has no mean, and its places a NULL sentiment.
  city as materialized (select sum(opinion_s) / nullif(sum(opinion_w), 0) as mean from facts_v2),
  scored as (
    select l.entity_key,
           coalesce(f.recent_people, 0)     as recent_people,
           coalesce(f.recent_reach, 0)      as recent_reach,
           coalesce(f.opinion_people, 0)    as opinion_people,
           coalesce(f.strong_neg_people, 0) as strong_neg_people,
           f.top_neg_score,
           coalesce(f.strong_neg_share, 0)  as strong_neg_share,
           f.trend_now, f.trend_before,
           -- Shrunk like the aspects: two raves are not a consensus.
           (coalesce(f.opinion_s, 0) + p.aspect_pseudo * c.mean)
             / (coalesce(f.opinion_w, 0) + p.aspect_pseudo)           as sentiment,
           coalesce(f.strong_neg_people, 0) >= p.flag_min_people
             and coalesce(f.strong_neg_share, 0) >= p.flag_min_share  as flagged,
           (f.food_s       + p.aspect_pseudo * m.food)       / (f.food_w       + p.aspect_pseudo) as food,
           (f.value_s      + p.aspect_pseudo * m.value)      / (f.value_w      + p.aspect_pseudo) as value,
           (f.service_s    + p.aspect_pseudo * m.service)    / (f.service_w    + p.aspect_pseudo) as service,
           (f.atmosphere_s + p.aspect_pseudo * m.atmosphere) / (f.atmosphere_w + p.aspect_pseudo) as atmosphere,
           (f.wait_s       + p.aspect_pseudo * m.wait)       / (f.wait_w       + p.aspect_pseudo) as wait
    from entity_leaderboard l
    left join facts_v2 f on f.entity_key = l.entity_key
    cross join means m
    cross join city c
    where l.subreddit = p_city
  )
  select l.subreddit, l.entity_key, l.raw_mentions, l.decayed_volume, l.volume_share,
         l.distinct_authors, l.firsthand_mentions, l.negated_mentions,
         l.momentum_sigma, l.momentum_window_days, l.momentum_fired,
         l.first_seen, l.last_seen, l.months_active, l.longest_gap_months,
         s.food, s.value, s.service, s.atmosphere, s.wait,
         l.official_name, l.cuisine, l.boroughs, l.is_chain, l.closed, l.location_count,
         s.recent_people, s.recent_reach::numeric as recent_reach, s.opinion_people,
         s.strong_neg_people, s.strong_neg_share, s.top_neg_score, s.flagged,
         s.sentiment,
         -- People in the last trend window against the one before, as a percent.
         -- NULL rather than infinite when nobody spoke in the earlier window.
         case when s.trend_before > 0
              then round(100.0 * (s.trend_now - s.trend_before) / s.trend_before)
         end::int                                              as trend_pct,
         s.recent_reach * (1.0 + s.sentiment) / 2.0
           * (case when s.flagged then p.flag_penalty else 1.0 end) as rank_score
  from scored s
  join entity_leaderboard l on l.subreddit = p_city and l.entity_key = s.entity_key
  order by l.entity_key;
  return serving_merge('entity_leaderboard_v2', 'pg_temp.fresh', p_city, null);
end $$;
