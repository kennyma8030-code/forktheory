"""Ask mode's `search` tool: find the comments that bear on a question.

The model sends several wordings at once -- meaning queries, keyword queries
and thread queries -- because no single wording finds everything people said
about "celebrations". Each runs on its own short connection, a few at a time,
and what they find is merged into one set of comments, saved for the session
(ctx.save_set) so the `sql` tool can shape it further and `read` can open any
of it. The reply is compact: counts, which wordings worked, and a preview.

Three kinds of query, because each misses what the others find:

  * Meaning (`queries`): the comments nearest the query's embedding, through
    the HNSW index on comment_embeddings. Only r/FoodNYC is embedded, and only
    its comments that name a place.
  * Keyword (`keywords`): Postgres full-text search on the comment's text,
    in every city and on every comment, whether it names a place or not.
    Needs comments_body_fts_idx (ask_search_schema.sql); until it exists a
    keyword query runs only inside a narrow scope (a few restaurants or a
    saved set), because a scan of one city's comments takes longer than the
    statement timeout (13.7 s for r/FoodNYC, measured 2026-12-03).
  * Thread (`thread_queries`): the threads nearest the query by their title
    and post, through thread_embeddings, and the comments in them that name
    a place. A reply to "where for a birthday dinner?" that says only "Lilia,
    get the pasta" is nowhere near "birthday" by its own words, but it is an
    answer to the question.

Rows are keyed one per (comment, place): a comment naming three places is
three rows, one naming none is a single row with entity_key null. That is
the shape the `sql` tool can group without unnesting, and it lets every
place-level fact (stance, experience, levels) sit on its own row.

Evidence follows the site's rule: a comment whose text is gone ([deleted],
[removed]) is not evidence and never matches; one deleted from Reddit after
it was collected keeps its text and its count, and is marked so that no
permalink is offered for it.

Nothing here invents a combined score. Similarity, keyword rank and thread
similarity are kept apart; a sort orders by one of them and breaks ties with
the next. Grouping by restaurant counts distinct people, and leaves out rows
that knock the place (queries.SEARCH_KNOCK, as the site's own search does),
unless the caller asks for stances explicitly.
"""

import difflib
import json
import logging
import re
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

import psycopg2
import psycopg2.errors

import embedding
import subreddits

from .. import queries
from .. import search as site_search
from ..db import POOL_TIMEOUT, STATEMENT_TIMEOUT_MS, PoolTimeout, fetch_all, fetch_value, transaction
from ..rankcache import RankCache
from .common import PERSON, badge_wording, pooled
from .tools import SearchUnavailable

log = logging.getLogger("uvicorn.error")

# --- bounds ------------------------------------------------------------------
#
# Each meaning query costs a vector scan (nearest 300 in 84 ms, 1,000 in
# 167 ms on production) after one embedding request for the whole call; a
# keyword query with its index is one GIN lookup and a rank of what it finds.
# Six wordings of each kind is more than any question needs, and keeps a call
# that uses them all inside a few seconds.
MAX_QUERIES = {"queries": 6, "keywords": 6, "thread_queries": 3}
QUERY_CHARS = 200
# Candidates per query. Past about 1,000 neighbours the similarity of a
# meaning hit falls to where it is about the topic in general (0.57 at the
# 1,000th against 0.73 at the 300th, for one measured query), so more is
# noise, and 6 x 1,000 already fills a saved set.
PER_QUERY_DEFAULT = 300
PER_QUERY_MAX = 1000
THREADS_DEFAULT = 10
THREADS_MAX = 30
# The most comments one thread gives a thread query, its most upvoted. Of
# r/FoodNYC's 11,110 threads with a place-naming comment (2026-12-03) the
# median has 7 and the 90th percentile 36, but the 1,427 with more than 30
# hold 54% of all such comments and the largest 1,229: without a cap the
# nearest thread, often a generic "my list for a visit" one, took the whole
# per_query before the next thread was read. No similarity floor: the only
# vectors that can be measured without an embedding call are documents', and
# their similarities to each other say nothing about where a query's fall.
PER_THREAD = 30
# Statements one call runs at once, each on its own pooled connection. The
# pre-flight and finishing statements run alone, before and after these.
# Every one is within Ask's share of the pool (common.DB_SLOTS, where the
# arithmetic is), so four searches at once wait for each other there rather
# than take the site's connections.
CONCURRENCY = 2
# The most rows a saved set holds (the contract's cap; the loop would cut
# there too, but then this tool could not say what it cut).
MAX_ROWS = 5000
# A place filter that leaves at most this many comments is searched exactly:
# every comment in it is compared, no index. Measured: 40 popular places'
# comments in 0.3 s by meaning and 7,900 comments in 0.33 s by keyword
# without an index. Past it, the index's scan with the filter is used.
EXACT_SCOPE = 20000
# Time kept back at the end of a call for the statements that turn matches
# into rows and the preview, and the least a query must have left to start.
FINISH_RESERVE = 1.5
MIN_START = 0.5
# The finishing statements stop this far inside the call's deadline, so a
# reply that is coming arrives before the loop stops waiting for it.
FINISH_MARGIN = 0.15


def _finishing(ctx):
    """Seconds a finishing statement (expand, the previews) may run: to the
    call's deadline less FINISH_MARGIN, never past it. Out of time already,
    the call is answered with that rather than a statement that cannot
    finish."""
    left = ctx.deadline - FINISH_MARGIN - time.monotonic()
    if left < 0.2:
        raise ValueError("The search ran out of time before it could finish; use fewer queries "
                         "or a smaller per_query.")
    return left

DEFAULT_MAX_CHARS = 6000
MAX_CHARS = 30000
PREVIEW_DEFAULT = 10
PREVIEW_MAX = 100
SNIPPET_DEFAULT = 160
IDS_DEFAULT = 3

KEYWORD_INDEX = "comments_body_fts_idx"
TS_CONFIG = "english"     # must match the index expression in ask_search_schema.sql

# The vector index is partial on the model key, and the planner only uses it
# when the statement says the key as a literal (SPEC.md, "Embeddings"). It is
# a module constant, never caller input.
MODEL = embedding.MODEL_KEY
assert "'" not in MODEL and "%" not in MODEL, MODEL

# Bodies that are not a comment any more. Such a comment is not evidence on
# any path; a comment deleted *later* keeps its text (was_deleted_later).
GONE = "('[deleted]', '[removed]')"

STANCES = ("pos", "endorse", "neutral", "neg", "none")
GROUPS = ("none", "restaurant", "neighbourhood", "thread")
SORTS = ("people", "closeness", "upvotes", "recency", "matches", "rating")
FIELDS = ("snippet", "levels", "rating")

COLUMNS = [
    ("comment_id", "text"),
    ("entity_key", "text"),          # null: the comment names no place
    ("thread_id", "text"),
    ("person", "text"),              # the author, or the comment id when the account is gone
    ("upvotes", "int4"),
    ("created_utc", "timestamptz"),
    ("deleted_later", "bool"),       # deleted from Reddit since: cite it, but it has no permalink
    ("similarity", "float8"),        # best meaning similarity; null if no meaning query found it
    ("keyword_rank", "float8"),      # best keyword rank; null if no keyword query found it
    ("thread_similarity", "float8"),  # its thread's similarity to a thread query; else null
    ("matched", "text[]"),           # the labels of the queries that found it: m1, k2, t1
    ("stance", "text"),              # pos | endorse | neutral | neg | none; null when no place
    ("experience", "text"),          # firsthand | secondhand | none; null when no place
    ("overall_level", "int4"),       # overall level -2..2 as extracted
    ("value_level", "int4"),
    ("price_level", "int4"),
]
COLUMN_NAMES = [c for c, _ in COLUMNS]


def stance_sql(v6):
    """What a mention says about its place, by the rating's rules (SPEC.md,
    "Rating and recommenders"). The knock is queries.SEARCH_KNOCK itself, so
    "neg" here is exactly what the site's search leaves out; the rest are
    the rating's own readings (queries.SAID), which the place tool's `said`
    uses too. The knock takes in every avoid, so what follows it reads as
    in the rating. Without the v6 columns only a negation is known."""
    if not v6:
        return "case when coalesce(w.is_negated, false) then 'neg' else 'none' end"
    said = queries.SAID
    return f"""case when coalesce({queries.SEARCH_KNOCK}, false) then 'neg'
                    when {said['recommendation']} then 'endorse'
                    when {said['positive']} then 'pos'
                    when {said['neutral']} then 'neutral'
                    else 'none' end"""


# --- the model's documentation -----------------------------------------------

DESCRIPTION = """\
Find Reddit comments that bear on a question, by several wordings at once, and save them as a result set.

Usually your first call. Send every wording you can think of in one call: meaning queries for what people say (["restaurants good for celebrations", "special occasion dinner", "where to go for a birthday"]), keyword queries for words people literally write (["birthday", "anniversary"]), and thread queries for questions people asked as posts (["where to celebrate a birthday"]). They run together and their matches are merged; the reply says how many comments each query found, so you can see which wordings worked.

What comes back:
- `set`: the name of a saved result set holding every matched row (not just the preview), with its columns. One row per (comment, place): a comment naming three places is three rows; a comment naming no place is one row with entity_key null. Count comments with count(distinct comment_id) and people with count(distinct person). Join it in the sql tool by its name, filter later searches to it with within_set, open comments with read.
- totals: comments, distinct people, distinct places matched.
- `queries`: per query its label (m1.., k1.., t1..), how many matched comments it found, whether it hit its per_query cap (more exist), and why it did not run if it did not. If the set had to be cut at 5,000 rows, each query's comments were kept in turn by its own rank, and `in_set` says how many of each made it.
- `preview`: rows grouped or not as you asked, with comment ids to cite or read.
- `notes`: anything that limits the answer (no meaning search for this city, keyword index missing, truncation).

Meaning and thread search cover r/FoodNYC only; in other cities only keyword queries run, and the reply says so. Keyword queries use web-search syntax: words are ANDed, "quoted phrase" matches the phrase, `or` between words, -word excludes; words are stemmed (birthday finds birthdays).

When grouping by restaurant, the count is distinct people, and comments that knock the place (stance neg: an avoid, a negation, or a stated negative verdict) are not counted toward it; they are reported as `knocks`. Pass stances to count exactly the stances you name instead.

Deleted comments: a comment whose text is gone ([deleted] or [removed]) is not evidence and never matches. A comment deleted from Reddit after it was collected keeps its text and counts, as on the site; `deleted_later` marks it (its snippet says so too), and it has no link to cite.

Filters narrow which rows count; all are optional and combine with AND. A narrow filter on a meaning query returns fewer than per_query when the index gives up looking (the query's status says `partial`)."""

INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "queries": {
            "type": "array", "items": {"type": "string"}, "maxItems": MAX_QUERIES["queries"],
            "description": ("Meaning queries: comments whose meaning is nearest each one, whatever "
                            "words they use. Write them as a commenter would put it or as a short "
                            "description (\"cheap omakase that is still good\"). A single string is "
                            f"accepted. Up to {MAX_QUERIES['queries']}. r/FoodNYC only."),
        },
        "keywords": {
            "type": "array", "items": {"type": "string"}, "maxItems": MAX_QUERIES["keywords"],
            "description": ("Keyword queries over the comment's text, any city: words ANDed, "
                            "\"quoted phrase\", `or`, -exclude; stemmed. Finds comments that name "
                            "no place too. Ranked by how densely the words occur. Avoid words in "
                            "nearly every comment (good, place, food): they hit the per_query cap "
                            f"with noise. Up to {MAX_QUERIES['keywords']}."),
        },
        "thread_queries": {
            "type": "array", "items": {"type": "string"}, "maxItems": MAX_QUERIES["thread_queries"],
            "description": ("Meaning queries over thread titles and posts. The comments that name a "
                            "place in the nearest threads are included (at most "
                            f"{PER_THREAD} per thread, most upvoted): replies to \"best spot for a "
                            "birthday dinner?\" answer that question even when their own words do "
                            "not. Helps with broad where-should-I-go questions people post about. "
                            "Adds noise for narrow or specific ones (budget omakase, one dish, one "
                            "place): a generic list thread can be nearest, and every place in it "
                            "comes in, whatever it is. Check `threads` in the reply, and filter "
                            "the set to rows a meaning or keyword query also matched (matched) "
                            f"when in doubt. Up to {MAX_QUERIES['thread_queries']}. r/FoodNYC only."),
        },
        "per_query": {
            "type": "integer", "minimum": 1, "maximum": PER_QUERY_MAX,
            "description": (f"Most comments each query may contribute (default {PER_QUERY_DEFAULT}). "
                            "Meaning queries take the nearest, keyword queries the best ranked, "
                            "thread queries the most upvoted in the nearest threads."),
        },
        "threads_per_query": {
            "type": "integer", "minimum": 1, "maximum": THREADS_MAX,
            "description": f"How many nearest threads each thread query opens (default {THREADS_DEFAULT}).",
        },
        "min_upvotes": {
            "type": "integer",
            "description": ("Only comments with at least this score. Three comments in four have 4 "
                            "upvotes or fewer (37% exactly 1), so a floor above 2-3 discards most of "
                            "the evidence; use it only to find what the subreddit agreed with."),
        },
        "months": {"type": "integer", "minimum": 1, "maximum": 240,
                   "description": "Only comments from the last N months. Not with since."},
        "since": {"type": "string", "description": "Only comments on or after this date, YYYY-MM-DD."},
        "until": {"type": "string", "description": "Only comments before this date, YYYY-MM-DD."},
        "area": {
            "type": "string",
            "description": ("A borough or neighbourhood as the site knows it (\"Brooklyn\", \"west "
                            "village\"). Keeps rows about places there; drops comments naming no place."),
        },
        "cuisine": {
            "type": "string",
            "description": ("A cuisine label as the site knows it (\"Italian\", \"dim sum\"). Keeps "
                            "rows about places of that cuisine; drops comments naming no place. "
                            "Often better as a meaning or keyword query, since most places have "
                            "no cuisine label."),
        },
        "restaurants": {
            "type": "array", "items": {"type": "string"}, "maxItems": 50,
            "description": ("Entity keys (or names) of places: only rows about these places. Use it "
                            "to ask what people said about specific places on a topic."),
        },
        "stances": {
            "type": "array", "items": {"type": "string", "enum": list(STANCES)},
            "description": ("Only rows whose comment takes one of these stances on the place: pos "
                            "(stated a positive verdict), endorse (recommended it without a "
                            "verdict), neutral, neg (avoid, negation or a negative verdict), none "
                            "(named it without an opinion). Positive = [pos, endorse]; a stated "
                            "opinion = [pos, neutral, neg]. Given, grouped counts count exactly "
                            "these stances."),
        },
        "firsthand": {"type": "boolean",
                      "description": "Only rows where the commenter speaks from their own visit."},
        "within_set": {
            "type": "string",
            "description": "A saved set's name (s1, s2..): only comments in it. The set needs a comment_id column.",
        },
        "group_by": {
            "type": "string", "enum": list(GROUPS),
            "description": ("none (default): one preview row per comment. restaurant: one per place, "
                            "counting distinct people. neighbourhood: one per neighbourhood the "
                            "site places each restaurant in. thread: one per thread."),
        },
        "sort": {
            "type": "string", "enum": list(SORTS),
            "description": ("people: distinct people (groups only; their default). closeness: "
                            "meaning similarity, then keyword rank, then thread similarity (the "
                            "default for comments). upvotes: a comment's score, or a group's summed "
                            "score. recency: newest first. matches: how many of this call's queries "
                            "found it. rating: the site's rating lower bound (group_by restaurant only)."),
        },
        "min_people": {"type": "integer", "minimum": 1,
                       "description": "Groups with fewer distinct people are left out of the preview (default 1)."},
        "limit": {"type": "integer", "minimum": 1, "maximum": PREVIEW_MAX,
                  "description": f"Preview rows (default {PREVIEW_DEFAULT}). The set always holds everything."},
        "offset": {"type": "integer", "minimum": 0, "description": "Skip this many preview rows (paging)."},
        "ids_per_group": {"type": "integer", "minimum": 0, "maximum": 20,
                          "description": f"Comment ids shown per group, closest first (default {IDS_DEFAULT})."},
        "fields": {
            "type": "array", "items": {"type": "string", "enum": list(FIELDS)},
            "description": ("Extras per preview row (default [\"snippet\"]; [] for ids and counts "
                            "only): snippet (text of the comment, or of a group's closest comment), "
                            "levels (price and value levels, -2..2; a group's mean and count), "
                            "rating (the site's rating, group_by restaurant only)."),
        },
        "snippet_chars": {"type": "integer", "minimum": 40, "maximum": 600,
                          "description": f"Snippet length (default {SNIPPET_DEFAULT}); centred on a keyword hit."},
        "max_chars": {"type": "integer", "minimum": 1000, "maximum": MAX_CHARS,
                      "description": f"Size cap of this reply in characters (default {DEFAULT_MAX_CHARS})."},
    },
    "required": [],
}

TOOL = {"name": "search", "description": DESCRIPTION, "input_schema": INPUT_SCHEMA}


# --- arguments ---------------------------------------------------------------

@dataclass
class Filters:
    """Which comments and rows count. Comment-level filters (upvotes, dates,
    a saved set) are pushed into every candidate statement; place-level ones
    (keys, stances, firsthand) too, through one correlated lookup per
    candidate, so a query's cap counts only rows that can survive. Both are
    applied again in Python on the expanded rows, where a comment's
    individual places are known."""
    min_upvotes: int = None
    since: datetime = None
    until: datetime = None
    keys: frozenset = None            # places allowed, after every place filter
    stances: tuple = None
    firsthand: bool = False
    set_ids: list = None
    set_name: str = None
    labels: list = field(default_factory=list)   # what each filter was, for the reply

    @property
    def per_place(self):
        """Whether rows must be about a place to count at all."""
        return self.keys is not None or self.stances is not None or self.firsthand


@dataclass
class Query:
    label: str
    kind: str                 # meaning | keyword | thread
    text: str
    status: str = "ok"        # ok | partial | capped | skipped | failed | unavailable | timeout
    why: str = None
    found: dict = field(default_factory=dict)   # comment_id -> score, in the query's own rank order
    threads: list = field(default_factory=list)  # thread queries: (thread_id, sim, title)
    capped: bool = False


def _need(cond, message):
    if not cond:
        raise ValueError(message)


def _int(args, name, lo, hi, default):
    v = args.get(name, default)
    if v is None:
        return default
    _need(isinstance(v, int) and not isinstance(v, bool), f"{name} must be an integer.")
    _need((lo is None or v >= lo) and (hi is None or v <= hi),
          f"{name} must be between {lo} and {hi}." if hi is not None else f"{name} must be at least {lo}.")
    return v


def _strings(args, name, cap):
    v = args.get(name)
    if v is None:
        return []
    if isinstance(v, str):
        v = [v]
    _need(isinstance(v, list) and all(isinstance(x, str) for x in v),
          f"{name} must be a list of strings.")
    out = []
    for x in v:
        x = " ".join(x.split())
        _need(len(x) <= QUERY_CHARS, f"Each of {name} must be at most {QUERY_CHARS} characters.")
        if x and x not in out:
            out.append(x)
    _need(len(out) <= cap, f"At most {cap} {name} per call; split the rest into another call.")
    return out


