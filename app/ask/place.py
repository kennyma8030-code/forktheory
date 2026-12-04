"""The `place` tool: one restaurant, or a few side by side, as the site shows
them, and the comments behind every number.

Every figure comes from the function the restaurant page's route uses
(app/routers/restaurants.py `detail`), and the rating from the same
`ratings_for` + `build_rating` pair, so an answer can never quote a rating the
site does not show. Nothing here recomputes a score; the few things the page
does not have (counts by quarter, dish opinions, price) are plain counts of
mentions, labelled as such, never a composite.

A typed name is resolved against the city's own names and spellings, and a
name that is ambiguous or unknown comes back as candidates with their keys
rather than as a guess: the model can ask again by key at the cost of a round,
which is cheaper than an answer about the wrong Joe's.

A section the database cannot serve (an old copy without the v6 extraction
or the rating views) is left out with a note, as the site's own routes
degrade, rather than failing the whole call.
"""

import difflib
import json
import re
import threading
import time
from datetime import timedelta

from .. import dishes as dish_groups
from .. import geo, queries
from ..db import fetch_all, fetch_one, fetch_value
from ..models import CATEGORY_VOICE_FILTERS, RATING_CATEGORIES, VOICE_FILTERS
from ..routers.ledger import build_rating, display_name
from ..search import name_key
from .common import (DEFAULT_MAX_CHARS, HARD_MAX_CHARS, PERSON, PRICE_NAMES, READING_SQL, SAID,
                     SAID_SQL, TIMEOUTS, arg_bool, arg_choice, arg_date, arg_int, arg_str,
                     bounded, clip, day, jsonable, reading, shrink, size)

# --- names -------------------------------------------------------------------

MAX_PLACES = 8
MAX_CANDIDATES = 8
# A typed name that names a little-known place exactly, when a place whose
# name contains it is this many times as talked about, is ambiguous rather
# than resolved: "Joe's" should not quietly become a 3-mention "joes".
OVERSHADOW = 5
NAMES_TTL = 600.0
_names = {}                 # sub -> (built_at, _Names)
_names_lock = threading.Lock()   # guards the dict only; never held over a query


