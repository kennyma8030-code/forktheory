"""The `read` tool: comments and threads in full, by id, with their context.

The other tools hand the model ids and snippets; this is where it reads what
it will cite. A comment comes with the places it mentions and what the
extractor read in it, and on request with the comments above it up to the
thread and the replies under it. A thread comes with its post and a page of
its comments, each with an id to read on from.

Nothing else in the app walks the reply tree. comments.parent_id is the raw
Reddit parent (t3_ for a top-level comment, t1_ for a reply) and
parent_comment_id the same id for replies only; both are set on every row in
production (checked 2026-12-03), and comments_parent_idx indexes the second.
Parents can be missing ("parents arrive late", schema.sql; 347 of New York's
391k replies had no stored parent that day), so a chain that stops short says
so instead of pretending the comment was top-level.

Mentions are read from live_mentions, what the board counts, rather than
through queries.item_extraction, which shows one prompt's rows whether live or
not and needs the city's prompt built to name it.
"""

import re

from .. import queries
from ..db import fetch_all, fetch_value
from ..routers.ledger import display_name
from .common import (DEFAULT_MAX_CHARS, HARD_MAX_CHARS, PERSON, READING_SQL, SAID_SQL,
                     TIMEOUTS, arg_bool, arg_choice, arg_int, bounded, clip, day, jsonable,
                     reading, shrink, size)

# Twenty ids is a paragraph's worth of citations; reading more at once is a
# sign the question wants the search tool's sets or the sql tool, and twenty
# full comments already fill the largest reply (30,000 characters at 1,500
# each).
MAX_IDS = 20
ID = re.compile(r"t[13]_[0-9a-z]{1,20}")
MAX_PARENTS = 30            # the deepest stored chain is 18 levels; this only bounds a cycle
THREAD_SORTS = {"upvotes": "c.score desc nulls last, c.created_utc",
                "oldest": "c.created_utc asc",
                "newest": "c.created_utc desc"}
GONE = ("[deleted]", "[removed]")


COMMENTS_SQL = f"""
    select c.id, c.thread_id, c.parent_id, c.depth, c.author, c.score, c.created_utc,
           c.was_deleted_later, {queries.permalink_sql("c")} as permalink,
           length(c.body) as body_chars,
           substr(c.body, %(start)s + 1, %(chars)s) as body,
           t.title as thread_title,
           (select count(*) from comments r where r.parent_comment_id = c.id) as replies
    from comments c
    join threads t on t.id = c.thread_id
    where c.id = any(%(ids)s) and c.subreddit = %(sub)s
"""


def _mentions_sql(v6):
    extra = f", {SAID_SQL} as said {READING_SQL}" if v6 else ""
    return f"""
        select m.comment_id, m.id as mention_id, m.restaurant_raw, m.entity_key as typed_key,
               al.resolved_key, l.official_name {extra}
        from live_mentions m
        left join entity_alias al on al.subreddit = %(sub)s and al.entity_key = m.entity_key
        left join entity_leaderboard l on l.subreddit = al.subreddit
                                      and l.entity_key = al.resolved_key
        where m.comment_id = any(%(ids)s)
        order by m.comment_id, m.id
    """


# Each asked-for comment's ancestors, nearest first in the recursion and
# returned top-down. The join on the parent's id is the primary key; a
# top-level comment's parent is a t3_ id no comment has, so the walk stops
# there by itself.
CHAIN_SQL = f"""
    with recursive chain as (
        select c.id as origin, p.id, p.parent_id, 1 as up
        from comments c
        join comments p on p.id = c.parent_id
        where c.id = any(%(ids)s) and c.subreddit = %(sub)s
      union all
        select ch.origin, p.id, p.parent_id, ch.up + 1
        from chain ch
        join comments p on p.id = ch.parent_id
        where ch.up < {MAX_PARENTS}
    )
    select ch.origin, ch.up, p.id, p.parent_id, p.author, p.score, p.created_utc,
           p.was_deleted_later, length(p.body) as body_chars,
           left(p.body, %(chars)s) as body
    from chain ch
    join comments p on p.id = ch.id
    order by ch.origin, ch.up desc
"""