def _day(args, name):
    v = args.get(name)
    if v is None:
        return None
    _need(isinstance(v, str), f"{name} must be a date like 2025-06-30.")
    try:
        d = date.fromisoformat(v.strip()[:10])
    except ValueError:
        raise ValueError(f"{name} must be a date like 2025-06-30, not {v!r}.") from None
    return datetime(d.year, d.month, d.day, tzinfo=timezone.utc)


def _enum(args, name, allowed, default):
    v = args.get(name, default)
    if v is None:
        return default
    _need(v in allowed, f"{name} must be one of {', '.join(allowed)}.")
    return v


@dataclass
class Plan:
    queries: list
    per_query: int
    threads_per_query: int
    filters: Filters
    group_by: str
    sort: str
    min_people: int
    limit: int
    offset: int
    ids_per_group: int
    fields: tuple
    snippet_chars: int
    max_chars: int
    words: list            # plain keyword words, for centring snippets
    v6: bool = True        # whether the database has the v6 extraction columns


def parse_args(ctx, args):
    """Validate everything that needs no database. Place filters that name
    cuisines, areas or restaurants are resolved later (_resolve_places)."""
    _need(isinstance(args, dict), "Arguments must be a JSON object.")
    unknown = sorted(set(args) - set(INPUT_SCHEMA["properties"]))
    _need(not unknown, f"Unknown parameter(s) {', '.join(unknown)}; "
          f"known: {', '.join(INPUT_SCHEMA['properties'])}.")

    qs = []
    for name, kind, prefix in (("queries", "meaning", "m"), ("keywords", "keyword", "k"),
                               ("thread_queries", "thread", "t")):
        for i, text in enumerate(_strings(args, name, MAX_QUERIES[name]), 1):
            qs.append(Query(f"{prefix}{i}", kind, text))
    _need(qs, "Give at least one of queries, keywords or thread_queries.")

    f = Filters()
    f.min_upvotes = _int(args, "min_upvotes", None, None, None)
    months = _int(args, "months", 1, 240, None)
    f.since, f.until = _day(args, "since"), _day(args, "until")
    _need(not (months and f.since), "Give months or since, not both.")
    if months:
        f.since = datetime.now(timezone.utc) - timedelta(days=round(months * 30.44))
    _need(not (f.since and f.until and f.since >= f.until), "since must be before until.")
    stances = args.get("stances")
    if stances is not None:
        _need(isinstance(stances, list) and stances and all(s in STANCES for s in stances),
              f"stances must be a non-empty list of {', '.join(STANCES)}.")
        f.stances = tuple(dict.fromkeys(stances))
    fh = args.get("firsthand", False)
    _need(isinstance(fh, bool), "firsthand must be true or false.")
    f.firsthand = fh
    within = args.get("within_set")
    if within is not None:
        _need(isinstance(within, str), "within_set must be a set name like s1.")
        rs = ctx.sets.get(within)
        _need(rs is not None, f"No saved set named {within!r}; saved sets: "
              f"{', '.join(ctx.sets) or 'none yet'}.")
        names = [c[0] for c in rs.columns]
        _need("comment_id" in names, f"Set {within} has no comment_id column, so it cannot narrow a search.")
        i = names.index("comment_id")
        f.set_ids = list(dict.fromkeys(r[i] for r in rs.rows if r[i] is not None))
        f.set_name = within

    group_by = _enum(args, "group_by", GROUPS, "none")
    sort = _enum(args, "sort", SORTS, "closeness" if group_by == "none" else "people")
    _need(not (sort == "people" and group_by == "none"),
          "sort people needs a group_by; plain comments sort by closeness, upvotes, recency or matches.")
    _need(not (sort == "rating" and group_by != "restaurant"), "sort rating needs group_by restaurant.")
    fields = args.get("fields", ["snippet"])
    _need(isinstance(fields, list) and all(x in FIELDS for x in fields),
          f"fields must be a list of {', '.join(FIELDS)} (or [] for ids and counts only).")
    _need("rating" not in fields or group_by == "restaurant", "fields rating needs group_by restaurant.")
    if args.get("restaurants") is not None:
        names = args["restaurants"]
        _need(isinstance(names, list) and names and len(names) <= 50
              and all(isinstance(x, str) and x.strip() for x in names),
              "restaurants must be a list of 1 to 50 entity keys.")
    for kind in ("cuisine", "area"):
        v = args.get(kind)
        _need(v is None or (isinstance(v, str) and v.strip()), f"{kind} must be a non-empty string.")

    words = []
    for q in qs:
        if q.kind == "keyword":
            for w in re.findall(r"[^\W_]+(?:['’][^\W_]+)?", q.text.lower()):
                if w != "or" and len(w) > 1 and not re.search(rf"-\"?{re.escape(w)}\b", q.text.lower()):
                    words.append(w)

    return Plan(queries=qs,
                per_query=_int(args, "per_query", 1, PER_QUERY_MAX, PER_QUERY_DEFAULT),
                threads_per_query=_int(args, "threads_per_query", 1, THREADS_MAX, THREADS_DEFAULT),
                filters=f, group_by=group_by, sort=sort,
                min_people=_int(args, "min_people", 1, None, 1),
                limit=_int(args, "limit", 1, PREVIEW_MAX, PREVIEW_DEFAULT),
                offset=_int(args, "offset", 0, None, 0),
                ids_per_group=_int(args, "ids_per_group", 0, 20, IDS_DEFAULT),
                fields=tuple(dict.fromkeys(fields)),
                snippet_chars=_int(args, "snippet_chars", 40, 600, SNIPPET_DEFAULT),
                max_chars=_int(args, "max_chars", 1000, MAX_CHARS, DEFAULT_MAX_CHARS),
                words=list(dict.fromkeys(words)))


# --- the pre-flight: what the database has, and what the filters name ---------

BUSY = "The database was too busy to start this search; try again in a moment."

# What a statement raises when the database is slow or out of reach rather
# than wrong. QueryCanceled is an OperationalError, so it is among these.
_TRANSIENT = (PoolTimeout, psycopg2.OperationalError, psycopg2.InterfaceError)


@contextmanager
def _db(seconds):
    """One pooled connection in one transaction, every statement in it
    capped at `seconds` (and never past the app's statement timeout). The
    connection is within Ask's share of the pool (common.pooled), and the
    wait for it is no longer than the statement would have."""
    with pooled(min(POOL_TIMEOUT, max(0.2, seconds))) as conn, transaction(conn):
        _bounded(conn, seconds)
        yield conn


def _bounded(conn, seconds):
    """Cap the next statements of this transaction at the time left."""
    ms = int(max(0.2, min(STATEMENT_TIMEOUT_MS / 1000, seconds)) * 1000)
    fetch_value(conn, "select set_config('statement_timeout', %s, true)", (str(ms),))


def _vocabulary(sub, deadline):
    """The site search's vocabulary for `sub`, waited for no longer than
    `deadline`. Its first build in a process takes about 14 s (measured on
    production) and cannot be interrupted, so it runs on its own thread and
    is left to finish there and be cached for the next call; this call is
    failed with a retry message instead of being answered without the
    filter it asked for."""
    box = {}

    def load():
        try:
            box["v"] = site_search.vocabulary(sub)
        except BaseException as e:      # handed to the caller below
            box["e"] = e

    t = threading.Thread(target=load, name="ask-search-vocabulary", daemon=True)
    t.start()
    t.join(max(0.0, deadline - time.monotonic()))
    if t.is_alive():
        raise ValueError(f"The site's list of cuisines, areas and place names for r/{sub} is "
                         "still being built (about 15 s, once per server); try again in a few "
                         "seconds, or search for the cuisine or area as a query instead of a filter.")
    if "e" in box:
        if isinstance(box["e"], (psycopg2.Error, PoolTimeout)):
            raise ValueError(BUSY) from None
        raise box["e"]
    return box["v"]


def _vocab_keys(vocab, kind, value):
    """The places the site's search files under a cuisine or an area, by the
    same vocabulary and rules (app/search.py), so "Italian" means here what
    it means in the search box."""
    t = vocab.lookup(site_search.fold(value), (kind,))
    if t is None:
        near = difflib.get_close_matches(site_search.fold(value), list(vocab.terms[kind]), n=5, cutoff=0.6)
        hint = f" Close: {', '.join(vocab.terms[kind][n].label for n in near)}." if near else ""
        raise ValueError(f"The site knows no {kind} {value!r}.{hint} "
                         f"Search for it as a meaning or keyword query instead.")
    return t.label, t.keys


def _preflight(ctx, plan, args, notes):
    """Everything to know before the queries run: whether the database has
    the v6 columns, which places the filters name, whether a place filter
    is narrow enough to search exactly, and whether the keyword index is
    there. Bounded by the call's deadline; a slow or busy database fails
    the call with a retry message rather than an unexplained error.

    Returns (exact, indexed)."""
    f = plan.filters
    finish_by = ctx.deadline - FINISH_RESERVE
    names = args.get("restaurants")
    wanted = list(dict.fromkeys(x.strip() for x in names)) if names else []
    wants_index = any(q.kind == "keyword" for q in plan.queries)
    known, indexed = set(), True
    try:
        with _db(finish_by - time.monotonic()) as conn:
            plan.v6 = queries.v6_ready(conn, fetch_value)
            if wanted:
                known = known_places(conn, ctx.sub, wanted)
            if wants_index:
                indexed = keyword_index_ready(conn)
    except _TRANSIENT:
        raise ValueError(BUSY) from None

    if not plan.v6:
        _need(f.stances is None and not f.firsthand,
              "stances and firsthand need the v6 extraction, which this database does not have; "
              "search without them.")
        if "levels" in plan.fields:
            plan.fields = tuple(x for x in plan.fields if x != "levels")
        notes.append("This database has no v6 extraction, so stance, experience and levels are "
                     "unknown (only negated mentions count as knocks) and the levels field is left out.")

    sets = []
    missing = [k for k in wanted if k not in known]
    vocab = None
    if missing or args.get("cuisine") is not None or args.get("area") is not None:
        vocab = _vocabulary(ctx.sub, finish_by)
    if wanted:
        keys, still = set(known), []
        for k in missing:
            # A name instead of a key ("Katz's"): the search box's own names.
            hit = vocab.names.get(site_search.name_key(k))
            if hit:
                keys.add(hit)
            else:
                still.append(k)
        _need(not still, f"No place in r/{ctx.sub} with key or name {', '.join(map(repr, still))}. "
              "Use entity_key values from a search or the place tool.")
        sets.append(keys)
        f.labels.append(f"restaurants={sorted(keys)}")
    for kind in ("cuisine", "area"):
        v = args.get(kind)
        if v is not None:
            label, keys = _vocab_keys(vocab, kind, v.strip())
            sets.append(set(keys))
            f.labels.append(f"{kind}={label} ({len(keys)} places)")
    if sets:
        f.keys = frozenset(set.intersection(*sets))
        if not f.keys:
            notes.append("No place satisfies all the place filters together, so nothing can match.")

    exact = f.set_ids is not None
    if f.keys is not None and not exact:
        try:
            with _db(finish_by - time.monotonic()) as conn:
                exact = scope_size(conn, ctx.sub, f.keys) <= EXACT_SCOPE
        except _TRANSIENT:
            raise ValueError(BUSY) from None
    return exact, indexed


