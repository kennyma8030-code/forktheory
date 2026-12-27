"""Every SQL statement the API runs.

Kept apart from the routers so the shape of a query is reviewable next to the
views it reads, and so nothing that builds SQL is mixed in with HTTP handling.

Three rules hold throughout:

  * Values are ALWAYS bound parameters. The only strings interpolated into SQL
    are looked up in a whitelist dict first (ORDER BY cannot take a parameter),
    so nothing a caller types reaches the statement.
  * Anything keyed on an entity reaches its evidence through `entity_alias`.
    l.entity_key is a RESOLVED key; mentions are keyed on what people actually
    typed. Joining them directly silently drops every merged spelling.
  * A place is (subreddit, entity_key): every city collected is scored in the
    same views (scoring.sql), so every function here takes `sub`, the
    subreddit whose board the request is about, right after the connection,
    and every read of a scoring view filters on it. A name alone would
    answer with another city's place of the same name. A mention has no
    subreddit of its own; it is its comment's, which is why PLACE_MENTIONS
    joins comments.

Evidence is read from `live_mentions`, not `mentions`. Two extractions write
into mentions side by side (the old prompts and v6), and live_mentions is the
one the board counts, chosen by extraction_settings (extract_v6_schema.sql).
Reading mentions directly would show both. Joins on a mention id that came
from mention_weights or mention_v2 may use mentions: those ids are already
live ones.
"""

import json
import re
import time

from psycopg2.errors import QueryCanceled, UndefinedColumn, UndefinedTable
from psycopg2.extras import Json

import embedding
import refresh

from . import dishes as dish_groups
from . import placepages
from .models import (ASPECTS, CATEGORY_VOICE_FILTERS, DEFAULT_SORT, OVERALL_BOARDS,
                     RATING_CATEGORIES, SORTS, V2_SORTS, VOICE_FILTERS)
from .rankcache import RankCache
from .db import fetch_value

# The columns the leaderboard exposes. Listed rather than `l.*` so a change to
# the materialized view cannot quietly alter the API's response shape.
BOARD_COLUMNS = """
    l.entity_key, l.raw_mentions, l.decayed_volume, l.volume_share,
    l.distinct_authors, l.firsthand_mentions, l.negated_mentions,
    l.momentum_sigma, l.momentum_window_days, l.momentum_fired,
    l.first_seen, l.last_seen, l.months_active, l.longest_gap_months,
    l.food, l.value, l.service, l.atmosphere, l.wait,
    l.official_name, l.cuisine, l.boroughs, l.is_chain, l.closed,
    l.location_count
"""

# entity_leaderboard_v2 has every column above under the same name, then these.
V2_COLUMNS = """,
    l.recent_people, l.recent_reach, l.opinion_people, l.strong_neg_people,
    l.strong_neg_share, l.top_neg_score, l.flagged, l.sentiment, l.trend_pct,
    l.rank_score
"""

BOARDS = {"v1": "entity_leaderboard", "v2": "entity_leaderboard_v2"}


def like_escape(text):
    """`text` with LIKE's own wildcards escaped, so a search for "100%" or
    "a_b" means those characters and not "anything"."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def like_pattern(text):
    """`text` as an escaped contains-pattern. Every LIKE on caller input goes
    through this or like_escape."""
    return "%" + like_escape(text) + "%"


# The most terms one comment search may hold, and the shortest worth
# matching: a single letter is in every comment.
FIND_TERMS = 8
FIND_MIN = 2
_FIND = re.compile(r'"([^"]*)"|(\S+)')


def find_terms(text):
    """The words and "quoted phrases" a reader typed to find comments by, in
    order, without repeats (case aside): at most FIND_TERMS, each at least
    FIND_MIN characters. A comment matches when it contains every one, as
    typed, anywhere in a word, so "pastr" finds pastrami while it is still
    being typed. frontend/src/lib/find.ts splits the same way, to mark what
    matched."""
    out, seen = [], set()
    for phrase, word in _FIND.findall(text or ""):
        term = " ".join((phrase or word.strip('"')).split())
        if len(term) < FIND_MIN or term.lower() in seen:
            continue
        seen.add(term.lower())
        out.append(term)
        if len(out) == FIND_TERMS:
            break
    return out


def _columns(algo):
    return BOARD_COLUMNS + (V2_COLUMNS if algo == "v2" else "")


# Places mentioned under a topic: in a thread whose title names it, or with it
# among the commenter's descriptors or dishes. mention_weights carries the
# RESOLVED key, so merged spellings count. v2 also needs each person's recency;
# v1 has no notion of it and takes every mention ever made.
TOPIC_TEXT_MATCH = """(t.title ilike %(topic)s
             or m.descriptors::text ilike %(topic)s
             or m.dishes::text ilike %(topic)s)"""

# The live mentions of the places of one city, each with its comment and the
# alias row that says which place it is. A typed name is only a place within
# its subreddit, so the alias is joined on the comment's.
PLACE_MENTIONS = """
        from live_mentions m
        join comments c on c.id = m.comment_id
        join entity_alias al on al.subreddit = c.subreddit and al.entity_key = m.entity_key
"""

TOPIC_HITS = """
    topic_hits as (
      select w.entity_key, v.person, max(v.w_recency) as w
      from mention_weights w
      join mention_v2 v on v.mention_id = w.mention_id
      join threads    t on t.id = w.thread_id
      join mentions   m on m.id = w.mention_id
      where w.subreddit = %(sub)s
        and {text_match}
        and (%(algo)s = 'v1' or v.w_recency > 0)
      group by 1, 2
    ),
    topic as (
      -- A place whose city cuisine label matches is in the topic with all of
      -- its recent reach: a French restaurant named in a steak thread is
      -- still French.
      select l.entity_key,
             coalesce(h.people, 0) as topic_people,
             greatest(coalesce(h.reach, 0),
                      case when l.cuisine ilike %(topic)s
                           then {cuisine_reach} else 0 end) as topic_reach
      from {board} l
      left join (select entity_key, count(*) as people, sum(w) as reach
                 from topic_hits group by 1) h on h.entity_key = l.entity_key
      where l.subreddit = %(sub)s
        and (h.entity_key is not null or l.cuisine ilike %(topic)s)
    )
"""

# Resolution status for a resolved entity: the strongest status among the
# spellings that merged into it. A lateral rather than a column on the
# materialized view, so scoring.sql stays independent of resolve.sql.
RESOLUTION_LATERAL = """
    left join lateral (
      select res.status, res.fuzzy_match, res.fuzzy_score
      from entity_alias al
      join mention_resolution res on res.subreddit = al.subreddit
                                 and res.entity_key = al.entity_key
      where al.subreddit = l.subreddit and al.resolved_key = l.entity_key
      order by case res.status when 'exact'    then 1
                               when 'fuzzy'    then 2
                               when 'unlisted' then 3
                               else                 4 end
      limit 1
    ) res on true
