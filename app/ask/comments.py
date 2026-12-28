"""The `comments` tool: what people say about a subject, whole threads, and
the full text of a comment or thread by its id.

Three ways in, together in one call. By meaning, over every comment that
names a place, on the search box's arrays. By words, over every comment of the
city, through the full-text index: a subject without a place in it (tipping,
bagel manners) is only found so. And by thread: a post that asked the same
question, with its best answers, is often the whole answer."""

import re
import threading
from collections import OrderedDict

import numpy as np

from .. import queryvec, search
from ..db import fetch_all
from . import look
from .common import arg_choice, arg_date, arg_int, bounded
from .find import place_of, stamp, strings

SORTS = ("best", "upvotes", "newest", "oldest")
TOOL = {
    "name": "comments",
    "description": """\
What people say about a subject, and full texts. The tool for customs, arguments, trends, tips and prices in general, \
for "most upvoted", for a specific phrase, and for reading something in full.
about: subjects matched by meaning, among comments that name a place, and the threads that asked about it, each with \
its best answers. words: exact words over all comments (web search syntax: "quoted phrase", or, -not, and $ for any amount of money: "omakase $"); use it for a \
subject that is not about places, for names, dishes and slang. Give both when unsure. place keeps to one place; alone, it gives \
that place's comments in the order of sort (upvotes for "most upvoted comment about X", newest for the latest word).
ids: comment ids (t1_) or thread ids (t3_) to read in full: a comment with what it answers and its replies, a thread \
with its post and most upvoted comments.""",
    "input_schema": {
        "type": "object",
        "properties": {
            "about": {"type": "array", "items": {"type": "string"}, "description": "Up to 3 subjects, a short phrase each."},
            "words": {"type": "array", "items": {"type": "string"}, "description": "Up to 4 word searches."},
            "place": {"type": "string", "description": "Key or name of a place."},
            "since": {"type": "string", "description": "YYYY, YYYY-MM or YYYY-MM-DD."},
            "until": {"type": "string"},
            "sort": {"type": "string", "enum": list(SORTS), "description": "best (default) weighs upvotes and how well it fits."},
            "limit": {"type": "integer", "description": "Comments per subject or word search, up to 30 (default 8); with ids, comments of a thread, up to 60 (default 20)."},
            "ids": {"type": "array", "items": {"type": "string"}, "description": "Up to 10 comment or thread ids to read in full."},
        },
    },
}

LINE = ("c.id as comment_id, c.body, c.score as upvotes, c.created_utc, c.thread_id, t.title, "
        "case when length(c.body) < 140 then (select left(p.body, 300) from comments p where p.id = c.parent_comment_id) end as parent")
STOP = set("the and for with that this from what where which who how are was were have has had can could would should you your our their any "
           "some good best great place places spot spots restaurant restaurants food eat looking recommendations recs anyone people".split())
GONE = "c.body not in ('[deleted]', '[removed]')"


PRICED = r"and c.body ~* '\$ ?[0-9]|[0-9] ?(dollars|bucks|usd|pp\M|per person|a person|a head)'"


def line(r, wish=None, chars=360, name=""):
    shown, _, _ = look.snippet(r["body"], name, wish, chars)
    return f"[{r['comment_id']}] {r['created_utc']:%b %Y}, {r['upvotes'] or 0} up: {shown}{look.answering(r)}"


def names_in(words):
    """The words of a search that are no words of the language: of "bodai
    peanut" it is the peanut that a comment on Bodai should be cut around."""
    from .. import reading
    return " ".join(w for w in search.fold(re.sub(r"[\"-]", " ", words)).split() if len(w) > 2 and w not in reading.common_words() and w not in reading.spelled_words())