# --- statements --------------------------------------------------------------

def _comment_where(f, params, alias="c"):
    """The comment-level conditions every candidate statement shares."""
    w = [f"{alias}.subreddit = %(sub)s",
         f"{alias}.body not in {GONE}",
         # The bot's pinned notices are not anyone's experience.
         f"{alias}.author is distinct from 'AutoModerator'"]
    if f.min_upvotes is not None:
        params["min_up"] = f.min_upvotes
        w.append(f"coalesce({alias}.score, 0) >= %(min_up)s")
    if f.since is not None:
        params["since"] = f.since
        w.append(f"{alias}.created_utc >= %(since)s")
    if f.until is not None:
        params["until"] = f.until
        w.append(f"{alias}.created_utc < %(until)s")
    if f.set_ids is not None:
        params["set_ids"] = f.set_ids
        w.append(f"{alias}.id = any(%(set_ids)s)")
    return w


def _mention_passes(f, params, v6):
    """The conditions a mention must meet for its row to count: the same
    list for the per-candidate lookup and for choosing which of a comment's
    mentions of a place becomes its row (expand), so a candidate admitted for
    one mention is never then shown, and dropped, by another."""
    cond = []
    if f.stances is not None:
        params["stances"] = list(f.stances)
        cond.append(f"({stance_sql(v6)}) = any(%(stances)s)")
    if f.firsthand:
        cond.append("m.experience = 'firsthand'")
    return cond


_NOT_EXCLUDED = ("not exists (select 1 from excluded_entities x"
                 " where x.subreddit = w.subreddit and x.entity_key = w.entity_key)")


def _place_lookup(f, params, v6, always=False):
    """A per-comment check that some mention of a counted place passes the
    place-level filters. A scalar subquery and not EXISTS on purpose: the
    planner turns an EXISTS into a hash semi-join over all of mentions, which
    drops the vector index (2.8 s instead of 52 ms, measured), while this
    runs once per candidate the index yields, through mentions_comment_idx."""
    if not (f.per_place or always):
        return []
    cond = ["m.comment_id = c.id", "w.subreddit = %(sub)s", _NOT_EXCLUDED]
    if f.keys is not None:
        params["keys"] = list(f.keys)
        cond.append("w.entity_key = any(%(keys)s)")
    cond += _mention_passes(f, params, v6)
    return [f"""coalesce((select true from mentions m
                   join mention_weights w on w.mention_id = m.id
                   where {' and '.join(cond)} limit 1), false)"""]


def _scope_sql(f, params, exact):
    """The comments an exact search compares: a saved set's, or those of a
    short list of places. None when the search is not narrowed that way."""
    if f.set_ids is not None:
        params["set_ids"] = f.set_ids
        return "select unnest(%(set_ids)s::text[]) as comment_id"
    if f.keys is not None and exact:
        params["keys"] = list(f.keys)
        return """select distinct w.comment_id from mention_weights w
                  where w.subreddit = %(sub)s and w.entity_key = any(%(keys)s)"""
    return None


def meaning_candidates(conn, sub, vec, k, f, exact, v6=True):
    """[(comment_id, similarity)], nearest first.

    Exact when the search is narrowed to a saved set or a short list of
    places: every comment in it is compared, so a narrow filter can never
    starve. Otherwise through the HNSW index with the filters in the same
    statement and iterative scanning on, so the index keeps going past
    filtered-out neighbours (up to hnsw.max_scan_tuples, 20,000 by default)."""
    params = {"sub": sub, "vec": vec, "k": k}
    where = _comment_where(f, params) + _place_lookup(f, params, v6)
    scope = _scope_sql(f, params, exact)
    if scope is not None:
        sql = f"""
            with scope as materialized ({scope}),
            d as materialized (
                select e.comment_id, e.embedding <=> %(vec)s::halfvec({embedding.DIMS}) as distance
                from comment_embeddings e
                join scope s on s.comment_id = e.comment_id
                where e.model = '{MODEL}'
            )
            select d.comment_id, 1 - d.distance as score
            from d join comments c on c.id = d.comment_id
            where {' and '.join(where)}
            order by d.distance, d.comment_id
            limit %(k)s"""
    else:
        with conn.cursor() as cur:
            cur.execute("set local hnsw.iterative_scan = relaxed_order")
        sql = f"""
            select e.comment_id, 1 - (e.embedding <=> %(vec)s::halfvec({embedding.DIMS})) as score
            from comment_embeddings e
            join comments c on c.id = e.comment_id
            where e.model = '{MODEL}' and {' and '.join(where)}
            order by e.embedding <=> %(vec)s::halfvec({embedding.DIMS})
            limit %(k)s"""
    rows = fetch_all(conn, sql, params)
    # relaxed_order may hand rows back slightly out of order.
    return sorted(((r["comment_id"], float(r["score"])) for r in rows), key=lambda x: (-x[1], x[0]))


def keyword_query_shape(conn, text):
    """The part of the query an index can look up: '' when it is only stop
    words, 'T' when nothing in it can be looked up (only excluded words, or
    an `or` with an excluded word). Neither can use the index, and the
    second would read every comment of the city."""
    return fetch_value(conn, f"select querytree(websearch_to_tsquery('{TS_CONFIG}', %s))", (text,), default="")


def keyword_candidates(conn, sub, text, k, f, exact, v6=True):
    """[(comment_id, rank)], best first. ts_rank_cd with normalisation 1
    (divided by 1 + log of the comment's length), so a long rant that says
    the word once does not outrank a short reply about it. With the index,
    one GIN lookup on (subreddit, words); without it, only a scope (a saved
    set or a short list of places) is searched, comment by comment."""
    params = {"sub": sub, "q": text, "k": k}
    tsq = f"websearch_to_tsquery('{TS_CONFIG}', %(q)s)"
    tsv = f"to_tsvector('{TS_CONFIG}', c.body)"
    where = [f"{tsv} @@ {tsq}"] + _comment_where(f, params) + _place_lookup(f, params, v6)
    scope = _scope_sql(f, params, exact)
    head = f"with scope as materialized ({scope})" if scope else ""
    join = "join scope s on s.comment_id = c.id" if scope else ""
    # Enough memory that a common word's bitmap stays exact; a lossy one
    # would recheck, that is re-parse, every comment on its pages.
    fetch_value(conn, "select set_config('work_mem', '32MB', true)")
    rows = fetch_all(conn, f"""
        {head}
        select c.id as comment_id, ts_rank_cd({tsv}, {tsq}, 1) as score
        from comments c {join}
        where {' and '.join(where)}
        order by score desc, c.id
        limit %(k)s""", params)
    return [(r["comment_id"], float(r["score"])) for r in rows]


def thread_candidates(conn, sub, vec, n_threads, k, f, v6=True):
    """([(comment_id, thread_similarity)], [(thread_id, similarity, title)]):
    the comments naming a place in the threads nearest the query, nearest
    thread first and most upvoted first within it."""
    params = {"sub": sub, "vec": vec, "n": n_threads, "k": k}
    where = _comment_where(f, params) + _place_lookup(f, params, v6, always=True)
    with conn.cursor() as cur:
        cur.execute("set local hnsw.iterative_scan = relaxed_order")
    threads = fetch_all(conn, f"""
        select t.thread_id, h.title, 1 - (t.embedding <=> %(vec)s::halfvec({embedding.DIMS})) as sim
        from thread_embeddings t
        join threads h on h.id = t.thread_id
        where t.model = '{MODEL}' and h.subreddit = %(sub)s
        order by t.embedding <=> %(vec)s::halfvec({embedding.DIMS})
        limit %(n)s""", params)
    if not threads:
        return [], []
    params["tids"] = [t["thread_id"] for t in threads]
    params["sims"] = [float(t["sim"]) for t in threads]
    params["per_thread"] = PER_THREAD
    rows = fetch_all(conn, f"""
        with th as (select unnest(%(tids)s::text[]) as thread_id, unnest(%(sims)s::float8[]) as sim),
        ranked as (
            select c.id as comment_id, th.sim as score, c.score as up,
                   row_number() over (partition by th.thread_id
                                      order by c.score desc nulls last, c.id) as n
            from th join comments c on c.thread_id = th.thread_id
            where {' and '.join(where)})
        select comment_id, score from ranked
        where n <= %(per_thread)s
        order by score desc, up desc nulls last, comment_id
        limit %(k)s""", params)
    return ([(r["comment_id"], float(r["score"])) for r in rows],
            [(t["thread_id"], float(t["sim"]), t["title"]) for t in threads])