REPLIES_SQL = """
    select * from (
      select r.parent_comment_id as origin, r.id, r.author, r.score, r.created_utc,
             r.was_deleted_later, length(r.body) as body_chars, left(r.body, %(chars)s) as body,
             row_number() over (partition by r.parent_comment_id
                                order by r.score desc nulls last, r.created_utc, r.id) as n
      from comments r
      where r.parent_comment_id = any(%(ids)s)
    ) x
    where n <= %(max)s
    order by origin, n
"""

THREADS_SQL = """
    select t.id, t.title, t.author, t.score, t.created_utc, t.num_comments, t.was_deleted_later,
           case when t.was_deleted_later then null
                else '/r/' || t.subreddit || '/comments/' || substr(t.id, 4) || '/' end as permalink,
           length(coalesce(t.selftext, '')) as body_chars,
           substr(coalesce(t.selftext, ''), %(start)s + 1, %(chars)s) as body,
           (select count(*) from comments c where c.thread_id = t.id) as stored_comments,
           (select count(*) from comments c
             where c.thread_id = t.id and c.parent_comment_id is null) as top_level_comments
    from threads t
    where t.id = any(%(ids)s) and t.subreddit = %(sub)s
"""


def _thread_comments_sql(scope, sort):
    top = "and c.parent_comment_id is null" if scope == "top_level" else ""
    return f"""
        select c.id, c.parent_id, c.depth, c.author, c.score, c.created_utc, c.was_deleted_later,
               length(c.body) as body_chars, left(c.body, %(chars)s) as body,
               (select count(*) from comments r where r.parent_comment_id = c.id) as replies,
               (select array_agg(distinct al.resolved_key)
                  from live_mentions m
                  join entity_alias al on al.subreddit = c.subreddit and al.entity_key = m.entity_key
                 where m.comment_id = c.id) as places
        from comments c
        where c.thread_id = %(id)s {top}
        order by {THREAD_SORTS[sort]}, c.id
        limit %(limit)s offset %(offset)s
    """


THREAD_PLACES_SQL = f"""
    select al.resolved_key as entity_key, max(l.official_name) as official_name,
           count(distinct c.id) as comments, count(distinct {PERSON}) as people
    from comments c
    join live_mentions m on m.comment_id = c.id
    join entity_alias al on al.subreddit = c.subreddit and al.entity_key = m.entity_key
    left join entity_leaderboard l on l.subreddit = al.subreddit and l.entity_key = al.resolved_key
    where c.thread_id = %(id)s
    group by 1
    order by people desc, comments desc, 1
    limit 15
"""


def _context_item(r, chars):
    """A parent, reply or thread comment: enough to follow the talk, with the
    id to read it whole."""
    text, cut = clip(r["body"], chars)
    out = {"id": r["id"], "author": r["author"], "upvotes": r["score"],
           "date": day(r["created_utc"]), "text": text}
    if cut or (r["body_chars"] or 0) > chars:
        out["cut"] = True
    if r["was_deleted_later"]:
        out["deleted_from_reddit"] = True
    return out


def _body(r, start, chars):
    """The text of an item from `start`, with where to go on from when it
    does not end there."""
    out = {"text": r["body"], "chars": r["body_chars"]}
    if start:
        out["from_char"] = start
    if start + chars < r["body_chars"]:
        out["more_from"] = start + chars
    if (r["body"] or "").strip() in GONE:
        out["text_removed"] = True
    return out


def _place(m, with_reading):
    out = {"entity_key": m["resolved_key"] or m["typed_key"],
           "name": display_name(m["official_name"], m["resolved_key"] or m["typed_key"]),
           "as_written": m["restaurant_raw"]}
    if not m["resolved_key"]:
        out["unresolved"] = True
    if m.get("said"):
        out["said"] = m["said"]
    if with_reading and "opinion" in m:
        out["reading"] = reading(m)
    return out