def with_places(conn, c, lines):
    """The lines, each comment with the places it was read as speaking of. A
    price in a thread about one restaurant is often another's."""
    at = {n: m[1] for n, x in enumerate(lines) if (m := re.match(r"\s*(?:reply )?\[(t1_\w+)\]", x))}
    of = {r["comment_id"]: r["keys"] for r in fetch_all(conn, """
        select m.comment_id, array_agg(distinct w.entity_key) as keys from mentions m join mention_weights w on w.mention_id = m.id
        where m.comment_id = any(%s) and w.subreddit = %s group by 1""", (list(set(at.values())), c.sub))} if at else {}
    gone = look.shut(conn, c, {k for v in of.values() for k in v}) if of else {}
    out = list(lines)
    for n, i in at.items():
        keys = [k for k in of.get(i, ()) if k in c.index]
        if keys and " (on " not in out[n]:
            first = out[n].split("\n", 1)
            first[0] += " (about " + ", ".join(f"[p:{k}]" + (f", {gone[k]}" if k in gone else "") for k in keys[:5]) + (f" and {len(keys) - 5} more" if len(keys) > 5 else "") + ")"
            out[n] = "\n".join(first)
    return out, [k for i in at.values() for k in of.get(i, ())[:5] if k in c.index]


def by_words(conn, sub, words, key, since, until, sort, limit):
    """Comments with these words. A "$" among them stands for any amount of
    money, which a word search has no way to ask for."""
    priced, words = "$" in words, words.replace("$", " ").strip()
    order = {"best": "ts_rank(to_tsvector('english', c.body), q) * (2 + ln(greatest(c.upvotes, 1))) desc",
             "upvotes": "c.upvotes desc nulls last", "newest": "c.created_utc desc", "oldest": "c.created_utc"}[sort]
    mine = "and c.id in (select comment_id from mention_weights where subreddit = %(sub)s and entity_key = %(key)s)" if key else ""
    return fetch_all(conn, f"""
        with found as materialized (
            select {LINE}, count(*) over () as n, q
            from websearch_to_tsquery('english', %(words)s) q, comments c join threads t on t.id = c.thread_id
            where c.subreddit = %(sub)s {"and to_tsvector('english', c.body) @@ q" if words else ""} and {GONE} {mine} {PRICED if priced else ""}
              and (%(since)s::date is null or c.created_utc >= %(since)s) and (%(until)s::date is null or c.created_utc < %(until)s)
            order by {"c.score desc nulls last" if sort in ("best", "upvotes") else order} limit 400)
        select * from found c order by {order} limit %(limit)s""",
                     {"words": words, "sub": sub, "key": key, "since": since, "until": until, "limit": limit})


def of_place(conn, sub, key, since, until, sort, limit):
    """A place's own comments, each once, in an order."""
    order = {"best": "ln(greatest(c.score, 1) + 1) + least(length(c.body), 400) / 150.0 desc", "upvotes": "c.score desc nulls last",
             "newest": "c.created_utc desc", "oldest": "c.created_utc"}[sort]
    return fetch_all(conn, f"""
        select {LINE}, x.raw, x.level, x.avoid, count(*) over () as n
        from (select distinct on (w.comment_id) w.comment_id, m.restaurant_raw as raw, m.overall_level as level, m.avoid
              from mention_weights w join mentions m on m.id = w.mention_id
              where w.subreddit = %s and w.entity_key = %s order by w.comment_id, m.id) x
        join comments c on c.id = x.comment_id join threads t on t.id = c.thread_id
        where {GONE} and (%s::date is null or c.created_utc >= %s) and (%s::date is null or c.created_utc < %s)
        order by {order} limit %s""", (sub, key, since, since, until, until, limit))


def by_meaning(conn, c, wish, place, since, until, sort, limit):
    """The comments nearest a subject: one a person, and none that only names a place."""
    likeness = {}
    for h in look.halves(c):
        a, j = h.a, h.j
        if j is None:
            continue
        own = np.arange(len(a["m_id"])) if place is None else np.flatnonzero(a["m_place"] == place)
        if since is not None:
            own = own[a["m_at"][own] >= since]
        if until is not None:
            own = own[a["m_at"][own] < until]
        row = j["comment_row"][j["m_comment"][own]]
        rows = np.unique(row[row >= 0])
        if not len(rows):
            continue
        if len(rows) > 1500:
            rows = np.sort(rows[np.argsort(h._distance(wish.ask.signs)[rows], kind="stable")[:1500]])
        near = h._similar(wish.ask, rows)
        best = np.argsort(-near, kind="stable")[:200]
        best = best[near[best] >= look.NEAR]
        first = a["comment_at"][j["row_comment"][rows[best]]]
        likeness.update((int(a["m_id"][m]), float(near[b])) for m, b in zip(first, best))
    likeness = dict(sorted(likeness.items(), key=lambda x: -x[1])[:60 if sort == "best" else 200])
    got = look.bodies(conn, list(likeness))
    out = []
    for i, r in got.items():
        _, uses, bare = look.snippet(r["body"], r["raw"], wish)
        if not (bare and not uses):
            out.append((likeness[i] + look.WORDED * uses + 0.02 * np.log(max(r["upvotes"] or 1, 1)), r))
    key = {"best": lambda x: -x[0], "upvotes": lambda x: -(x[1]["upvotes"] or 0),
           "newest": lambda x: -x[1]["created_utc"].timestamp(), "oldest": lambda x: x[1]["created_utc"].timestamp()}[sort]
    return [r for _, r in sorted(out, key=key)[:limit]]