def known_places(conn, sub, keys):
    """Which of `keys` are places of this city with any counted mention."""
    return {r["entity_key"] for r in fetch_all(conn, """
        select distinct entity_key from mention_weights
        where subreddit = %s and entity_key = any(%s)
    """, (sub, list(keys)))}


def scope_size(conn, sub, keys):
    """How many comments name any of `keys`, to choose exact or indexed."""
    return fetch_value(conn, """
        select count(distinct comment_id) from mention_weights
        where subreddit = %s and entity_key = any(%s)
    """, (sub, list(keys)), default=0)


# Whether the keyword index is there, kept briefly: after a drop for a
# rebuild, a worker that still believed in it would send whole-city scans to
# the statement timeout, so the answer is short-lived either way, and a
# keyword query that times out drops it at once (_recheck_index).
INDEX_TTL = 30.0
_INDEX = RankCache(INDEX_TTL, 4, 5.0, timeout_error=lambda: psycopg2.errors.QueryCanceled(
    "waited too long for another request's check of the keyword index"))


def keyword_index_ready(conn):
    """Whether comments_body_fts_idx exists and is valid. A concurrent build
    that failed leaves an INVALID index, which the planner ignores, so that
    reads as missing."""
    return _INDEX.get(KEYWORD_INDEX, lambda: bool(fetch_value(conn, """
        select coalesce(bool_and(i.indisvalid and i.indisready), false)
        from pg_index i join pg_class x on x.oid = i.indexrelid
        where x.relname = %s
    """, (KEYWORD_INDEX,), default=False)))


def forget():
    """Drop what this module keeps between calls. For tests, which build
    and drop the index under a running process."""
    _INDEX.clear()
    site_search.forget_vectors()


def expand(conn, sub, ids, f, v6=True):
    """Every matched comment as its rows: one per place it names, or one
    with no place. Of several mentions of one place in a comment (two
    spellings that resolve together) the row is the one that passes the
    place-level filters (_mention_passes), then a stated one, then the
    first. Mentions of excluded entities are not places here; a comment
    whose text is gone is not here at all."""
    if not ids:
        return []
    params = {"sub": sub, "ids": list(ids)}
    passes = " and ".join(_mention_passes(f, params, v6))
    passes = f"({passes}) desc," if passes else ""     # ORDER BY refuses a bare constant
    if v6:
        cols = "m.experience, m.overall_level, m.value_level, m.price_level"
        stated = "(m.opinion = 'stated') desc,"
    else:
        cols = ("null::text as experience, null::int as overall_level, null::int as value_level, "
                "null::int as price_level")
        stated = ""
    return fetch_all(conn, f"""
        select c.id as comment_id, c.thread_id,
               {PERSON} as person,
               c.score as upvotes, c.created_utc, c.was_deleted_later as deleted_later,
               p.entity_key, p.stance, p.experience, p.overall_level, p.value_level, p.price_level
        from comments c
        left join lateral (
            select distinct on (w.entity_key) w.entity_key, {stance_sql(v6)} as stance, {cols}
            from mentions m
            join mention_weights w on w.mention_id = m.id
            where m.comment_id = c.id and w.subreddit = %(sub)s and {_NOT_EXCLUDED}
            order by w.entity_key, {passes} {stated} m.id
        ) p on true
        where c.id = any(%(ids)s) and c.subreddit = %(sub)s and c.body not in {GONE}
    """, params)


def bodies(conn, ids):
    if not ids:
        return {}
    return {r["id"]: r["body"] for r in fetch_all(conn, "select id, body from comments where id = any(%s)",
                                                  (list(ids),))}


def thread_titles(conn, ids):
    if not ids:
        return {}
    return {r["id"]: r["title"] for r in fetch_all(conn, "select id, title from threads where id = any(%s)",
                                                   (list(ids),))}


def place_info(conn, sub, keys):
    from ..routers.ledger import display_name
    return {r["entity_key"]: {"name": display_name(r["official_name"], r["entity_key"]),
                              "borough": r["borough"]}
            for r in queries.search_places(conn, sub, keys, fetch_all)}


def neighbourhoods(conn, sub, keys):
    """Each place's neighbourhood as the site shows it (the one commenters
    name most), else its borough."""
    hoods = {r["entity_key"]: r["name"] for r in queries.top_neighborhoods(conn, sub, keys, fetch_all)}
    info = place_info(conn, sub, [k for k in keys if k not in hoods])
    for k, i in info.items():
        if i["borough"]:
            hoods[k] = i["borough"]
    return hoods


def ratings(conn, sub, keys):
    return queries.ratings_for(conn, sub, keys, fetch_all, fetch_value)


# --- embedding ---------------------------------------------------------------

class EmbedFailed:
    """What embed_texts gives for a text this question may not pay to embed
    (its embedding budget is used up). Not the provider's doing, so the
    query fails on its own and the call goes on."""

    def __init__(self, why):
        self.why = why


class EmbedDown(Exception):
    """The provider would not embed the texts: it timed out, failed every
    attempt, or refused the key or the account. `timed_out` when the
    request's window ran out rather than its attempts; `why` is for the log
    and the trace, never the reader."""

    def __init__(self, why, timed_out=False):
        super().__init__(why)
        self.why = why
        self.timed_out = timed_out


# The embedding request's bounds on this path: one window of EMBED_SECONDS
# for the whole request, retries included. The first attempt may use all of
# it, so a provider that takes 6-8 s still answers (OpenRouter answered
# slower than 3 s on 2026-12-04 and 12-05, when each attempt had 3 s and
# every question went without meaning search). One that fails fast (a
# dropped connection, a 5xx) leaves the rest of the window for another
# attempt, up to EMBED_ATTEMPTS, and none starts with less than
# EMBED_MIN_ATTEMPT left. A search call has ASK_TOOL_SECONDS (20 by default)
# less FINISH_RESERVE and MIN_START, about 18 s once its pre-flight has run,
# so the window fits with time after it for the vector scans and the
# finishing statements; a call with less time left gets a shorter window
# (_run_queries).
EMBED_SECONDS = 10.0
EMBED_ATTEMPTS = 3
EMBED_PAUSE = 0.5
EMBED_MIN_ATTEMPT = 2.0


# The most one question may spend on embedding its wordings. At $0.01 per
# million tokens (embedding.PRICE_PER_TOKEN) a wording costs about $0.0000005,
# so this is a few thousand wordings: a bound on a runaway, never reached by
# a real question. Two searches in one round can each reserve what is left,
# so the cap can be passed by at most one more call's estimate.
EMBED_USD_PER_REQUEST = 0.001


def _embed_for(ctx, texts, seconds):
    """embed_texts under this question's embedding cap, with what it cost
    reported to the loop (ctx.spend), so it reaches usage.usd, the log row
    and the daily total. A ctx without spend (a test's) is not capped by
    the question, only by EMBED_USD_PER_REQUEST."""
    spent = getattr(ctx, "spent", None)
    room = EMBED_USD_PER_REQUEST - (spent("embedding") if callable(spent) else 0.0)
    budget = embedding.Budget(max(0.0, room))
    try:
        return embed_texts(texts, budget, seconds=seconds)
    finally:
        spend = getattr(ctx, "spend", None)
        if callable(spend) and budget.spent:
            spend(budget.spent, "embedding")


def embed_texts(texts, budget=None, seconds=EMBED_SECONDS):
    """{text: pgvector literal or EmbedFailed} for distinct `texts`, in one
    request for every text not already kept. Same model, instruction and cut
    as embedding.embed_query, which embeds one text a request, within a
    window of `seconds` for every attempt together (EMBED_ATTEMPTS,
    EMBED_PAUSE, EMBED_MIN_ATTEMPT). Vectors are kept in app/search.py's
    store (peek_vector, put_vector), so a wording the search box or an
    earlier call embedded costs nothing, and a model that retries a wording
    does not pay for it again. `budget` (embedding.Budget) caps and records
    the spend.

    Raises EmbedDown when the provider will not give the vectors. Attempts
    are made here, one embed_batch attempt at a time, because each gets the
    time the window has left rather than a fixed share of it."""
    out, todo = {}, []
    for t in dict.fromkeys(texts):
        vec = site_search.peek_vector(t)
        if vec is not None:
            out[t] = vec
        else:
            todo.append(t)
    if not todo:
        return out
    budget = budget or embedding.Budget(EMBED_USD_PER_REQUEST)
    inputs = [embedding.format_query(t) for t in todo]
    end = time.monotonic() + seconds
    # `answered` is whether the provider ever came back with an error before
    # its attempt's time was up: then running out of window afterwards is
    # still the provider failing, not only being slow.
    pairs, last, ran_out, answered, tries = None, None, False, False, 0
    for attempt in range(EMBED_ATTEMPTS):
        if attempt:
            if end - time.monotonic() - EMBED_PAUSE < EMBED_MIN_ATTEMPT:
                ran_out = True
                break
            time.sleep(EMBED_PAUSE)
        left = end - time.monotonic()
        if left <= 0:
            ran_out = True
            break
        sent = time.monotonic()
        tries += 1
        try:
            pairs = embedding.embed_batch(inputs, budget, attempts=1, timeout=left)
            break
        except embedding.BudgetExceeded as e:
            log.warning("ask search embedding cap reached: %s", e)
            return dict(out, **{t: EmbedFailed("this question's embedding budget is used up") for t in todo})
        except embedding.InputRejected as e:
            raise EmbedDown(f"the embedding provider rejected the request: {str(e)[:200]}") from None
        except embedding.ServiceError as e:
            if e.refused:
                raise EmbedDown(f"the embedding provider refused the key or account: {str(e)[:200]}") from None
            last = str(e)[:200]
        except (embedding.EmbedError, ValueError) as e:
            last = f"{type(e).__name__}: {str(e)[:200]}"
        answered = answered or time.monotonic() - sent < left - 0.1
    if pairs is None:
        if ran_out and not answered:
            raise EmbedDown(f"the embedding provider did not answer within {seconds:.1f} s"
                            + (f" (last error: {last})" if last else ""), timed_out=True)
        raise EmbedDown(f"the embedding provider failed {tries} attempt{'s' if tries != 1 else ''}: {last}")
    bad = None
    for t, (vec, err) in zip(todo, pairs):
        if err:
            bad = bad or f"the embedding provider sent an unusable vector: {err}"
            continue
        out[t] = embedding.to_pgvector(vec)
        site_search.put_vector(t, out[t])
    if bad:
        raise EmbedDown(bad)
    return out