class _Names:
    """Every place on a city's board with the spellings that resolve to it,
    as name_key (app/search.py) folds them, so "Katz's", "katzs" and "KATZ'S
    DELICATESSEN" all meet."""

    def __init__(self, rows):
        self.places = {r["entity_key"]: r for r in rows}
        self.by_name = {}
        for r in rows:
            for spelling in {r["entity_key"], r["official_name"], *(r["aliases"] or [])}:
                k = name_key(spelling) if spelling else ""
                if k:
                    keys = self.by_name.setdefault(k, [])
                    if r["entity_key"] not in keys:
                        keys.append(r["entity_key"])
        for keys in self.by_name.values():
            keys.sort(key=lambda k: -(self.places[k]["raw_mentions"] or 0))

    def mentions(self, key):
        return self.places[key]["raw_mentions"] or 0

    def busiest(self, keys):
        return sorted(keys, key=lambda k: (-self.mentions(k), k))

    def containing(self, want):
        """Keys with a name that contains `want` as whole words, busiest first."""
        if not want:
            return []
        pattern = re.compile(rf"(^| ){re.escape(want)}( |$)")
        return self.busiest({k for name, keys in self.by_name.items()
                             if pattern.search(name) for k in keys})

    def similar(self, want):
        """Keys with a name spelled nearly like `want`, busiest first. Only
        names of about the same length are compared: difflib over every name
        of a big city is tens of milliseconds, over these a few."""
        if len(want) < 4:
            return []
        pool = [n for n in self.by_name if abs(len(n) - len(want)) <= max(3, len(want) // 3)]
        return self.busiest({k for name in difflib.get_close_matches(
            want, pool, n=MAX_CANDIDATES, cutoff=0.75) for k in self.by_name[name]})

    def candidate(self, key):
        r = self.places[key]
        out = {"entity_key": key, "name": display_name(r["official_name"], key),
               "cuisine": r["cuisine"], "borough": r["borough"], "mentions": r["raw_mentions"]}
        if r["closed"]:
            out["closed"] = True
        if r["is_chain"]:
            out["chain"] = True
        return out


def names(conn, sub):
    """The city's _Names, kept NAMES_TTL per process. A place new to the board
    since is still found by its exact key (resolve), which reads the board."""
    with _names_lock:
        got = _names.get(sub)
    if got is not None and time.monotonic() - got[0] < NAMES_TTL:
        return got[1]
    built = _Names(queries.all_names(conn, sub, 1, fetch_all))
    with _names_lock:
        _names[sub] = (time.monotonic(), built)
    return built


def forget_names():
    with _names_lock:
        _names.clear()


def resolve(conn, sub, ref):
    """(entity_key, None), or (None, {"asked", "status", "candidates"}) where
    status is "ambiguous" (the name is several places', or one little-known
    place's beside a much busier one containing it), "close_matches" (no
    place has this name; these are near it) or "unknown".

    An exact key the cached names lack is looked up on the board before any
    name matching: the place may be newer than the cache (NAMES_TTL), and a
    key passed back from another tool's reply must not be refused for that.
    """
    index = names(conn, sub)
    if ref in index.places or queries.board_row(conn, sub, ref, fetch_one) is not None:
        return ref, None
    want = name_key(ref)
    exact = index.by_name.get(want, [])
    containing = [k for k in index.containing(want) if k not in exact]
    if len(exact) == 1:
        top = exact[0]
        if not containing or index.mentions(containing[0]) < OVERSHADOW * max(index.mentions(top), 1):
            return top, None
    near = containing + [k for k in index.similar(want) if k not in exact and k not in containing]
    keys = (exact + index.busiest(near))[:MAX_CANDIDATES]
    status = "ambiguous" if exact else ("close_matches" if keys else "unknown")
    return None, {"asked": ref, "status": status,
                  "candidates": [index.candidate(k) for k in keys]}


# --- sections ----------------------------------------------------------------

SECTIONS = ("rating", "summary", "price", "location", "dishes", "descriptors", "negatives",
            "trend", "spellings", "aspect_scores", "comments")
DEFAULT_ONE = ("rating", "summary", "price", "location", "dishes", "descriptors", "negatives",
               "trend")
DEFAULT_MANY = ("rating", "summary")

LEVEL_SIGN = {"positive": "> 0", "negative": "< 0", "neutral": "= 0", "any": "is not null"}
# What "with substance" means: the extractor recorded a stated opinion, an
# avoid, a note or an opinion of a dish. What is left out is the bare
# name-drop: a place named in answer to a question, with nothing said of it.
SUBSTANCE = """(m.opinion = 'stated' or coalesce(m.avoid, false)
       or (jsonb_typeof(m.notes) = 'array' and jsonb_array_length(m.notes) > 0)
       or (jsonb_typeof(m.dish_opinions) = 'array' and jsonb_array_length(m.dish_opinions) > 0))"""
FIRSTHAND = "coalesce(m.experience = 'firsthand', m.is_firsthand, false)"


class Unavailable(Exception):
    """A section this database cannot serve; the call goes on without it."""


def site_percent(share):
    """A share as the site prints it: Math.round(share * 100), which rounds
    halves up where Python's round() would round them to even."""
    return None if share is None else int(share * 100 + 0.5)


CATEGORY_COLUMNS = queries.CATEGORY_RATING_COLUMNS + ("percent_shown",)


def _rating(entry):
    """build_rating's Rating, the one the restaurant page shows, with the
    percentage the site prints beside each share (null where it prints
    none: fewer people than the floor, or nobody for or against). Each
    percentage is taken from the unrounded share, as the site takes it;
    the shares themselves are shown to four places."""
    r = build_rating(entry)
    if r is None:
        return None
    d = jsonable(r.model_dump())
    d.pop("neg_share", None)          # 1 - pct_pos, kept by the API for old clients
    d.pop("window_days")              # the same for every place: stated once, in `legend`
    d["percent_shown"] = site_percent(r.pct_pos) if r.rankable else None
    # Rows under columns named once in `legend`, rather than an object per
    # category: a comparison of eight places then fits the default size.
    cats = d.pop("categories")
    d["categories"] = {}
    for name in RATING_CATEGORIES:
        c = cats.get(name)
        if c is not None:
            raw = r.categories[name]
            c["percent_shown"] = site_percent(raw.pct_pos) if raw.rankable else None
            d["categories"][name] = [c[k] for k in CATEGORY_COLUMNS]
    return d


def _basics(key, row):
    out = {"entity_key": key, "name": display_name(row["official_name"], key),
           "cuisine": row["cuisine"], "boroughs": row["boroughs"],
           "mentions": row["raw_mentions"], "people": row["distinct_authors"],
           "firsthand_mentions": row["firsthand_mentions"],
           "first_seen": day(row["first_seen"]), "last_seen": day(row["last_seen"])}
    if row["is_chain"]:
        out["chain"] = True
    if row["closed"]:
        out["closed"] = True
    if row["momentum_fired"]:
        out["rising"] = True
    if (row["location_count"] or 0) > 1:
        out["location_count"] = row["location_count"]
    return out


def _need_v6(conn):
    if not queries.v6_ready(conn, fetch_value):
        raise Unavailable("this database has no v6 extraction")


def _summary(conn, sub, key):
    s = queries.place_summary(conn, sub, key, fetch_one, fetch_value)
    if not s:
        return None
    return {"text": s["text"], "ai_written_from_comments": s["comment_count"],
            "written": day(s["written_at"])}


PRICE_SQL = f"""
    select m.price_level as level, count(*) as n
    {queries.PLACE_MENTIONS}
    where al.subreddit = %s and al.resolved_key = %s and m.price_level is not null
    group by 1
"""


def _price(conn, sub, key):
    """How commenters described the price, as counts of mentions per level.
    The site has no price; this is what the extractor heard, not a figure."""
    _need_v6(conn)
    rows = fetch_all(conn, PRICE_SQL, (sub, key))
    counts = {PRICE_NAMES[r["level"]]: r["n"] for r in sorted(rows, key=lambda r: r["level"])
              if r["level"] in PRICE_NAMES}
    return {"mentions_by_level": counts} if counts else None


def _location(conn, sub, key):
    pins = geo.locations(sub, key)
    out = {"locations": [{k: v for k, v in p.items() if v is not None} for p in pins[:5]]}
    if len(pins) > 5:
        out["more_locations"] = len(pins) - 5
    if not pins:
        official = queries.official_record(conn, sub, key, fetch_one) or {}
        if official.get("addresses"):
            out["addresses"] = official["addresses"][:5]
    hoods = queries.neighborhoods(conn, sub, key, fetch_all)
    if hoods:
        out["neighborhoods_commenters_named"] = [[h["name"], h["n"]] for h in hoods]
    return out


DISH_OPINIONS_SQL = f"""
    select d->>'dish' as dish,
           case when jsonb_typeof(d->'level') = 'number' then (d->>'level')::numeric end as level,
           coalesce(case when jsonb_typeof(d->'avoid') = 'boolean' then (d->>'avoid')::boolean end,
                    false) as avoid
    {queries.PLACE_MENTIONS}
    cross join lateral jsonb_array_elements(
        case when jsonb_typeof(m.dish_opinions) = 'array' then m.dish_opinions
             else '[]'::jsonb end) d
    where al.subreddit = %s and al.resolved_key = %s
      and jsonb_typeof(d) = 'object' and jsonb_typeof(d->'dish') = 'string'
"""


def _dishes(conn, sub, key):
    """The page's most-mentioned dishes (top_dishes, merged by dishes.py),
    each with how many mentions praised or knocked it, and the dishes most
    knocked that are not among them. The opinions are grouped by the same
    names the page merges, so "pastrami" and "pastrami sandwich" count
    together where the page counts them together. Without the v6
    extraction there are no dish opinions: the page's list alone, with the
    opinion counts null."""
    top = queries.top_dishes(conn, sub, key, fetch_all, 10)
    v6 = queries.v6_ready(conn, fetch_value)
    labels, dropped = dish_groups.groups(sub, key)
    tally, names_seen = {}, {}
    for r in fetch_all(conn, DISH_OPINIONS_SQL, (sub, key)) if v6 else []:
        f = dish_groups.fold(r["dish"])
        if not f or f in dropped:
            continue
        if f in labels:
            names_seen[dish_groups.fold(labels[f])] = labels[f]
            f = dish_groups.fold(labels[f])
        else:
            names_seen.setdefault(f, dish_groups.clean(r["dish"]))
        t = tally.setdefault(f, [0, 0])
        if r["avoid"] or (r["level"] is not None and r["level"] < 0):
            t[1] += 1
        elif r["level"] is not None and r["level"] > 0:
            t[0] += 1
    shown = set()
    most = []
    for d in top:
        f = dish_groups.fold(d["name"])
        shown.add(f)
        pos, neg = tally.get(f, (0, 0)) if v6 else (None, None)
        most.append([d["name"], d["n"], pos, neg])
    knocked = sorted(((names_seen[f], pos, neg) for f, (pos, neg) in tally.items()
                      if f not in shown and neg >= 2), key=lambda x: (-x[2], x[0]))[:5]
    if not most and not knocked:
        return None
    out = {"columns": ["dish", "mentions", "praised", "knocked"], "most_mentioned": most}
    if knocked:
        out["also_knocked"] = [[n, None, pos, neg] for n, pos, neg in knocked]
    return out


def _descriptors(conn, sub, key):
    rows = queries.top_descriptors(conn, sub, key, fetch_all)
    return [[r["name"], r["n"]] for r in rows] or None


def _snippet(row, chars):
    text, cut = clip(row["body"], chars)
    out = {"id": row["comment_id"], "author": row["author"], "upvotes": row["score"],
           "date": day(row["created_utc"]), "text": text}
    if cut:
        out["cut"] = True
    if row.get("was_deleted_later"):
        out["deleted_from_reddit"] = True
    return out


def _negatives(conn, sub, key):
    """standout_negatives, the comments behind the site's warning flag:
    recent, first-hand and harsh, most agreed-with first. Returned whether or
    not the place is flagged, as on the page."""
    rows = queries.standout_negatives(conn, sub, key, 5, fetch_all)
    return [_snippet(r, 240) for r in rows] or None


TREND_SQL = f"""
    select extract(year from c.created_utc)::int as year,
           extract(quarter from c.created_utc)::int as quarter,
           count(*) as mentions,
           count(distinct {PERSON}) as people,
           count(*) filter (where {SAID['positive']}) as positive,
           count(*) filter (where {SAID['negative']}) as negative,
           count(*) filter (where {SAID['neutral']}) as neutral,
           count(*) filter (where {SAID['recommendation']}) as recommendation,
           count(*) filter (where m.timeframe = 'past') as about_the_past,
           count(*) filter (where m.trend = 'declined') as said_declined,
           count(*) filter (where m.trend = 'improved') as said_improved
    {queries.PLACE_MENTIONS}
    where al.subreddit = %s and al.resolved_key = %s
    group by grouping sets ((extract(year from c.created_utc), extract(quarter from c.created_utc)),
                            (extract(year from c.created_utc)))
    order by 1, 2 nulls first
"""
TREND_COLUMNS = ("period", "mentions", "people", "positive", "negative", "neutral",
                 "recommendation", "about_the_past", "said_declined", "said_improved",
                 "positive_share")
# Quarters while a place's mentions fit in this many, years beyond. The
# extraction reaches back to mid-2025, so most places have a handful of
# quarters, where years would give "then versus now" two rows. Both are
# counted in one statement (grouping sets) because people per year cannot be
# added up from people per quarter.
MAX_QUARTERS = 12


def _trend(conn, sub, key):
    """Then against now: each period's mentions by what they said, read with
    the rating's per-mention tests but none of its other rules (every
    mention counts, not one per person, and no time window), plus the
    momentum ladder the site's "rising" badge is read from. `grain` says
    whether the periods are quarters ("2026-Q3") or years ("2026")."""
    _need_v6(conn)
    rows = fetch_all(conn, TREND_SQL, (sub, key))
    quarters = [r for r in rows if r["quarter"] is not None]
    grain = "quarter" if len(quarters) <= MAX_QUARTERS else "year"
    out = []
    for r in (quarters if grain == "quarter" else [r for r in rows if r["quarter"] is None]):
        opinions = r["positive"] + r["negative"]
        r["period"] = f"{r['year']}-Q{r['quarter']}" if grain == "quarter" else str(r["year"])
        r["positive_share"] = round(r["positive"] / opinions, 2) if opinions else None
        out.append([r[c] for c in TREND_COLUMNS])
    momentum = [[m["window_days"], round(m["sigma"], 1) if m["sigma"] is not None else None,
                 round(m["recent_volume"] or 0, 1), round(m["expected"] or 0, 1), m["fired"]]
                for m in queries.momentum_windows(conn, sub, key, fetch_all)]
    return {"grain": grain, "columns": list(TREND_COLUMNS), "rows": out,
            "momentum": {"columns": ["window_days", "sigma", "recent", "expected", "fired"],
                         "rows": momentum}}


def _spellings(conn, sub, key):
    return [[s["entity_key"], s["method"], s["mentions"]]
            for s in queries.spellings(conn, sub, key, fetch_all)] or None


def _aspect_scores(conn, sub, key):
    """The older per-aspect scores (aspect_scores), shrunk toward the city's
    mean. Slow (seconds on a busy place) and not what the page rates by any
    more, so only on request."""
    return [[a["aspect"], a["n_obs"], jsonable(a["raw_mean"]), jsonable(a["city_mean"]),
             jsonable(a["aspect_score"])]
            for a in queries.aspect_detail(conn, sub, key, fetch_all)] or None


SECTION_FUNCS = {"summary": _summary, "price": _price, "location": _location,
                 "dishes": _dishes, "descriptors": _descriptors, "negatives": _negatives,
                 "trend": _trend, "spellings": _spellings, "aspect_scores": _aspect_scores}


# --- comments ----------------------------------------------------------------

COMMENT_SORTS = ("recent", "oldest", "upvotes") + tuple(queries.LEVEL_SORTS)
SENTIMENTS = ("positive", "negative", "neutral", "recommendation", "any")
ASPECTS = RATING_CATEGORIES
MAX_COMMENTS = 50
SET_ROWS = 5000
COMMENT_OPTIONS = ("voice", "aspect", "sentiment", "firsthand", "substance_only", "contains",
                   "since", "until", "min_upvotes", "include_deleted", "sort", "order", "limit",
                   "offset", "snippet_chars", "extraction", "save_as_set")
# The options that decide which comments are counted, as opposed to how a
# page of them is shown: every one the caller set is echoed back.
FILTER_OPTIONS = ("voice", "aspect", "sentiment", "firsthand", "substance_only", "contains",
                  "since", "until", "min_upvotes", "include_deleted")


class CommentFilter:
    """The `comments` argument, checked. A null option means not given."""

    def __init__(self, a):
        if not isinstance(a, dict):
            raise ValueError("comments must be an object of filters, e.g. {\"sentiment\": \"negative\"}")
        unknown = set(a) - set(COMMENT_OPTIONS)
        if unknown:
            raise ValueError(f"comments has no option {', '.join(sorted(unknown))}")
        self.given = {k for k, v in a.items() if v is not None}
        aspect = "taste" if a.get("aspect") == "food" else a.get("aspect")
        self.aspect = arg_choice({"aspect": aspect}, "aspect", ASPECTS)
        self.voice = arg_choice(a, "voice", VOICE_FILTERS)
        self.sentiment = arg_choice(a, "sentiment", SENTIMENTS)
        if self.voice and self.aspect and self.voice not in CATEGORY_VOICE_FILTERS:
            raise ValueError(f"voice {self.voice!r} has no per-aspect list; with an aspect use one of "
                             f"{', '.join(CATEGORY_VOICE_FILTERS)}")
        if self.voice and self.sentiment:
            raise ValueError("voice already picks the side (pos, neg, ...); drop sentiment")
        if self.aspect and self.sentiment == "recommendation":
            raise ValueError("a recommendation has no per-aspect level; drop aspect or "
                             "use sentiment positive")
        self.firsthand = arg_bool(a, "firsthand", None)
        self.substance_only = arg_bool(a, "substance_only", False)
        self.contains = arg_str(a, "contains", 100)
        self.since = arg_date(a, "since")
        self.until = arg_date(a, "until", end=True)
        self.min_upvotes = arg_int(a, "min_upvotes", None, -1000, 100000)
        self.include_deleted = arg_bool(a, "include_deleted", True)
        self.sort = arg_choice(a, "sort", COMMENT_SORTS, "recent")
        self.order = arg_choice(a, "order", ("desc", "asc"), "desc")
        self.limit = arg_int(a, "limit", 10, 0, MAX_COMMENTS)
        self.offset = arg_int(a, "offset", 0, 0, 100000)
        self.snippet_chars = arg_int(a, "snippet_chars", 300, 40, 2000)
        self.extraction = arg_bool(a, "extraction", False)
        self.save_as_set = arg_bool(a, "save_as_set", False)

    def echo(self):
        """Every filter the caller set, whatever its value (firsthand false and
        min_upvotes 0 filter as surely as true and 10), with the sort, so a
        count is never reported without what it was counted under."""
        out = {k: jsonable(getattr(self, k)) for k in FILTER_OPTIONS if k in self.given}
        if "until" in out:
            out["until"] = jsonable(self.until - timedelta(days=1))
        out["sort"] = self.sort
        if self.sort in queries.LEVEL_SORTS:
            out["order"] = self.order
        return out


def comment_source(sub, key, f):
    """(FROM ... WHERE ..., params) for a place's comments under `f`.

    Without `voice` it is every live mention of the place, through every
    spelling that resolved to it (queries.PLACE_MENTIONS), so `total` is what
    the site's comment list counts. With `voice` it is exactly the one
    mention per person the rating counted, picked by the same
    queries.VOICE_SOURCES / CATEGORY_VOICE_SOURCES tests voices_page uses,
    so `total` is the number on the card. voices_page builds its FROM and
    WHERE inline, so the four join lines are repeated here; a
    queries.voice_source(voice, category) returning them would remove the
    copy. Every name interpolated comes from a module literal picked by a
    checked key; values are bound."""
    params = {"sub": sub, "key": key}
    if f.voice:
        if f.aspect:
            table, voice_sql = "place_category_voices", queries.CATEGORY_VOICE_SOURCES[f.voice]
        else:
            table, voice_sql = queries.VOICE_SOURCES[f.voice]
        source = f"""
            from {table} pv
            join mentions m on m.id = pv.mention_id
            join comments c on c.id = pv.comment_id
            join threads  t on t.id = c.thread_id"""
        where = ["pv.subreddit = %(sub)s", "pv.entity_key = %(key)s", voice_sql]
        if f.aspect:
            where.append("pv.category = %(category)s")
            params["category"] = f.aspect
    else:
        source = queries.PLACE_MENTIONS + " join threads t on t.id = c.thread_id"
        where = ["al.subreddit = %(sub)s", "al.resolved_key = %(key)s"]
        if f.aspect:
            where.append(f"m.{f.aspect}_level {LEVEL_SIGN[f.sentiment or 'any']}")
        elif f.sentiment and f.sentiment != "any":
            where.append(SAID[f.sentiment])
    if f.firsthand is not None:
        where.append(FIRSTHAND if f.firsthand else f"not {FIRSTHAND}")
    if f.substance_only:
        where.append(SUBSTANCE)
    if f.contains:
        where.append("c.body ilike %(contains)s")
        params["contains"] = queries.like_pattern(f.contains)
    if f.since:
        where.append("c.created_utc >= %(since)s")
        params["since"] = f.since
    if f.until:
        where.append("c.created_utc < %(until)s")
        params["until"] = f.until
    if f.min_upvotes is not None:
        where.append("c.score >= %(min_upvotes)s")
        params["min_upvotes"] = f.min_upvotes
    if not f.include_deleted:
        where.append("not c.was_deleted_later")
    return f"{source} where {' and '.join(where)}", params


def _check_storage(conn, f):
    """A ValueError the model can act on when `f` needs what this database
    lacks: the v6 extraction for its readings, the rating views for voice."""
    if not queries.v6_ready(conn, fetch_value) and (
            f.extraction or f.sort in queries.LEVEL_SORTS or f.aspect or f.substance_only
            or (f.sentiment and f.sentiment != "any") or f.voice):
        raise ValueError("this database has no v6 extraction, so comments can only be "
                         "listed by date or upvotes, without sentiment, aspect or voice filters")
    if f.voice and not queries.rating_ready(conn, fetch_value):
        raise ValueError("the rating is not built on this database, so there are no voice "
                         "lists; drop voice and use sentiment instead")


def _order(f):
    return queries.mention_order("score" if f.sort == "upvotes" else f.sort, f.order)


def place_comments(conn, sub, key, f):
    """One page of a place's comments under `f`, with the totals behind it."""
    _check_storage(conn, f)
    v6 = queries.v6_ready(conn, fetch_value)
    base, params = comment_source(sub, key, f)
    counts = fetch_one(conn, f"""
        select count(*) as mentions, count(distinct c.id) as comments,
               count(distinct {PERSON}) as people
        {base}
    """, params)
    out = {"total": counts["mentions"], "comments": counts["comments"],
           "people": counts["people"], "offset": f.offset}
    if f.limit and counts["mentions"] > f.offset:
        voice_cols = ", pv.voice, pv.level" if f.voice else ""
        said = f", {SAID_SQL} as said" if v6 else ""
        rows = fetch_all(conn, f"""
            select m.id as mention_id, m.comment_id, c.author, c.score, c.created_utc,
                   c.was_deleted_later, left(c.body, %(chars)s) as body,
                   length(c.body) as body_chars, t.id as thread_id,
                   left(t.title, 90) as thread_title
                   {voice_cols}{said}{READING_SQL if f.extraction else ""}
            {base}
            order by {_order(f)}, m.id
            limit %(limit)s offset %(offset)s
        """, dict(params, chars=f.snippet_chars + 1, limit=f.limit, offset=f.offset))
        items = []
        for r in rows:
            item = _snippet(r, f.snippet_chars)
            if r["body_chars"] > f.snippet_chars:
                item["cut"], item["chars"] = True, r["body_chars"]
            if r.get("said"):
                item["said"] = r["said"]
            if f.voice:
                item["voice"], item["level"] = r["voice"], r["level"]
            item["thread"] = [r["thread_id"], r["thread_title"]]
            if f.extraction:
                item["reading"] = reading(r)
            items.append(item)
        out["items"] = items
        if f.offset + len(items) < counts["mentions"]:
            out["next_offset"] = f.offset + len(items)
    return out


# Named as the search tool's sets name the same things, so the model can join
# them without guessing: person is the rating's (a deleted account's comments
# are each their own person), upvotes the comment's score.
SET_COLUMNS = [("comment_id", "text"), ("mention_id", "int8"), ("entity_key", "text"),
               ("thread_id", "text"), ("person", "text"), ("upvotes", "int4"),
               ("created_utc", "timestamptz"), ("said", "text"), ("overall_level", "int4")]


def comment_set_rows(conn, sub, key, f):
    """Every matching mention (up to one past SET_ROWS, so truncation shows)
    for ctx.save_set, in SET_COLUMNS' order and the list's own order."""
    base, params = comment_source(sub, key, f)
    if queries.v6_ready(conn, fetch_value):
        said, level = SAID_SQL, "m.overall_level"
    else:
        said, level = "null::text", "null::int"
    with conn.cursor() as cur:
        cur.execute(f"""
            select m.comment_id, m.id, %(key)s::text, c.thread_id, {PERSON}, c.score,
                   c.created_utc, {said}, {level}
            {base}
            order by {_order(f)}, m.id
            limit %(cap)s
        """, dict(params, cap=SET_ROWS + 1))
        return cur.fetchall()


# --- fitting -----------------------------------------------------------------

def _trim_lists(p):
    did = False
    for sec, n in (("descriptors", 8), ("spellings", 5), ("negatives", 2)):
        if isinstance(p.get(sec), list) and len(p[sec]) > n:
            p[sec] = p[sec][:n]
            did = True
    d = p.get("dishes")
    if d and len(d["most_mentioned"]) > 5:
        d["most_mentioned"] = d["most_mentioned"][:5]
        did = True
    loc = p.get("location")
    if loc and len(loc.get("locations", [])) > 1:
        loc["more_locations"] = loc.get("more_locations", 0) + len(loc["locations"]) - 1
        loc["locations"] = loc["locations"][:1]
        did = True
    if loc and len(loc.get("neighborhoods_commenters_named", [])) > 3:
        loc["neighborhoods_commenters_named"] = loc["neighborhoods_commenters_named"][:3]
        did = True
    return "lists shortened (dishes, descriptors, locations)" if did else None


def _short_snippets(p):
    c = p.get("comments")
    did = False
    for item in (c or {}).get("items", []):
        if len(item["text"]) > 161:
            item["text"], _ = clip(item["text"], 160)
            item["cut"] = True
            did = True
    for item in p.get("negatives") or []:
        if len(item["text"]) > 121:
            item["text"], _ = clip(item["text"], 120)
            item["cut"] = True
            did = True
    return "comment snippets shortened (read their ids for full text)" if did else None


def _drop(section):
    def op(p):
        if p.get(section) is not None:
            del p[section]
            return f"section {section} left out"
        return None
    return op


def _fewer_comments(p):
    c = p.get("comments")
    if not c or len(c.get("items", [])) <= 1:
        return None
    c["items"].pop()
    c["next_offset"] = c["offset"] + len(c["items"])
    return "fewer comments (page on from next_offset)"


# In order: what is cheapest to lose first. Each op is tried on every place,
# last place first, until the reply fits.
FIT_OPS = [_trim_lists, _short_snippets, _drop("aspect_scores"), _drop("spellings"),
           _drop("descriptors"), _drop("trend"), _drop("location"), _drop("price"),
           _drop("negatives"), _fewer_comments, _drop("dishes"), _drop("summary"),
           _drop("comments")]


def _fewer_candidates(reply, budget):
    """Names not resolved can outweigh the places (eight names, eight
    candidates each): cut their candidates to 3, then to 1, then to none,
    keeping the busiest, before any place is touched."""
    misses = reply.get("not_resolved") or []
    for keep in (3, 1, 0):
        if size(reply) <= budget:
            return
        cut = [m["asked"] for m in misses if len(m["candidates"]) > keep]
        if not cut:
            continue
        for m in misses:
            if len(m["candidates"]) > keep:
                m["more_candidates"] = m.get("more_candidates", 0) + len(m["candidates"]) - keep
                m["candidates"] = m["candidates"][:keep]
        reply.setdefault("omitted", []).append(
            f"candidates cut to {keep} for: {', '.join(cut)} (ask for one name at a time "
            f"to see them all)")


def fit(reply, budget):
    """The place reply within `budget` characters: unresolved names'
    candidates first, then the places (common.shrink)."""
    _fewer_candidates(reply, budget)
    shrink(reply, budget, "places", lambda p: p["basics"]["entity_key"], FIT_OPS,
           (_fewer_comments,), "left out entirely (ask for it in another call)",
           f"all cut to stay under max_chars={budget}; raise max_chars (up to "
           f"{HARD_MAX_CHARS}) or ask for fewer sections or places")


# --- the tool ----------------------------------------------------------------

TOOL = {
    "name": "place",
    "description": (
        "Look closely at one restaurant, or up to 8 side by side, exactly as the site's "
        "restaurant page shows them, and pull the comments behind any number. Use it for "
        "questions about named places: \"is Carbone worth it?\", \"what should I order at "
        "Thai Diner?\", \"has Katz's gone downhill?\", \"Lucali or L'industrie?\".\n\n"
        "Places: give each as its entity_key (from any earlier tool reply) or as a name "
        "as written. A name that is ambiguous or unknown is not guessed: it comes back in "
        "not_resolved with candidates (entity_key, name, cuisine, borough, mentions); call "
        "again with the right key.\n\n"
        "Each place always has `basics` (name, cuisine, boroughs, mentions, people, first/"
        "last seen, chain/closed/rising flags). Sections, via `include`:\n"
        "- rating: the site's rating, over the last legend.rating_window_days. pos/neg/"
        "neutral = people whose latest STATED opinion was positive/negative/neutral (one "
        "voice per person); superlative = pos who called it the best; recommenders = "
        "people whose latest word recommends it, including bare recommendations (volume, "
        "not rating); endorse = recommenders whose latest word was a bare name-drop; "
        "pct_pos = pos/(pos+neg); lb = its Wilson lower bound (what the boards rank by); "
        "rankable = enough people for the site to show a percentage; percent_shown = the "
        "percentage the site prints (null when it prints none); busy, badge (consensus, "
        "overhyped_mixed, hidden_gem); categories = the same for taste, value, service, "
        "atmosphere and wait, one row each under legend.rating_category_columns. null = no "
        "one stated an opinion in the window. Quote these numbers as they are; never "
        "compute your own score.\n"
        "- summary: the stored AI-written description, if the place has one (most do not).\n"
        "- price: mentions per price level the extractor heard (very_cheap..very_expensive).\n"
        "- location: map locations with addresses, and neighbourhoods commenters named.\n"
        "- dishes: most-mentioned dishes with how many mentions praised or knocked each, "
        "and other dishes knocked at least twice.\n"
        "- descriptors: the tags commenters' mentions carry most, with counts.\n"
        "- negatives: up to 5 recent, first-hand, harsh comments (the site's warning flag "
        "evidence).\n"
        "- trend: then versus now, one row per period: by quarter (\"2026-Q3\"), or by year "
        "when the place's mentions span more than 12 quarters; `grain` says which. Each "
        "row: mentions, people, mentions read as positive/negative/neutral/recommendation "
        "(every mention, not one per person), about_the_past (verdicts on how it used to "
        "be), said_declined/said_improved, positive_share. Plus the momentum windows "
        "behind the site's rising badge.\n"
        "- spellings: the typed names merged into this place, with mention counts.\n"
        "- aspect_scores: the older per-aspect scores; slow, rarely needed.\n"
        "- comments: the place's comments, filtered and sorted (see `comments`). Giving "
        "`comments` turns this on.\n"
        "Default include: for one place everything except spellings, aspect_scores and "
        "comments; for several, rating and summary only. A section this database cannot "
        "serve is left out and named in `omitted`.\n\n"
        "Comment snippets carry ids: use the read tool for full text and context. "
        "The reply is kept under max_chars; anything cut is listed in `omitted` with how "
        "to get it."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "places": {
                "type": "array", "minItems": 1, "maxItems": MAX_PLACES,
                "items": {"type": "string"},
                "description": "1 to 8 places, each an entity_key or a name as written "
                               "(\"Katz's\", \"thai diner\").",
            },
            "include": {
                "type": "array", "items": {"type": "string", "enum": list(SECTIONS)},
                "description": "Which sections to return. Omit for the default (see above). "
                               "For a comparison ask only for what you compare, e.g. "
                               "[\"rating\"].",
            },
            "comments": {
                "type": "object",
                "description": (
                    "Return the place's comments (for several places, each its own list). "
                    "All filters combine with AND, and every filter you set is echoed in "
                    "comment_filters. Without `voice` the list is every mention of the "
                    "place; `total` counts mentions, `comments` distinct comments, `people` "
                    "distinct authors (count people, not comments). Each item: id, author, "
                    "upvotes, date, text (snippet; cut=true and chars when longer), said "
                    "(how the mention reads overall: positive, negative, neutral, "
                    "recommendation, or absent for a bare fact or question), thread [id, "
                    "title], deleted_from_reddit when so."),
                "properties": {
                    "voice": {"type": "string", "enum": list(VOICE_FILTERS),
                              "description": "Exactly the people the rating counted, one "
                                             "comment each, so total equals the rating's "
                                             "number: pos, neg, neutral, opinions (pos+neg), "
                                             "superlative, endorse, recommenders, all. With "
                                             "aspect: that category's pos, neg, neutral, "
                                             "opinions or all. Items then carry voice and "
                                             "level, the list's own (the aspect's when "
                                             "aspect is set; `said` stays the overall "
                                             "reading)."},
                    "aspect": {"type": "string", "enum": list(ASPECTS),
                               "description": "Only mentions where the extractor gave this "
                                              "aspect a level; sentiment then picks its "
                                              "sign."},
                    "sentiment": {"type": "string", "enum": list(SENTIMENTS),
                                  "description": "positive / negative / neutral: a stated "
                                                 "opinion (overall, or of `aspect`) of that "
                                                 "sign; an avoid ('skip it') is negative. "
                                                 "recommendation: a bare recommendation, "
                                                 "no stated opinion. any: no filter."},
                    "firsthand": {"type": "boolean",
                                  "description": "true: only people who say they went; "
                                                 "false: only those who did not."},
                    "substance_only": {"type": "boolean",
                                       "description": "Only mentions where the extractor "
                                                      "recorded a stated opinion, an avoid, "
                                                      "a note or a dish opinion: no bare "
                                                      "name-drops."},
                    "contains": {"type": "string",
                                 "description": "Only comments whose text contains this "
                                                "(case-insensitive), e.g. a dish name."},
                    "since": {"type": "string",
                              "description": "From this date: YYYY, YYYY-MM or YYYY-MM-DD."},
                    "until": {"type": "string",
                              "description": "Through the end of this date, month or year."},
                    "min_upvotes": {"type": "integer"},
                    "include_deleted": {"type": "boolean",
                                        "description": "Default true: comments deleted from "
                                                       "Reddit since are kept (their text is "
                                                       "stored; they have no link)."},
                    "sort": {"type": "string", "enum": list(COMMENT_SORTS),
                             "description": "recent (default), oldest, upvotes, or by an "
                                            "extracted level: overall, taste, value, service, "
                                            "atmosphere, wait, price (comments without that "
                                            "level come last)."},
                    "order": {"type": "string", "enum": ["desc", "asc"],
                              "description": "For level sorts: desc highest first (default), "
                                             "asc lowest first."},
                    "limit": {"type": "integer", "minimum": 0, "maximum": MAX_COMMENTS,
                              "description": "Comments per page, default 10. 0 returns "
                                             "only the counts."},
                    "offset": {"type": "integer", "minimum": 0,
                               "description": "Skip this many, to page on (next_offset)."},
                    "snippet_chars": {"type": "integer", "minimum": 40, "maximum": 2000,
                                      "description": "Characters of each comment, default 300."},
                    "extraction": {"type": "boolean",
                                   "description": "Add `reading`: what the extractor recorded "
                                                  "(opinion, experience, levels -2..2, avoid, "
                                                  "dish opinions, notes, tags, price, "
                                                  "timeframe, trend)."},
                    "save_as_set": {"type": "boolean",
                                    "description": "Also save every matching mention (up to "
                                                   "5,000, all places together) as a result "
                                                   "set for the sql tool, with columns "
                                                   "comment_id, mention_id, entity_key, "
                                                   "thread_id, person, upvotes, created_utc, "
                                                   "said, overall_level. The reply's `set` "
                                                   "names the places it holds and any it "
                                                   "could not."},
                },
            },
            "max_chars": {"type": "integer", "minimum": 1000, "maximum": HARD_MAX_CHARS,
                          "description": f"Reply size limit, default {DEFAULT_MAX_CHARS}."},
        },
        "required": ["places"],
    },
}


def _places_arg(args):
    v = args.get("places")
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list) or not v:
        raise ValueError("places must be a list of 1 to 8 entity keys or names")
    if len(v) > MAX_PLACES:
        raise ValueError(f"at most {MAX_PLACES} places per call; split the rest into another call")
    out = []
    for p in v:
        if not isinstance(p, str) or not p.strip() or len(p) > 200:
            raise ValueError("each place must be a non-empty entity key or name of at most 200 characters")
        if p.strip() not in out:
            out.append(p.strip())
    return out