TITLES = 70            # titles compared by meaning for one subject
COMMON = 1500          # a word in more titles than this says little about them
_titles = OrderedDict()                 # the meaning of titles met lately
_titles_lock = threading.Lock()


def _meaning(title):
    """A title's vector from the encoder in this process. Never the large
    model's: a subject is compared with dozens of titles at once."""
    with _titles_lock:
        v = _titles.get(title)
        if v is not None:
            _titles.move_to_end(title)
            return v
    v = np.asarray(queryvec.encoder()(title[:200]), np.float32)
    with _titles_lock:
        _titles[title] = v
        while len(_titles) > 4000:
            _titles.popitem(last=False)
    return v


def threads_about(conn, c, wish, since, until, most=4, first=5, short=None):
    """[(thread row, its most upvoted comments)] for the posts that asked
    nearest the subject. The threads of the nearest comments and those whose
    titles share its rarer words are put in order by what their titles mean:
    "cheap food with a great view" is one thread's whole title, and neither
    its comments nor any one word leads to it. `short` is the same subject in
    fewer words, for a long question; a title near either will do."""
    a, j = c.a, c.j
    plain = [w for w in re.findall(r"[^\W\d_]{3,}", f"{short or ''} {wish.text}".lower()) if w not in STOP]
    plain = list(dict.fromkeys(plain + [w for t in wish.terms for w in t.split() if len(w) > 2]))[:12]
    at = j["row_comment"][np.argsort(c._distance(wish.ask.signs), kind="stable")[:400]]
    params = {"sub": c.sub, "since": since, "until": until, "plain": plain, "common": COMMON,
              "ids": [int(x) for x in a["m_id"][a["comment_at"][at[at < len(a["comment"])]]]]}
    rows = fetch_all(conn, """
        with word as (select w, plainto_tsquery('english', w) as q from unnest(%(plain)s::text[]) w),
        hit as (select h.id, count(*) over (partition by word.w) as n from word
                cross join lateral (select id from threads where subreddit = %(sub)s
                    and to_tsvector('english', title) @@ word.q limit %(common)s) h where numnode(word.q) > 0),
        named as (select id, sum(ln(1 + %(common)s::float8 / n)) as worth from hit group by 1 order by 2 desc limit 400),
        near as (select x.thread_id as id, count(*) as n from mentions m join comments x on x.id = m.comment_id
                 where m.id = any(%(ids)s) group by 1),
        met as (select id, coalesce(named.worth, 0) + 1.5 * ln(1 + coalesce(near.n, 0)) as worth from named full join near using (id))
        select h.id, h.title, h.selftext, h.created_utc, h.num_comments from met join threads h using (id)
        where h.subreddit = %(sub)s and h.num_comments >= 3
          and (%(since)s::date is null or h.created_utc >= %(since)s) and (%(until)s::date is null or h.created_utc < %(until)s)
        order by met.worth desc limit """ + str(TITLES), params)
    if not rows:
        return []
    mine = np.array([queryvec.vector(x) for x in (wish.text, short) if x], np.float32)
    near = np.array([float((mine @ _meaning(r["title"])).max()) for r in rows])
    now = max(r["created_utc"] for r in rows)
    # Of threads that ask the same, the one more people answered, and lately.
    worth = [n + 0.02 * min(np.log(r["num_comments"] + 1), 4.5) - 0.012 * (now - r["created_utc"]).days / 365 for n, r in zip(near, rows)]
    order = [i for i in np.argsort(worth)[::-1] if near[i] >= 0.55][:most]
    rows = [rows[i] for i in order]
    if not rows:
        return []
    said = {}
    for r in fetch_all(conn, f"""
        select * from (select {LINE}, row_number() over (partition by c.thread_id order by c.score desc nulls last) as nth
            from comments c join threads t on t.id = c.thread_id
            where c.thread_id = any(%s) and c.parent_comment_id is null and {GONE}) x
        where nth <= case when thread_id = %s then %s else 5 end order by nth""", ([r["id"] for r in rows], rows[0]["id"], first)):
        said.setdefault(r["thread_id"], []).append(r)
    return [(r, said.get(r["id"], [])) for r in rows]