# --- running the queries -----------------------------------------------------

@dataclass
class Outcome:
    """What one query came back with. Returned from its worker thread and
    copied onto the Query by the calling thread only, so a query still
    running after the call gave up on it can never change the reply."""
    status: str = "ok"
    why: str = None
    found: list = field(default_factory=list)
    threads: list = field(default_factory=list)


def _names_vectors(e):
    """Whether a database error is about the vector storage itself (a
    database without pgvector, its tables, or its index settings), the
    same test app/search.py makes before it says "no vectors"."""
    said = str(e)
    return any(s in said for s in ("comment_embeddings", "thread_embeddings", "vector", "hnsw"))


def _run_one(q, sub, plan, finish_by, exact, vectors, short):
    """One query from start to end. Waits for the call's one embedding
    request holding no connection, and starts no statement once the call
    is out of time.

    A meaning or thread query whose embedding the provider would not give
    comes back "down", which ends the call (_run_queries). Only when the
    window was cut short by the call's own deadline (`short`) is running out
    of time this call's problem rather than the provider's, and then it is
    an ordinary "timeout"."""
    f = plan.filters
    vec = None
    if q.kind in ("meaning", "thread"):
        try:
            vec = vectors.result(timeout=max(0.0, finish_by - MIN_START - time.monotonic()))[q.text]
        except FutureTimeout:
            # The request overran its own window (a timeout bounds each read,
            # not the whole response).
            down = EmbedDown("the embedding provider did not answer in time", timed_out=True)
        except EmbedDown as e:
            down = e
        else:
            down = None
        if down is not None:
            if down.timed_out and short:
                return Outcome("timeout", "the embedding did not come back in the time this call had left")
            return Outcome("down", down.why)
        if isinstance(vec, EmbedFailed):
            return Outcome("failed", vec.why)
    if time.monotonic() > finish_by - MIN_START:
        return Outcome("skipped", "no time left in this call")
    out = Outcome()
    try:
        with _db(finish_by - time.monotonic()) as conn:
            if q.kind == "meaning":
                out.found = meaning_candidates(conn, sub, vec, plan.per_query, f, exact, plan.v6)
            elif q.kind == "thread":
                out.found, out.threads = thread_candidates(conn, sub, vec, plan.threads_per_query,
                                                           plan.per_query, f, plan.v6)
            else:
                shape = keyword_query_shape(conn, q.text)
                if shape in ("", "T"):
                    return Outcome("skipped", "only stop words" if shape == "" else
                                   "nothing in it to look for: every word is excluded, or an `or` "
                                   "joins a -word; give at least one plain word")
                out.found = keyword_candidates(conn, sub, q.text, plan.per_query, f, exact, plan.v6)
    except psycopg2.errors.QueryCanceled:
        return Outcome("timeout", "the statement ran out of time; narrow it with filters or fewer queries")
    except _TRANSIENT as e:
        log.warning("ask search query lost its connection: %s: %s", type(e).__name__, str(e)[:200])
        return Outcome("failed", "the database was busy or unreachable; try again")
    except psycopg2.Error as e:
        if q.kind != "keyword" and _names_vectors(e):
            log.warning("ask search has no vectors to read: %s", type(e).__name__)
            return Outcome("unavailable", "this database has no embeddings")
        log.error("ask search %s query failed: %s: %s", q.kind, type(e).__name__, str(e)[:300],
                  exc_info=True)
        return Outcome("failed", "the database refused this query (logged); try again later")
    if len(out.found) >= plan.per_query:
        out.status = "capped"
    elif q.kind == "meaning" and not exact and (f.per_place or f.min_upvotes or f.since or f.until):
        # The index stops after hnsw.max_scan_tuples candidates; with a
        # narrow filter that can be before per_query were found.
        out.status = "partial"
        out.why = "the filters are narrow and the index stopped looking; there may be more"
    return out


TIME_NOTE = ("Some queries did not finish in the time this call had; send them again in another "
             "call, or with fewer queries or a smaller per_query.")


def _run_queries(ctx, plan, notes, exact, indexed):
    """Run every query that can run here, CONCURRENCY at a time, and mark
    the rest with why not. Keyword queries go first: they need no
    embedding, so they run while the one embedding request is out."""
    finish_by = ctx.deadline - FINISH_RESERVE
    home = ctx.sub == subreddits.HOME
    runnable = []
    for q in plan.queries:
        if q.kind in ("meaning", "thread") and not home:
            q.status, q.why = "unavailable", f"meaning search covers r/{subreddits.HOME} only"
        elif q.kind == "keyword" and not indexed and not exact:
            q.status = "unavailable"
            q.why = (f"keyword search over a whole city needs the index {KEYWORD_INDEX}, "
                     "not built yet; it works narrowed by restaurants or within_set")
        else:
            runnable.append(q)
    if not home and any(q.kind in ("meaning", "thread") for q in plan.queries):
        notes.append(f"Meaning and thread search cover r/{subreddits.HOME} only, so for r/{ctx.sub} "
                     "only the keyword queries ran.")
    if any(q.kind == "keyword" and q.status == "unavailable" for q in plan.queries):
        notes.append("Keyword search over a whole city is not available yet (its index is not "
                     "built); narrowed by restaurants or a saved set it still runs.")
    if not runnable:
        return
    if time.monotonic() > finish_by - MIN_START:
        for q in runnable:
            q.status, q.why = "skipped", "no time left in this call"
        notes.append(TIME_NOTE)
        return

    runnable.sort(key=lambda q: q.kind != "keyword")
    texts = list(dict.fromkeys(q.text for q in runnable if q.kind != "keyword"))
    # The embedding gets its whole window when the call has time for it,
    # else what the call has left; only then is its running out of time the
    # call's, not the provider's (_run_one).
    window = min(EMBED_SECONDS, finish_by - MIN_START - time.monotonic())
    short = window < EMBED_SECONDS
    embedder = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ask-search-embed")
    pool = ThreadPoolExecutor(max_workers=CONCURRENCY, thread_name_prefix="ask-search")
    vectors = embedder.submit(_embed_for, ctx, texts, window) if texts else None
    futures = {pool.submit(_run_one, q, ctx.sub, plan, finish_by, exact, vectors, short): q
               for q in runnable}
    done, pending, down = [], set(futures), None
    watching = pending | ({vectors} if vectors else set())
    try:
        # Each query as it finishes, and the embedding itself, so a provider
        # failure ends the call at once instead of after the keyword queries
        # (which may be holding both workers) it would throw away.
        while pending and down is None:
            finished, watching = wait(watching, timeout=max(0.0, finish_by - time.monotonic()),
                                      return_when=FIRST_COMPLETED)
            if not finished:
                break
            for fut in finished:
                if fut is vectors:
                    e = fut.exception()
                    if isinstance(e, EmbedDown) and not (e.timed_out and short):
                        down = e.why
                    continue
                pending.discard(fut)
                done.append(fut)
                out = fut.result()              # a bug in a query surfaces here
                if out.status == "down":
                    down = out.why
    finally:
        # Running ones finish on their own, under their statement timeout;
        # nothing waits for them.
        pool.shutdown(wait=False, cancel_futures=True)
        embedder.shutdown(wait=False)
    if down is not None:
        # Meaning search was asked for and cannot be had. The question ends
        # here (loop.SEARCH_DOWN) rather than going on with keywords alone,
        # which answered every question silently worse while the provider
        # was slow.
        log.warning("ask search: no embedding, so the question ends: %s", down)
        raise SearchUnavailable(down)
    for fut in pending:
        q = futures[fut]
        q.status, q.why = "timeout", "did not finish in the time this call had"
    for fut in done:
        q, out = futures[fut], fut.result()
        q.status, q.why, q.threads = out.status, out.why, out.threads
        q.found = dict(out.found)
        q.capped = out.status == "capped"
    if any(q.status in ("timeout", "skipped") and q.why and "time" in q.why for q in plan.queries):
        notes.append(TIME_NOTE)
    if not exact and any(q.kind == "keyword" and q.status == "timeout" for q in plan.queries):
        _recheck_index(ctx, plan, notes)


def _recheck_index(ctx, plan, notes):
    """A whole-city keyword query that timed out may have run without its
    index (dropped for a rebuild since it was last seen): ask again now,
    rather than let every call for the next INDEX_TTL seconds do the same."""
    _INDEX.discard(KEYWORD_INDEX)
    try:
        with _db(min(2.0, max(0.2, ctx.deadline - time.monotonic()))) as conn:
            ready = keyword_index_ready(conn)
    except _TRANSIENT:
        return
    if not ready:
        for q in plan.queries:
            if q.kind == "keyword" and q.status == "timeout":
                q.status = "unavailable"
                q.why = f"the index {KEYWORD_INDEX} is not there (being rebuilt?); try again later"
        notes.append("Keyword search's index is missing just now, so whole-city keyword queries "
                     "cannot run; narrowed by restaurants or a saved set they still do.")


# --- merging, filtering, grouping --------------------------------------------

