"""One restaurant's page, read from the tables laid out for it.

serving_places.sql holds each place's counts and its mentions as short lists,
so a request here is one statement that reads one row, picks its page from
the lists, and looks up only the comments it shows. Those come from the live
tables every time, so what is said of a comment, and whether it may be linked
to (queries.permalink_sql), is never older than the database.

What can lag is which mentions there are: a comment read since the last
refresh joins the page with the next one, together with the number on the
card that counts it.

Every function returns None when it cannot answer: the tables are not there
yet, or this place is not in them (it is new since they were built, or is not
on the board at all). The callers in queries.py and the routes then ask the
scoring views and the raw tables, as they did before there was anything else,
which is slower and never wrong. So a web app deployed before the first build
serves every page.
"""

import json
import time

from psycopg2.errors import UndefinedColumn, UndefinedTable

import serving

from .db import fetch_all as read_all

# Where each thing is in place_pages.bits, and from how many mentions a place
# has its text in place_texts: serving_places() in serving_places.sql writes both.
NEGATED, FIRSTHAND, NOT_FIRSTHAND, DELETED = 0, 1, 2, 29
ASPECT_AT = {a: 3 + i for i, a in enumerate(("food", "value", "service", "atmosphere", "wait"))}
LEVEL_AT = {c: 8 + 3 * i for i, c in enumerate((
    "overall_level", "taste_level", "value_level", "service_level", "atmosphere_level", "wait_level", "price_level"))}
TEXT_MIN = 100

MISSING = (UndefinedTable, UndefinedColumn)
# How long "the tables are there" and "they are not" are believed, as for the
# rating views (queries.RATING_READY_TTL): a first build shows up in seconds.
READY_TTL = {True: 30.0, False: 5.0}
_ready = {"at": None, "ready": False}


def forget_ready():
    _ready.update(at=None)


def ready(conn, fetch_value):
    """Whether the tables are there and filled by the build this process ships
    with (serving.ready), kept a while. One still being filled for the first
    time is not read, or a place it has not come to would seem to have moved."""
    now = time.monotonic()
    at, yes = _ready["at"], _ready["ready"]
    if at is not None and now - at < READY_TTL[yes]:
        return yes
    yes = "places" in serving.ready(conn, read_all)
    _ready.update(at=now, ready=yes)
    return yes


def _read(conn, fetch, sql, params):
    """fetch(...), or None when the tables went away since ready() looked."""
    try:
        return fetch(conn, sql, params)
    except MISSING:
        # Another table of the statement may be the missing one, and then the
        # live path is the one that says so.
        conn.rollback()
        forget_ready()
        return None


def _bit(at):
    return f"e.bits & {1 << at} <> 0"


def _level(column):
    """The level packed into `bits`, null where the comment said nothing."""
    return f"nullif(e.bits >> {LEVEL_AT[column]} & 7, 0) - 3"


# The place's mentions, one row each, from its lists.
EVIDENCE = """
    evidence as materialized (
      select u.id, u.at, u.score, u.bits
      from place_pages p cross join lateral unnest(p.ids, p.times, p.scores, p.bits) as u(id, at, score, bits)
      where p.subreddit = %(sub)s and p.entity_key = %(key)s
    )"""


def _said_sql(terms, params):
    """The ids of the place's mentions whose comment holds every term. A
    place with many mentions keeps their text beside it (place_texts), and
    one with few has it read from its comments: only the branch that applies
    runs, since the other's condition is false before it reads a row."""
    holds = []
    for i, term in enumerate(terms):
        params[f"term{i}"] = term
        holds.append(f"%(term{i})s")
    return f"""
    many as materialized (select count(*) >= {TEXT_MIN} as yes from evidence),
    said as materialized (
      select u.id
      from place_texts x cross join lateral unnest(x.ids, x.bodies) as u(id, body)
      where (select yes from many) and x.subreddit = %(sub)s and x.entity_key = %(key)s
        and {" and ".join(f"u.body ilike {h}" for h in holds)}
      union all
      select e.id
      from evidence e join mentions m on m.id = e.id join comments c on c.id = m.comment_id
      where not (select yes from many)
        and {" and ".join(f"c.body ilike {h}" for h in holds)}
    )"""


def _order(sort, order, levels):
    """queries.mention_order over the lists. The id settles ties, as there."""
    if sort in levels:
        way = "asc" if order == "asc" else "desc"
        return f"{_level(levels[sort])} {way} nulls last, e.score desc, e.id"
    return {"recent": "e.at desc, e.id", "oldest": "e.at, e.id", "score": "e.score desc, e.id"}[sort]


def _page(conn, ctes, source, order, select, params, fetch_all):
    """(rows, total) of one page of `source`, a from-and-where over `e`; None
    when the place has no row. One statement: the page is cut from the lists,
    and only its mentions are looked up."""
    rows = _read(conn, fetch_all, f"""
        with {", ".join(ctes)},
        found as materialized (select e.* from {source}),
        page as materialized (select x.*, row_number() over () as nth
                              from (select * from found e order by {order} limit %(limit)s offset %(offset)s) x)
        select head.here, head.total, shown.*
        from (select exists (select 1 from place_pages
                             where subreddit = %(sub)s and entity_key = %(key)s) as here,
                     (select count(*) from found) as total) head
        left join (
          select page.nth, {select}
          from page
          join mentions m on m.id = page.id
          join comments c on c.id = m.comment_id
          join threads  t on t.id = c.thread_id
        ) shown on true
        order by shown.nth
    """, params)
    if rows is None or not rows[0]["here"]:
        return None
    total = rows[0]["total"]
    for r in rows:
        for k in ("here", "total", "nth"):
            del r[k]
    return [r for r in rows if r["mention_id"] is not None], total


