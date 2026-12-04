"""The `place` tool: one restaurant, or a few side by side, as the site shows
them, and the comments behind every number.

Every figure comes from the function the restaurant page's route uses
(app/routers/restaurants.py `detail`), and the rating from the same
`ratings_for` + `build_rating` pair, so an answer can never quote a rating the
site does not show. Nothing here recomputes a score; the few things the page
does not have (counts by year, dish opinions, price) are plain counts of
mentions, labelled as such, never a composite.

A typed name is resolved against the city's own names and spellings, and a
name that is ambiguous or unknown comes back as candidates with their keys
rather than as a guess: the model can ask again by key at the cost of a round,
which is cheaper than an answer about the wrong Joe's.

The helpers near the top (time, size, argument checks) are shared with
read.py, the other tool this module's author owns.
"""

import difflib
import json
import re
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal

from psycopg2.errors import QueryCanceled

from .. import dishes as dish_groups
from .. import geo, queries
from ..db import PoolTimeout, STATEMENT_TIMEOUT_MS, connection, fetch_all, fetch_one, fetch_value
from ..models import CATEGORY_VOICE_FILTERS, RATING_CATEGORIES, VOICE_FILTERS
from ..routers.ledger import build_rating, display_name
from ..search import name_key

# --- shared helpers (read.py imports these) ---------------------------------

DEFAULT_MAX_CHARS = 6000
HARD_MAX_CHARS = 30000
# Below this much time left a statement is not worth starting: the loop will
# have given up on the call before its answer arrives.
MIN_SECONDS = 0.3


def remaining(ctx):
    return ctx.deadline - time.monotonic()


@contextmanager
def bounded(ctx):
    """A pooled connection whose statements stop at the call's deadline.

    The pool's 10s statement timeout is per statement; a tool call has one
    deadline for all of them, so the session's timeout is lowered to what is
    left and put back before the connection returns to the pool. If putting
    it back fails the connection is closed instead, so a shortened timeout
    never reaches another request."""
    left = remaining(ctx)
    if left < MIN_SECONDS:
        raise ValueError("this call had no time left to read the database; ask for less, "
                         "or ask again in a new call")
    try:
        with connection() as conn:
            ms = int(min(left, STATEMENT_TIMEOUT_MS / 1000) * 1000)
            with conn.cursor() as cur:
                cur.execute("set statement_timeout = %s", (ms,))
            try:
                yield conn
            finally:
                try:
                    with conn.cursor() as cur:
                        cur.execute("reset statement_timeout")
                except Exception:
                    conn.close()
    except PoolTimeout:
        raise ValueError("the database is busy right now; try the same call again") from None
    except QueryCanceled:
        raise ValueError("the database took longer than this call's time allows; ask for "
                         "less (fewer places or sections, or narrower filters)") from None


def jsonable(v):
    """Database values as JSON can carry them: dates as ISO text, Decimals as
    floats, floats to four places (more digits are noise to a reader)."""
    if isinstance(v, dict):
        return {k: jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [jsonable(x) for x in v]
    if isinstance(v, datetime):
        return v.isoformat(timespec="seconds")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, Decimal):
        return round(float(v), 4)
    if isinstance(v, float):
        return round(v, 4)
    return v


def size(obj):
    """Characters of the reply as the loop will send it."""
    return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str))


def day(v):
    return v.date().isoformat() if isinstance(v, datetime) else v


def clip(text, n):
    """(text cut to n characters, whether it was cut). Cut at a word boundary
    when one is near, so a snippet does not end mid-word."""
    text = text or ""
    if len(text) <= n:
        return text, False
    cut = text[:n]
    space = cut.rfind(" ")
    if space > n * 0.8:
        cut = cut[:space]
    return cut.rstrip() + "…", True