def _guarded(conn, key, what, omitted, run):
    """run(), or None with a note in `omitted` when the call ran out of time
    or the database cannot serve it. A view found missing is rolled back and
    forgotten, as queries.ratings_for does, so the next call looks again."""
    try:
        return run()
    except TIMEOUTS:
        omitted.append(f"{key}: {what} (out of time; ask for it alone)")
    except Unavailable as e:
        omitted.append(f"{key}: {what} ({e})")
    except queries.RATING_MISSING:
        conn.rollback()
        queries.forget_rating_ready()
        omitted.append(f"{key}: {what} (not available on this database)")
    return None


def run(ctx, args):
    if not isinstance(args, dict):
        raise ValueError("arguments must be an object")
    refs = _places_arg(args)
    budget = arg_int(args, "max_chars", DEFAULT_MAX_CHARS, 1000, HARD_MAX_CHARS)
    comments = CommentFilter(args["comments"]) if args.get("comments") is not None else None
    include = args.get("include")
    if include is None:
        include = list(DEFAULT_ONE if len(refs) == 1 else DEFAULT_MANY)
    elif not isinstance(include, list) or any(s not in SECTIONS for s in include):
        raise ValueError(f"include must be a list drawn from {', '.join(SECTIONS)}")
    if "comments" in include and comments is None:
        comments = CommentFilter({})
    if comments is not None and "comments" not in include:
        include = list(include) + ["comments"]

    reply = {"places": []}
    not_resolved, omitted = [], []
    set_rows, in_set, not_in_set = [], [], []
    with bounded(ctx) as conn:
        resolved = []
        for ref in refs:
            key, miss = resolve(conn, ctx.sub, ref)
            if miss:
                not_resolved.append(miss)
                continue
            row = queries.board_row(conn, ctx.sub, key, fetch_one)
            if row is None:
                not_resolved.append({"asked": ref, "status": "unknown", "candidates": []})
                continue
            if key not in [k for k, _, _ in resolved]:
                resolved.append((key, row, ref))

        ratings = {}
        if "rating" in include and resolved:
            ratings = queries.ratings_for(conn, ctx.sub, [k for k, _, _ in resolved],
                                          fetch_all, fetch_value)
            if ratings:
                reply["legend"] = {
                    "rating_window_days": next(iter(ratings.values()))["window_days"],
                    "rating_category_columns": list(CATEGORY_COLUMNS)}
        for key, row, ref in resolved:
            p = {"basics": _basics(key, row)}
            if ref != key:
                p["basics"]["asked_as"] = ref
            if "rating" in include:
                p["rating"] = _rating(ratings.get(key))
            for section in include:
                if section in ("rating", "comments"):
                    continue
                got = _guarded(conn, key, f"section {section}", omitted,
                               lambda: SECTION_FUNCS[section](conn, ctx.sub, key))
                if got is not None:
                    p[section] = got
            if comments is not None:
                got = _guarded(conn, key, "comments", omitted,
                               lambda: place_comments(conn, ctx.sub, key, comments))
                if got is not None:
                    p["comments"] = got
                if comments.save_as_set:
                    rows = None if got is None else _guarded(
                        conn, key, "saved set rows", omitted,
                        lambda: comment_set_rows(conn, ctx.sub, key, comments))
                    if rows is None:
                        not_in_set.append(key)
                    else:
                        in_set.append(key)
                        set_rows += rows
            reply["places"].append(p)

    if comments is not None:
        reply["comment_filters"] = comments.echo()
    if comments is not None and comments.save_as_set:
        reply["set"] = _save_set(ctx, comments, set_rows, in_set, not_in_set)
    if not_resolved:
        reply["not_resolved"] = not_resolved
    reply = jsonable(reply)
    if omitted:
        reply["omitted"] = omitted
    fit(reply, budget)
    return reply


def _save_set(ctx, comments, rows, in_set, not_in_set):
    """Save the places' matching mentions as one set, and say exactly which
    places it holds: a place whose comments could not be read is named as
    missing, in the reply and in the set's own description, never silently
    absent from a set described as all of them."""
    if not in_set:
        return {"saved": False, "reason": "no place's comments could be read",
                "places_missing": not_in_set}
    truncated = len(rows) > SET_ROWS
    rows = rows[:SET_ROWS]
    about = f"comments of {', '.join(in_set)}"
    if not_in_set:
        about += f" (not {', '.join(not_in_set)})"
    about += f" filtered by {json.dumps(comments.echo())}"
    name = ctx.save_set(SET_COLUMNS, rows, about[:300])
    out = {"name": name, "rows": len(rows), "places": in_set,
           "columns": [f"{c} {t}" for c, t in SET_COLUMNS]}
    if not_in_set:
        out["places_missing"] = not_in_set
    if truncated:
        out["truncated_at"] = SET_ROWS
    return out
