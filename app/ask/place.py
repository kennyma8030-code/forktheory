"""The `place` tool: everything the site has on one place or a few side by
side, and what people say there about given topics.

One call holds what a question about a place can need: the rating as the site
shows it, who talks about it and since when, price, hours, address and phone
from the researched details, the dishes people praise and knock, and the
comments nearest each topic. The numbers are the ones the restaurant page
reads (entity_rating, entity_leaderboard), so an answer never gives a rating
the site does not show."""

import datetime as dt
import difflib
import json

from .. import dishes as dish_groups
from .. import queries, search
from ..db import fetch_all, fetch_value
from . import look
from .common import arg_date, arg_int, bounded
from .find import place_of, stamp, strings

MOST = 6
TOOL = {
    "name": "place",
    "description": """\
Everything known about one place, or up to six side by side: kind, area, addresses, price tier, opening hours, phone \
and website where they were looked up, whether it closed, how many people talk about it this year and last, its rating \
overall and for taste, value, service, atmosphere and wait, a summary, the dishes people praise and knock, places \
most like it, and for each topic in `about` the comments that speak to it (without topics: strong recent praise and \
knocks). The tool for "is X worth it", "X or Y", "what to order at X", "is X open on Monday", "can X do gluten free". \
A misspelt or partial name is matched to the likeliest place, and others of a similar name are listed.""",
    "input_schema": {
        "type": "object",
        "properties": {
            "places": {"type": "array", "items": {"type": "string"}, "description": "Keys or names, up to 6."},
            "about": {"type": "array", "items": {"type": "string"},
                      "description": "Up to 6 topics, each a short phrase (\"noise level\", \"gluten free\", \"how long is the wait\", \"has it gone downhill\")."},
            "since": {"type": "string", "description": "YYYY, YYYY-MM or YYYY-MM-DD: quote only comments from then on."},
            "quotes": {"type": "integer", "description": "Comments per topic, 1 to 8 (default 3)."},
        },
        "required": ["places"],
    },
}

DISHES_SQL = """
    select w.entity_key as key, d->>'dish' as dish, count(distinct w.author) as people,
           count(distinct w.author) filter (where (d->>'level')::numeric > 0) as praised,
           count(distinct w.author) filter (where (d->>'level')::numeric < 0 or (d->>'avoid')::boolean) as knocked
    from mention_weights w join mentions m on m.id = w.mention_id
    cross join lateral jsonb_array_elements(case when jsonb_typeof(m.dish_opinions) = 'array' then m.dish_opinions else '[]'::jsonb end) d
    where w.subreddit = %s and w.entity_key = any(%s) and jsonb_typeof(d->'level') = 'number'
    group by 1, 2"""

BOTH_SIDES_SQL = """
    select * from (
        select m.id as mention_id, w.entity_key as key, m.comment_id, m.restaurant_raw as raw, m.overall_level as level, m.avoid, m.opinion,
               c.body, c.score as upvotes, c.created_utc, c.thread_id, t.title, m.overall_level > 0 as good,
               array(select o.restaurant_raw from mentions o where o.comment_id = m.comment_id and o.id <> m.id limit 30) as others,
               row_number() over (partition by w.entity_key, m.overall_level > 0 order by
                   ln(greatest(c.score, 1) + 1) + least(length(c.body), 400) / 200.0
                   - extract(epoch from now() - c.created_utc) / 31536000 desc) as nth
        from mention_weights w join mentions m on m.id = w.mention_id
        join comments c on c.id = m.comment_id join threads t on t.id = c.thread_id
        where w.subreddit = %s and w.entity_key = any(%s) and m.overall_level <> 0 and m.opinion = 'stated'
          and c.created_utc >= %s) x
    where nth <= %s order by key, good desc, nth"""


def dishes(conn, sub, keys):
    """{key: "cacio e pepe 44 (30 praise, 2 knock), ..."}, the names merged as
    the restaurant page merges them."""
    tally = {}
    for r in fetch_all(conn, DISHES_SQL, (sub, keys)):
        labels, dropped = dish_groups.groups(sub, r["key"])
        f = dish_groups.fold(r["dish"])
        if not f or f in dropped:
            continue
        name = labels.get(f) or dish_groups.clean(r["dish"])
        t = tally.setdefault(r["key"], {}).setdefault(dish_groups.fold(name), [name, 0, 0, 0])
        for i, k in enumerate(("people", "praised", "knocked"), 1):
            t[i] += r[k]
    return {k: ", ".join(f"{n} {p} ({g} praise, {b} knock)" for n, p, g, b in sorted(v.values(), key=lambda t: -t[1])[:9] if p > 1 or len(v) < 4)
            for k, v in tally.items()}


def others(name, key, vocab):
    """Well-known places somebody could mean by the same name."""
    lx = vocab.reader
    want = search.name_key(name).split()
    if not want:
        return []
    found = {k for spelling, k in vocab.names.items() if k != key and spelling.split()[:len(want)] == want and lx.people(k) >= 5}
    return sorted(found, key=lambda k: -lx.people(k))[:5]