TOOL = {
    "name": "read",
    "description": (
        "Read comments and threads in full by id, with context. Use it before quoting or "
        "citing a comment, to see what a snippet left out, or to follow a conversation.\n\n"
        "ids: up to 20, mixing comments (t1_...) and threads (t3_...). Each id is answered "
        "on its own; the ones that cannot be are listed in `missing`: not_an_id (malformed, "
        "shown clipped) or not_found (no such comment or thread in this city).\n\n"
        "A comment comes back with: author, upvotes, created_utc, permalink (null when "
        "deleted from Reddit since; the text is still stored), thread [id, title], "
        "parent_id, depth, replies (count), text with chars (its full length) and "
        "more_from when cut (ask again with start_char = more_from for the rest), and "
        "places: each restaurant it mentions as the board counts it (entity_key, name, "
        "as_written, said = positive/negative/neutral/recommendation, and with extraction "
        "the extractor's full reading). With parents=true, the comments above it up to the "
        "thread, top first; with replies=N, its N most upvoted direct replies.\n\n"
        "A thread comes back with: title, author, upvotes, created_utc, permalink, its post "
        "text (same cutting rules), stored_comments, places_named (the places its comments "
        "mention most, by people), and a page of its comments (thread_comments, "
        "thread_sort, limit, offset), each with id, upvotes, date, snippet, parent_id, "
        "depth, replies and the place keys it mentions.\n\n"
        "The reply is kept under max_chars; what was cut is listed in `omitted`."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "ids": {"type": "array", "minItems": 1, "maxItems": MAX_IDS,
                    "items": {"type": "string"},
                    "description": "Comment (t1_...) and thread (t3_...) ids, up to 20."},
            "max_chars_per_item": {"type": "integer", "minimum": 100, "maximum": 10000,
                                   "description": "Characters of each comment or post text, "
                                                  "default 2000."},
            "start_char": {"type": "integer", "minimum": 0,
                           "description": "Start each text here, to read on from more_from."},
            "parents": {"type": "boolean",
                        "description": "Add each comment's chain of parent comments up to "
                                       "the thread."},
            "replies": {"type": "integer", "minimum": 0, "maximum": 50,
                        "description": "Add this many of each comment's direct replies, most "
                                       "upvoted first. Default 0."},
            "context_chars": {"type": "integer", "minimum": 50, "maximum": 2000,
                              "description": "Characters of each parent, reply and thread "
                                             "comment, default 300."},
            "extraction": {"type": "boolean",
                           "description": "Include the extractor's full reading of each "
                                          "place a comment mentions (default true)."},
            "thread_comments": {"type": "string", "enum": ["top_level", "all", "none"],
                                "description": "For threads: top_level comments (default), "
                                               "all comments, or none."},
            "thread_sort": {"type": "string", "enum": list(THREAD_SORTS),
                            "description": "For threads: upvotes (default), oldest, newest."},
            "limit": {"type": "integer", "minimum": 0, "maximum": 100,
                      "description": "Thread comments per page, default 20."},
            "offset": {"type": "integer", "minimum": 0,
                       "description": "Skip this many thread comments (page on)."},
            "max_chars": {"type": "integer", "minimum": 1000, "maximum": HARD_MAX_CHARS,
                          "description": f"Reply size limit, default {DEFAULT_MAX_CHARS}."},
        },
        "required": ["ids"],
    },
}


def _ids(args):
    v = args.get("ids")
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list) or not v:
        raise ValueError("ids must be a list of comment (t1_...) or thread (t3_...) ids")
    if len(v) > MAX_IDS:
        raise ValueError(f"at most {MAX_IDS} ids per call; read the rest in another call")
    good, malformed = [], []
    for i in v:
        if not isinstance(i, str) or not ID.fullmatch(i.strip()):
            # Echoed clipped: a malformed id can be any length, and the
            # reply's size is bounded.
            malformed.append(clip(i if isinstance(i, str) else repr(i), MISSING_ECHO)[0])
        elif i.strip() not in good:
            good.append(i.strip())
    return good, malformed


# Characters of a malformed id echoed back in `missing`.
MISSING_ECHO = 40


def _step(key, what, omitted, run):
    """run(), or a note in `omitted` when the call ran out of time for it:
    what was already read is still returned."""
    try:
        run()
    except TIMEOUTS:
        omitted.append(f"{key}: {what} (out of time; ask again)")