def mentions(conn, sub, entity_key, q, terms, levels, select, fetch_all):
    """queries.mentions_page from the lists. `terms` are LIKE patterns."""
    params = {"sub": sub, "key": entity_key, "limit": q.limit, "offset": q.offset}
    where, ctes = [], [EVIDENCE]
    if q.negated is not None:
        where.append(_bit(NEGATED) if q.negated else f"not {_bit(NEGATED)}")
    if q.firsthand is not None:
        where.append(_bit(FIRSTHAND if q.firsthand else NOT_FIRSTHAND))
    if q.aspect:
        where.append(_bit(ASPECT_AT[q.aspect]))
    if not q.include_deleted:
        where.append(f"not {_bit(DELETED)}")
    if terms:
        ctes.append(_said_sql(terms, params))
        where.append("e.id in (select id from said)")
    source = "evidence e" + (f" where {' and '.join(where)}" if where else "")
    got = _page(conn, ctes, source, _order(q.sort, q.order, levels), select, params, fetch_all)
    if got and not q.include_deleted:
        # One deleted since the lists were built is still counted, not shown.
        got = [r for r in got[0] if not r["was_deleted_later"]], got[1]
    return got


def voices(conn, sub, entity_key, table, voice_sql, category, sort, order, limit, offset, terms, levels,
           select, fetch_all):
    """queries.voices_page: the voices come from the rating's own view, so the
    total is the card's number, and the lists only put them in order. One the
    lists do not hold yet, counted since they were built, keeps its place by
    date and goes last by score."""
    params = {"sub": sub, "key": entity_key, "limit": limit, "offset": offset}
    where = ["pv.subreddit = %(sub)s", "pv.entity_key = %(key)s", voice_sql]
    if category:
        where.append("pv.category = %(category)s")
        params["category"] = category
    ctes = [EVIDENCE]
    if terms:
        ctes.append(_said_sql(terms, params))
        where.append("pv.mention_id in (select id from said)")
    ctes.append(f"""
    heard as materialized (
      select pv.mention_id as id, extract(epoch from pv.created_utc) as at, coalesce(e.score, -1000000) as score,
             coalesce(e.bits, 0) as bits, pv.voice, pv.level
      from {table} pv left join evidence e on e.id = pv.mention_id
      where {" and ".join(where)}
    )""")
    return _page(conn, ctes, "heard e", _order(sort, order, levels),
                 f"{select}, page.voice, page.level", params, fetch_all)


def standout_negatives(conn, sub, entity_key, limit, select, fetch_all):
    """queries.standout_negatives. The lists keep them in order; one that has
    aged out of the window since is left off here."""
    rows = _read(conn, fetch_all, f"""
        with {EVIDENCE},
        page as materialized (
          select u.id, u.nth
          from place_pages p
          cross join lateral unnest(p.standouts) with ordinality as u(id, nth)
          join evidence e on e.id = u.id
          where p.subreddit = %(sub)s and p.entity_key = %(key)s
            and e.at >= extract(epoch from now()) - 86400.0 * (select recent_days from scoring_v2_params)
          order by u.nth limit %(limit)s
        )
        select head.here, shown.*
        from (select exists (select 1 from place_pages
                             where subreddit = %(sub)s and entity_key = %(key)s) as here) head
        left join (
          select page.nth, {select}
          from page
          join mentions m on m.id = page.id
          join comments c on c.id = m.comment_id
          join threads  t on t.id = c.thread_id
        ) shown on true
        order by shown.nth
    """, {"sub": sub, "key": entity_key, "limit": limit})
    if rows is None or not rows[0]["here"]:
        return None
    for r in rows:
        del r["here"], r["nth"]
    return [r for r in rows if r["mention_id"] is not None]


COUNTED = ("descriptors", "hoods")


def pairs(value):
    """[[name, n], ...] as stored, in the shape the API gives it."""
    return [{"name": name, "n": n} for name, n in value]


def counted(conn, sub, entity_key, column, fetch_value):
    """One of the place's counted lists (COUNTED), or None."""
    if column not in COUNTED:
        raise ValueError(f"not a counted list: {column!r}")
    value = _read(conn, fetch_value, f"""
        select {column} from place_pages where subreddit = %s and entity_key = %s
    """, (sub, entity_key))
    return None if value is None else pairs(value)


def dish_lists(conn, sub, entity_key, fetch_value):
    """The dish names of each mention that has any (dishes.top groups and
    counts them), or None."""
    return _read(conn, fetch_value, """
        select dishes from place_pages where subreddit = %s and entity_key = %s
    """, (sub, entity_key))


def top_hoods(conn, sub, keys, fetch_all):
    """queries.top_neighborhoods: the first of each place's counted ones."""
    return _read(conn, fetch_all, """
        select entity_key, hoods -> 0 ->> 0 as name from place_pages
        where subreddit = %s and entity_key = any(%s) and hoods <> '[]'
        order by entity_key
    """, (sub, list(keys)))


def details(rows):
    """restaurant_details rows as queries.researched_details gives them."""
    # Hours and dishes are JSON kept as text; load_details.py checked both.
    return {r["field"]: dict(r, value=json.loads(r["value"])) if r["field"] in ("hours", "dishes") else r
            for r in rows}