def _rows(plan, queries_run, expanded):
    """The final rows: expanded comments with what found them, after every
    filter, as dicts in COLUMNS order."""
    f = plan.filters
    hits = {}
    for q in queries_run:
        col = {"meaning": "similarity", "keyword": "keyword_rank", "thread": "thread_similarity"}[q.kind]
        for cid, score in q.found.items():
            h = hits.setdefault(cid, {"similarity": None, "keyword_rank": None,
                                      "thread_similarity": None, "matched": []})
            if h[col] is None or score > h[col]:
                h[col] = score
            h["matched"].append(q.label)
    set_ids = set(f.set_ids) if f.set_ids is not None else None
    out = []
    for r in expanded:
        h = hits.get(r["comment_id"])
        if h is None:
            continue
        if f.min_upvotes is not None and (r["upvotes"] or 0) < f.min_upvotes:
            continue
        if f.since is not None and r["created_utc"] < f.since:
            continue
        if f.until is not None and r["created_utc"] >= f.until:
            continue
        if set_ids is not None and r["comment_id"] not in set_ids:
            continue
        if r["entity_key"] is None:
            if f.per_place:
                continue
        else:
            if f.keys is not None and r["entity_key"] not in f.keys:
                continue
            if f.stances is not None and r["stance"] not in f.stances:
                continue
            if f.firsthand and r["experience"] != "firsthand":
                continue
        row = dict(r, **h)
        row["matched"] = sorted(h["matched"], key=_label_order)
        out.append(row)
    return out


def _label_order(label):
    return ("mkt".index(label[0]), int(label[1:]))


def _desc(v):
    """A sort key part: larger first, None last."""
    return (v is None, -(v or 0))


def _closeness(x):
    return (_desc(x.get("similarity")), _desc(x.get("keyword_rank")), _desc(x.get("thread_similarity")))


def _comment_key(sort):
    def key(c):
        if sort == "upvotes":
            head = (_desc(c["upvotes"]),)
        elif sort == "recency":
            head = (_desc(c["created_utc"].timestamp()),)
        elif sort == "matches":
            head = (-len(c["matched"]),)
        else:
            head = ()
        return head + _closeness(c) + (c["comment_id"],)
    return key


def comments_of(rows):
    """One entry per comment, its places in a list."""
    by = {}
    for r in rows:
        c = by.get(r["comment_id"])
        if c is None:
            c = by[r["comment_id"]] = {k: r[k] for k in (
                "comment_id", "thread_id", "person", "upvotes", "created_utc", "deleted_later",
                "similarity", "keyword_rank", "thread_similarity", "matched")}
            c["places"] = []
        if r["entity_key"] is not None:
            c["places"].append(r)
    return list(by.values())


def fair_order(plan, rows):
    """The matched comments in turns: each query's best remaining comment in
    rank order, one query after another, so a cut keeps the top of every
    query. Ordering by closeness instead would put every meaning hit before
    any keyword-only or thread-only one and cut those kinds out wholesale."""
    alive = {r["comment_id"] for r in rows}
    streams = [iter([c for c in q.found if c in alive]) for q in plan.queries if q.found]
    order, seen = [], set()
    while streams:
        still = []
        for s in streams:
            for c in s:
                if c not in seen:
                    seen.add(c)
                    order.append(c)
                    still.append(s)
                    break
        streams = still
    return order


def truncate(rows, order):
    """At most MAX_ROWS rows, whole comments only, taken in `order`: a
    comment's places are kept together or not at all. Rows come back in
    that order."""
    by = {}
    for r in rows:
        by.setdefault(r["comment_id"], []).append(r)
    kept = []
    for cid in order:
        block = sorted(by.get(cid, []), key=lambda r: r["entity_key"] or "")
        if len(kept) + len(block) > MAX_ROWS:
            break
        kept += block
    return kept


def _counted(row, f):
    """Whether a row counts toward its place's group: knocks do not, unless
    the caller named the stances to count."""
    return f.stances is not None or row["stance"] != "neg"


def group(rows, plan, hood_of=None):
    """Groups as dicts with their counts. Restaurant and neighbourhood
    groups count the rows that count (_counted); thread groups count every
    row, since a thread is where a discussion is, not a verdict."""
    f, by = plan.filters, {}
    for r in rows:
        if plan.group_by == "restaurant":
            key = r["entity_key"]
        elif plan.group_by == "neighbourhood":
            key = (hood_of or {}).get(r["entity_key"]) if r["entity_key"] else None
        else:
            key = r["thread_id"]
        if key is None:
            continue
        g = by.setdefault(key, {"key": key, "people": set(), "comments": {}, "knocks": set(),
                                "places": set(), "matched": set(), "rows": []})
        if plan.group_by != "thread" and not _counted(r, f):
            g["knocks"].add(r["person"])
            continue
        g["people"].add(r["person"])
        g["comments"][r["comment_id"]] = r
        g["matched"].update(r["matched"])
        g["rows"].append(r)
        if r["entity_key"]:
            g["places"].add(r["entity_key"])
    out = []
    for g in by.values():
        cs = sorted(g["comments"].values(), key=_comment_key("closeness"))
        g.update(n_people=len(g["people"]), n_comments=len(cs),
                 n_knocks=len(g["knocks"] - g["people"]) if plan.group_by != "thread" else 0,
                 similarity=max((c["similarity"] for c in cs if c["similarity"] is not None), default=None),
                 keyword_rank=max((c["keyword_rank"] for c in cs if c["keyword_rank"] is not None),
                                  default=None),
                 thread_similarity=max((c["thread_similarity"] for c in cs
                                        if c["thread_similarity"] is not None), default=None),
                 upvotes=sum(c["upvotes"] or 0 for c in cs),
                 latest=max((c["created_utc"] for c in cs), default=None),
                 ids=[c["comment_id"] for c in cs],
                 deleted={c["comment_id"] for c in cs if c["deleted_later"]})
        out.append(g)
    return out


def _group_key(sort, rating_of):
    def key(g):
        if sort == "people":
            head = (-g["n_people"], -g["n_comments"])
        elif sort == "upvotes":
            head = (-g["upvotes"],)
        elif sort == "recency":
            head = (_desc(g["latest"].timestamp() if g["latest"] else None),)
        elif sort == "matches":
            head = (-len(g["matched"]),)
        elif sort == "rating":
            r = (rating_of.get(g["key"]) or {}).get("overall") or {}
            head = (_desc(r.get("lb")),)
        else:
            head = ()
        return head + _closeness(g) + (-g["n_people"], str(g["key"]))
    return key


# --- the reply ---------------------------------------------------------------

DELETED_MARK = "[deleted on Reddit since; no link] "


def snippet(body, words, n, deleted_later=False):
    """`n` characters of a comment, around the first keyword hit if any, so
    the preview shows why a keyword query matched. A comment deleted from
    Reddit since says so first, so it is not cited as if it could be linked."""
    text = " ".join((body or "").split())
    mark = DELETED_MARK if deleted_later else ""
    if len(text) <= n:
        return mark + text
    low, at = text.lower(), -1
    for w in words:
        i = low.find(w)
        if i >= 0 and (at < 0 or i < at):
            at = i
    start = 0 if at < n // 3 else min(at - n // 3, len(text) - n)
    cut = text[start:start + n]
    return mark + ("…" if start else "") + cut + ("…" if start + n < len(text) else "")


def _r(v, places=3):
    return None if v is None else round(v, places)


def _day_of(t):
    return t.date().isoformat() if t else None


def _mean(values):
    vs = [v for v in values if v is not None]
    return [round(sum(vs) / len(vs), 2), len(vs)] if vs else None


def _plain_preview(plan, rows, ctx):
    """One preview row per comment, its places with their stances."""
    fields = plan.fields
    items = sorted(comments_of(rows), key=_comment_key(plan.sort))
    shown = items[plan.offset:plan.offset + plan.limit]
    text = {}
    if "snippet" in fields and shown:
        with _db(_finishing(ctx)) as conn:
            text = bodies(conn, [c["comment_id"] for c in shown])
    cols = ["comment_id", "places", "upvotes", "date", "similarity", "keyword_rank",
            "thread_similarity", "matched"]
    cols += ["levels"] if "levels" in fields else []
    cols += ["snippet"] if "snippet" in fields else []
    out = []
    for c in shown:
        row = [c["comment_id"], [[p["entity_key"], p["stance"]] for p in c["places"]], c["upvotes"],
               _day_of(c["created_utc"]), _r(c["similarity"]), _r(c["keyword_rank"], 4),
               _r(c["thread_similarity"]), c["matched"]]
        if "levels" in fields:
            row.append([[p["entity_key"], p["price_level"], p["value_level"]] for p in c["places"]])
        if "snippet" in fields:
            row.append(snippet(text.get(c["comment_id"]), plan.words, plan.snippet_chars,
                               c["deleted_later"]))
        out.append(row)
    return cols, out, len(items)