def run(ctx, args):
    if not isinstance(args, dict):
        raise ValueError("arguments must be an object")
    ids, malformed = _ids(args)
    chars = arg_int(args, "max_chars_per_item", 2000, 100, 10000)
    start = arg_int(args, "start_char", 0, 0, 1_000_000)
    parents = arg_bool(args, "parents", False)
    n_replies = arg_int(args, "replies", 0, 0, 50)
    ctx_chars = arg_int(args, "context_chars", 300, 50, 2000)
    with_reading = arg_bool(args, "extraction", True)
    scope = arg_choice(args, "thread_comments", ("top_level", "all", "none"), "top_level")
    sort = arg_choice(args, "thread_sort", tuple(THREAD_SORTS), "upvotes")
    limit = arg_int(args, "limit", 20, 0, 100)
    offset = arg_int(args, "offset", 0, 0, 1_000_000)
    budget = arg_int(args, "max_chars", DEFAULT_MAX_CHARS, 1000, HARD_MAX_CHARS)

    comment_ids = [i for i in ids if i.startswith("t1_")]
    thread_ids = [i for i in ids if i.startswith("t3_")]
    found, omitted = {}, []
    if ids:
        with bounded(ctx) as conn:
            v6 = queries.v6_ready(conn, fetch_value)
            if comment_ids:
                _read_comments(conn, ctx, comment_ids, found, omitted, v6, chars, start, parents,
                               n_replies, ctx_chars, with_reading)
            if thread_ids:
                _read_threads(conn, ctx, thread_ids, found, omitted, chars, start, scope, sort,
                              limit, offset, ctx_chars)
    items = [found[i] for i in ids if i in found]
    missing = {}
    if malformed:
        missing["not_an_id"] = malformed
    if any(i not in found for i in ids):
        missing["not_found"] = [i for i in ids if i not in found]
    reply = {"items": jsonable(items)}
    if missing:
        reply["missing"] = missing
    if omitted:
        reply["omitted"] = omitted
    fit(reply, budget)
    return reply


def _read_comments(conn, ctx, ids, found, omitted, v6, chars, start, parents, n_replies,
                   ctx_chars, with_reading):
    params = {"ids": ids, "sub": ctx.sub, "start": start, "chars": chars}
    for r in fetch_all(conn, COMMENTS_SQL, params):
        item = {"id": r["id"], "type": "comment", "author": r["author"], "upvotes": r["score"],
                "created_utc": r["created_utc"], "permalink": r["permalink"]}
        if r["was_deleted_later"]:
            item["deleted_from_reddit"] = True
        item.update({"thread": [r["thread_id"], r["thread_title"]], "parent_id": r["parent_id"],
                     "depth": r["depth"], "replies": r["replies"]})
        item.update(_body(r, start, chars))
        item["places"] = []
        found[r["id"]] = item
    have = [i for i in ids if i in found]
    if not have:
        return
    label = ", ".join(have)

    def places():
        for m in fetch_all(conn, _mentions_sql(v6), {"ids": have, "sub": ctx.sub}):
            found[m["comment_id"]]["places"].append(_place(m, with_reading))

    def chains():
        got = {}
        for p in fetch_all(conn, CHAIN_SQL, {"ids": have, "sub": ctx.sub,
                                             "chars": ctx_chars + 1}):
            got.setdefault(p["origin"], []).append(p)
        for i in have:
            chain = got.get(i, [])
            found[i]["parents"] = [_context_item(p, ctx_chars) for p in chain]
            top = chain[0]["parent_id"] if chain else found[i]["parent_id"]
            if top.startswith("t1_"):
                # The walk stopped at a parent that is not stored.
                found[i]["parents_missing_above"] = top

    def replies():
        got = {}
        for r in fetch_all(conn, REPLIES_SQL, {"ids": have, "chars": ctx_chars + 1,
                                               "max": n_replies}):
            got.setdefault(r["origin"], []).append(_context_item(r, ctx_chars))
        for i in have:
            found[i]["replies_shown"] = got.get(i, [])

    _step(label, "places mentioned", omitted, places)
    if parents:
        _step(label, "parents", omitted, chains)
    if n_replies:
        _step(label, "replies", omitted, replies)