def arg_int(args, name, default, lo, hi):
    v = args.get(name, default)
    if v is None:
        return default
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != int(v):
        raise ValueError(f"{name} must be a whole number from {lo} to {hi}")
    v = int(v)
    if not lo <= v <= hi:
        raise ValueError(f"{name} must be from {lo} to {hi}, not {v}")
    return v


def arg_bool(args, name, default):
    v = args.get(name, default)
    if v is None:
        return default
    if not isinstance(v, bool):
        raise ValueError(f"{name} must be true or false")
    return v


def arg_choice(args, name, choices, default=None):
    v = args.get(name, default)
    if v is None:
        return default
    if v not in choices:
        raise ValueError(f"{name} must be one of {', '.join(map(str, choices))}; got {v!r}")
    return v


def arg_str(args, name, max_len=200):
    v = args.get(name)
    if v is None:
        return None
    if not isinstance(v, str) or not v.strip():
        raise ValueError(f"{name} must be a non-empty string")
    if len(v) > max_len:
        raise ValueError(f"{name} is limited to {max_len} characters")
    return v.strip()


def arg_date(args, name, end=False):
    """YYYY, YYYY-MM or YYYY-MM-DD as the first instant of that period, or the
    first instant after it when `end`, so `until` takes in the whole day,
    month or year it names."""
    v = arg_str(args, name, 10)
    if v is None:
        return None
    m = re.fullmatch(r"(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?", v)
    try:
        if not m:
            raise ValueError
        y, mo, d = int(m[1]), int(m[2] or 1), int(m[3] or 1)
        start = date(y, mo, d)
        if not end:
            return start
        if m[3]:
            return start + timedelta(days=1)
        if m[2]:
            return date(y + (mo == 12), mo % 12 + 1, 1)
        return date(y + 1, 1, 1)
    except ValueError:
        raise ValueError(f"{name} must be a date as YYYY, YYYY-MM or YYYY-MM-DD; got {v!r}") from None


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

    def _busiest(self, keys):
        return sorted(keys, key=lambda k: (-self.mentions(k), k))

    def containing(self, want):
        """Keys with a name that contains `want` as whole words, busiest first."""
        if not want:
            return []
        pattern = re.compile(rf"(^| ){re.escape(want)}( |$)")
        return self._busiest({k for name, keys in self.by_name.items()
                              if pattern.search(name) for k in keys})

    def similar(self, want):
        """Keys with a name spelled nearly like `want`, busiest first. Only
        names of about the same length are compared: difflib over every name
        of a big city is tens of milliseconds, over these a few."""
        if len(want) < 4:
            return []
        pool = [n for n in self.by_name if abs(len(n) - len(want)) <= max(3, len(want) // 3)]
        return self._busiest({k for name in difflib.get_close_matches(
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
    place has this name; these are near it) or "unknown"."""
    index = names(conn, sub)
    if ref in index.places:
        return ref, None
    want = name_key(ref)
    exact = index.by_name.get(want, [])
    containing = [k for k in index.containing(want) if k not in exact]
    if len(exact) == 1:
        top = exact[0]
        if not containing or index.mentions(containing[0]) < OVERSHADOW * max(index.mentions(top), 1):
            return top, None
    near = containing + [k for k in index.similar(want) if k not in exact and k not in containing]
    keys = (exact + index._busiest(near))[:MAX_CANDIDATES]
    if not keys and queries.board_row(conn, sub, ref, fetch_one) is not None:
        # On the board since the names were read (NAMES_TTL).
        return ref, None
    status = "ambiguous" if exact else ("close_matches" if keys else "unknown")
    return None, {"asked": ref, "status": status,
                  "candidates": [index.candidate(k) for k in keys]}


# --- sections ----------------------------------------------------------------

SECTIONS = ("rating", "summary", "price", "location", "dishes", "descriptors", "negatives",
            "trend", "spellings", "aspect_scores", "comments")
DEFAULT_ONE = ("rating", "summary", "price", "location", "dishes", "descriptors", "negatives",
               "trend")
DEFAULT_MANY = ("rating", "summary")

PRICE_NAMES = {-2: "very_cheap", -1: "cheap", 0: "moderate", 1: "expensive", 2: "very_expensive"}
LEVELS = ("overall", "taste", "value", "service", "atmosphere", "wait")

# How a single mention reads overall, by the rating's own tests
# (scoring.sql, rating_mentions `said`): an avoid is negative whatever else
# it says, a bare recommendation is not an opinion, and only a stated level
# is positive, negative or neutral. Module literals: the caller picks a key.
SAID = {
    "negative": "(coalesce(m.avoid, false) or (m.opinion = 'stated' and m.overall_level < 0))",
    "recommendation": "(not coalesce(m.avoid, false) and m.opinion = 'endorse')",
    "positive": "(not coalesce(m.avoid, false) and m.opinion = 'stated' and m.overall_level > 0)",
    "neutral": "(not coalesce(m.avoid, false) and m.opinion = 'stated' and m.overall_level = 0)",
}
SAID_SQL = "case " + " ".join(f"when {sql} then '{name}'" for name, sql in SAID.items()) + " end"
LEVEL_SIGN = {"positive": "> 0", "negative": "< 0", "neutral": "= 0", "any": "is not null"}
# What "with substance" means: the extractor recorded a stated opinion, an
# avoid, a note or an opinion of a dish. What is left out is the bare
# name-drop: a place named in answer to a question, with nothing said of it.
SUBSTANCE = """(m.opinion = 'stated' or coalesce(m.avoid, false)
       or (jsonb_typeof(m.notes) = 'array' and jsonb_array_length(m.notes) > 0)
       or (jsonb_typeof(m.dish_opinions) = 'array' and jsonb_array_length(m.dish_opinions) > 0))"""
FIRSTHAND = "coalesce(m.experience = 'firsthand', m.is_firsthand, false)"
# Each deleted account's comments are their own person, as in the rating.
PERSON = "coalesce(nullif(c.author, '[deleted]'), c.id)"


def site_percent(share):
    """A share as the site prints it: Math.round(share * 100), which rounds
    halves up where Python's round() would round them to even."""
    return None if share is None else int(share * 100 + 0.5)


def _rating(entry):
    """build_rating's Rating, the one the restaurant page shows, with the
    percentage the site prints beside each share (null where it prints
    none: fewer people than the floor, or nobody for or against)."""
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
            c["percent_shown"] = site_percent(c["pct_pos"]) if c["rankable"] else None
            d["categories"][name] = [c[k] for k in CATEGORY_COLUMNS]
    return d


CATEGORY_COLUMNS = queries.CATEGORY_RATING_COLUMNS + ("percent_shown",)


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
    together where the page counts them together."""
    top = queries.top_dishes(conn, sub, key, fetch_all, 10)
    labels, dropped = dish_groups.groups(sub, key)
    tally, names_seen = {}, {}
    for r in fetch_all(conn, DISH_OPINIONS_SQL, (sub, key)):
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
        pos, neg = tally.get(f, (0, 0))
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
    momentum ladder the site's "rising" badge is read from."""
    if not queries.v6_ready(conn, fetch_value):
        return None
    rows = fetch_all(conn, TREND_SQL, (sub, key))
    quarters = [r for r in rows if r["quarter"] is not None]
    by = "quarter" if len(quarters) <= MAX_QUARTERS else "year"
    out = []
    for r in (quarters if by == "quarter" else [r for r in rows if r["quarter"] is None]):
        opinions = r["positive"] + r["negative"]
        r["period"] = f"{r['year']}-Q{r['quarter']}" if by == "quarter" else str(r["year"])
        r["positive_share"] = round(r["positive"] / opinions, 2) if opinions else None
        out.append([r[c] for c in TREND_COLUMNS])
    momentum = [[m["window_days"], round(m["sigma"], 1) if m["sigma"] is not None else None,
                 round(m["recent_volume"] or 0, 1), round(m["expected"] or 0, 1), m["fired"]]
                for m in queries.momentum_windows(conn, sub, key, fetch_all)]
    return {"by_" + by: {"columns": list(TREND_COLUMNS), "rows": out},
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

READING_SQL = """, m.opinion, m.experience, m.avoid, m.overall_level, m.taste_level,
       m.value_level, m.service_level, m.atmosphere_level, m.wait_level, m.price_level,
       m.timeframe, m.trend, m.status, m.dish_opinions, m.notes, m.tags"""


class CommentFilter:
    """The `comments` argument, checked."""

    def __init__(self, a):
        if not isinstance(a, dict):
            raise ValueError("comments must be an object of filters, e.g. {\"sentiment\": \"negative\"}")
        unknown = set(a) - {"voice", "aspect", "sentiment", "firsthand", "substance_only",
                            "contains", "since", "until", "min_upvotes", "include_deleted",
                            "sort", "order", "limit", "offset", "snippet_chars", "extraction",
                            "save_as_set"}
        if unknown:
            raise ValueError(f"comments has no option {', '.join(sorted(unknown))}")
        aspect = a.get("aspect")
        if aspect == "food":
            aspect = "taste"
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
        sort = a.get("sort", "recent")
        self.sort = arg_choice({"sort": sort}, "sort", COMMENT_SORTS)
        self.order = arg_choice(a, "order", ("desc", "asc"), "desc")
        self.limit = arg_int(a, "limit", 10, 0, MAX_COMMENTS)
        self.offset = arg_int(a, "offset", 0, 0, 100000)
        self.snippet_chars = arg_int(a, "snippet_chars", 300, 40, 2000)
        self.extraction = arg_bool(a, "extraction", False)
        self.save_as_set = arg_bool(a, "save_as_set", False)

    def echo(self):
        """The filters that are set, for the reply to state what it counted."""
        keys = ("voice", "aspect", "sentiment", "firsthand", "substance_only", "contains",
                "since", "until", "min_upvotes", "sort")
        out = {k: jsonable(getattr(self, k)) for k in keys
               if getattr(self, k) not in (None, False)}
        if self.until:
            out["until"] = jsonable(self.until - timedelta(days=1))
        if not self.include_deleted:
            out["include_deleted"] = False
        if self.sort in queries.LEVEL_SORTS:
            out["order"] = self.order
        return out


def comment_source(sub, key, f):
    """(FROM ... WHERE ..., params) for a place's comments under `f`.

    Without `voice` it is every live mention of the place, through every
    spelling that resolved to it (PLACE_MENTIONS), so `total` is what the
    site's comment list counts. With `voice` it is exactly the one mention
    per person the rating counted (queries.VOICE_SOURCES), so `total` is the
    number on the card. Every name interpolated comes from a module literal
    picked by a checked key; values are bound."""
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


def reading(r):
    """What the extractor recorded for one mention, with the empty fields
    left out: the shape a model can read at a glance."""
    out = {}
    for k in ("opinion", "experience", "timeframe", "trend", "status"):
        if r.get(k) and r[k] != "none":
            out[k] = r[k]
    levels = {a: r[f"{a}_level"] for a in LEVELS if r.get(f"{a}_level") is not None}
    if levels:
        out["levels"] = levels
    if r.get("avoid"):
        out["avoid"] = True
    if r.get("price_level") in PRICE_NAMES:
        out["price"] = PRICE_NAMES[r["price_level"]]
    dishes = [d for d in (r.get("dish_opinions") or []) if isinstance(d, dict) and d.get("dish")]
    if dishes:
        out["dishes"] = [{k: d[k] for k in ("dish", "level", "avoid")
                          if d.get(k) not in (None, False)} for d in dishes]
    notes = [n.get("text") if isinstance(n, dict) else n for n in (r.get("notes") or [])]
    if any(notes):
        out["notes"] = [n for n in notes if n]
    if r.get("tags"):
        out["tags"] = r["tags"]
    return out


def place_comments(conn, sub, key, f):
    """One page of a place's comments under `f`, with the totals behind it."""
    v6 = queries.v6_ready(conn, fetch_value)
    if not v6 and (f.extraction or f.sort in queries.LEVEL_SORTS or f.aspect or f.substance_only
                   or (f.sentiment and f.sentiment != "any") or f.voice):
        raise ValueError("this database has no v6 extraction, so comments can only be "
                         "listed by date or upvotes, without sentiment, aspect or voice filters")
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
            order by {queries.mention_order("score" if f.sort == "upvotes" else f.sort, f.order)}, m.id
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


def comment_set_rows(conn, sub, key, f):
    """Every matching mention (up to one past SET_ROWS, so truncation shows)
    for ctx.save_set, in the list's own order."""
    base, params = comment_source(sub, key, f)
    if queries.v6_ready(conn, fetch_value):
        said, level = SAID_SQL, "m.overall_level"
    else:
        said, level = "null::text", "null::int"
    with conn.cursor() as cur:
        cur.execute(f"""
            select m.comment_id, m.id, %(key)s::text, c.author, c.score, c.created_utc,
                   {said}, {level}
            {base}
            order by {queries.mention_order("score" if f.sort == "upvotes" else f.sort, f.order)}, m.id
            limit %(cap)s
        """, dict(params, cap=SET_ROWS + 1))
        return cur.fetchall()


SET_COLUMNS = [("comment_id", "text"), ("mention_id", "int8"), ("entity_key", "text"),
               ("author", "text"), ("score", "int4"), ("created_utc", "timestamptz"),
               ("said", "text"), ("overall_level", "int4")]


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
# Room first kept for the notes that say what was cut, which are part of the
# reply too; shrink() takes more if they turn out longer.
NOTE_ROOM = 500


def shrink(reply, budget, key, ident, ops, repeat, gone, how):
    """Shrink `reply` in place until it, with its notes, is within `budget`
    characters, and say in reply["omitted"] what was cut, from which units
    and how to get it back. Shared by both tools.

    reply[key] is the list of units (places, items), ident(unit) names one.
    Each op cuts something from one unit and returns a note, or None when it
    has nothing left to cut there. Each runs once over the units, last first,
    so the first one asked about keeps the most; the ops in `repeat` run
    again until they fit or run dry. Last of all, whole units go from the
    end, under the `gone` note. The notes cannot be measured before the cuts
    they describe, so when they overflow, the cutting runs again with less
    room.
    """
    if size(reply) <= budget:
        return
    before = list(reply.get("omitted", []))
    cut = {}                     # note -> the units it applies to
    room = budget - NOTE_ROOM

    def note(what, unit):
        names = cut.setdefault(what, [])
        if ident(unit) not in names:
            names.append(ident(unit))

    while True:
        changed = False
        for op in ops:
            progressed = True
            while progressed and size(reply) > room:
                progressed = False
                for unit in reversed(reply[key]):
                    did = op(unit)
                    if did:
                        progressed = changed = True
                        note(did, unit)
                        if size(reply) <= room:
                            break
                if op not in repeat:
                    break
            if size(reply) <= room:
                break
        while size(reply) > room and len(reply[key]) > 1:
            note(gone, reply[key].pop())
            changed = True
        if not cut:
            return               # nothing could be cut; the reply is as small as it gets
        cut_size = size(reply)
        reply["omitted"] = before + [f"{what}: {', '.join(reversed(names))}"
                                     for what, names in cut.items()] + [how]
        over = size(reply) - budget
        if over <= 0 or not changed:
            return
        reply["omitted"] = before
        # What the notes take is now known: cut the rest down to what they leave.
        room = cut_size - over


def fit(reply, budget):
    """The place reply within `budget` characters (shrink)."""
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
        "- rating: the site's rating, over the last legend.rating_window_days. pos/neg/neutral = "
        "people whose latest STATED opinion was positive/negative/neutral (one voice per "
        "person); superlative = pos who called it the best; recommenders = people whose "
        "latest word recommends it, including bare recommendations (volume, not rating); "
        "endorse = recommenders whose latest word was a bare name-drop; pct_pos = "
        "pos/(pos+neg); lb = its Wilson lower bound (what the boards rank by); rankable = "
        "enough people for the site to show a percentage; percent_shown = the percentage "
        "the site prints (null when it prints none); busy, badge (consensus, "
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
        "- trend: then versus now: per year, mentions and people, and mentions read as "
        "positive/negative/neutral/recommendation (every mention, not one per person), "
        "about_the_past (verdicts on how it used to be), said_declined/said_improved, "
        "positive_share; plus the momentum windows behind the site's rising badge.\n"
        "- spellings: the typed names merged into this place, with mention counts.\n"
        "- aspect_scores: the older per-aspect scores; slow, rarely needed.\n"
        "- comments: the place's comments, filtered and sorted (see `comments`). Giving "
        "`comments` turns this on.\n"
        "Default include: for one place everything except spellings, aspect_scores and "
        "comments; for several, rating and summary only.\n\n"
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
                    "All filters combine with AND. Without `voice` the list is every "
                    "mention of the place; `total` counts mentions, `comments` distinct "
                    "comments, `people` distinct authors (count people, not comments). Each "
                    "item: id, author, upvotes, date, text (snippet; cut=true and chars when "
                    "longer), said (how the mention reads overall: positive, negative, "
                    "neutral, recommendation, or absent for a bare fact or question), thread "
                    "[id, title], deleted_from_reddit when so."),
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
                                                   "author, score, created_utc, said, "
                                                   "overall_level."},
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
        set_rows, set_truncated = [], False
        for key, row, ref in resolved:
            p = {"basics": _basics(key, row)}
            if ref != key:
                p["basics"]["asked_as"] = ref
            if "rating" in include:
                p["rating"] = _rating(ratings.get(key))
            for section in include:
                if section in ("rating", "comments"):
                    continue
                if remaining(ctx) < MIN_SECONDS:
                    omitted.append(f"{key}: section {section} (out of time; ask for it alone)")
                    continue
                try:
                    got = SECTION_FUNCS[section](conn, ctx.sub, key)
                except QueryCanceled:
                    omitted.append(f"{key}: section {section} (timed out; ask for it alone)")
                    continue
                if got is not None:
                    p[section] = got
            if comments is not None:
                if remaining(ctx) < MIN_SECONDS:
                    omitted.append(f"{key}: comments (out of time; ask again)")
                else:
                    try:
                        p["comments"] = place_comments(conn, ctx.sub, key, comments)
                        if comments.save_as_set and len(set_rows) <= SET_ROWS:
                            rows = comment_set_rows(conn, ctx.sub, key, comments)
                            set_rows += rows
                    except QueryCanceled:
                        omitted.append(f"{key}: comments (timed out; narrow the filters)")
            reply["places"].append(p)

    if comments is not None:
        reply["comment_filters"] = comments.echo()
    if comments is not None and comments.save_as_set and resolved:
        if len(set_rows) > SET_ROWS:
            set_rows, set_truncated = set_rows[:SET_ROWS], True
        about = (f"comments of {', '.join(k for k, _, _ in resolved)} "
                 f"filtered by {json.dumps(comments.echo())}")
        name = ctx.save_set(SET_COLUMNS, set_rows, about[:300])
        reply["set"] = {"name": name, "rows": len(set_rows),
                        "columns": [f"{c} {t}" for c, t in SET_COLUMNS]}
        if set_truncated:
            reply["set"]["truncated_at"] = SET_ROWS
    if not_resolved:
        reply["not_resolved"] = not_resolved
    reply = jsonable(reply)
    if omitted:
        reply["omitted"] = omitted
    fit(reply, budget)
    return reply