def named_there(conn, c, found, ids, most=12):
    """The places the people of these threads recommend: what somebody who
    reads them through would take from them, in one line."""
    rows = fetch_all(conn, """
        select w.entity_key, count(distinct coalesce(c.author, c.id)) as people
        from mentions m join mention_weights w on w.mention_id = m.id join comments c on c.id = m.comment_id
        where c.thread_id = any(%s) and w.subreddit = %s
          and (m.overall_level > 0 or m.opinion = 'endorse')
        group by 1 order by 2 desc, 1 limit %s""", ([t["id"] for t, _ in found], c.sub, most))
    rows = [r for r in rows if r["entity_key"] in c.index]
    ids += [r["entity_key"] for r in rows]
    gone = look.shut(conn, c, [r["entity_key"] for r in rows])
    return ["People in these threads recommend: " + ", ".join(f"[p:{r['entity_key']}] ({r['people']}{', ' + gone[r['entity_key']] if r['entity_key'] in gone else ''})" for r in rows)] if len(rows) > 1 else []


def show_threads(found, wish, ids, chars=240):
    out = []
    for t, said in found:
        ids.append(t["id"])
        post = " ".join((t["selftext"] or "").split())
        out.append(f"Thread [{t['id']}] \"{t['title'][:160]}\" {t['created_utc']:%b %Y}, {t['num_comments']} comments"
                   + (f". Post: {post[:220]}{'…' if len(post) > 220 else ''}" if post else ""))
        for r in said:
            ids.append(r["comment_id"])
            out.append("  " + line(r, wish, chars))
    return out


def full(conn, sub, wanted, limit, ids):
    """Whole texts: comments with what they answer and their replies, threads with their comments."""
    out = []
    ones, threads = [i for i in wanted if i.startswith("t1_")], [i for i in wanted if i.startswith("t3_")]
    if ones:
        rows = {r["comment_id"]: r for r in fetch_all(conn, f"""
            select {LINE}, c.parent_comment_id, p.body as parent, p.id as parent_id from comments c join threads t on t.id = c.thread_id
            left join comments p on p.id = c.parent_comment_id where c.id = any(%s) and c.subreddit = %s""", (ones, sub))}
        replies = fetch_all(conn, f"""select * from (select {LINE}, c.parent_comment_id as of,
            row_number() over (partition by c.parent_comment_id order by c.score desc nulls last) as nth
            from comments c join threads t on t.id = c.thread_id where c.parent_comment_id = any(%s) and {GONE}) x where nth <= 4""", (list(rows),))
        for i in ones:
            r = rows.get(i)
            if r is None:
                out.append(f"{i}: no such comment in this city")
                continue
            ids += [i, r["thread_id"]]
            out.append(f"[{i}] {r['created_utc']:%Y-%m-%d}, {r['upvotes'] or 0} up, in [{r['thread_id']}] \"{r['title']}\"")
            if r["parent"]:
                ids.append(r["parent_id"])
                out.append(f"  answering [{r['parent_id']}]: {' '.join(r['parent'].split())[:400]}")
            out.append(f"  {r['body'][:4000]}")
            for x in replies:
                if x["of"] == i:
                    ids.append(x["comment_id"])
                    out.append("  reply " + line({**x, "parent": None}, None, 300))
    if threads:
        for t in fetch_all(conn, "select id, title, selftext, created_utc, num_comments, score from threads where id = any(%s) and subreddit = %s", (threads, sub)):
            ids.append(t["id"])
            out.append(f"\nThread [{t['id']}] \"{t['title']}\" {t['created_utc']:%Y-%m-%d}, {t['score']} up, {t['num_comments']} comments\n{(t['selftext'] or '')[:2500]}")
            for r in fetch_all(conn, f"select {LINE} from comments c join threads t on t.id = c.thread_id where c.thread_id = %s and {GONE} "
                                     "order by c.score desc nulls last limit %s", (t["id"], limit)):
                ids.append(r["comment_id"])
                out.append("  " + line(r, None, 500))
    return out