"""


def _board_filters(sub, f):
    """Translate validated query params into (where_sql, params).

    `f` is a LeaderboardQuery; every field has already been range-checked by
    Pydantic, so this only has to decide which predicates apply. The city is
    always one of them.
    """
    where, params = ["l.subreddit = %s"], [sub]

    if f.search:
        # Both the typed key and the city's display name, so searching
        # "delicatessen" finds katzs whether or not anyone typed it that way.
        where.append("(l.entity_key ilike %s or l.official_name ilike %s)")
        params += [like_pattern(f.search)] * 2
    if f.cuisine:
        where.append("l.cuisine = %s")
        params.append(f.cuisine)
    if f.borough:
        where.append("%s = any(l.boroughs)")
        params.append(f.borough)
    if f.status:
        where.append("res.status = %s")
        params.append(f.status)
    if f.hide_chains:
        where.append("coalesce(l.is_chain, false) = false")
    if not f.include_closed:
        where.append("coalesce(l.closed, false) = false")
    if f.rising:
        where.append("coalesce(l.momentum_fired, false)")
    if f.min_mentions is not None:
        where.append("l.raw_mentions >= %s")
        params.append(f.min_mentions)
    if f.min_authors is not None:
        where.append("coalesce(l.distinct_authors, 0) >= %s")
        params.append(f.min_authors)

    for aspect in ASPECTS:
        v = getattr(f, f"min_{aspect}", None)
        if v is not None:
            # Aspect name comes from the module constant, never the caller.
            # NULL is excluded by the comparison itself: an unmeasured aspect
            # must not pass a threshold test by looking average.
            where.append(f"l.{aspect} >= %s")
            params.append(v)

    if f.descriptor:
        # `?` is jsonb key-exists, and rides mentions_desc_idx (schema.sql).
        # Reached through entity_alias because descriptors hang off the typed
        # spelling, not the resolved one.
        where.append(f"""exists (
            select 1 {PLACE_MENTIONS}
            where al.subreddit = l.subreddit and al.resolved_key = l.entity_key
              and jsonb_typeof(m.descriptors) = 'array'
              and m.descriptors ? %s
        )""")
        params.append(f.descriptor)

    return " where " + " and ".join(where), params


def _named(where, params):
    """_board_filters speaks positional %s; the topic CTE needs named
    parameters. Rename in order so both can share one statement."""
    named = {}
    for i, v in enumerate(params):
        where = where.replace("%s", f"%(p{i})s", 1)
        named[f"p{i}"] = v
    return where, named


def leaderboard_page(conn, sub, f, fetch_all, fetch_value):
    """One page of the board, plus the unpaginated total.

    The count runs against the same predicates so a client can page without
    guessing how many rows exist. Both statements read a materialized table of
    a few thousand rows, so two queries is cheaper than one with a window
    function over the whole set.

    `algo` picks the table; everything else is shared. A v2-only sort under
    v1 falls back to v1's default rather than erroring, so a client can flip
    the switch without also having to reset its sort.
    """
    algo = f.algo
    board = BOARDS[algo]
    sort = f.sort or DEFAULT_SORT[algo]
    if algo == "v1" and sort in V2_SORTS:
        sort = DEFAULT_SORT["v1"]
    order = SORTS[sort]

    where, params = _named(*_board_filters(sub, f))
    cte, join, extra = "", "", ""
    if f.topic:
        params.update(topic=like_pattern(f.topic), algo=algo, sub=sub)
        cuisine_reach = "l.recent_reach" if algo == "v2" else "1"
        cte = "with " + TOPIC_HITS.format(board=board, cuisine_reach=cuisine_reach,
                                          text_match=TOPIC_TEXT_MATCH)
        join = "join topic tp on tp.entity_key = l.entity_key"
        if algo == "v2":
            # Within a topic, rank by reach WITHIN it, not overall reach:
            # Peter Luger is loud everywhere and should not top "omakase".
            extra = """, tp.topic_people,
                tp.topic_reach * (1.0 + l.sentiment) / 2.0
                  * (case when l.flagged
                          then (select flag_penalty from scoring_v2_params)
                          else 1.0 end) as topic_rank"""
            if f.sort is None:
                order = "topic_rank desc nulls last"
        else:
            extra = ", tp.topic_people"

    # The count does NOT get the lateral unless the caller filtered on status.
    # count(*) has no LIMIT to stop at, so joining it would resolve the status
    # of every one of the ~8,000 entities to return a single number -- measured
    # at 2.8s per request, against 3ms for the page itself. The page query
    # keeps the lateral because `status` is part of the response, but there it
    # runs for one page of rows, not the whole board.
    count_join = RESOLUTION_LATERAL if f.status else ""
    total = fetch_value(
        conn, f"{cte} select count(*) from {board} l {join} {count_join} {where}",
        params, default=0)

    rows = fetch_all(conn, f"""
        {cte}
        select {_columns(algo)}, res.status, res.fuzzy_match, res.fuzzy_score {extra}
        from {board} l
        {join}
        {RESOLUTION_LATERAL}
        {where}
        order by {order}, l.entity_key
        limit %(limit)s offset %(offset)s
    """, dict(params, limit=f.limit, offset=f.offset))
    return rows, total


def board_row(conn, sub, entity_key, fetch_one, algo="v1"):
    return fetch_one(conn, f"""
        select {_columns(algo)}, res.status, res.fuzzy_match, res.fuzzy_score
        from {BOARDS[algo]} l
        {RESOLUTION_LATERAL}
        where l.subreddit = %s and l.entity_key = %s
    """, (sub, entity_key))


def place_detail(conn, sub, entity_key, fetch_all, fetch_one, fetch_value, algo="v1"):
    """Everything a place's page shows but its workings, in one statement:
    {"summary", "official", "rating", "place_summary", "researched", "dishes",
    "descriptors", "hoods"}, each as the function of its own below gives it.
    None for a place that is not on the board.

    One statement because the page is one place: ten of them were ten round
    trips, each of them a few reads by key. What a database may be without
    (the rating, the summaries, the lookups, the counted lists) is left out of
    the statement when it is not there, as those functions leave it out."""
    for attempt in range(3):
        rated = attempt < 2 and rating_ready(conn, fetch_value)
        try:
            row = fetch_one(conn, _detail_sql(
                algo, rated, summary_ready(conn, fetch_value),
                table_ready(conn, "restaurant_details", fetch_value),
                placepages.ready(conn, fetch_value)), {"sub": sub, "key": entity_key})
            break
        except RATING_MISSING:
            # Something went away since it was looked for: look again. If that
            # does not help, the rating views are an older build's, which
            # looking does not tell, and the page does without them.
            conn.rollback()
            if attempt == 2:
                raise
            forget_rating_ready()
            forget_summary_ready()
            forget_tables_ready()
            placepages.forget_ready()
    if row is None:
        return None
    extra = {k: row.pop(k) for k in ("addresses", "rating", "categories", "place_summary", "researched",
                                     "dishes", "descriptors", "hoods")}
    overall = extra["rating"]
    window = overall.pop("window_days") if overall else None
    counted = extra["dishes"] is not None
    return {
        "summary": row,
        "addresses": extra["addresses"],
        "rating": None if not overall or not (overall["entity_key"] or extra["categories"]) else {
            "overall": overall if overall["entity_key"] else None,
            "categories": extra["categories"] or [], "window_days": window},
        "place_summary": extra["place_summary"],
        "researched": placepages.details(extra["researched"] or []),
        "dishes": dish_groups.top(extra["dishes"], sub, entity_key) if counted
        else top_dishes(conn, sub, entity_key, fetch_all),
        "descriptors": placepages.pairs(extra["descriptors"]) if counted
        else top_descriptors(conn, sub, entity_key, fetch_all),
        "hoods": placepages.pairs(extra["hoods"]) if counted
        else neighborhoods(conn, sub, entity_key, fetch_all),
    }


def _detail_sql(algo, rated, summarized, looked_up, counted):
    rating = f"""
        (select row_to_json(x) from (
           select p.window_days, er.entity_key, {", ".join(f"er.{c}" for c in RATING_COLUMNS)}
           from rating_params p
           left join entity_rating er on er.subreddit = l.subreddit and er.entity_key = l.entity_key) x) as rating,
        (select json_agg(row_to_json(x)) from (
           select category, {", ".join(CATEGORY_RATING_COLUMNS)} from entity_category_rating cr
           where cr.subreddit = l.subreddit and cr.entity_key = l.entity_key) x) as categories
    """ if rated else "null::json as rating, null::json as categories"
    summary = f"""
        (select row_to_json(x) from (
           select {SHOWN_SUMMARY} as text, input_comments as comment_count, written_at
           from place_summaries s
           where s.subreddit = l.subreddit and s.resolved_key = l.entity_key
             and s.summary is not null) x) as place_summary
    """ if summarized else "null::json as place_summary"
    researched = """
        (select json_agg(row_to_json(x)) from (
           select field, value, source_url, checked_at, branch_address from restaurant_details d
           where d.subreddit = l.subreddit and d.entity_key = l.entity_key) x) as researched
    """ if looked_up else "null::json as researched"
    lists = ("pp.dishes, pp.descriptors, pp.hoods" if counted
             else "null::jsonb as dishes, null::jsonb as descriptors, null::jsonb as hoods")
    return f"""
        select {_columns(algo)}, res.status, res.fuzzy_match, res.fuzzy_score,
               (select o.addresses from places o
                where o.subreddit = l.subreddit and o.name_key = l.entity_key) as addresses,
               {rating}, {summary}, {researched}, {lists}
        from {BOARDS[algo]} l
        {RESOLUTION_LATERAL}
        {"left join place_pages pp on pp.subreddit = l.subreddit and pp.entity_key = l.entity_key" if counted else ""}
        where l.subreddit = %(sub)s and l.entity_key = %(key)s
    """


# What a place's own mentions add up to for each aspect, by each board's
# weights: the per_entity step of aspect_scores and of aspect_scores_v2, for
# one place, with how many mentions it was made from.
_ASPECT_SUMS = {
    "v1": """
        select aspect, count(*) as n_obs, sum(w_decayed * val) as s, sum(w_decayed) as w
        from aspect_observations
        where subreddit = %(sub)s and entity_key = %(key)s
        group by aspect""",
    "v2": """
        select aspect, count(*) as n_obs, sum(w * val) as s, sum(w) as w
        from (
          select a.key as aspect, x.val, m.w_agree * m.w_recency * (case when x.val < 0 then p.neg_weight else 1.0 end) as w
          from mention_v2 m
          cross join scoring_v2_params p
          cross join lateral jsonb_each(case when jsonb_typeof(m.aspects) = 'object' then m.aspects else '{}'::jsonb end) a
          cross join lateral (select case when m.is_negated then -abs((a.value #>> '{}')::float8)
                                          else (a.value #>> '{}')::float8 end as val) x
          where m.subreddit = %(sub)s and m.entity_key = %(key)s and not m.bare and m.w_recency > 0
            and a.key in ('food', 'value', 'service', 'atmosphere', 'wait') and jsonb_typeof(a.value) = 'number'
        ) o
        group by aspect""",
}

# How much every weight of the place has faded since the board was built. v1's
# weights all halve every half_life_days, whatever their age, so one ratio
# holds for all of them; v2's are fixed when mention_v2 is refreshed. NULL when
# the place has had a mention counted since that the board has not: then the
# board's scores are not made of these sums.
_BOARD_AGE = {
    "v1": """(select case when count(*) = l.raw_mentions then
                     l.decayed_volume / nullif(sum(w.w_volume * power(2.0,
                       -extract(epoch from (now() - w.created_utc)) / 86400.0 / sp.half_life_days)), 0) end
              from mention_weights w cross join scoring_params sp
              where w.subreddit = l.subreddit and w.entity_key = l.entity_key)""",
    "v2": """(select case when count(*) = l.raw_mentions then 1.0 end from mention_v2 w
              where w.subreddit = l.subreddit and w.entity_key = l.entity_key)""",
}


def aspect_detail(conn, sub, entity_key, fetch_all, algo="v1"):
    """Per-aspect workings: what the mentions said, and what it was shrunk to.

    The city's mean is taken over every mention in the city, which is the
    slowest read there is, and it is already on the board: a place's score is
    (s + k * mean) / (w + k), and s and w are the place's own, so the mean is
    what is left (scoring.sql, section 5). Read that way it is the mean the
    score was made with, not one of a moment later. Where the board does not
    go with the place's sums (a refresh is part way), the city is read after
    all."""
    rows = fetch_all(conn, f"""
        with sums as ({_ASPECT_SUMS[algo]}),
        board as materialized (
          select l.food, l.value, l.service, l.atmosphere, l.wait, p.aspect_pseudo as k,
                 {_BOARD_AGE[algo]} as faded
          from {BOARDS[algo]} l
          cross join {"scoring_v2_params" if algo == "v2" else "scoring_params"} p
          where l.subreddit = %(sub)s and l.entity_key = %(key)s
        ),
        means as (
          select s.*, b.k,
                 ((case s.aspect when 'food' then b.food when 'value' then b.value when 'service' then b.service
                                 when 'atmosphere' then b.atmosphere else b.wait end)
                  * (s.w * b.faded + b.k) - s.s * b.faded) / b.k as city_mean
          from sums s cross join board b
        )
        select aspect, n_obs, w as aspect_weight, s / nullif(w, 0) as raw_mean, city_mean,
               (s + k * city_mean) / (w + k) as aspect_score
        from means
        order by array_position(array['food','value','service','atmosphere','wait'], aspect)
    """, {"sub": sub, "key": entity_key})
    if all(r["city_mean"] is not None for r in rows):
        return rows
    table = "aspect_scores_v2" if algo == "v2" else "aspect_scores"
    return fetch_all(conn, f"""
        select aspect, n_obs, aspect_weight, raw_mean, city_mean, aspect_score
        from {table}
        where subreddit = %s and entity_key = %s
        order by array_position(
            array['food','value','service','atmosphere','wait'], aspect)
    """, (sub, entity_key))


def momentum_windows(conn, sub, entity_key, fetch_all):
    """All four windows, not just the one that fired.

    entity_momentum reports the shortest window clearing the threshold; this
    shows the whole ladder, which is what makes a 'rising' badge auditable.
    """
    return fetch_all(conn, """
        select ma.window_days,
               ma.sigma,
               ma.recent_volume,
               ma.baseline_volume,
               ma.expected,
               ma.sigma >= p.momentum_sigma as fired
        from entity_momentum_all ma
        cross join scoring_params p
        where ma.subreddit = %s and ma.entity_key = %s
        order by ma.window_days
    """, (sub, entity_key))


def spellings(conn, sub, entity_key, fetch_all):
    """Which typed names merged into this entity, and by what method. How
    often each was typed is counted by mention_resolution, as of the refresh
    the board's own count is from."""
    return fetch_all(conn, """
        select a.entity_key, a.method, a.score, coalesce(r.mentions, 0) as mentions
        from entity_alias a
        left join mention_resolution r on r.subreddit = a.subreddit and r.entity_key = a.entity_key
        where a.subreddit = %s and a.resolved_key = %s
        order by mentions desc, a.entity_key
    """, (sub, entity_key))


_tables_ready = {}


def forget_tables_ready():
    _tables_ready.clear()


def table_ready(conn, name, fetch_value):
    """Whether a table that came later than the site exists, kept as long as
    rating_ready keeps its answer: a page asks this of several."""
    now = time.monotonic()
    at, ready = _tables_ready.get(name, (None, False))
    if at is not None and now - at < RATING_READY_TTL[ready]:
        return ready
    ready = bool(fetch_value(conn, "select to_regclass(%s) is not null", (name,), default=False))
    _tables_ready[name] = (now, ready)
    return ready


_summary_ready = {"at": None, "ready": False}


def forget_summary_ready():
    _summary_ready.update(at=None)


def summary_ready(conn, fetch_value):
    """Whether place_summaries exists with its per-city key, cached with the
    rating views' TTLs so a database without it does not run a failing
    statement on every card load. A table from before summaries were keyed by
    subreddit counts as absent: its rows cannot be read for one city, and the
    poller's next boot upgrades it (summary_schema.sql), as it does one
    without summary_v1."""
    now = time.monotonic()
    at, ready = _summary_ready["at"], _summary_ready["ready"]
    if at is not None and now - at < RATING_READY_TTL[ready]:
        return ready
    ready = bool(fetch_value(conn, """
        select count(*) = 2 from pg_attribute
        where attrelid = to_regclass('place_summaries')
          and attname in ('subreddit', 'summary_v1') and not attisdropped
    """, default=False))
    _summary_ready.update(at=now, ready=ready)
    return ready


# What a place's summary reads as on the site: the short one where it has been
# written, the older one everywhere else. Both queries keep `summary is not
# null`, because summarize.py empties that column when a place has lost the
# comments behind it, and the short one was written from the same comments.
SHOWN_SUMMARY = "coalesce(summary_v1, summary)"


def place_summary(conn, sub, entity_key, fetch_one, fetch_value):
    """The AI-written summary of what the sub says about a place, or None.
    A summary is keyed by subreddit and resolved name, so another city's place
    of the same name is never shown here. Only about a hundred busy places
    have one, so None is the normal answer; it is also the answer when
    place_summaries does not exist (an old or local database). comment_count
    is input_comments, the comments the model was actually sent. The table's
    bookkeeping columns are left unread on purpose."""
    if not summary_ready(conn, fetch_value):
        return None
    try:
        return fetch_one(conn, f"""
            select {SHOWN_SUMMARY} as text, input_comments as comment_count, written_at
            from place_summaries
            where subreddit = %s and resolved_key = %s and summary is not null
        """, (sub, entity_key))
    except (UndefinedTable, UndefinedColumn):
        # Dropped since the check: roll back so the connection stays usable.
        conn.rollback()
        forget_summary_ready()
        return None


def summaries_for(conn, sub, keys, fetch_all, fetch_value):
    """{entity_key: summary text} for the places of `sub` among `keys` that
    have one: what a list row's brief is cut from (app/brief.py). Empty when
    place_summaries does not exist, as place_summary is None."""
    if not keys or not summary_ready(conn, fetch_value):
        return {}
    try:
        rows = fetch_all(conn, f"""
            select resolved_key, {SHOWN_SUMMARY} as summary from place_summaries
            where subreddit = %s and resolved_key = any(%s) and summary is not null
        """, (sub, list(keys)))
    except (UndefinedTable, UndefinedColumn):
        conn.rollback()
        forget_summary_ready()
        return {}
    return {r["resolved_key"]: r["summary"] for r in rows}


def similar_places(conn, sub, entity_key, fetch_all, fetch_value):
    """The places similar.py matched to this one, best first, each with its
    reasons. Empty for a place too little is said of, and where the table is
    absent (an old or local database, or one similar.py never ran on).

    Joined to the board because the stored names are the ones of the day it
    ran: a match merged into another place since has no page to open.

    Each comes with `pct`, the percent positive a pin shows (pin_percents),
    null without the rating. None, not empty, when the place asked about is
    not on the board."""
    def read(matched, rated):
        if not matched:
            return [{"entity_key": None}] if entity_exists(conn, sub, entity_key, fetch_value) else []
        return fetch_all(conn, f"""
            select s.*
            from entity_leaderboard here
            left join lateral (
              select s.rank, s.match_key as entity_key, s.reasons, l.official_name, l.cuisine, l.boroughs,
                     {"er.pct_pos" if rated else "null::float8"} as pct
              from similar_places s
              join entity_leaderboard l on l.subreddit = s.subreddit and l.entity_key = s.match_key
              {"""left join entity_rating er on er.subreddit = s.subreddit and er.entity_key = s.match_key
                                              and er.rankable""" if rated else ""}
              where s.subreddit = here.subreddit and s.entity_key = here.entity_key
                and not coalesce(l.closed, false)
            ) s on true
            where here.subreddit = %s and here.entity_key = %s
            order by s.rank
        """, (sub, entity_key))
    try:
        rows = read(table_ready(conn, "similar_places", fetch_value), rating_ready(conn, fetch_value))
    except RATING_MISSING:
        # One of the two went away since it was looked for.
        conn.rollback()
        forget_rating_ready()
        forget_tables_ready()
        rows = read(table_ready(conn, "similar_places", fetch_value), False)
    if not rows:
        return None
    return [dict(r, pct=None if r["pct"] is None else round(float(r["pct"]) * 100))
            for r in rows if r["entity_key"] is not None]


def similar_evidence(conn, sub, entity_key, match_key, fetch_all, fetch_value):
    """{'here': [...], 'there': [...]}, the comments behind one match's reasons
    in the reasons' order; None when the two are not matched. A comment
    deleted since is left out: there is nothing of it left to read."""
    try:
        reasons = fetch_value(conn, """
            select reasons from similar_places
            where subreddit = %s and entity_key = %s and match_key = %s
        """, (sub, entity_key, match_key))
    except UndefinedTable:
        conn.rollback()
        return None
    if reasons is None:
        return None
    out = {}
    for side, place in (("here", entity_key), ("there", match_key)):
        ids = list(dict.fromkeys(r[f"{side}_comment"] for r in reasons))
        # One row a comment: it can name a place twice, under two spellings.
        out[side] = fetch_all(conn, f"""
            select * from (
                select distinct on (c.id) {_mention_select(conn, "recent", False, fetch_value)}
                {PLACE_MENTIONS}
                join threads t on t.id = c.thread_id
                where al.subreddit = %s and al.resolved_key = %s and c.id = any(%s)
                  and not c.was_deleted_later
                order by c.id, m.id
            ) found
            order by array_position(%s, found.comment_id)
        """, (sub, place, ids, ids))
    return out


def researched_details(conn, sub, entity_key, fetch_all, fetch_value):
    """{field: row} of what was looked up on the place's own site
    (load_details.py). Empty for the many places nobody looked up, and where
    the table is absent.

    Read under the board's own name for the place and never through
    entity_alias: a merge can fold one location into a chain, whose page would
    then give that location's phone as the chain's (SPEC.md, "Researched
    details")."""
    if not table_ready(conn, "restaurant_details", fetch_value):
        return {}
    return placepages.details(fetch_all(conn, """
        select field, value, source_url, checked_at, branch_address
        from restaurant_details
        where subreddit = %s and entity_key = %s
    """, (sub, entity_key)))


def price_tiers(conn, sub, keys, fetch_all, fetch_value):
    """{entity_key: "$" to "$$$$"} for the places among `keys` whose price was
    looked up: the mark a list's card shows. Read under the board's own name,
    for the reason researched_details gives."""
    if not keys or not fetch_value(conn, "select to_regclass('restaurant_details') is not null", default=False):
        return {}
    rows = fetch_all(conn, """
        select entity_key, value from restaurant_details
        where subreddit = %s and field = 'price_tier' and entity_key = any(%s)
    """, (sub, list(keys)))
    return {r["entity_key"]: r["value"] for r in rows}


def priced(conn, sub, tier, fetch_all, fetch_value):
    """The keys of the places whose price was looked up and is `tier`."""
    if not fetch_value(conn, "select to_regclass('restaurant_details') is not null", default=False):
        return frozenset()
    return frozenset(r["entity_key"] for r in fetch_all(conn, """
        select entity_key from restaurant_details
        where subreddit = %s and field = 'price_tier' and value = %s
    """, (sub, tier)))


def opening_weeks(conn, sub, fetch_all, fetch_value):
    """{entity_key: its week of hours} for the places whose hours were looked
    up, as load_details.py checked them."""
    if not fetch_value(conn, "select to_regclass('restaurant_details') is not null", default=False):
        return {}
    return {r["entity_key"]: json.loads(r["value"]) for r in fetch_all(conn, """
        select entity_key, value from restaurant_details
        where subreddit = %s and field = 'hours'
    """, (sub,))}


def city_clock(conn, zone, fetch_one):
    """The day (0 is Monday) and the time ("HH:MM") it is in `zone`."""
    return fetch_one(conn, """
        select extract(isodow from t)::int - 1 as day, to_char(t, 'HH24:MI') as at
        from (select now() at time zone %s as t) here
    """, (zone,))


# What people say they go to a place for, read from the tags of their
# comments: words of their own, so each is a pattern of the ways it is put.
# serving_lists.sql has the same two, to say it of every place ahead of time.
GOODS = {
    "drinks": r"cocktail|wine bar|natural wine|\mbeers?\M|happy hour|speakeasy|day drinking"
              r"|^((cheap|good|great|quick|after|pre|post)[ -]?(\w+ )?)?drinks?$",
    "date": r"\mdate[ -](night|spot|place)|^(first |good |great )?date$|romantic"
            r"|anniversary|special occasion|celebrat|birthday",
}
# One person's word is one person's evening.
GOOD_PEOPLE = 2                                              # TUNE


def good_for(conn, sub, fetch_all):
    """{good: the keys of the places that enough people tagged so}, for every
    one of GOODS in one pass over the city's mentions. The same mentions the
    rating counts, without the ones that speak against the place."""
    found = {good: set() for good in GOODS}
    names = list(GOODS)
    values = ", ".join(["(%s, x.tag ~* %s)"] * len(names))
    for r in fetch_all(conn, f"""
        select r.entity_key, g.good
        from rating_mentions r
        join mentions m on m.id = r.mention_id
        cross join lateral jsonb_array_elements_text(
          case when jsonb_typeof(m.tags) = 'array' then m.tags else '[]'::jsonb end) x(tag)
        cross join lateral (values {values}) g(good, said)
        where r.subreddit = %s and g.said and r.voice is distinct from 'neg'
        group by 1, 2
        having count(distinct r.person) >= %s
    """, (*(v for n in names for v in (n, GOODS[n])), sub, GOOD_PEOPLE)):
        found[r["good"]].add(r["entity_key"])
    return {good: frozenset(keys) for good, keys in found.items()}


def official_record(conn, sub, entity_key, fetch_one):
    """The city's own record of the place, from its city's list (`places`,
    scoring.sql). `boroughs` is the list's areas, under the name the board
    reads them by."""
    return fetch_one(conn, """
        select name, name_key, cuisine, areas as boroughs, location_count,
               addresses, is_chain, closed, last_seen
        from places
        where subreddit = %s and name_key = %s
    """, (sub, entity_key))


def _jsonb_top(conn, sub, entity_key, column, fetch_all, limit=15):
    """Top values from a jsonb array column on mentions.

    column is a module-level literal, never caller input. The array-type guard
    matters: a model that emitted a bare string instead of a list would
    otherwise abort the whole query.
    """
    return fetch_all(conn, f"""
        select v as name, count(*) as n
        {PLACE_MENTIONS}
        cross join lateral jsonb_array_elements_text(m.{column}) v
        where al.subreddit = %s and al.resolved_key = %s
          and jsonb_typeof(m.{column}) = 'array'
        group by 1
        order by 2 desc, 1
        limit %s
    """, (sub, entity_key, limit))


def top_dishes(conn, sub, entity_key, fetch_all, limit=15):
    """Dishes by distinct mentions, with names that are one dish merged and
    filler dropped (dishes.py). Grouped in Python because the merge is a
    lookup, and a place has at most a few hundred mentions with dishes.

    The names come together in the place's own row where that is built
    (app/placepages.py), and from its mentions otherwise."""
    if placepages.ready(conn, fetch_value):
        found = placepages.dish_lists(conn, sub, entity_key, fetch_value)
        if found is not None:
            return dish_groups.top(found, sub, entity_key, limit)
    rows = fetch_all(conn, f"""
        select m.dishes
        {PLACE_MENTIONS}
        where al.subreddit = %s and al.resolved_key = %s
          and jsonb_typeof(m.dishes) = 'array'
    """, (sub, entity_key))
    return dish_groups.top([r["dishes"] for r in rows], sub, entity_key, limit)


def top_descriptors(conn, sub, entity_key, fetch_all):
    if placepages.ready(conn, fetch_value):
        found = placepages.counted(conn, sub, entity_key, "descriptors", fetch_value)
        if found is not None:
            return found
    return _jsonb_top(conn, sub, entity_key, "descriptors", fetch_all)


def neighborhoods(conn, sub, entity_key, fetch_all):
    if placepages.ready(conn, fetch_value):
        found = placepages.counted(conn, sub, entity_key, "hoods", fetch_value)
        if found is not None:
            return found
    return fetch_all(conn, f"""
        select m.neighborhood_hint as name, count(*) as n
        {PLACE_MENTIONS}
        where al.subreddit = %s and al.resolved_key = %s
          and m.neighborhood_hint is not null
        group by 1
        order by 2 desc, 1
        limit 10
    """, (sub, entity_key))


def permalink_sql(alias):
    """The permalink of `alias`'s row, or NULL once it was deleted from Reddit.

    SPEC.md makes click-through non-negotiable, and the other half of that
    promise is never linking something that 404s. Written once, here, so no
    query can return a link without the rule.
    """
    return f"case when {alias}.was_deleted_later then null else {alias}.permalink end"


# What every mention-returning query selects, in the shape models.Mention
# reads. Needs `m` (mentions), `c` (comments) and `t` (threads) in scope.
#
# The jsonb columns are typed here rather than trusted: two legacy rows store
# descriptors as a bare string, and each of those turned a whole restaurant's
# comment list into a 500. A value of the wrong shape reads as absent.
MENTION_COLUMNS = f"""
    m.id as mention_id, m.comment_id, m.restaurant_raw,
    m.entity_key as typed_key,
    case when jsonb_typeof(m.aspects) = 'object' then m.aspects end as aspects,
    case when jsonb_typeof(m.dishes) = 'array' then m.dishes end as dishes,
    case when jsonb_typeof(m.descriptors) = 'array' then m.descriptors end as descriptors,
    m.expensiveness, m.is_firsthand, m.is_negated,
    m.neighborhood_hint,
    c.author, c.score, c.controversiality, c.created_utc, c.body,
    {permalink_sql("c")} as permalink,
    c.was_deleted_later,
    t.id as thread_id, t.title as thread_title
"""


MENTION_SORTS = {
    "recent": "c.created_utc desc",
    "oldest": "c.created_utc asc",
    "score":  "c.score desc nulls last",
}

# The extraction's own levels, for the dev view's sorts: the name a caller
# asks for and the mentions column it reads. Each is -2..2 (price_level on
# its own scale, very cheap to very expensive), null where the comment said
# nothing.
LEVEL_SORTS = {
    "overall": "overall_level", "taste": "taste_level", "value": "value_level",
    "service": "service_level", "atmosphere": "atmosphere_level", "wait": "wait_level",
    "price": "price_level",
}

# One mention row as the v6 extractor filled it, under the schema's own
# names where the column was renamed (location is neighborhood_hint). Null
# for a row an older prompt wrote, which has none of this. Needs `m` in
# scope and the v6 columns in the database (v6_ready).
EXTRACTION_COLUMN = """
    case when m.schema_version = 6 then jsonb_build_object(
        'kind', m.kind, 'named_in', m.named_in, 'location', m.neighborhood_hint,
        'experience', m.experience, 'opinion', m.opinion,
        'overall_level', m.overall_level, 'taste_level', m.taste_level,
        'value_level', m.value_level, 'service_level', m.service_level,
        'atmosphere_level', m.atmosphere_level, 'wait_level', m.wait_level,
        'avoid', m.avoid, 'dish_opinions', m.dish_opinions, 'notes', m.notes,
        'tags', m.tags, 'price_level', m.price_level, 'timeframe', m.timeframe,
        'trend', m.trend, 'status', m.status, 'is_chain', m.is_chain) end as extraction
"""


class NoExtraction(Exception):
    """A sort or a column of the v6 extraction was asked of a database that
    has no v6 extraction storage."""


class NotOnBoard(Exception):
    """The comments of a place were asked for and the board has no such place."""


def _require_on_board(conn, sub, entity_key, fetch_value):
    """For the reads of a place's comments from the live tables. The lists
    (placepages) need no such look: a place that has them is on the board."""
    if not entity_exists(conn, sub, entity_key, fetch_value):
        raise NotOnBoard()


def mention_order(sort, order="desc"):
    """The ORDER BY for a list of mentions. A level sort puts the comments
    that said nothing about it last in either direction, since they have no
    place on the scale, and breaks ties by upvotes so equal levels (there are
    only five) come in a useful order. `order` means nothing to the others,
    which name their own direction."""
    if sort in LEVEL_SORTS:
        direction = "asc" if order == "asc" else "desc"
        return f"m.{LEVEL_SORTS[sort]} {direction} nulls last, c.score desc nulls last"
    return MENTION_SORTS[sort]


def _mention_select(conn, sort, extraction, fetch_value):
    """The columns a mention list selects: `said`, whether the comment is for
    or against the place (SAID_SQL), and the extraction when asked for.
    Raises NoExtraction when the request needs the v6 columns and this
    database lacks them: the statement would fail on them, and a level sort
    quietly answered in another order would mislead whoever is debugging.
    `said` reads them too but is only shown beside a comment, so without them
    it is null and the list still comes."""
    ready = v6_ready(conn, fetch_value)
    if (extraction or sort in LEVEL_SORTS) and not ready:
        raise NoExtraction()
    said = SAID_SQL if ready else "null::text"
    return f"{MENTION_COLUMNS}, {said} as said" + ("," + EXTRACTION_COLUMN if extraction else "")


def _find_filters(text):
    """A reader's search of one place's comments, as (conditions, params):
    every term must be in the text of the comment `c`. No index is needed:
    the scan is one place's comments, a few thousand at the most (Katz's),
    which Postgres reads in milliseconds."""
    terms = find_terms(text)
    return ["c.body ilike %s"] * len(terms), [like_pattern(t) for t in terms]


def mentions_page(conn, sub, entity_key, q, fetch_all, fetch_value):
    """The evidence behind a score. With q.extraction each row carries what
    the extractor filled in for it (EXTRACTION_COLUMN).

    permalink is returned as NULL when the comment is gone from Reddit rather
    than left for the client to suppress. SPEC.md calls click-through
    non-negotiable, and the other half of that promise is never linking
    something that 404s -- which is only kept if the API keeps it.

    From the place's own lists where they are built (app/placepages.py), and
    from the raw tables where they are not.
    """
    select = _mention_select(conn, q.sort, q.extraction, fetch_value)
    if placepages.ready(conn, fetch_value):
        found = placepages.mentions(conn, sub, entity_key, q, [like_pattern(t) for t in find_terms(q.q)],
                                    LEVEL_SORTS, select, fetch_all)
        if found is not None:
            return found

    _require_on_board(conn, sub, entity_key, fetch_value)
    where = ["al.subreddit = %s", "al.resolved_key = %s"]
    params = [sub, entity_key]

    if q.negated is not None:
        where.append("m.is_negated = %s")
        params.append(q.negated)
    if q.firsthand is not None:
        where.append("m.is_firsthand = %s")
        params.append(q.firsthand)
    if q.aspect:
        # Aspect is whitelisted by the route's Literal, and still bound rather
        # than interpolated. 'number' excludes JSON null, so "mentioned the
        # wait" and "wait was mixed" stay distinguishable.
        where.append("jsonb_typeof(m.aspects -> %s) = 'number'")
        params.append(q.aspect)
    if not q.include_deleted:
        where.append("c.was_deleted_later = false")
    found, terms = _find_filters(q.q)
    where += found
    params += terms

    base = f"""
        {PLACE_MENTIONS}
        join threads  t on t.id = c.thread_id
        where {" and ".join(where)}
    """

    total = fetch_value(conn, f"select count(*) {base}", params, default=0)
    rows = fetch_all(conn, f"""
        select {select}
        {base}
        order by {mention_order(q.sort, q.order)}, m.id
        limit %s offset %s
    """, params + [q.limit, q.offset])
    return rows, total


def feed_items(conn, sub, q, places_only, before, after, limit, fetch_all):
    """One subreddit's posts and comments together, newest first, optionally only those
    containing `q`. Comments carry the places they mention, in the order they
    mention them; posts carry none (extraction reads comments only), so
    `places_only` leaves posts out.

    `before` / `after` are (created_utc, id) pairs: id breaks ties between
    items posted in the same second (t1_ comments and t3_ posts never collide).
    `after` returns the `limit` items immediately after the cursor, not the
    newest `limit`: a reader catching up must not skip what came in between.
    They still come back newest first, so a full page means "ask again".
    A text search has no index; it walks comments_created_idx backwards, which
    is ~0.1s for a common word and ~1s for one that is in nothing. Posts are
    few enough (~43k) to scan.
    """
    # The feed is one city's, and the tables hold every city. Filtered first,
    # where comments_sub_created_idx can walk one city's comments in order.
    c_where = ["c.subreddit = %(sub)s", "c.body not in ('[deleted]', '[removed]')"]
    t_where = ["t.subreddit = %(sub)s"]
    params = {"limit": limit, "sub": sub}
    if q:
        c_where.append("c.body ilike %(q)s")
        t_where.append("(t.title ilike %(q)s or t.selftext ilike %(q)s)")
        params["q"] = like_pattern(q)
    if places_only:
        c_where.append("exists (select 1 from live_mentions m where m.comment_id = c.id)")
    for cursor, op, name in ((before, "<", "b"), (after, ">", "a")):
        if cursor:
            c_where.append(f"(c.created_utc, c.id) {op} (%({name}_at)s, %({name}_id)s)")
            t_where.append(f"(t.created_utc, t.id) {op} (%({name}_at)s, %({name}_id)s)")
            params[f"{name}_at"], params[f"{name}_id"] = cursor
    # Walk away from the cursor: `before` down from it, `after` up from it.
    d = "asc" if after else "desc"
    posts = "" if places_only else f"""
          union all
          (select 'post', t.id, t.id, t.author, t.score, t.created_utc,
                  case when t.selftext in ('[deleted]', '[removed]') then '' else coalesce(t.selftext, '') end,
                  '/r/' || t.subreddit || '/comments/' || substr(t.id, 4) || '/', t.was_deleted_later
           from threads t
           where {" and ".join(t_where)}
           order by t.created_utc {d}, t.id {d}
           limit %(limit)s)"""
    return fetch_all(conn, f"""
        with page as (
          select * from (
            (select 'comment' as kind, c.id, c.thread_id, c.author, c.score, c.created_utc,
                    c.body, c.permalink, c.was_deleted_later
             from comments c
             where {" and ".join(c_where)}
             order by c.created_utc {d}, c.id {d}
             limit %(limit)s){posts}
          ) u
          order by created_utc {d}, id {d}
          limit %(limit)s
        )
        select p.kind, p.id, p.author, p.score, p.created_utc, p.body,
               {permalink_sql("p")} as permalink,
               p.was_deleted_later, t.title,
               case when p.kind = 'post' then
                 greatest(t.num_comments, (select count(*) from comments x where x.thread_id = t.id))
               end as num_comments,
               coalesce(pl.places, '[]'::json) as places
        from page p
        join threads t on t.id = p.thread_id
        left join lateral (
          select json_agg(json_build_object('key', x.key, 'official_name', x.official_name)
                          order by x.first) as places
          from (
            select al.resolved_key as key, min(m.id) as first, max(l.official_name) as official_name
            from live_mentions m
            join entity_alias al on al.subreddit = %(sub)s and al.entity_key = m.entity_key
            join entity_leaderboard l on l.subreddit = al.subreddit
                                     and l.entity_key = al.resolved_key
            where m.comment_id = p.id
            group by al.resolved_key
          ) x
        ) pl on true
        order by p.created_utc desc, p.id desc
    """, params)


def standout_negatives(conn, sub, entity_key, limit, fetch_all):
    """The comments behind a v2 flag: recent, firsthand, strongly negative,
    harshest and most upvoted first. Same shape as mentions_page so the UI renders both alike."""
    if placepages.ready(conn, fetch_value):
        found = placepages.standout_negatives(conn, sub, entity_key, limit, MENTION_COLUMNS, fetch_all)
        if found is not None:
            return found
    _require_on_board(conn, sub, entity_key, fetch_value)
    return fetch_all(conn, f"""
        select {MENTION_COLUMNS}
        from mention_v2 v
        join mentions m on m.id = v.mention_id
        join comments c on c.id = v.comment_id
        join threads  t on t.id = v.thread_id
        cross join scoring_v2_params p
        where v.subreddit = %s and v.entity_key = %s
          and v.age_days <= p.recent_days
          and v.is_firsthand
          and v.worst <= p.strong_neg
        -- Harshest and most agreed-with first: worst is <= -0.6 here, so the
        -- product is most negative for a severe complaint the sub upvoted.
        order by v.worst * v.w_agree asc, c.created_utc desc
        limit %s
    """, (sub, entity_key, limit))


def search(conn, sub, q, limit, fetch_all):
    """Typeahead. Deliberately does not touch the scoring views.

    Prefix match first, then trigram similarity, so typing "katz" ranks katzs
    above an incidental substring match elsewhere.
    """
    return fetch_all(conn, """
        select l.entity_key, coalesce(l.official_name, l.entity_key) as display_name,
               l.raw_mentions, l.cuisine
        from entity_leaderboard l
        where l.subreddit = %s
          and (l.entity_key ilike %s or l.official_name ilike %s)
        order by (l.entity_key ilike %s) desc,
                 similarity(l.entity_key, %s) desc,
                 l.raw_mentions desc nulls last
        limit %s
    """, (sub, like_pattern(q), like_pattern(q), like_escape(q) + "%", q, limit))


def facets_version(conn, fetch_value):
    """A cheap fingerprint of what facets() and the ledger's rankings read,
    so a result can be kept until a refresh changes it.

    The newest mention the scoring layer has weighed moves on every refresh
    that brought in new evidence, and is an index lookup (mention_weights_pk)
    rather than the full scan of mentions that the descriptor counts cost.
    One number for every city: a refresh rebuilds them all together.
    """
    return fetch_value(conn, "select max(mention_id) from mention_weights")


def place_facets(conn, sub, fetch_all):
    """The filters that are counted over the city's places, and so cost
    milliseconds: facets() adds the two counted over its mentions."""
    cuisines = fetch_all(conn, """
        select cuisine as name, count(*) as n
        from entity_leaderboard
        where subreddit = %s and cuisine is not null
        group by 1 order by 2 desc, 1 limit 40
    """, (sub,))
    # The parts of the city its places are in: the five boroughs in New York,
    # and as many as 80 cities and districts elsewhere, so the most common.
    boroughs = fetch_all(conn, """
        select b as name, count(*) as n
        from entity_leaderboard l, unnest(l.boroughs) b
        where l.subreddit = %s
        group by 1 order by 2 desc, 1 limit 40
    """, (sub,))
    return {"cuisines": cuisines, "boroughs": boroughs}


def facets(conn, sub, fetch_all):
    statuses = fetch_all(conn, """
        select status as name, count(*) as n
        from mention_resolution
        where subreddit = %s
        group by 1 order by 2 desc, 1
    """, (sub,))
    # The vocabulary is open by design (the prompt says so), so this reports
    # what the model actually produced rather than a fixed list. A full scan of
    # the city's mentions, so the router keeps the result until facets_version
    # moves.
    descriptors = fetch_all(conn, """
        select v as name, count(*) as n
        from mention_weights w
        join mentions m on m.id = w.mention_id
        cross join lateral jsonb_array_elements_text(m.descriptors) v
        where w.subreddit = %s
          and jsonb_typeof(m.descriptors) = 'array' and v is not null
        group by 1 having count(*) >= 3
        order by 2 desc, 1 limit 60
    """, (sub,))
    return {**place_facets(conn, sub, fetch_all),
            "statuses": statuses, "descriptors": descriptors}


def stats(conn, sub, fetch_one):
    """Corpus counts for one city; the other cities collected beside it are
    not what these numbers describe. Mentions and models are read live, not
    from the scoring layer, so a switch of extraction shows at once; a
    mention's city is its comment's."""
    return fetch_one(conn, """
        select (select count(*) from live_mentions m
                  join comments c on c.id = m.comment_id
                 where c.subreddit = %(sub)s)                         as mentions,
               (select count(distinct resolved_key) from entity_alias
                 where subreddit = %(sub)s)                           as entities,
               (select count(*) from comments
                 where subreddit = %(sub)s)                           as comments,
               -- Each extraction keeps its own cursor (extract_v6_schema.sql),
               -- so "extracted" follows the one the board is reading.
               (select case (select read_version from extraction_settings)
                         when 'v6' then
                           (select count(*) from extraction_state s
                              join comments c on c.id = s.item_id
                             where s.version = 'v6' and s.extracted_at is not null
                               and c.subreddit = %(sub)s)
                         else
                           (select count(*) from comments
                             where subreddit = %(sub)s
                               and extracted_at is not null)
                       end)                                           as extracted,
               (select count(*) from threads
                 where subreddit = %(sub)s)                           as threads,
               (select string_agg(distinct m.model_version, ', ')
                  from live_mentions m
                  join comments c on c.id = m.comment_id
                 where c.subreddit = %(sub)s)                         as models,
               (select max(created_utc) from comments
                 where subreddit = %(sub)s)                           as newest_comment
    """, {"sub": sub})


def view_health(conn, fetch_all):
    """Which materialized views exist and hold data.

    A view that has never been populated is the difference between an empty
    leaderboard and a broken one, and the API should be able to say which.
    The list is refresh.VIEWS, the one refresh.py rebuilds, so a view added
    there is reported here without anyone remembering to; a missing one
    reads as False rather than vanishing from the answer.
    """
    names = [name for name, _ in refresh.VIEWS]
    rows = fetch_all(conn, """
        select matviewname as name, ispopulated
        from pg_matviews
        where schemaname = current_schema() and matviewname = any(%s)
    """, (names,))
    populated = {r["name"]: bool(r["ispopulated"]) for r in rows}
    return {name: populated.get(name, False) for name in names}


def unresolved(conn, sub, limit, offset, fetch_all, fetch_value):
    """The identity correction queue, worst-first.

    Ordered by mention count because a wrong merge on a place with 200
    mentions costs 200 rows of evidence and one on one with 3 costs 3. Fuzzy
    matches are included: they are the ones a threshold guessed at, which is
    exactly what a person is needed to confirm.
    """
    base = """
        from mention_resolution res
        left join alias_overrides o on o.subreddit = res.subreddit
                                   and o.entity_key = res.entity_key
        where res.subreddit = %s
          and o.entity_key is null
          and res.status in ('unverified', 'unlisted', 'fuzzy')
    """
    total = fetch_value(conn, f"select count(*) {base}", (sub,), default=0)
    rows = fetch_all(conn, f"""
        select res.entity_key, res.mentions, res.distinct_authors, res.threads,
               res.status, res.fuzzy_match, res.fuzzy_score
        {base}
        order by res.mentions desc, res.entity_key
        limit %s offset %s
    """, (sub, limit, offset))
    return rows, total


def upsert_alias(conn, sub, entity_key, resolved_key, note, fetch_one):
    return fetch_one(conn, """
        insert into alias_overrides (subreddit, entity_key, resolved_key, note)
        values (%s, %s, %s, %s)
        on conflict (subreddit, entity_key) do update
          set resolved_key = excluded.resolved_key,
              note         = excluded.note,
              created_at   = now()
        returning subreddit, entity_key, resolved_key, note, created_at
    """, (sub, entity_key, resolved_key, note))


def delete_alias(conn, sub, entity_key, fetch_value):
    return fetch_value(conn, """
        delete from alias_overrides where subreddit = %s and entity_key = %s
        returning entity_key
    """, (sub, entity_key))


def list_aliases(conn, sub, limit, offset, fetch_all, fetch_value):
    total = fetch_value(conn, "select count(*) from alias_overrides where subreddit = %s",
                        (sub,), default=0)
    rows = fetch_all(conn, """
        select subreddit, entity_key, resolved_key, note, created_at
        from alias_overrides
        where subreddit = %s
        order by created_at desc
        limit %s offset %s
    """, (sub, limit, offset))
    return rows, total


def entity_exists(conn, sub, entity_key, fetch_value):
    return fetch_value(conn,
                       "select 1 from entity_leaderboard where subreddit = %s and entity_key = %s",
                       (sub, entity_key)) is not None


def cities(conn, fetch_all):
    """The subreddits that have a board, with how many places each holds."""
    return fetch_all(conn, """
        select subreddit, count(*) as places
        from entity_leaderboard
        group by subreddit
    """)


def city_averages(conn, fetch_all):
    """Each city's mean share of positive voices, overall and per category,
    over the places with enough voices to be rated: what a page colours a
    percentage against. Empty while the rating's views are missing, so the
    list of cities still answers."""
    try:
        return fetch_all(conn, """
            select subreddit, 'overall' as category, avg(pct_pos) as mean
            from entity_rating where rankable and pct_pos is not null
            group by subreddit
            union all
            select subreddit, category, avg(pct_pos) as mean
            from entity_category_rating where rankable and pct_pos is not null
            group by subreddit, category
        """)
    except RATING_MISSING:
        conn.rollback()
        return []


def pin_percents(conn, sub, keys, fetch_all, category=None):
    """{entity_key: percent positive, 0 to 100} for the places of `sub`
    among `keys` with enough voices to show a percentage: what the map
    scores a pin by. Of the place as a whole, or of one `category`, so that
    a pin on Best value says the number its row does. `keys` None is every such place of the city, about a
    thousand. Empty while the rating's views are missing, so the pins still
    come, uncoloured."""
    if keys is not None and not keys:
        return {}
    source, params = "entity_rating where subreddit = %s", [sub]
    if category is not None:
        source, params = "entity_category_rating where subreddit = %s and category = %s", [sub, category]
    if keys is not None:
        source += " and entity_key = any(%s)"
        params.append(list(keys))
    try:
        rows = fetch_all(conn, f"""
            select entity_key, pct_pos from {source} and rankable and pct_pos is not null
        """, params)
    except RATING_MISSING:
        conn.rollback()
        return {}
    return {r["entity_key"]: round(float(r["pct_pos"]) * 100) for r in rows}


def pin_cuisines(conn, sub, keys, fetch_all):
    """{entity_key: cuisine} for the places of `sub` among `keys` that have
    one: what the map picks a pin's icon by."""
    if not keys:
        return {}
    rows = fetch_all(conn, """
        select entity_key, cuisine from entity_leaderboard
        where subreddit = %s and entity_key = any(%s) and cuisine is not null
    """, (sub, list(keys)))
    return {r["entity_key"]: r["cuisine"] for r in rows}


# ---------------------------------------------------------------------------
# The ledger: rankings over a rolling window, for the React frontend.
#
# Counts are raw mentions (one row of mention_weights each), not decayed
# volume: the ledger shows "84 mentions in the last 30 days", and a decayed
# figure would be a number nobody can check against the comments.
# ---------------------------------------------------------------------------

# "Known for" filters: keep a place only if people rate that aspect at least
# this well. The column name is interpolated, so these keys are the whitelist.
# Food is praised nearly everywhere, so its line is higher: 0.3 kept 82% of New
# York's places with ten people or more, and 0.47 keeps about the top 30%.
LEDGER_NEEDS = {"food": 0.47, "value": 0.2, "atmosphere": 0.3, "service": 0.2, "wait": -0.1}


def _need_filters(needs, params):
    """The conditions that keep a place `l` rated well enough for each of
    `needs`, for a ledger list and a rating board alike. The column names are
    LEDGER_NEEDS' own; the thresholds are bound, added to `params`."""
    for need in needs:
        params[f"need_{need}"] = LEDGER_NEEDS[need]
    return [f"l.{need} >= %(need_{need})s" for need in needs]


# A flaw is the bottom slice of scored places for an aspect, measured live.
LEDGER_FLAW_SHARE = 0.10                                     # TUNE

# Per-category ranking as (where_sql, rank_sql), both written against the
# `pool` CTE in ledger_ranking, and both module literals -- never caller input.
LEDGER_CATEGORIES = {
    "top":      ("current > 0",
                 "current"),
    # Loved, but talked about no more than the median place this window.
    # raw_mentions >= 3 so a single glowing comment is not a gem.
    "gems":     ("sentiment >= 0.25 and current >= 1 and current <= median.m"
                 " and raw_mentions >= 3",                    # TUNE gem thresholds
                 "sentiment"),
    # Talked about more than the window before, by how unusual the rise is:
    # a count is about as uncertain as its own square root, so 200 -> 260
    # (4.2) comes above 1 -> 6 (3.5). The floor keeps two comments against
    # none from reading as a spike. The rank is (current - previous) /
    # sqrt(previous + 1), squared: the same order, a rise being above zero,
    # and two equal rises are then equal numbers, where a rounded root made
    # one of them the larger and the tie never reached `current`.
    "rising":   ("current >= 5 and current > previous",       # TUNE rising floor
                 "(current - previous)::float8 * (current - previous) / (previous + 1)"),
}


# The same categories under scoring v2 (scoring_v2.sql). `people` is distinct
# commenters in the window, `sentiment` is v2's (negatives 2x, bare name-drops
# ignored) and a flagged place -- a big share of recent opinion is a bad
# firsthand experience -- ranks at flag_penalty.
_FLAG_PENALTY = ("(case when flagged then (select flag_penalty from scoring_v2_params)"
                 " else 1.0 end)")
LEDGER_CATEGORIES_V2 = {
    "top":      ("current > 0",
                 f"people * (1.0 + coalesce(sentiment, 0)) / 2.0 * {_FLAG_PENALTY}"),
    "gems":     (LEDGER_CATEGORIES["gems"][0] + " and not coalesce(flagged, false)",
                 "sentiment"),
    # A rise is in the number of mentions, whatever they say.
    "rising":   LEDGER_CATEGORIES["rising"],
}

def _ledger_select(algo):
    """The per-place columns that differ by algorithm."""
    if algo == "v2":
        return """l.sentiment, l.flagged, l.strong_neg_people, l.strong_neg_share,
                  l.recent_people"""
    return """(select avg(x) from unnest(array[l.food, l.value, l.service,
                                                l.atmosphere, l.wait]) x) as sentiment,
              null::boolean as flagged, null::int as strong_neg_people,
              null::float8 as strong_neg_share, null::int as recent_people"""


def _ledger_columns(algo):
    """A ledger row's leaderboard columns, over `l`: everything but the
    windowed counts. One list for the ranking's pool and the page's rows, so
    a page cut from a cached ranking has the columns the ranking had."""
    return f"""l.official_name, l.cuisine, l.boroughs,
               l.raw_mentions, l.distinct_authors,
               l.food, l.value, l.service, l.atmosphere, l.wait,
               {_ledger_select(algo)}"""


# A topic narrows what is COUNTED, not just which rows show: "omakase" over a
# month means mentions in omakase threads or tagged omakase, so Keens' two
# passing omakase mentions do not ride its steakhouse volume to the top. A
# place the city files under that cuisine counts in full.
TOPIC_JOIN = """
    join threads t on t.id = v.thread_id
    join mentions m on m.id = v.mention_id
    left join places rt on rt.subreddit = v.subreddit and rt.name_key = v.entity_key
"""
TOPIC_WHERE = f"""
    and ({TOPIC_TEXT_MATCH}
         or rt.cuisine ilike %(topic)s)
"""


def _people_sql(algo):
    """Distinct commenters in the window, v2 only: v1 has no use for it, and
    the count(distinct) is not free."""
    if algo != "v2":
        return "null::bigint as people"
    return ("count(distinct v.person) filter (where v.created_utc >"
            " now() - make_interval(days => %(window)s)) as people")


def window_counts_sql(where, algo="v1", topic=None, group=False):
    """Mentions in the window (`current`), in the window before it
    (`previous`) and, under v2, distinct people in the window -- the counts
    every ledger-shaped row carries. One statement for all three callers, so
    a list, a single place and a rating board count alike: `group` for
    every place of the city at once (ledger_ranking), else one place picked by
    `where`, as a lateral (ledger_one, board_items). Needs %(sub)s and
    %(window)s, and %(topic)s when `topic` is set.

    mention_v2 is one row per mention_weights row, plus `person`, so only v2,
    which counts people, reads it. v1 reads mention_weights: that one has an
    index on created_utc, and without one a whole list is a scan of every
    city's mentions, past the statement timeout when the disk cache is cold."""
    return f"""
          select {"v.entity_key," if group else ""}
                 count(*) filter (where v.created_utc >  now() - make_interval(days => %(window)s)) as current,
                 count(*) filter (where v.created_utc <= now() - make_interval(days => %(window)s)) as previous,
                 {_people_sql(algo)}
          from {"mention_v2" if algo == "v2" else "mention_weights"} v
          {TOPIC_JOIN if topic else ""}
          where v.subreddit = %(sub)s
            and {where}
            and v.created_utc > now() - make_interval(days => 2 * %(window)s)
            {TOPIC_WHERE if topic else ""}
          {"group by v.entity_key" if group else ""}"""


# How long one computed ranking serves the pages of its list. Ranking a list
# aggregates every mention of the city in the window (0.1 s to 1 s on the
# production database), and a reader scrolling to the end asks for a page
# every few seconds. The key carries facets_version, so a refresh that brings
# in new mentions starts every list afresh; the TTL bounds what that misses
# -- a refresh that only re-resolved names, and the window sliding forward
# with the clock -- to a minute.
LEDGER_CACHE_TTL = 60.0
# How many rankings one worker keeps. Only lists someone has scrolled past
# their first page, or opened beside the map (ledger_top), are cached. An
# entry is (key, current,
# previous, people) per ranked place, about 140 bytes each: a filtered list
# is a few hundred places, the largest (r/FoodNYC over a year, unfiltered)
# ~23,000, 3.3 MB. So one worker holds at most ~53 MB of them, and the two
# web workers (Procfile) ~105 MB together, in the worst case; a typical
# worker a few MB, since few combinations come near that size.
LEDGER_CACHE_ENTRIES = 16
# How long a request waits for another request's ranking of the same list
# before giving up. It holds a pooled connection while it waits, so it gives
# up well before the 10 s statement timeout (app/db.py) would end a query of
# its own; a ranking normally takes under a second. It is answered as a
# timed-out query is: 503, try again.
LEDGER_CACHE_WAIT = 4.0
LEDGER_CACHE = RankCache(
    LEDGER_CACHE_TTL, LEDGER_CACHE_ENTRIES, LEDGER_CACHE_WAIT,
    timeout_error=lambda: QueryCanceled("waited too long for another request's ranking"))


def ledger_page(conn, sub, category, window, cuisine, borough, needs, flaws, limit,
                fetch_all, fetch_value, algo="v1", topic=None, offset=0, within=None):
    """One ranked page for (category, window, filters) and the number of
    places the whole list holds.

    `within` is a set of entity keys (geo.inside: the places pinned in the
    map's visible area, hoods.inside: the places of a neighborhood, or both
    at once), or None for the whole city. It picks rows out of
    the whole list's ranking rather than ranking those places on their own,
    so a place keeps its order, counts and scores, and the gems median and
    flaw cut-offs stay the city's, whatever area is shown. The coordinates
    live in memory, not in the database, which is the other reason it is
    applied here and not in SQL. A list read inside an area is always cut
    from the cached ranking, so a reader panning the map costs one ranking
    a minute rather than one per move.

    Most lists are only ever read to their first page, so a first page is
    answered by the ranking statement with a LIMIT, as it always was, and
    nothing is kept. The first request past it ranks the whole list once and
    caches it (LEDGER_CACHE), and every later page -- the first one too,
    while the entry lasts -- is cut from that, with its rows read for its
    places alone. Counts on a page cut from the cache can lag the comments
    by up to LEDGER_CACHE_TTL.

    The cache key is exactly the arguments ledger_ranking is called with,
    plus facets_version, so nothing that changes the list can be left out of
    it. Needs and flaws are sorted for the key because their order does not
    change the list.
    """
    args = (sub, category, window, cuisine, borough, tuple(sorted(needs)), tuple(sorted(flaws)),
            algo, topic)
    key = (facets_version(conn, fetch_value),) + args
    ranked = LEDGER_CACHE.peek(key)
    if ranked is None and offset == 0 and within is None:
        return ledger_first_page(conn, *args, fetch_all=fetch_all, limit=limit)
    if ranked is None:
        ranked = _ledger_ranked(conn, key, args, fetch_all, fallback=within is not None)
    if within is not None:
        ranked = tuple(r for r in ranked if r[0] in within)
    # A place in a cached ranking can have left the board since (a refresh
    # that only re-resolved names merged it away). The client takes a short
    # page for the end of the list, so a page is topped up from the places
    # ranked after it, and is short only where the ranking runs out.
    rows, start = [], offset
    while len(rows) < limit and start < len(ranked):
        chunk = ranked[start:start + limit - len(rows)]
        rows += _ledger_rows(conn, sub, chunk, algo, fetch_all)
        start += len(chunk)
    return rows, len(ranked)


def _ledger_ranked(conn, key, args, fetch_all, fallback=False):
    """The whole ranking for ledger_page's `key` and `args`, from the cache
    or ranked now and kept there.

    `fallback` is for a reader inside a map area, who has no limited query
    to fall back on as a first page does: one that has waited its turn on
    someone else's ranking of the same list ranks it itself rather than
    failing, a slower answer and not a 503 where the whole city would have
    answered."""
    def rank():
        return ledger_ranking(conn, *args, fetch_all=fetch_all)
    return LEDGER_CACHE.get(key, rank, on_timeout=rank if fallback else None)


def ledger_top(conn, sub, category, window, cuisine, borough, needs, flaws, limit,
               fetch_all, fetch_value, algo="v1", topic=None, within=None):
    """The first `limit` places of one list as (position, row) pairs, each
    row its entity_key and official_name: what the map needs to pin them,
    with none of the counts a page carries. Cut from the same cached ranking
    as the list's pages (ledger_page), so the pins and the rows are one
    order. A place that has left the board since keeps its position empty.

    `within` keeps the list to a map area as ledger_page does, and the
    positions are then counted within the area, as the area's rows are
    numbered: the pins and the rows beside them agree. The area's pins are
    cut from the same cached ranking as its pages, so a pan costs neither a
    ranking."""
    args = (sub, category, window, cuisine, borough, tuple(sorted(needs)), tuple(sorted(flaws)),
            algo, topic)
    ranked = _ledger_ranked(conn, (facets_version(conn, fetch_value),) + args, args, fetch_all,
                            fallback=within is not None)
    if within is not None:
        ranked = tuple(r for r in ranked if r[0] in within)
    keys = [r[0] for r in ranked[:limit]]
    if not keys:
        return []
    found = {r["entity_key"]: r for r in fetch_all(conn, f"""
        select l.entity_key, l.official_name
        from {BOARDS[algo]} l
        where l.subreddit = %(sub)s and l.entity_key = any(%(keys)s)
    """, {"sub": sub, "keys": keys})}
    return [(n, found[k]) for n, k in enumerate(keys, 1) if k in found]


def _ledger_rows(conn, sub, ranked, algo, fetch_all):
    """Ledger rows for a slice of a ledger_ranking, in its order: its counts
    with each place's leaderboard columns. A place no longer on the board is
    left out."""
    if not ranked:
        return []
    found = {r["entity_key"]: r for r in fetch_all(conn, f"""
        select l.entity_key, {_ledger_columns(algo)}
        from {BOARDS[algo]} l
        where l.subreddit = %(sub)s and l.entity_key = any(%(keys)s)
    """, {"sub": sub, "keys": [r[0] for r in ranked]})}
    return [{"entity_key": key, "current": current, "previous": previous, "people": people,
             **found[key]}
            for key, current, previous, people in ranked if key in found]


def ledger_first_page(conn, sub, category, window, cuisine, borough, needs, flaws, algo, topic,
                      fetch_all, limit):
    """The first `limit` rows of one list, whole, and how many places the
    list holds: the ranking statement with a LIMIT, for a list nobody has
    scrolled."""
    sql, params = _ledger_statement(sub, category, window, cuisine, borough, needs, flaws,
                                    algo, topic, limit)
    rows = fetch_all(conn, sql, params)
    total = rows[0]["total"] if rows else 0
    return [{k: v for k, v in r.items() if k not in ("rank_value", "total")} for r in rows], total


def ledger_ranking(conn, sub, category, window, cuisine, borough, needs, flaws, algo, topic,
                   fetch_all):
    """Every place on one list, ranked, as (entity_key, current, previous,
    people) tuples: the windowed counts, which are what costs to compute.
    The leaderboard columns are read per page (_ledger_rows), so a cached
    ranking stays small."""
    sql, params = _ledger_statement(sub, category, window, cuisine, borough, needs, flaws,
                                    algo, topic)
    # Tuples, not dicts: a fraction of the memory, and immutable, so threads
    # reading the same cached ranking cannot change it under each other.
    return tuple((r["entity_key"], r["current"], r["previous"], r["people"])
                 for r in fetch_all(conn, sql, params))


def _ledger_statement(sub, category, window, cuisine, borough, needs, flaws, algo, topic,
                      limit=None):
    """The one ranking statement, as (sql, params): for a whole list, or
    with `limit` for its first page, every column and the list's size as
    `total`. One text for both, so a first page answered directly and a page
    cut from a cached ranking cannot rank differently.

    Aspect scores are the all-time shrunk scores from entity_leaderboard; only
    the counts are windowed. A week is too little evidence to score taste.
    """
    where_sql, rank_sql = (LEDGER_CATEGORIES_V2 if algo == "v2" else LEDGER_CATEGORIES)[category]
    board = BOARDS[algo]
    filters, params = [], {"sub": sub, "window": window}
    if topic:
        params["topic"] = like_pattern(topic)
    if cuisine:
        filters.append("l.cuisine = %(cuisine)s")
        params["cuisine"] = cuisine
    if borough:
        filters.append("%(borough)s = any(l.boroughs)")
        params["borough"] = borough
    filters += _need_filters(needs, params)
    for flaw in flaws:
        # Whitelisted twice: the route's Literal and this check. Compared
        # against the live cut-off in the `cuts` CTE below.
        if flaw not in ASPECTS:
            raise ValueError(f"unknown aspect {flaw!r}")
        filters.append(f"l.{flaw} <= cuts.{flaw}")
    extra = "".join(f" and {f}" for f in filters)
    if flaws:
        params["flaw_share"] = LEDGER_FLAW_SHARE
    # Percentiles over every open, non-chain place with a real score --
    # percentile_cont skips nulls, so "nobody mentioned the wait" never counts
    # as a long one. One pass for all five; only built when a flaw asks.
    cuts_cte = """
        cuts as (
          select """ + ", ".join(
              f"percentile_cont(%(flaw_share)s) within group (order by {a}) as {a}"
              for a in ASPECTS) + """
          from """ + board + """
          where subreddit = %(sub)s
            and coalesce(is_chain, false) = false and coalesce(closed, false) = false
            and raw_mentions >= 3
        ),""" if flaws else ""
    cuts_join = "cross join cuts" if flaws else ""

    # A whole list returns only what a cached ranking keeps; a first page is
    # served as it stands, so it returns every column.
    if limit is None:
        columns, tail = "pool.entity_key, pool.current, pool.previous, pool.people", ""
    else:
        columns, tail = "pool.*, count(*) over () as total", "limit %(limit)s"
        params["limit"] = limit

    # Raw counts are the same under either algorithm; people, which the v2
    # "top" ranking counts, are only counted under v2.
    sql = f"""
        with counts as ({window_counts_sql("true", algo, topic, group=True)}
        ),
        -- Over every place mentioned this window, before filters, so a borough
        -- filter does not redefine what "not many people know" means.
        median as (
          select coalesce(percentile_disc(0.5) within group (order by current), 0) as m
          from counts where current > 0
        ),{cuts_cte}
        pool as (
          select c.entity_key, c.current::int as current, c.previous::int as previous,
                 c.people::int as people,
                 {_ledger_columns(algo)}
          from counts c
          join {board} l on l.subreddit = %(sub)s and l.entity_key = c.entity_key
          {cuts_join}
          where coalesce(l.is_chain, false) = false
            and coalesce(l.closed, false) = false
            {extra}
        )
        select {columns}, ({rank_sql})::float8 as rank_value
        from pool cross join median
        where {where_sql}
        order by rank_value desc, current desc, entity_key
        {tail}
    """
    return sql, params


def ledger_one(conn, sub, entity_key, window, fetch_all, algo="v1", topic=None):
    """ledger_page's row shape for a single entity, ranked or not.

    Zero counts are real answers here -- a place searched for by name may not
    have been mentioned this window -- so this starts from the leaderboard
    and left-joins the counts rather than starting from the counts. Under a
    `topic` it counts the same mentions ledger_ranking does, so a place opened
    from search shows the numbers it has in the list -- counted now, where a
    list page after the first carries counts from a cached ranking up to
    LEDGER_CACHE_TTL old, so the two can differ by what came in since.
    """
    params = {"sub": sub, "key": entity_key, "window": window}
    if topic:
        params["topic"] = like_pattern(topic)
    return fetch_all(conn, f"""
        select l.entity_key,
               coalesce(c.current, 0)::int  as current,
               coalesce(c.previous, 0)::int as previous,
               c.people::int as people,
               l.official_name, l.cuisine, l.boroughs,
               l.raw_mentions, l.distinct_authors,
               l.food, l.value, l.service, l.atmosphere, l.wait,
               {_ledger_select(algo)}
        from {BOARDS[algo]} l
        left join lateral ({window_counts_sql("v.entity_key = l.entity_key", algo, topic)}
        ) c on true
        where l.subreddit = %(sub)s and l.entity_key = %(key)s
    """, params)


def all_names(conn, sub, min_mentions, fetch_all):
    """Every leaderboard entity with the typed spellings that resolve to it.

    Only spellings that differ from the key itself are listed; the key is
    already searchable. Ordered by mentions so a client that truncates keeps
    the places people actually talk about.
    """
    return fetch_all(conn, """
        select l.entity_key, l.official_name, l.cuisine, l.boroughs[1] as borough,
               l.raw_mentions, l.is_chain, l.closed,
               coalesce(array_agg(a.entity_key order by a.entity_key)
                          filter (where a.entity_key <> l.entity_key), '{}') as aliases
        from entity_leaderboard l
        left join entity_alias a on a.subreddit = l.subreddit and a.resolved_key = l.entity_key
        where l.subreddit = %s and l.raw_mentions >= %s
        group by l.entity_key, l.official_name, l.cuisine, l.boroughs,
                 l.raw_mentions, l.is_chain, l.closed
        order by l.raw_mentions desc nulls last, l.entity_key
    """, (sub, min_mentions))


def ledger_series(conn, sub, keys, window, bucket, fetch_all, topic=None):
    """Mention counts per bucket, for the current and the previous window.

    Buckets count back from now inside each window separately, so the two
    series line up bucket for bucket even when the window is not a whole
    number of weeks. Under a `topic` only the mentions ledger_ranking counts are
    drawn, so the chart adds up to `current` and `previous` when both are
    counted at once. On a list page after the first they are not: the series
    is drawn now and the counts come from a cached ranking up to
    LEDGER_CACHE_TTL old, so they can differ by what came in since.
    """
    if not keys:
        return []
    params = {"sub": sub, "keys": list(keys), "window": window, "bucket": bucket}
    if topic:
        params["topic"] = like_pattern(topic)
    return fetch_all(conn, f"""
        select entity_key,
               age < %(window)s as is_current,
               floor((case when age < %(window)s then age else age - %(window)s end)
                     / %(bucket)s)::int as idx,
               count(*)::int as n
        from (
          select v.entity_key,
                 extract(epoch from (now() - v.created_utc)) / 86400.0 as age
          from mention_weights v
          {TOPIC_JOIN if topic else ""}
          where v.subreddit = %(sub)s
            and v.entity_key = any(%(keys)s)
            and v.created_utc > now() - make_interval(days => 2 * %(window)s)
            {TOPIC_WHERE if topic else ""}
        ) s
        group by 1, 2, 3
    """, params)


# ---------------------------------------------------------------------------
# The rating (scoring.sql, section 8): stated opinions make the rating, bare
# recommendations only the volume, one voice per person over a fixed window.
# ---------------------------------------------------------------------------

# entity_rating's per-place columns, grouped by what a place with no overall
# voice reports for them (0, false, null), and entity_category_rating's.
# app/routers/ledger.build_rating reads these and passes them to Rating by
# name, so their order does not matter.
RATING_COUNTS = ("pos", "neg", "neutral", "endorse", "superlative", "recommenders")
RATING_FLAGS = ("rankable", "busy")
RATING_VALUES = ("pct_pos", "lb", "badge", "last_voice")
RATING_COLUMNS = RATING_COUNTS + RATING_VALUES + RATING_FLAGS
CATEGORY_RATING_COLUMNS = ("pos", "neg", "neutral", "pct_pos", "lb", "rankable")

# What the rating reads. The web app does not build these -- scoring.sql
# does, on the poller's boot or `refresh.py --apply` -- so a web app deployed
# first, or still running after a rollback dropped them, must not fail on
# its main list. rating_ready() looks them up and keeps the answer a while,
# so it costs one catalog read per worker now and then rather than one per
# request: a yes for 30 seconds, a no for 5, so a fresh apply is picked up
# almost at once. A query that finds them gone anyway forgets the answer
# (forget_rating_ready) and is served as if they were never there. The apply
# runs in another process, so it cannot clear this cache itself; the 5
# seconds are that.
RATING_VIEWS = ("rating_params", "rating_mentions", "place_voices", "place_recommenders",
                "place_category_voices", "entity_rating", "entity_category_rating")
RATING_READY_TTL = {True: 30.0, False: 5.0}
# What a rating query raises when its views are missing, or are an older
# build's without a column this code reads (place_recommenders.recommends).
RATING_MISSING = (UndefinedTable, UndefinedColumn)
_rating_ready = {"at": None, "ready": False}


def rating_ready(conn, fetch_value):
    """Whether every view the rating reads exists, cached (RATING_READY_TTL)."""
    now = time.monotonic()
    at, ready = _rating_ready["at"], _rating_ready["ready"]
    if at is not None and now - at < RATING_READY_TTL[ready]:
        return ready
    ready = bool(fetch_value(conn, """
        select bool_and(to_regclass(n) is not null) from unnest(%s::text[]) n
    """, (list(RATING_VIEWS),), default=False))
    _rating_ready.update(at=now, ready=ready)
    return ready


def forget_rating_ready():
    _rating_ready.update(at=None)


def ratings_for(conn, sub, keys, fetch_all, fetch_value, strict=False):
    """{entity_key: {"overall": entity_rating row or None, "categories": [...],
    "window_days": n}} for the places of `sub` among `keys` that have any rating, read
    for a whole page at once. Every rating the API shows comes through here,
    so this is the one place that degrades: {} when the rating views are not
    built, are an older build's (a column missing), or vanish under the
    query, and the callers show rating: null. `strict` raises instead, for a
    route that turns it into a 503 (app/routers/ledger.rating_only)."""
    if not keys or not rating_ready(conn, fetch_value):
        return {}
    keys = list(keys)
    try:
        # From rating_params, so the window comes back even when no key has
        # an overall row (a place with category voices only).
        overall = fetch_all(conn, f"""
            select p.window_days, er.entity_key, {", ".join(f"er.{c}" for c in RATING_COLUMNS)}
            from rating_params p
            left join entity_rating er on er.subreddit = %s and er.entity_key = any(%s)
        """, (sub, keys))
        categories = fetch_all(conn, f"""
            select entity_key, category, {", ".join(CATEGORY_RATING_COLUMNS)}
            from entity_category_rating
            where subreddit = %s and entity_key = any(%s)
        """, (sub, keys))
    except RATING_MISSING:
        if strict:
            raise
        conn.rollback()
        forget_rating_ready()
        return {}
    window = overall[0]["window_days"]
    out = {}

    def entry(key):
        return out.setdefault(key, {"overall": None, "categories": [], "window_days": window})
    for r in overall:
        if r["entity_key"] is not None:
            entry(r["entity_key"])["overall"] = r
    for c in categories:
        entry(c["entity_key"])["categories"].append(c)
    return out


def rating_lines(conn, sub, fetch_one):
    """The settings and this rebuild's cut-offs for one city. Every
    entity_rating row of a city holds the same lines, so any one will do;
    none at all means no rebuild yet, or no voice in that city."""
    return fetch_one(conn, """
        select p.window_days, p.z, p.min_rated, p.min_category_rated,
               p.busy_pct, p.share_pct, p.gem_pct,
               er.busy_line, er.share_line, er.gem_line
        from rating_params p
        left join lateral (select busy_line, share_line, gem_line
                           from entity_rating where subreddit = %s limit 1) er on true
    """, (sub,))


# Each overall board as (where_sql, order_sql) over `er` (entity_rating), and
# the category boards' over `cr` (entity_category_rating). Module literals,
# never caller input: ORDER BY cannot take a parameter. One value ranks each
# board; everything else is a filter.
RATING_BOARDS = {
    # Every place anyone has stated an opinion of, best liked first. It has
    # no floor of its own: lb is the Wilson lower bound, which already puts
    # 1 for 1 (0.38) far below 50 of 52 (0.91), so thin evidence sinks down
    # the list instead of being cut off it. lb is null only with no pos or neg.
    "top":     ("er.lb is not null",
                "er.lb desc nulls last, er.recommenders desc"),
    # Most recommended, among places liked at least as well as the median.
    "popular": ("er.rankable and er.lb >= er.share_line",
                "er.recommenders desc, er.lb desc nulls last"),
    "gems":    ("er.badge = 'hidden_gem'",
                "er.lb desc nulls last, er.recommenders desc"),
}
CATEGORY_BOARD = ("cr.rankable",
                  "cr.lb desc nulls last, cr.pos + cr.neg desc")
# The route's Literal is the whitelist; this keeps the SQL above in step with it.
assert set(RATING_BOARDS) == set(OVERALL_BOARDS), "RATING_BOARDS out of step with OverallBoard"


# A board's order, as entity keys, for the boards read inside a map area
# (board_items, board_top). Keyed by what decides the order -- city, board,
# filters, `rated` -- and not by `window`, which only sets the counts shown
# beside each row; with facets_version, so a refresh that brings in new
# evidence starts afresh, and the TTL bounds what that misses, as on the
# ledger. A board is a few thousand keys of ~25 bytes, so 16 of them are a
# few MB at most. A request that waits past the wait for another's read of
# the same board reads it itself rather than failing.
BOARD_ORDER = RankCache(
    LEDGER_CACHE_TTL, 16, LEDGER_CACHE_WAIT,
    timeout_error=lambda: QueryCanceled("waited too long for another request's board"))


def board_source(sub, board, cuisine, borough, rated=False, needs=()):
    """What a rating board holds and how it is ordered, as (the FROM and
    WHERE, the ORDER BY, their params): one text for the board's pages, its
    pins and the neighborhood counts, so they cannot list different places.
    `needs` keeps places as the ledger's do (LEDGER_NEEDS)."""
    params = {"sub": sub}
    if board in OVERALL_BOARDS:
        where_sql, order_sql = RATING_BOARDS[board]
        if rated:
            where_sql += " and er.rankable"
        source = """from entity_rating er
          join entity_leaderboard l on l.subreddit = er.subreddit
                                   and l.entity_key = er.entity_key"""
    elif board in RATING_CATEGORIES:
        where_sql, order_sql = CATEGORY_BOARD
        source = """from entity_category_rating cr
          join entity_leaderboard l on l.subreddit = cr.subreddit
                                   and l.entity_key = cr.entity_key"""
        where_sql += " and cr.category = %(category)s"
        params["category"] = board
    else:
        raise ValueError(f"unknown board {board!r}")
    filters = ["l.subreddit = %(sub)s", where_sql, "coalesce(l.is_chain, false) = false",
               "coalesce(l.closed, false) = false"]
    if cuisine:
        filters.append("l.cuisine = %(cuisine)s")
        params["cuisine"] = cuisine
    if borough:
        filters.append("%(borough)s = any(l.boroughs)")
        params["borough"] = borough
    filters += _need_filters(needs, params)
    return f"{source} where {' and '.join(filters)}", order_sql, params


def board_areas(conn, sub, fetch_all):
    """(entity_key, area) for every place on the city's Highest rated board,
    the area being the first its official record names, or None: what the
    neighborhood filter's values are counted over. Raises one of
    RATING_MISSING as board_items does."""
    base, _, params = board_source(sub, "top", None, None)
    return [(r["entity_key"], r["area"]) for r in fetch_all(
        conn, f"select l.entity_key, l.boroughs[1] as area {base}", params)]


def _board_order(conn, sub, board, cuisine, borough, rated, needs, fetch_all, fetch_value):
    """The whole board's order, by key only, kept a minute (BOARD_ORDER): one
    read for every page and every pin of a board inside a map area, however
    often the reader pans."""
    base, order_sql, params = board_source(sub, board, cuisine, borough, rated, needs)

    def order():
        return tuple(r["entity_key"] for r in fetch_all(
            conn, f"select l.entity_key {base} order by {order_sql}, l.entity_key", params))
    # Sorted, as the ledger's are: the order of needs does not change the board.
    key = (facets_version(conn, fetch_value), sub, board, cuisine or None, borough or None, bool(rated),
           tuple(sorted(needs)))
    return BOARD_ORDER.get(key, order, on_timeout=order)


def board_top(conn, sub, board, cuisine, borough, limit, fetch_all, fetch_value=None, within=None,
              needs=()):
    """The first `limit` places of a rating board as (position, row) pairs,
    each row its entity_key and official_name, in the board's order: what
    the map needs to pin them (ledger_top is the ledger's). Raises one of
    RATING_MISSING as board_items does.

    `within` keeps the board to a map area as board_items does, cut from the
    same cached order (BOARD_ORDER), and the positions are then counted
    within the area, as the area's rows are numbered."""
    if within is None:
        base, order_sql, params = board_source(sub, board, cuisine, borough, needs=needs)
        params["limit"] = limit
        rows = fetch_all(conn, f"""
            select l.entity_key, l.official_name
            {base}
            order by {order_sql}, l.entity_key
            limit %(limit)s
        """, params)
        return list(enumerate(rows, 1))
    keys = [k for k in _board_order(conn, sub, board, cuisine, borough, False, needs, fetch_all, fetch_value)
            if k in within][:limit]
    if not keys:
        return []
    found = {r["entity_key"]: r for r in fetch_all(conn, """
        select l.entity_key, l.official_name
        from entity_leaderboard l
        where l.subreddit = %(sub)s and l.entity_key = any(%(keys)s)
    """, {"sub": sub, "keys": keys})}
    return [(n, found[k]) for n, k in enumerate(keys, 1) if k in found]


def board_items(conn, sub, board, window, cuisine, borough, limit, offset, fetch_all, fetch_value,
                rated=False, within=None, needs=()):
    """One page of a rating board in the row shape ledger_page returns, and
    the number of places the board holds (right even for a page past the
    end). The rating itself is added per page by ratings_for, like any
    ledger row's.

    Chains and closed places are left out, as on the ledger. The rating is
    over rating_params.window_days whatever `window` is; `window` only sets
    the mention counts (current, previous) shown beside it. `rated` keeps
    only places with enough opinions to show a percentage, for a reader of
    Highest rated who shows nothing else (the landing page's three): the
    board itself holds thinner places, and one of those can sit above every
    rated place of a small city. They are counted
    for the page alone, after ranking, so a board costs one pass over a few
    thousand cached rows and one over the page's mentions. Raises one of
    RATING_MISSING when the rating views are missing or stale; the route
    turns that into a 503.

    `within` is a set of entity keys (geo.inside, hoods.inside), or None for
    the whole city. As on the ledger (ledger_page), it picks places out of the whole
    board's order instead of ranking them apart: the board's keys are cut
    from BOARD_ORDER, which keeps that order a minute, the ones outside are
    dropped, and the page's rows are then read for the page's keys alone,
    so `total` counts what the area holds.
    """
    base, order_sql, params = board_source(sub, board, cuisine, borough, rated, needs)
    params.update(window=window, limit=limit, offset=offset)

    if within is None:
        total = fetch_value(conn, f"select count(*) {base}", params, default=0)
    else:
        kept = [k for k in _board_order(conn, sub, board, cuisine, borough, rated, needs, fetch_all, fetch_value)
                if k in within]
        total = len(kept)
        keys = kept[offset:offset + limit]
        if not keys:
            return [], total
        # The same statement as any page, held to this page's keys: a subset
        # of one ordering keeps that ordering, so the rows come back in it.
        base += " and l.entity_key = any(%(keys)s)"
        params.update(keys=keys, offset=0)
    rows = fetch_all(conn, f"""
        with page as (
          select l.entity_key, l.official_name, l.cuisine, l.boroughs,
                 l.raw_mentions, l.distinct_authors,
                 l.food, l.value, l.service, l.atmosphere, l.wait,
                 {_ledger_select("v1")},
                 row_number() over (order by {order_sql}, l.entity_key) as position
          {base}
          order by {order_sql}, l.entity_key
          limit %(limit)s offset %(offset)s
        )
        select page.*,
               coalesce(c.current, 0)::int  as current,
               coalesce(c.previous, 0)::int as previous,
               c.people::int                as people
        from page
        left join lateral ({window_counts_sql("v.entity_key = page.entity_key")}
        ) c on true
        order by page.position
    """, params)
    return rows, total


# Which voices /voices lists, as (view, SQL over `pv`). Module literals: the
# caller picks a key, never the text.
#   place_voices        each person's latest stated opinion: the rating
#   place_recommenders  each person's latest stated-or-endorse word: the
#                       volume, with `recommends` saying who counts
# So every list's total is the number on the card it opens from.
VOICE_SOURCES = {
    "pos":          ("place_voices", "pv.voice = 'pos'"),
    "neg":          ("place_voices", "pv.voice = 'neg'"),
    "neutral":      ("place_voices", "pv.voice = 'neutral'"),
    "opinions":     ("place_voices", "pv.voice in ('pos', 'neg')"),          # pos + neg
    "superlative":  ("place_voices", "pv.voice = 'pos' and pv.level = 2"),
    "endorse":      ("place_recommenders", "pv.voice = 'endorse' and pv.recommends"),
    "recommenders": ("place_recommenders", "pv.recommends"),
    "all":          ("place_recommenders", "true"),                          # every person
}
# A category's voices are stated levels only, so only these filters apply,
# with the same tests on place_category_voices' own voice column.
CATEGORY_VOICE_SOURCES = {v: VOICE_SOURCES[v][1] for v in CATEGORY_VOICE_FILTERS}
assert set(VOICE_SOURCES) == set(VOICE_FILTERS), "VOICE_SOURCES out of step with VoiceFilter"

# How a single mention reads overall, by the rating's own tests: the `said`
# CASE of rating_mentions in scoring.sql, in the same order (an avoid is
# negative whatever else it says, a bare recommendation is not an opinion,
# only a stated level is positive, negative or neutral). A copy, because SQL
# in scoring.sql cannot be imported; tests/test_ask_place_read.py holds the
# two to one reading. Conditions over a mention `m`; callers pick a key.
SAID = {
    "negative": "(coalesce(m.avoid, false) or (m.opinion = 'stated' and m.overall_level < 0))",
    "recommendation": "(not coalesce(m.avoid, false) and m.opinion = 'endorse')",
    "positive": "(not coalesce(m.avoid, false) and m.opinion = 'stated' and m.overall_level > 0)",
    "neutral": "(not coalesce(m.avoid, false) and m.opinion = 'stated' and m.overall_level = 0)",
}
SAID_SQL = "case " + " ".join(f"when {sql} then '{name}'" for name, sql in SAID.items()) + " end"


def voice_source(voice, category=None):
    """(FROM clause, condition) for one voice list: the voices view as `pv`
    joined to its mention `m`, comment `c` and thread `t`, and the voice's
    test on `pv`. Shared by voices_page and Ask's place tool, so both list
    exactly the people the rating counted. Every name comes from a module
    literal picked by a checked key."""
    if category is None:
        table, voice_sql = VOICE_SOURCES[voice]
    elif voice in CATEGORY_VOICE_SOURCES:
        table, voice_sql = "place_category_voices", CATEGORY_VOICE_SOURCES[voice]
    else:
        raise ValueError(f"voice {voice!r} does not apply to a category")
    return f"""
        from {table} pv
        join mentions m on m.id = pv.mention_id
        join comments c on c.id = pv.comment_id
        join threads  t on t.id = c.thread_id""", voice_sql


def voices_page(conn, sub, entity_key, voice, category, sort, limit, offset,
                fetch_all, fetch_value, order="desc", extraction=False, q=None):
    """The comments behind a rating: exactly the one mention per person that
    the count was made from, so a list's total is the number on the card.
    `q` keeps the ones whose text holds every term, as mentions_page does,
    and the total is then what is left.
    Permalinks of comments deleted from Reddit come back NULL (permalink_sql).
    Raises one of RATING_MISSING when the rating views are missing or stale."""
    source, voice_sql = voice_source(voice, category)
    select = _mention_select(conn, sort, extraction, fetch_value)
    if placepages.ready(conn, fetch_value):
        listed = placepages.voices(
            conn, sub, entity_key, "place_category_voices" if category else VOICE_SOURCES[voice][0], voice_sql,
            category, sort, order, limit, offset, [like_pattern(t) for t in find_terms(q)], LEVEL_SORTS,
            select, fetch_all)
        if listed is not None:
            return listed
    _require_on_board(conn, sub, entity_key, fetch_value)
    where = ["pv.subreddit = %s", "pv.entity_key = %s", voice_sql]
    params = [sub, entity_key]
    if category:
        where.append("pv.category = %s")
        params.append(category)
    found, terms = _find_filters(q)
    where += found
    params += terms
    base = f"""{source}
        where {" and ".join(where)}
    """
    total = fetch_value(conn, f"select count(*) {base}", params, default=0)
    rows = fetch_all(conn, f"""
        select {select}, pv.voice, pv.level
        {base}
        order by {mention_order(sort, order)}, m.id
        limit %s offset %s
    """, params + [limit, offset])
    return rows, total


def top_neighborhoods(conn, sub, keys, fetch_all):
    """The neighborhood commenters most often place each entity in."""
    if not keys:
        return []
    if placepages.ready(conn, fetch_value):
        found = placepages.top_hoods(conn, sub, keys, fetch_all)
        if found is not None:
            return found
    return fetch_all(conn, f"""
        select distinct on (al.resolved_key)
               al.resolved_key as entity_key, m.neighborhood_hint as name
        {PLACE_MENTIONS}
        where al.subreddit = %s and al.resolved_key = any(%s)
          and m.neighborhood_hint is not null
        group by al.resolved_key, m.neighborhood_hint
        order by al.resolved_key, count(*) desc, m.neighborhood_hint
    """, (sub, list(keys)))


def place_neighborhoods(conn, sub, fetch_all):
    """{entity_key: neighborhood} from place_labels, for one city. Empty when
    the table does not exist: schema.sql creates it on the poller's boot, so
    a web app deployed first, or an old copy, is without it. app/hoods.py
    keeps the answer, that one too, so this does not fail on every request."""
    try:
        rows = fetch_all(conn, """
            select name_key, neighborhood from place_labels
            where subreddit = %s and neighborhood is not null
        """, (sub,))
    except (UndefinedTable, UndefinedColumn):
        conn.rollback()
        return {}
    return {r["name_key"]: r["neighborhood"] for r in rows}


_v6_ready = {"at": None, "ready": False}


def forget_v6_ready():
    _v6_ready.update(at=None)


def v6_ready(conn, fetch_value):
    """Whether the v6 extraction storage is here (extract_v6_schema.sql):
    extraction_state, and the v6 columns on mentions. Cached like
    summary_ready, so an old or local database without it does not run a
    failing statement each time someone opens an extraction."""
    now = time.monotonic()
    at, ready = _v6_ready["at"], _v6_ready["ready"]
    if at is not None and now - at < RATING_READY_TTL[ready]:
        return ready
    ready = bool(fetch_value(conn, """
        select to_regclass('extraction_state') is not null
           and exists (select 1 from pg_attribute
                       where attrelid = to_regclass('mentions')
                         and attname = 'overall_level' and not attisdropped)
    """, default=False))
    _v6_ready.update(at=now, ready=ready)
    return ready


def item_extraction(conn, sub, item_id, prompt_hashes, fetch_all, fetch_one, fetch_value):
    """(the mention rows `prompt_hashes` wrote for a comment (t1_) or post
    (t3_) of this city, what the extractor's cursor says of the item), or
    None when this database has no v6 extraction storage.

    An item id is Reddit's and names one comment or post in any city, so the
    item is checked to be the page's city's own before anything about it is
    shown, like every other read. A post's mentions carry thread_id and a
    null comment_id; the two kinds are read by separate statements, each on
    its own index, because one statement with an OR over both columns can
    use neither. Read from `mentions`, not `live_mentions`: this is for
    inspecting what the extraction said, live or not. The typed name is
    resolved within the city, where it is a place.

    The cursor row is the item's latest v6 read, under whichever prompt
    that was, so `this_prompt` says whether it is the read the rows are
    from: without it "read, found nothing" would be said of an item whose
    last read was another prompt's. A row with no prompt recorded is not
    this prompt's. `pending` is the row being in a submitted batch: putting
    an item in one sets the row's prompt to the batch's (unless the item is
    done and being read again) and leaves
    extracted_at as the earlier read left it (extract_v6._submit), so until
    the answer is stored that time belongs to a read this prompt may not
    have made, and it is not returned. Only these, when, and whether it
    failed are returned; the error text, cost, model and attempts are the
    pipeline's bookkeeping and stay out of a public response."""
    if not v6_ready(conn, fetch_value):
        return None
    if item_id.startswith("t3_"):
        table, mine = "threads", "m.thread_id = %(id)s and m.comment_id is null"
    else:
        table, mine = "comments", "m.comment_id = %(id)s"
    in_city = f"exists (select 1 from {table} i where i.id = %(id)s and i.subreddit = %(sub)s)"
    args = {"id": item_id, "sub": sub, "hashes": list(prompt_hashes)}
    try:
        rows = fetch_all(conn, f"""
            select m.id as mention_id, m.restaurant_raw, m.entity_key,
                   r.resolved_key, r.official_name,
                   m.prompt_hash, m.created_at,
                   m.kind, m.named_in, m.neighborhood_hint as location,
                   m.experience, m.opinion, m.avoid,
                   m.overall_level, m.taste_level, m.value_level, m.service_level,
                   m.atmosphere_level, m.wait_level,
                   m.dish_opinions, m.notes, m.tags, m.price_level, m.timeframe,
                   m.trend, m.status, m.is_chain, m.better_than, m.worse_than
            from mentions m
            left join lateral (
              select al.resolved_key, l.official_name
              from entity_alias al
              left join entity_leaderboard l
                on l.subreddit = al.subreddit and l.entity_key = al.resolved_key
              where al.subreddit = %(sub)s and al.entity_key = m.entity_key
              limit 1
            ) r on true
            where {mine}
              and m.prompt_hash = any(%(hashes)s)
              and {in_city}
            order by m.id
        """, args)
        state = fetch_one(conn, f"""
            select case when batch_id is null then extracted_at end as extracted_at,
                   extract_error is not null as failed,
                   coalesce(prompt_hash = any(%(hashes)s), false) as this_prompt,
                   batch_id is not null as pending
            from extraction_state
            where item_id = %(id)s and version = 'v6'
              and {in_city}
        """, args)
    except RATING_MISSING:
        # Dropped since the check: roll back so the connection stays usable.
        conn.rollback()
        forget_v6_ready()
        return None
    return rows, state


# --- Search ------------------------------------------------------------------
#
# What app/search.py reads. A search has three kinds of statement: the
# vocabulary (what words the board can explain without a model), the
# retrieval (nearest comments to the query, or the board when there is no
# text to embed), and the two tables search writes to, neither of which is
# evidence: search_parses caches what a model made of a query, search_log
# says what was asked.

# The embedding model's key, as a literal in the statement and not a bound
# value: comment_embeddings' vector index is partial on exactly this literal,
# and the planner only proves a partial index applies from a constant
# (SPEC.md, "Embeddings"). It is a module constant, never caller input.
SEARCH_MODEL = embedding.MODEL_KEY
assert "'" not in SEARCH_MODEL and "%" not in SEARCH_MODEL, SEARCH_MODEL

# A comment that knocks a place does not count toward it in a search: "skip
# X, it is overrated" is near "best X" in meaning and must not rank X.
# is_negated and avoid say "do not go"; a stated opinion below zero says the
# commenter went and did not like it.
SEARCH_KNOCK = ("(w.is_negated or coalesce(m.avoid, false)"
                " or (m.opinion = 'stated' and coalesce(m.overall_level, 0) < 0))")


def vocab_places(conn, sub, fetch_all):
    """Every place on the city's board with what search filters on, and the
    typed spellings that resolve to it."""
    return fetch_all(conn, """
        select l.entity_key, l.official_name, l.cuisine, l.boroughs,
               coalesce(l.distinct_authors, 0) as people,
               coalesce(l.is_chain, false) as is_chain, coalesce(l.closed, false) as closed,
               coalesce(array_agg(a.entity_key) filter (where a.entity_key <> l.entity_key),
                        '{}') as aliases
        from entity_leaderboard l
        left join entity_alias a on a.subreddit = l.subreddit and a.resolved_key = l.entity_key
        where l.subreddit = %s
        group by l.entity_key, l.official_name, l.cuisine, l.boroughs,
                 l.distinct_authors, l.is_chain, l.closed
    """, (sub,))


def vocab_terms(conn, sub, min_n, fetch_all):
    """The dishes and descriptors commenters used at least `min_n` times, in
    lower case: (kind, term, n) with kind 'dish' or 'tag'. Two scans of the
    city's mentions, so the caller keeps the result (search.vocabulary)."""
    return fetch_all(conn, """
        select 'dish' as kind, lower(v) as term, count(*) as n
        from mention_weights w
        join mentions m on m.id = w.mention_id
        cross join lateral jsonb_array_elements_text(m.dishes) v
        where w.subreddit = %(sub)s and jsonb_typeof(m.dishes) = 'array' and v is not null
        group by 2 having count(*) >= %(min_n)s
        union all
        select 'tag', lower(v), count(*)
        from mention_weights w
        join mentions m on m.id = w.mention_id
        cross join lateral jsonb_array_elements_text(m.descriptors) v
        where w.subreddit = %(sub)s and jsonb_typeof(m.descriptors) = 'array' and v is not null
        group by 2 having count(*) >= %(min_n)s
    """, {"sub": sub, "min_n": min_n})


def vocab_areas(conn, sub, fetch_all):
    """(entity_key, term, n): how many of a place's mentions put it in each
    neighbourhood, in the commenters' own words, lower case."""
    return fetch_all(conn, """
        select w.entity_key, lower(m.neighborhood_hint) as term, count(*) as n
        from mention_weights w
        join mentions m on m.id = w.mention_id
        where w.subreddit = %s and m.neighborhood_hint is not null
        group by 1, 2
    """, (sub,))


def vocab_cuisine_tags(conn, sub, terms, min_n, fetch_all):
    """(entity_key, term, n): how many different people tagged each place
    with one of the cuisine words `terms`, where at least `min_n` did. The
    city's own cuisine label is missing for three places in four, so the
    tags fill it in. People, not mentions, so `n` compares with the place's
    distinct_authors."""
    if not terms:
        return []
    return fetch_all(conn, """
        select w.entity_key, lower(v) as term,
               count(distinct coalesce(nullif(w.author, '[deleted]'), w.comment_id)) as n
        from mention_weights w
        join mentions m on m.id = w.mention_id
        cross join lateral jsonb_array_elements_text(m.descriptors) v
        where w.subreddit = %s and jsonb_typeof(m.descriptors) = 'array'
          and lower(v) = any(%s)
        group by 1, 2
        having count(distinct coalesce(nullif(w.author, '[deleted]'), w.comment_id)) >= %s
    """, (sub, list(terms), min_n))


def _search_place_filters(include, exclude, show_chains, params):
    """The SQL that keeps a place `l` in a search, for both retrievals.

    `include` is a list of key lists, one per kind of filter (every kind must
    hold, so each is its own ANY); `exclude` is one list. Closed places never
    show; chains only when the search names a place."""
    where = ["not coalesce(l.closed, false)",
             "not exists (select 1 from excluded_entities x"
             " where x.subreddit = l.subreddit and x.entity_key = l.entity_key)"]
    if not show_chains:
        where.append("not coalesce(l.is_chain, false)")
    for i, keys in enumerate(include):
        params[f"inc{i}"] = list(keys)
        where.append(f"l.entity_key = any(%(inc{i})s)")
    if exclude:
        params["exc"] = list(exclude)
        where.append("not (l.entity_key = any(%(exc)s))")
    return " and ".join(where)


def semantic_matches(conn, sub, vec, k, min_similarity, include, exclude, show_chains, fetch_all):
    """The mentions in the `k` comments nearest the query vector `vec` (a
    pgvector literal): (entity_key, mention_id, comment_id, person,
    similarity), after the cutoff, the knocks and the place filters.

    Must run inside db.transaction: the SET LOCAL only lasts that long. It
    lets the index keep scanning when the filters below drop most of what it
    found first (SPEC.md, "Embeddings"); without the index it does nothing.

    The nearest comments are taken before any filter, so a narrow filter can
    leave few of the `k`: the caller says so rather than pretending the count
    is of every comment. A person is the author, or the comment itself when
    the account is gone, so two deleted accounts are not one voice.
    """
    params = {"sub": sub, "vec": vec, "k": k, "min": min_similarity}
    places = _search_place_filters(include, exclude, show_chains, params)
    with conn.cursor() as cur:
        cur.execute("set local hnsw.iterative_scan = relaxed_order")
    return fetch_all(conn, f"""
        with near as materialized (
            select e.comment_id, e.embedding <=> %(vec)s::halfvec({embedding.DIMS}) as distance
            from comment_embeddings e
            where e.model = '{SEARCH_MODEL}'
            order by 2
            limit %(k)s
        )
        select w.entity_key, w.mention_id, w.comment_id,
               coalesce(nullif(w.author, '[deleted]'), w.comment_id) as person,
               1 - n.distance as similarity
        from near n
        join mentions m on m.comment_id = n.comment_id
        join mention_weights w on w.mention_id = m.id
        join entity_leaderboard l on l.subreddit = w.subreddit and l.entity_key = w.entity_key
        where w.subreddit = %(sub)s
          and 1 - n.distance >= %(min)s
          and not {SEARCH_KNOCK}
          and {places}
    """, params)


def _text_hits(words, params):
    """The SQL for the mentions a text match reads, one per place and
    comment, each with `n`: how many of `words` it uses. A word matches a
    mention the way the ledger's topic does (TOPIC_TEXT_MATCH): in the
    thread's title or among the commenter's dishes or descriptors. Each word
    is a CASE and not a cast of the match, so a mention with no dishes
    counts nought for it instead of making the whole sum null. The caller
    supplies %(sub)s and %(floor)s, adds to the WHERE and gives the order
    that picks a comment's mention."""
    each = []
    for i, word in enumerate(words):
        params[f"w{i}"] = like_pattern(word)
        match = TOPIC_TEXT_MATCH.replace("%(topic)s", f"%(w{i})s")
        each.append(f"case when {match} then 1 else 0 end")
    return f"""
            select distinct on (w.entity_key, w.comment_id)
                   w.entity_key, w.mention_id, k.n,
                   coalesce(nullif(w.author, '[deleted]'), w.comment_id) as person,
                   c.score, c.created_utc
            from mention_weights w
            join mentions m on m.id = w.mention_id
            join comments c on c.id = w.comment_id
            join threads t on t.id = w.thread_id
            join entity_leaderboard l on l.subreddit = w.subreddit and l.entity_key = w.entity_key
            cross join lateral (select {" + ".join(each)} as n) k
            where w.subreddit = %(sub)s
              and k.n >= %(floor)s
              and not {SEARCH_KNOCK}"""


def text_matches(conn, sub, words, loose, include, exclude, show_chains, limit, ids, fetch_all):
    """A search whose text cannot be matched by meaning (a city without
    vectors, a provider or an index that did not answer): the places whose
    comments use `words`, by how many different people did.

    A comment counts when it uses every word. With `loose`, when no comment
    in the city does, the ones that use the most of them together count
    instead: a question typed as a sentence is rarely all in one comment,
    and an empty list for it helps nobody. Both come from the one scan, and
    `need` on every row says how many words a counted comment uses, so the
    caller can say what was matched. The rank is still the one count.

    Knocks are left out and a person is counted as in semantic_matches.
    Returns (entity_key, people, comments, mention_ids, total, need):
    `comments` is every comment counted, one mention each, and `mention_ids`
    names only the `ids` most upvoted of them, since a common word is in
    thousands (text_match_ids pages through the rest); `total` is the number
    of places before `limit`. No index serves this; it is one scan of the
    city's mentions, as a topic is.
    """
    params = {"sub": sub, "limit": limit, "ids": ids, "floor": 1 if loose else len(words)}
    places = _search_place_filters(include, exclude, show_chains, params)
    hits = _text_hits(words, params)
    return fetch_all(conn, f"""
        with hits as ({hits}
              and {places}
            order by w.entity_key, w.comment_id, k.n desc, w.mention_id
        ), best as (
            select max(n) as n from hits
        ), ranked as (
            select h.*, row_number() over (partition by h.entity_key
                                           order by h.score desc nulls last, h.created_utc desc,
                                                    h.mention_id) as rn
            from hits h join best b on h.n = b.n
        )
        select entity_key, count(distinct person)::int as people, count(*)::int as comments,
               coalesce(array_agg(mention_id order by rn) filter (where rn <= %(ids)s),
                        '{{}}') as mention_ids,
               (count(*) over ())::int as total,
               (select n from best)::int as need
        from ranked
        group by entity_key
        order by 2 desc, entity_key
        limit %(limit)s
    """, params)


def text_match_ids(conn, sub, entity_key, words, need, offset, limit, fetch_all):
    """One page of the mentions text_matches counts for one place: a mention
    per comment that uses at least `need` of `words`, in the order its
    `mention_ids` are in, so a count too long to name in the answer can
    still be read to its end."""
    params = {"sub": sub, "key": entity_key, "floor": need, "offset": offset, "limit": limit}
    hits = _text_hits(words, params)
    return fetch_all(conn, f"""
        with hits as ({hits}
              and w.entity_key = %(key)s
            order by w.entity_key, w.comment_id, k.n desc, w.mention_id
        )
        select mention_id from hits
        order by score desc nulls last, created_utc desc, mention_id
        limit %(limit)s offset %(offset)s
    """, params)


def search_board(conn, sub, include, exclude, show_chains, limit, fetch_all, fetch_value):
    """A search with nothing to embed ("italian in brooklyn"): the filtered
    board by how many people brought each place up. Returns (rows, total)."""
    params = {"sub": sub, "limit": limit}
    places = _search_place_filters(include, exclude, show_chains, params)
    total = fetch_value(conn, f"""
        select count(*) from entity_leaderboard l
        where l.subreddit = %(sub)s and {places}
    """, params, default=0)
    rows = fetch_all(conn, f"""
        select l.entity_key, coalesce(l.distinct_authors, 0) as people
        from entity_leaderboard l
        where l.subreddit = %(sub)s and {places}
        order by l.distinct_authors desc nulls last, l.entity_key
        limit %(limit)s
    """, params)
    return rows, total


def search_places(conn, sub, keys, fetch_all):
    """What a result row shows about each place."""
    if not keys:
        return []
    return fetch_all(conn, """
        select l.entity_key, l.official_name, l.cuisine, l.boroughs[1] as borough,
               coalesce(l.distinct_authors, 0) as total_people
        from entity_leaderboard l
        where l.subreddit = %s and l.entity_key = any(%s)
    """, (sub, list(keys)))


def search_evidence(conn, sub, mention_ids, fetch_all):
    """The comments behind a result, in models.Mention's shape, with the
    resolved place each belongs to."""
    if not mention_ids:
        return []
    return fetch_all(conn, f"""
        select w.entity_key, {MENTION_COLUMNS}
        from mention_weights w
        join mentions m on m.id = w.mention_id
        join comments c on c.id = m.comment_id
        join threads t on t.id = c.thread_id
        where w.subreddit = %s and w.mention_id = any(%s)
    """, (sub, list(mention_ids)))


def board_evidence(conn, sub, keys, per_place, fetch_all):
    """The `per_place` most upvoted comments that do not knock each place,
    for a search that ranked by the board and so has no nearest comments."""
    if not keys:
        return []
    return fetch_all(conn, f"""
        select * from (
            select w.entity_key, {MENTION_COLUMNS},
                   row_number() over (partition by w.entity_key
                                      order by c.score desc nulls last, c.created_utc desc,
                                               m.id) as rn
            from mention_weights w
            join mentions m on m.id = w.mention_id
            join comments c on c.id = m.comment_id
            join threads t on t.id = c.thread_id
            where w.subreddit = %s and w.entity_key = any(%s)
              and not {SEARCH_KNOCK}
        ) x where rn <= %s
    """, (sub, list(keys), per_place))


def search_parse_get(conn, sub, query, model, prompt_hash, fetch_value):
    """What the model made of this query before, or None. Keyed on the model
    and the prompt, so changing either asks again instead of serving an
    answer to a different question."""
    return fetch_value(conn, """
        select parse from search_parses
        where subreddit = %s and query = %s and model = %s and prompt_hash = %s
    """, (sub, query, model, prompt_hash))


def search_parse_put(conn, sub, query, model, prompt_hash, parse):
    with conn.cursor() as cur:
        cur.execute("""
            insert into search_parses (subreddit, query, model, prompt_hash, parse)
            values (%s, %s, %s, %s, %s)
            on conflict (subreddit, query, model, prompt_hash) do nothing
        """, (sub, query, model, prompt_hash, Json(parse)))


def search_log_put(conn, sub, query, mode, source, parse, results, ms):
    with conn.cursor() as cur:
        cur.execute("""
            insert into search_log (subreddit, query, mode, source, parse, results, ms)
            values (%s, %s, %s, %s, %s, %s, %s)
        """, (sub, query, mode, source, Json(parse), results, ms))