def _grouped_preview(plan, rows, ctx, notes):
    """One preview row per group, after min_people, sort, offset and limit.
    Names, titles, ratings and snippets are read for the shown rows only;
    neighbourhoods and a rating sort need every group's places."""
    f, fields, by = plan.filters, plan.fields, plan.group_by
    hood_of, rating_of = None, {}
    with _db(_finishing(ctx)) as conn:
        if by == "neighbourhood":
            counted = sorted({r["entity_key"] for r in rows if r["entity_key"] and _counted(r, f)})
            hood_of = neighbourhoods(conn, ctx.sub, counted)
        groups = group(rows, plan, hood_of)
        everyone = len(groups)
        groups = [g for g in groups if g["n_people"] >= plan.min_people]
        if everyone > len(groups):
            notes.append(
                f"{everyone - len(groups)} of {everyone} groups are left out of the preview: "
                + ("they were only knocked, so no one counts toward them (the knocks are in the set)."
                   if plan.min_people == 1 else
                   f"fewer than {plan.min_people} counted people (knocks do not count)."))
        if by == "restaurant" and plan.sort == "rating":
            rating_of = ratings(conn, ctx.sub, [g["key"] for g in groups])
        groups.sort(key=_group_key(plan.sort, rating_of))
        shown = groups[plan.offset:plan.offset + plan.limit]
        keys = [g["key"] for g in shown]
        if by == "restaurant" and "rating" in fields and plan.sort != "rating":
            rating_of = ratings(conn, ctx.sub, keys)
        info = place_info(conn, ctx.sub, keys) if by == "restaurant" else {}
        titles = thread_titles(conn, keys) if by == "thread" else {}
        text = bodies(conn, [g["ids"][0] for g in shown if g["ids"]]) if "snippet" in fields else {}

    knocks = by != "thread" and f.stances is None
    if by == "restaurant":
        cols = ["entity_key", "name", "people", "comments"]
    elif by == "neighbourhood":
        cols = ["neighbourhood", "people", "comments", "places", "top_places"]
    else:
        cols = ["thread_id", "title", "people", "comments"]
    cols += ["knocks"] if knocks else []
    cols += ["similarity", "keyword_rank", "upvotes", "latest", "matched", "ids"]
    cols += ["price", "value"] if "levels" in fields else []
    cols += ["rating"] if "rating" in fields else []
    cols += ["snippet"] if "snippet" in fields else []
    out = []
    for g in shown:
        if by == "restaurant":
            row = [g["key"], (info.get(g["key"]) or {}).get("name"), g["n_people"], g["n_comments"]]
        elif by == "neighbourhood":
            people = {}
            for r in g["rows"]:
                people.setdefault(r["entity_key"], set()).add(r["person"])
            top = sorted(people, key=lambda k: (-len(people[k]), k))[:5]
            row = [g["key"], g["n_people"], g["n_comments"], len(g["places"]), top]
        else:
            row = [g["key"], (titles.get(g["key"]) or "")[:100], g["n_people"], g["n_comments"]]
        if knocks:
            row.append(g["n_knocks"])
        row += [_r(g["similarity"]), _r(g["keyword_rank"], 4), g["upvotes"], _day_of(g["latest"]),
                sorted(g["matched"], key=_label_order), g["ids"][:plan.ids_per_group]]
        if "levels" in fields:
            row += [_mean(r["price_level"] for r in g["rows"]), _mean(r["value_level"] for r in g["rows"])]
        if "rating" in fields:
            o = (rating_of.get(g["key"]) or {}).get("overall")
            row.append(None if o is None else {
                "pct_pos": _r(o["pct_pos"], 2), "pos": o["pos"], "neg": o["neg"],
                "rankable": o["rankable"], "badge": badge_wording(o["badge"])})
        if "snippet" in fields:
            first = g["ids"][0] if g["ids"] else None
            row.append(snippet(text.get(first), plan.words, plan.snippet_chars, first in g["deleted"]))
        out.append(row)
    return cols, out, len(groups)


def preview(plan, rows, ctx, notes):
    """(columns, rows, total) of the preview."""
    if not rows:
        return [], [], 0
    try:
        if plan.group_by == "none":
            return _plain_preview(plan, rows, ctx)
        return _grouped_preview(plan, rows, ctx, notes)
    except psycopg2.errors.QueryCanceled:
        raise ValueError("The preview ran out of time (neighbourhoods of many places are slow to "
                         "look up); narrow the search, or group the saved set with sql.") from None
    except _TRANSIENT:
        raise ValueError(BUSY) from None


def _query_line(q, comments_by_label, in_set):
    out = {"id": q.label, "type": q.kind, "q": q.text, "status": q.status,
           "comments": comments_by_label.get(q.label, 0)}
    if in_set is not None:
        out["in_set"] = in_set.get(q.label, 0)
    if q.capped:
        out["capped"] = True
    if q.why:
        out["why"] = q.why
    if q.threads:
        out["threads"] = [[t, _r(s), (title or "")[:70]] for t, s, title in q.threads[:3]]
    return out


def _size(reply):
    return len(json.dumps(reply, default=str, ensure_ascii=False))


def _fit(reply, max_chars):
    """Make the reply fit max_chars. Preview rows go first, from the end;
    then the fixed part shrinks: thread titles, the query texts (their
    labels stay, and the model sent the texts), long reasons and notes, the
    columns' types. If even that is too large it is sent anyway, saying so,
    since an answer without its set name would be worse than a long one."""
    rows = reply["preview"]["rows"]
    total = len(rows)
    while rows and _size(reply) > max_chars:
        rows.pop()
    if len(rows) < total:
        reply["notes"].append(
            f"Preview cut to {len(rows)} of {total} rows to fit {max_chars} characters; raise "
            "max_chars, page with offset, drop fields, or query the set with sql.")
        while rows and _size(reply) > max_chars:      # room for the note itself
            rows.pop()
            reply["notes"][-1] = (f"Preview cut to {len(rows)} of {total} rows to fit {max_chars} "
                                  "characters; raise max_chars, page with offset, or query the set with sql.")
    for step in range(5):
        if _size(reply) <= max_chars:
            return reply
        for q in reply["queries"]:
            if step == 0:
                q.pop("threads", None)
            elif step == 1:
                q.pop("q", None)
            elif step == 2 and q.get("why"):
                q["why"] = q["why"][:60]
        if step == 3:
            reply["notes"] = [n[:100] for n in reply["notes"]]
        elif step == 4:
            reply["set"]["columns"] = [c.split(" ")[0] for c in reply["set"]["columns"]]
    if _size(reply) > max_chars:
        reply["notes"].append(f"This reply is over max_chars ({max_chars}) even without its preview; "
                              "raise max_chars or send fewer queries.")
    return reply


def run(ctx, args):
    """Run the search, save every matched row as a set, and reply."""
    plan = parse_args(ctx, args)
    notes = []
    exact, indexed = _preflight(ctx, plan, args, notes)
    f = plan.filters
    _run_queries(ctx, plan, notes, exact, indexed)

    ids = set()
    for q in plan.queries:
        ids.update(q.found)
    expanded = []
    if ids:
        try:
            with _db(_finishing(ctx)) as conn:
                expanded = expand(conn, ctx.sub, ids, f, plan.v6)
        except psycopg2.errors.QueryCanceled:
            raise ValueError("The search ran out of time turning its matches into rows; "
                             "use fewer queries or a smaller per_query.") from None
        except _TRANSIENT:
            raise ValueError(BUSY) from None
    rows = _rows(plan, plan.queries, expanded)

    saved = truncate(rows, fair_order(plan, rows))
    cut = len(saved) < len(rows)
    in_set = None
    if cut:
        kept = {r["comment_id"] for r in saved}
        in_set = {q.label: sum(1 for c in q.found if c in kept) for q in plan.queries}
        notes.append(f"The set holds {len(saved)} of the {len(rows)} matched rows: each query's "
                     "comments were taken in turn, best first, until 5,000 (in_set per query). The "
                     "counts here are over all of them. Narrow with filters or a smaller per_query "
                     "to keep everything.")

    sampled = [q.label for q in plan.queries if q.kind != "keyword" and q.capped]
    if sampled:
        notes.append(f"{', '.join(sampled)} hit the per_query cap: the set holds the "
                     f"{plan.per_query} comments nearest each of those wordings, a sample, not "
                     "everyone who said it. Counts and rankings over this set are within that "
                     "sample. For how many people say something about a place, count in sql "
                     "over mentions or place_voices.")

    comments = comments_of(rows)
    by_label = {}
    for c in comments:
        for label in c["matched"]:
            by_label[label] = by_label.get(label, 0) + 1
    if not rows:
        ran = any(q.status in ("ok", "capped", "partial") for q in plan.queries)
        notes.append("Nothing matched." if ran else "No query could run, so nothing matched.")

    cols, prow, total = preview(plan, rows, ctx, notes)
    # Saved last, with no statement left to run: a set is kept only when the
    # reply that names it is about to be returned. A call the loop already
    # gave up on is refused here (session.Abandoned), so its set never
    # lingers in the session unnamed.
    name = ctx.save_set(COLUMNS, [tuple(r[c] for c in COLUMN_NAMES) for r in saved], _about(plan))
    reply = {
        "set": {"name": name, "rows": len(saved), "truncated": cut,
                "row_is": "one (comment, place); entity_key null when the comment names no place",
                "columns": [f"{c} {t}" for c, t in COLUMNS]},
        "matched": {"comments": len(comments),
                    "people": len({r["person"] for r in rows}),
                    "places": len({r["entity_key"] for r in rows if r["entity_key"]})},
        "queries": [_query_line(q, by_label, in_set) for q in plan.queries],
        "filters": _filter_lines(f),
        "preview": {"group_by": plan.group_by, "sort": plan.sort, "total": total,
                    "offset": plan.offset, "columns": cols, "rows": prow},
        "notes": notes,
    }
    if plan.group_by in ("restaurant", "neighbourhood"):
        reply["preview"]["counts"] = (
            "people: distinct people; comments knocking a place are not counted (knocks: people "
            "who only knocked it)" if f.stances is None else
            "people: distinct people among rows with the stances asked for")
    elif plan.group_by == "thread":
        reply["preview"]["counts"] = "people: distinct people among the thread's matched comments"
    return _fit(reply, plan.max_chars)


def _filter_lines(f):
    out = []
    if f.min_upvotes is not None:
        out.append(f"min_upvotes={f.min_upvotes}")
    if f.since:
        out.append(f"since={f.since.date().isoformat()}")
    if f.until:
        out.append(f"until={f.until.date().isoformat()}")
    out += [x if len(x) < 200 else x[:197] + "..." for x in f.labels]
    if f.stances:
        out.append(f"stances={list(f.stances)}")
    if f.firsthand:
        out.append("firsthand")
    if f.set_name:
        out.append(f"within_set={f.set_name}")
    return out


def _about(plan):
    qs = "; ".join(f"{q.label} {q.text}" for q in plan.queries)
    s = f"search results for {qs}"
    if plan.filters.labels or plan.filters.set_name:
        s += " (filtered)"
    return s if len(s) <= 200 else s[:197] + "..."