def run(ctx, args):
    c, vocab = look.city(ctx.sub), search.vocabulary(ctx.sub)
    wanted = [i for i in strings(args, "ids", 10) if re.fullmatch(r"t[13]_[0-9a-z]{1,20}", i)]
    about, words = strings(args, "about", 3), strings(args, "words", 4)
    if not wanted and not about and not words and not args.get("place"):
        raise ValueError("give about, words, place or ids")
    sort, limit = arg_choice(args, "sort", SORTS, "best"), arg_int(args, "limit", 20 if wanted else 8, 1, 60)
    since, until = arg_date(args, "since"), arg_date(args, "until", end=True)
    threads_only = args.get("threads_only") is True          # the loop's own first look, not offered to the model
    key = None
    if args.get("place"):
        key = place_of(str(args["place"]), vocab)
        if key is None:
            raise ValueError(f"no place called {args['place']!r} is known here")
    out, ids, seen = [], [], set()
    with bounded(ctx) as conn:
        if wanted:
            out += full(conn, ctx.sub, wanted, limit, ids)
        limit = min(limit, 30)
        if key and not about and not words and not wanted:
            rows = of_place(conn, ctx.sub, key, since, until, sort, limit)
            out.append(f"Comments on [p:{key}]: {rows[0]['n'] if rows else 0} in all, " + {"best": "the longest liked", "upvotes": "most upvoted", "newest": "newest", "oldest": "oldest"}[sort] + " first")
            ids.append(key)
            for r in rows:
                ids += [r["comment_id"], r["thread_id"]]
                shown, _, _ = look.snippet(r["body"], r["raw"], None, 360)
                out.append(look.quote(shown, r) + f" (in \"{r['title'][:70]}\")")
        for w in words:
            if not key and not w.replace("$", "").strip():
                out.append(f"\n{w!r} needs a word beside it, or a place.")
                continue
            rows = by_words(conn, ctx.sub, w, key, since, until, sort, limit)
            out.append(f"\nComments with the words {w!r}: " + (f"{rows[0]['n'] if rows[0]['n'] < 400 else '400 or more'} found" if rows else "none"))
            plain = re.sub(r"[\"-]|\bor\b", " ", w)
            name = names_in(plain)
            rest = " ".join(x for x in plain.split() if search.fold(x) not in name.split())
            wish = look.Wish(rest or plain, vocab) if rows else None
            for r in rows:
                if r["comment_id"] not in seen:
                    seen.add(r["comment_id"])
                    ids += [r["comment_id"], r["thread_id"]]
                    out.append(line(r, wish, name=name if rest else "") + f" (in \"{r['title'][:70]}\")")
        for x in about:
            wish = look.Wish(x, vocab, subject=key is None)
            if key is None:
                got = threads_about(conn, c, wish, since, until, first=14 if threads_only else 5,
                                    short=str(args.get("or") or "")[:200] or None)
                if got:
                    out.append(f"\nThreads near {x!r}:")
                    out += show_threads(got, wish, ids)
                    out += named_there(conn, c, got, ids)
            if threads_only:
                continue
            rows = by_meaning(conn, c, wish, c.index.get(key) if key else None, stamp(since), stamp(until), sort, limit)
            out.append(f"\nComments near {x!r}:" + ("" if rows else " none"))
            for r in rows:
                if r["comment_id"] not in seen:
                    seen.add(r["comment_id"])
                    ids += [r["comment_id"], r["thread_id"]]
                    shown, _, _ = look.snippet(r["body"], r["raw"], wish, 360)
                    out.append(look.quote(shown, r) + f" (on {r['raw']}, in \"{r['title'][:70]}\")")
        if key is None:
            out, named = with_places(conn, c, out)
            ids += named
    return look.Reply("\n".join(out).strip(), ids)