def run(ctx, args):
    c, vocab = look.city(ctx.sub), search.vocabulary(ctx.sub)
    names = strings(args, "places", MOST)
    if not names:
        raise ValueError("places must name at least one place")
    about, quotes = strings(args, "about", 6), arg_int(args, "quotes", 3, 1, 8)
    since = arg_date(args, "since")
    keys, out, ids, asked = [], [], [], {}
    for n in names:
        key = place_of(n, vocab)
        if key is None:
            near = [vocab.names[x] for x in difflib.get_close_matches(search.name_key(n), list(vocab.names), 5, 0.75)]
            ids += near
            out.append(f"No place called {n!r} is known in this city's comments."
                       + (f" Names near it: {', '.join(f'[p:{k}]' for k in dict.fromkeys(near))}." if near else ""))
        elif key not in keys:
            keys.append(key)
            asked[key] = n
    if not keys:
        return look.Reply("\n".join(out), ids)
    many = len(keys) > 2
    with bounded(ctx) as conn:
        facts = look.facts(conn, c, keys)
        ordered = dishes(conn, ctx.sub, keys)
        wishes = [look.Wish(x, vocab) for x in about]
        spots = [c.index[k] for k in keys if k in c.index]
        proof = look.evidence(conn, c, spots, wishes, quotes, stamp(since)) if wishes and spots else {}
        sides = {}
        if not wishes:
            start = since or ctx.today - dt.timedelta(days=550)
            for r in fetch_all(conn, BOTH_SIDES_SQL, (ctx.sub, keys, start, 2 if many else 4)):
                sides.setdefault(r["key"], []).append(r)
        changed = look.news(conn, c, keys, 1 if many else 2)
        newest = {} if many or since else {k: look.latest(conn, c, k) for k in keys}
        alike = {k: (queries.similar_places(conn, ctx.sub, k, fetch_all, fetch_value) or [])[:4] for k in keys} if not many else {}
    for k in keys:
        f = facts.get(k)
        if f is None:
            continue
        d = f["details"]
        ids.append(k)
        out.append(f"\n[p:{k}] {f['name']}: {look.head(f)}")
        if search.name_key(asked[k]) != search.name_key(k):
            out.append(f"Matched to {asked[k]!r}.")
        same = others(asked[k], k, vocab)
        if same:
            ids += same
            out.append("Others of a similar name: " + ", ".join(f"[p:{x}] ({vocab.reader.people(x)} people)" for x in same))
        if len(f["at"]) > 1:
            out.append("Addresses (which of them is in which area is not on record): " + "; ".join(look._street(a) for a in f["at"][:8]))
        out.append(f"Talked about by {look.crowd(f)}; last on {f['last_seen']:%Y-%m-%d}.")
        out.append(f"Rating: {look.rated(f)}. {f['recommenders'] or 0} people recommend it."
                   + (f" By category: {look.categories(f)}." if f["categories"] else "")
                   + (f" The site calls it {look.BADGES[f['badge']]}." if f["badge"] in look.BADGES else ""))
        known = []
        if d.get("hours"):
            known.append(f"Hours{' at ' + look._street(f['hours_at']) if f['hours_at'] else ''}: {look.hours(d['hours'])}")
        known += [f"{n}: {d[x]}" for n, x in (("Phone", "phone"), ("Website", "website")) if d.get(x)]
        if d.get("dishes"):
            known.append("On its menu: " + ", ".join(json.loads(d["dishes"])[:10]))
        out.append(("Looked up in December 2026 (tell the reader to confirm): " + ". ".join(known)) if known
                   else "Hours, phone and menu were not looked up for this place.")
        for change in changed.get(k, ()):
            ids.append(change[1]["comment_id"])
            out.append(look.told(change)[0].upper() + look.told(change)[1:])
        if f["summary"]:
            out.append(f"Summary, written by a model from its comments: {f['summary'] if not many else f['summary'][:500]}")
        if ordered.get(k):
            out.append(f"Dishes by people who judged them: {ordered[k]}")
        if alike.get(k) and alike[k][0].get("entity_key"):
            ids += [x["entity_key"] for x in alike[k]]
            out.append("Most like it: " + ", ".join(f"[p:{x['entity_key']}]" for x in alike[k]))
        for i, w in enumerate(wishes):
            e = proof.get((c.index.get(k), i))
            if e is None:
                continue
            out.append(f"On \"{w.text}\"" + (f", noted by {e['noted']}:" if e["noted"] else ":"))
            if not e["quotes"] and not e["named"]:
                out.append("  nobody found speaking to it")
            for shown, r in e["quotes"]:
                ids.append(r["comment_id"])
                out.append("  " + look.quote(shown, r))
            for cid, title in e["named"][:max(0, quotes - len(e["quotes"]))]:
                ids.append(cid)
                out.append(f"  [{cid}] only named, in the thread \"{title[:90]}\"")
        for r in sides.get(k, ()):
            shown, _, _ = look.snippet(r["body"], r["raw"], None, 320, others=r["others"])
            ids.append(r["comment_id"])
            out.append("  " + look.quote(shown, r))
        fresh = [(shown, r) for shown, r in newest.get(k, ()) if r["comment_id"] not in ids]
        if fresh:
            out.append("The newest comments that say something of it, whatever they speak to:")
            for shown, r in fresh:
                ids.append(r["comment_id"])
                out.append("  " + look.quote(shown, r))
    if len(keys) == 1:
        # What a rise or a fall in talk is read against.
        now, before = look.everybody(c)
        out.append(f"\nIn the whole city {now} people named a place in the past year, {before} the year before.")
    return look.Reply("\n".join(out).strip(), ids)