def _read_threads(conn, ctx, ids, found, omitted, chars, start, scope, sort, limit, offset,
                  ctx_chars):
    rows = fetch_all(conn, THREADS_SQL, {"ids": ids, "sub": ctx.sub, "start": start,
                                         "chars": chars})
    for t in rows:
        item = {"id": t["id"], "type": "thread", "title": t["title"], "author": t["author"],
                "upvotes": t["score"], "created_utc": t["created_utc"],
                "permalink": t["permalink"]}
        if t["was_deleted_later"]:
            item["deleted_from_reddit"] = True
        item.update(_body(t, start, chars))
        item.update({"stored_comments": t["stored_comments"],
                     "top_level_comments": t["top_level_comments"]})
        if (t["num_comments"] or 0) > t["stored_comments"]:
            item["reddit_comment_count"] = t["num_comments"]
        found[t["id"]] = item
        _step(t["id"], "places_named", omitted, lambda: _places_named(conn, t, item))
        if scope != "none" and limit:
            _step(t["id"], "comments", omitted,
                  lambda: _thread_page(conn, t, item, scope, sort, limit, offset, ctx_chars))


def _places_named(conn, t, item):
    named = fetch_all(conn, THREAD_PLACES_SQL, {"id": t["id"]})
    if named:
        item["places_named"] = {
            "columns": ["entity_key", "name", "comments", "people"],
            "rows": [[p["entity_key"], display_name(p["official_name"], p["entity_key"]),
                      p["comments"], p["people"]] for p in named]}


def _thread_page(conn, t, item, scope, sort, limit, offset, ctx_chars):
    rows = fetch_all(conn, _thread_comments_sql(scope, sort),
                     {"id": t["id"], "chars": ctx_chars + 1, "limit": limit, "offset": offset})
    listed = []
    for c in rows:
        entry = _context_item(c, ctx_chars)
        entry.update({"parent_id": c["parent_id"], "depth": c["depth"], "replies": c["replies"]})
        if c["places"]:
            entry["places"] = sorted(c["places"])
        listed.append(entry)
    total = t["top_level_comments"] if scope == "top_level" else t["stored_comments"]
    item["comments"] = {"scope": scope, "sort": sort, "total": total, "offset": offset,
                        "items": listed}
    if offset + len(listed) < total:
        item["comments"]["next_offset"] = offset + len(listed)


# --- fitting -----------------------------------------------------------------

def _short_context(item):
    did = False
    lists = [item.get("parents") or [], item.get("replies_shown") or [],
             (item.get("comments") or {}).get("items", [])]
    for lst in lists:
        for c in lst:
            if len(c["text"]) > 151:
                c["text"], _ = clip(c["text"], 150)
                c["cut"] = True
                did = True
    return "parents, replies and thread comments shortened to 150 characters" if did else None


def _fewer_context(item):
    if item.get("replies_shown"):
        item["replies_shown"].pop()
        return "fewer replies shown"
    c = item.get("comments")
    if c and c.get("items"):
        c["items"].pop()
        c["next_offset"] = c["offset"] + len(c["items"])
        return "fewer thread comments (page on from next_offset)"
    if item.get("parents") and len(item["parents"]) > 1:
        # Keep the nearest parent, the one this comment answers.
        item["parents"].pop(0)
        item["parents_cut_above"] = item["parents"][0]["id"]
        return "parent chains shortened from the top (read the topmost id for more)"
    return None


def _shorter_body(item):
    """Cut a main text to a third of what it was, no shorter than 300."""
    text = item.get("text") or ""
    if len(text) <= 300:
        return None
    keep = max(300, len(text) // 3)
    item["text"] = text[:keep]
    item["more_from"] = item.get("from_char", 0) + keep
    return "texts cut (read on with start_char = more_from)"


def fit(reply, budget):
    """The read reply within `budget` characters (common.shrink): context
    first, then the main texts, then whole items from the end; and if the
    list of missing ids alone is still too long, only its first few."""
    shrink(reply, budget, "items", lambda it: it["id"],
           [_short_context, _fewer_context, _shorter_body], (_fewer_context, _shorter_body),
           "not shown (ask for these ids in another call)",
           f"all cut to stay under max_chars={budget}; raise max_chars (up to "
           f"{HARD_MAX_CHARS}) or read fewer ids")
    missing = reply.get("missing") or {}
    for keep in (5, 1):
        if size(reply) <= budget:
            return
        for kind, ids in missing.items():
            if len(ids) > keep:
                missing[kind] = ids[:keep] + [f"... and {len(ids) - keep} more"]
                reply.setdefault("omitted", []).append(
                    f"missing.{kind} cut to its first {keep}")
