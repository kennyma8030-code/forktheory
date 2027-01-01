"""The `find` tool: which places. The search box's own reading and ranking of
a query (app/reading.py, app/searchpack.py), with filters a model can also set
by name, orders for "most", "best" and "rising", and for each place the
comments that speak to each condition.

A condition is looked up at each place by itself. One search for "quiet date
spot with good cocktails" finds comments that sound like the whole phrase and
checks nothing; here every place comes with what was said of it being quiet,
and with nothing where nobody said a word, which is as good to know."""

import dataclasses
import datetime as dt
import difflib
import re

import numpy as np

from .. import search
from ..db import fetch_all
from . import look
from .common import arg_bool, arg_choice, arg_date, arg_int, bounded

SORTS = ("match", "people", "rating", "recommended", "taste", "value", "service", "atmosphere", "wait",
         "divisive", "overrated", "hidden_gem", "rising", "falling", "declined", "longest_wait")

TOOL = {
    "name": "find",
    "description": """\
Finds places and, for each, the comments that speak to each condition. The tool for every "where should I", \
"best X", "most talked about", "somewhere like Y".
query is read as people type it: cuisine, dish, area or landmark ("near barclays center"), price ("under $60 a \
person"), mood, occasion, party size, diet, opening time ("open late", "sunday brunch"), "like X but cheaper", \
"not X". The reply starts with how it was read; if a filter was missed or misread, set it with the named arguments.
Each place comes with kind, area, price, address, hours when asked for, how many people talk about it, its rating, \
and for each entry of `check` the best quotes. No quote under a condition means nobody was found saying it.
Orders other than match rank all places that pass the filters by one number: people (use since for "this year"), \
rating or a category of it, recommended, divisive, overrated (much recommended, rated low), hidden_gem, declined (how \
many people said in the past year that it has got worse), longest_wait (how many complain of the line or of getting \
a table), rising and falling (people this year against the year before; \
with since, from that day on against the months before it).
To check a condition for places you already have, pass them in places.
by gives groups instead of places: which areas, cuisines or dishes the people who talk about the matching places talk \
about most, how well each is rated and its busiest places ("best neighborhood for dumplings", "what is this city known \
for", "most ordered dish at pizzerias").""",
    "input_schema": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "What is wanted, in the asker's words. May be empty when filters say it all."},
            "check": {"type": "array", "items": {"type": "string"},
                      "description": "Up to 5 conditions, each a short phrase on its own (\"quiet enough to talk\", \"price for a dinner\", \"good for eight people\"). Left out: taken from the query."},
            "places": {"type": "array", "items": {"type": "string"}, "description": "Only these places (keys or names, up to 15)."},
            "area": {"type": "array", "items": {"type": "string"}, "description": "Neighborhoods, boroughs or landmarks; a place in any of them passes."},
            "cuisine": {"type": "array", "items": {"type": "string"}},
            "max_price": {"type": "integer", "description": "1 to 4: a main under $15, under $30, under $60, above. Leaves out places known to be dearer."},
            "open_at": {"type": "string", "description": "\"now\" or a day and time, \"fri 22:30\". Leaves out places known to be shut then."},
            "exclude": {"type": "array", "items": {"type": "string"}, "description": "Places, cuisines or areas to leave out."},
            "sort": {"type": "string", "enum": list(SORTS)},
            "by": {"type": "string", "enum": ["area", "cuisine", "dish"], "description": "Rank groups instead of places."},
            "since": {"type": "string", "description": "YYYY, YYYY-MM or YYYY-MM-DD: count people and quote comments from then on."},
            "until": {"type": "string"},
            "chains": {"type": "boolean", "description": "Include chains (left out by default)."},
            "quotes": {"type": "integer", "description": "Comments per condition, 0 to 4 (default 2; 0 for a bare ranking)."},
            "limit": {"type": "integer", "description": "Places, up to 30 (default 8)."},
        },
    },
}


def strings(args, name, most):
    v = args.get(name)
    if v is None:
        return []
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise ValueError(f"{name} must be a list of strings")
    return [x.strip()[:200] for x in v if x.strip()][:most]


def area_of(name, vocab):
    """The places of an area as the model wrote it, or an error with names near it."""
    lx, m = vocab.reader, vocab.reader.m
    f = search.fold(re.sub(r"^\s*(?:near|around|in|the)\s+", "", name, flags=re.I))
    # As a card writes it first: Near South Side is no place near the South Side.
    area = m.shown.get(search.fold(name)) or m.shown.get(f) or lx.areas.get(f) or m.area_words.get(f)
    if area is None:
        near = difflib.get_close_matches(f, list(m.area_words), 5, 0.7)
        raise ValueError(f"no area called {name!r} is known here" + (f"; near it: {', '.join(near)}" if near else ""))
    return m.areas[area]


def cuisine_of(name, vocab):
    m, f = vocab.reader.m, search.fold(name)
    known = m.cuisine_words.get(f)
    keys = m.cuisines[known] if known else m.diets.get(f) or m._tagged(search._variants(f))
    if not keys:
        raise ValueError(f"no places are known as {name!r}; put it in the query, which also matches what comments say")
    return keys


def place_of(name, vocab):
    """The key of a place as the model wrote it (a key, a name, a near miss), or None."""
    from .. import reading
    lx = vocab.reader
    if name in lx.m.people:
        return name
    key = vocab.names.get(search.name_key(name))
    return key or reading._guess_name(search.fold(name).split(), lx)


def at_time(text, sub):
    """(weekday, "HH:MM") of "now" or "fri 22:30"."""
    from .. import narrow, reading
    if text.strip().lower() == "now":
        return reading.clock(narrow.ZONES[sub])
    got = re.fullmatch(r"\s*([a-z]{3})[a-z]*\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*", text.lower())
    if not got or got[1] not in look.DAYS:
        raise ValueError("open_at must be \"now\" or a day and a time such as \"fri 22:30\"")
    hour = int(got[2]) % 12 + 12 * (got[4] == "pm") if got[4] else int(got[2])
    return look.DAYS.index(got[1]), f"{hour % 24:02d}:{got[3] or '00'}"


def stamp(day):
    return None if day is None else int(dt.datetime.combine(day, dt.time(), dt.timezone.utc).timestamp())


def conditions(parsed, query):
    """What to look up at each place when the model did not say: each wish of
    the query by its first wording, and its price when it named one."""
    out = [t[0] for t in parsed.terms]
    out += [f"{f.label} options" for f in parsed.include if f.kind == "diet" and f.label not in " ".join(out)]
    if look.ABOUT_MONEY.search(query) and not any(look.ABOUT_MONEY.search(x) for x in out):
        out.append("price per person")
    return list(dict.fromkeys(out))[:4]


def run(ctx, args):
    c, vocab = look.city(ctx.sub), search.vocabulary(ctx.sub)
    query = str(args.get("query") or "").strip()[:600]
    sort = arg_choice(args, "sort", SORTS, "match")
    limit = arg_int(args, "limit", 8, 1, 30)
    since, until = stamp(arg_date(args, "since")), stamp(arg_date(args, "until", end=True))
    parsed, _ = search.read_query(query, vocab) if query else (search.Parsed(), [])
    m, notes, read = vocab.reader.m, [], []
    named = [f for f in parsed.include if f.kind == "restaurant"]
    include = [f for f in parsed.include if f.kind != "restaurant"]
    exclude = [f for f in parsed.exclude]
    F = search.Filter

    if args.get("area"):
        areas, unknown = [], []
        for a in strings(args, "area", 8):
            try:
                area_of(a, vocab)
                areas.append(a)
            except ValueError as e:
                unknown.append(a)
                # Only the order "match" reads wishes; a ranking is by one number.
                notes.append(f"{e}. " + ("It was matched by what people say instead" + (", beside the areas that are known." if areas else ".")
                                         if sort == "match" and not args.get("by") else "It could not be applied, so these are not limited to it."))
        if unknown and not areas:
            # No list of places for it, so what commenters write of it has to do.
            parsed.terms.append([f"near {unknown[0]}"])
        include = [f for f in include if f.kind != "area" or not areas]
    if args.get("area") and areas:
        include = [f for f in include if f.kind != "area"] + [F("area", " or ".join(areas), frozenset().union(*(area_of(a, vocab) for a in areas)))]
    if args.get("cuisine"):
        kinds = strings(args, "cuisine", 6)
        include = [f for f in include if f.kind != "cuisine"] + [F("cuisine", " or ".join(kinds), frozenset().union(*(cuisine_of(k, vocab) for k in kinds)))]
    top = arg_int(args, "max_price", None, 1, 4)
    if top is not None and top < 4:
        exclude = [f for f in exclude if f.kind != "price"] + [F("price", "over " + look.PRICES[top], m.dearer(top))]
    clock = None
    if args.get("open_at"):
        clock = at_time(str(args["open_at"]), ctx.sub)
        exclude.append(F("hours", f"shut {look.DAYS[clock[0]].title()} {clock[1]}", m.shut_at(*clock)))
    for x in strings(args, "exclude", 12):
        f = search.fold(x)
        area = m.shown.get(f) or m.area_words.get(f)
        keys = m.cuisines.get(m.cuisine_words.get(f)) or (m.areas[area] if area else None)
        key = place_of(x, vocab) if keys is None or f in vocab.names else None
        if key is None and keys is None:
            notes.append(f"nothing called {x!r} is known, so nothing was left out for it")
        else:
            exclude.append(F("restaurant" if key else "kind", x, frozenset([key]) if key else keys))
    only = []
    for x in strings(args, "places", 15):
        key = place_of(x, vocab)
        if key is None:
            notes.append(f"no place called {x!r} is known here")
        elif key not in only:
            only.append(key)
    if args.get("places") and not only:
        raise ValueError("none of those places are known here: " + ", ".join(strings(args, "places", 15)))
    if named and not only and not include and not parsed.search_text:
        only = [k for f in named for k in f.keys]

    if args.get("by") == "area" and not args.get("area") and (
            sum(f.kind == "area" for f in include) > 1 or any(f.kind == "area" and " or " in f.label for f in include)):
        # "Chinatown or Flushing or somewhere else": the areas named are what
        # is compared, and no filter.
        include = [f for f in include if f.kind != "area"]
    parsed = dataclasses.replace(parsed, include=include, exclude=exclude, also=None)
    want = search._wanted(parsed, limit)
    chains = arg_bool(args, "chains", False) or want.named
    checks = strings(args, "check", 5) or conditions(parsed, query)
    quotes = arg_int(args, "quotes", 2 if sort == "match" or limit <= 8 else 0, 0, 4)

    if include or exclude or parsed.similar:
        said = [f"{f.kind} {f.label}" for f in include] + [f"without {f.label}" for f in exclude]
        if parsed.similar:
            said.insert(0, f"like {vocab.labels.get(parsed.similar, parsed.similar)}")
        read.append("Read as: " + "; ".join(said) + (f"; matching {parsed.search_text!r}" if parsed.search_text else ""))

    lines, near, total = [], {}, None
    if args.get("by"):
        with bounded(ctx) as conn:
            text, ids = groups(conn, c, m, vocab, parsed, want, chains, arg_choice(args, "by", ("area", "cuisine", "dish"), "area"),
                               only, since, until, arg_int(args, "limit", 12, 1, 30))
        return look.Reply("\n".join(read + [f"Note: {n}" for n in parsed.notes + notes] + text), ids)
    with bounded(ctx) as conn:
        if only:
            keys, total = only, len(only)
        elif sort == "match" and (query or include):
            found, total, *_ = search._find(c, dataclasses.replace(want, limit=min(30, limit + 6)), parsed.twice)
            near = {c.keys[f.place]: f for f in found}
            keys = list(near)
        else:
            keys, total, lines = ranked(conn, c, m, parsed, want, chains, "people" if sort == "match" else sort, limit, since, until)
        facts = look.facts(conn, c, keys)
        keys = [k for k in keys if k in facts]
        wishes = [look.Wish(x, vocab) for x in checks] if quotes else []
        spots = [c.index[k] for k in keys if k in c.index]
        proof = look.evidence(conn, c, spots, wishes, quotes, since) if wishes and spots else {}
        if near and wishes and len(keys) > limit:
            # The engine's order is by people who came near the whole query.
            # Of a few more than are shown, those come first that have
            # something said of more of the conditions.
            has = {k: sum(bool(proof[c.index[k], i]["quotes"] or proof[c.index[k], i]["noted"]) for i in range(len(wishes))) for k in keys}
            keys.sort(key=lambda k: -has[k])
        keys = keys[:limit]
        changed = look.news(conn, c, keys[:12]) if quotes else {}
        plain = {}
        if quotes and not wishes and near:
            ids = {k: near[k].mentions[:quotes] for k in keys}
            got = look.bodies(conn, [i for v in ids.values() for i in v])
            plain = {k: [got[i] for i in v if i in got] for k, v in ids.items()}
    out = read + [f"Note: {n}" for n in parsed.notes + notes]
    if not keys:
        return look.Reply("\n".join(out + ["No place passes these filters. Drop or widen one."]), [])
    out.append(f"{len(keys)} of {total} places" + (f", {ORDER[sort]}" if not only else "") + ":")
    ids = []
    for n, k in enumerate(keys, 1):
        f = facts[k]
        ids.append(k)
        out.append(f"\n{n}. [p:{k}] {look.head(f)}")
        extra = lines[k] if k in lines else look.crowd(f) if k not in near or near[k].people >= f["people"] else f"{near[k].people} people came near this query; {look.crowd(f)}"
        out.append(f"   {extra}. {look.rated(f)}" + (f"; {look.categories(f)}" if f["categories"] and (only or quotes) else ""))
        week = f["details"].get("hours")
        if clock is not None or any(x.kind == "hours" for x in include + exclude) or week and quotes:
            out.append("   hours: " + (look.hours(week) if week else "not known"))
        for change in changed.get(k, ()):
            ids.append(change[1]["comment_id"])
            out.append("   " + look.told(change))
        for i, w in enumerate(wishes):
            e = proof.get((c.index.get(k), i))
            if e is None:
                continue
            out.append(f"   {w.text}: " + (f"noted by {e['noted']}" if e["noted"] else "nobody found saying it" if not e["quotes"] and not e["named"] else "see quotes"))
            for shown, r in e["quotes"]:
                ids.append(r["comment_id"])
                out.append("     " + look.quote(shown, r))
            if len(e["quotes"]) < quotes:
                for cid, title in e["named"]:
                    ids.append(cid)
                    out.append(f"     [{cid}] only named, in the thread \"{title[:90]}\"")
        for r in plain.get(k, ()):
            shown, _, _ = look.snippet(r["body"], r["raw"], others=r["others"])
            ids.append(r["comment_id"])
            out.append("     " + look.quote(shown, r))
    return look.Reply("\n".join(out), ids)


ORDER = {"match": "nearest first", "people": "most people first", "rating": "best rated first (lower bound of the share positive)",
         "recommended": "most people recommending it first", "divisive": "most evenly and heavily split first",
         "overrated": "much recommended yet rated below the middle, most recommended first", "hidden_gem": "little talked about and rated high",
         "rising": "largest growth in people against the time before", "falling": "largest drop in people against the time before",
         "declined": "most people saying in the past year that it has got worse first",
         "longest_wait": "most people complaining of the line, the wait or getting a table first",
         **{k: f"best rated for {k} first" for k in ("taste", "value", "service", "atmosphere", "wait")}}

RATING_ORDER = {
    "rating": ("r.rankable", "r.lb desc"), "recommended": ("r.recommenders > 0", "r.recommenders desc, r.lb desc"),
    "divisive": ("r.rankable and r.pos + r.neg >= 20 and r.pct_pos between 0.38 and 0.62", "least(r.pos, r.neg) desc"),
    "overrated": ("r.badge = 'overhyped_mixed'", "r.recommenders desc"), "hidden_gem": ("r.badge = 'hidden_gem'", "r.lb desc"),
}


def _said(m, words):
    """The places that a fair share of their people name with a dish or a tag."""
    return frozenset(k for k, n in m.counted(words).items() if n >= 2 and n >= 0.05 * m.people[k])


def passing(c, m, parsed, want, chains):
    """bool per place: passes the filters. With a dish or a wish in the query
    only places of which somebody says it take part, or a ranking of ramen
    would hold steakhouses."""
    ok = c.allowed(want.include, want.exclude, chains)
    if parsed.terms and (said := [_said(m, t) for t in parsed.terms]) and len(frozenset.intersection(*said) & c.index.keys()) >= 3:
        one = np.zeros(c.places, bool)
        one[[c.index[k] for k in frozenset.intersection(*said) if k in c.index]] = True
        ok &= one
    elif parsed.tell:
        for keys in parsed.tell:
            one = np.zeros(c.places, bool)
            one[[c.index[k] for k in keys if k in c.index]] = True
            ok &= one
    elif parsed.terms or parsed.search_text and not parsed.include:
        found = search._find(c, dataclasses.replace(want, limit=80))[0]
        one = np.zeros(c.places, bool)
        one[[f.place for f in found]] = True
        ok &= one
    for lesser, main in parsed.twice.items():
        if lesser in c.index and main in c.index and ok[c.index[main]]:
            ok[c.index[lesser]] = False
    return ok


def groups(conn, c, m, vocab, parsed, want, chains, by, only, since, until, limit):
    """(lines, ids): the areas, cuisines or dishes of the places that pass, by
    how many different people talk of them."""
    ok = passing(c, m, parsed, want, chains)
    if only:
        ok[:] = False
        ok[[c.index[k] for k in only if k in c.index]] = True
    names, of, who, where = [], [], [], []
    if by == "dish":
        a = c.a
        labels = look.searchpack._texts(a["term"], a["term_at"])
        number, spelled = {}, {}
        group = np.full(len(labels), -1, np.int64)
        for t in np.flatnonzero(a["term_dish"]).tolist():
            f = " ".join(sorted(search.stem(w) for w in search.fold(labels[t]).split()))
            if f:
                group[t] = number.setdefault(f, len(number))
        names = [None] * len(number)
    else:
        shown = [c.show(p) for p in range(c.places)]
        of_place = [(x["neighborhood"] or x["borough"]) if by == "area" else x["cuisine"] for x in shown]
        number = {n: i for i, n in enumerate(sorted({n for n in of_place if n}))}
        names, place_group = list(number), np.array([number.get(n, -1) for n in of_place], np.int64)
    asked = [w for t in parsed.terms for w in t]
    for h in look.halves(c):
        a = h.a
        keep = ok[a["m_place"]]
        if since:
            keep &= a["m_at"] >= since
        if until:
            keep &= a["m_at"] < until
        if by == "dish":
            t = np.repeat(np.arange(len(group)), np.diff(a["term_m_at"]))
            rows, g = a["term_m"], group[t]
            on = (g >= 0) & keep[rows]
            rows, g, t = rows[on], g[on], t[on]
            for x, n in zip(*np.unique(t, return_counts=True)):
                if n > spelled.get(int(group[x]), (0, 0))[0]:
                    spelled[int(group[x])] = (int(n), int(x))
        else:
            if asked and not only:
                terms = np.unique(np.concatenate([c._terms("phrase", w) for w in asked]))
                if len(terms):
                    keep &= h._mentions_of(terms)       # of a hood's places, what was said of the dish
            rows = np.flatnonzero(keep & (place_group[a["m_place"]] >= 0))
            g = place_group[a["m_place"][rows]]
        of.append(g)
        who.append(a["m_person"][rows].astype(np.int64))
        where.append(a["m_place"][rows].astype(np.int64))
    of, who, where = map(np.concatenate, (of, who, where))
    if not len(of):
        return ["Nothing is said of any place that passes these filters."], []
    people = np.bincount(np.unique(of << 32 | who) >> 32, minlength=len(names))
    # Per group its places by people, and how the people who rate them judge.
    kinds = []
    if by == "dish":
        # "Birria taco", "fish taco" and "taco" are three dishes and one kind.
        last, kind_of = {}, np.zeros(len(number), np.int64)
        for f, i in number.items():
            spoken = search.fold(labels[spelled[i][1]]).split() if i in spelled else f.split()
            kind_of[i] = last.setdefault(search.stem(spoken[-1]), len(last))
        crowd = np.bincount(np.unique(kind_of[of] << 32 | who) >> 32, minlength=len(last))
        named = {}
        for i in np.argsort(-np.array([spelled.get(i, (0, 0))[0] for i in range(len(number))]), kind="stable").tolist():
            if i in spelled:
                named.setdefault(int(kind_of[i]), labels[spelled[i][1]].split()[-1].lower())       # as it is most often written
        kinds = [(named.get(int(i), ""), int(crowd[i])) for i in np.argsort(-crowd, kind="stable")[:limit + 4] if crowd[i] >= 3]
    each, first = np.unique(np.stack([of, where, who]), axis=1), {}
    pair, n = np.unique(each[0] << 32 | each[1], return_counts=True)
    for i in np.argsort(-n, kind="stable").tolist():
        first.setdefault(int(pair[i] >> 32), []).append((int(pair[i] & 0xffffffff), int(n[i])))
    best = [int(i) for i in np.argsort(-people, kind="stable")[:limit] if people[i] >= min(3, people.max())]
    rating = {}
    if by != "dish":
        every = [c.keys[p] for g in best for p, _ in first[g][:200]]
        rating = {r["entity_key"]: r for r in fetch_all(conn, "select entity_key, pos, neg, rankable, lb from entity_rating where subreddit = %s and entity_key = any(%s)", (c.sub, every))}
    lines, ids = (["Kinds of dish by how many people name one, every sort of it together: " + ", ".join(f"{k} {n}" for k, n in kinds) + "."] if kinds else []) + [f"{by.title() + ('es' if by == 'dish' else 's')} by how many people talk of them" + (f" for {asked[0]}" if asked and by != "dish" else "") + (" (a place with branches counts in one area only)" if by == "area" else "") + ":"], []
    for g in best:
        places = first[g]
        name = names[g] if by != "dish" else " ".join(labels[spelled[g][1]].split())
        line = f"{name}: {people[g]} people, {len(places)} places"
        rated = [rating[c.keys[p]] for p, _ in places[:200] if c.keys[p] in rating]
        pos, neg = sum(r["pos"] or 0 for r in rated), sum(r["neg"] or 0 for r in rated)
        if pos + neg >= 10:
            line += f", {look.percent(pos, neg)} positive over them"
        top = [c.keys[p] for p, _ in places[:5]]
        line += ". Most talked about: " + ", ".join(f"[p:{c.keys[p]}] ({k})" for p, k in places[:5])
        liked = [r["entity_key"] for r in sorted((r for r in rated if r["rankable"] and r["entity_key"] not in top), key=lambda r: -r["lb"])[:2]]
        if liked:
            line += ". Best rated beside those: " + ", ".join(f"[p:{k}]" for k in liked)
        ids += top + liked
        lines.append(line)
    return lines, ids


def ranked(conn, c, m, parsed, want, chains, sort, limit, since, until):
    """(keys, how many pass, {key: a line on its number}) for an order that is
    one number."""
    ok = passing(c, m, parsed, want, chains)
    a, lines = c.a, {}
    newest = int(a["m_at"].max())

    def people(lo, hi):
        return look.people(c, ok, lo, hi)
    if sort == "declined":
        said = np.sort(np.array([r["id"] for r in fetch_all(conn, "select id from mentions where trend = 'declined'")], np.int64))
        who = []
        for h in look.halves(c):
            b = h.a
            rows = np.flatnonzero(ok[b["m_place"]] & (b["m_at"] >= (since or newest - look.YEAR)) & (b["m_at"] < (until or newest + 1)) & np.isin(b["m_id"], said))
            who.append(b["m_place"][rows].astype(np.int64) << 32 | b["m_person"][rows])
        n = np.bincount(np.unique(np.concatenate(who)) >> 32, minlength=c.places)
        order = np.argsort(-n, kind="stable")
        order = order[n[order] > 0]
        return [c.keys[p] for p in order[:limit]], len(order), {c.keys[p]: f"{n[p]} people said it has got worse" for p in order[:limit]}
    if sort != "people" and sort in ("rising", "falling") and since:
        # "This month": the people since then against as long a stretch of the
        # year before it.
        length = max(1, newest - since)
        now, before = people(since, newest + 1), people(since - look.YEAR, since) * length / look.YEAR
        least = max(3, 0.02 * now.max())
        grown = np.log((now + least) / (before + least))
        pool = np.flatnonzero((now if sort == "rising" else before) >= least)
        order = pool[np.argsort(-grown[pool] if sort == "rising" else grown[pool], kind="stable")]
        return [c.keys[p] for p in order[:limit]], len(order), {c.keys[p]: f"{now[p]} people in those {round(length / 86400)} days, about {before[p]:.1f} in as many days of the year before" for p in order[:limit]}
    if sort in ("people", "rising", "falling"):
        now = people(since or 0, until or newest + 1) if sort == "people" else people(newest - look.YEAR, newest + 1)
        if sort == "people":
            order = np.argsort(-now, kind="stable")
            order = order[now[order] > 0]
            for p in order[:limit]:
                if since or until:
                    lines[c.keys[p]] = f"{now[p]} people in that period, {a['place_people'][p]} ever"
        else:
            before = people(newest - 2 * look.YEAR, newest - look.YEAR)
            least = max(5, 0.02 * max(now.max(), before.max()))
            grown = np.log((now + least) / (before + least))
            pool = np.flatnonzero((now if sort == "rising" else before) >= least)
            order = pool[np.argsort(-grown[pool] if sort == "rising" else grown[pool], kind="stable")]
            for p in order[:limit]:
                lines[c.keys[p]] = f"{now[p]} people in the past year, {before[p]} the year before"
        return [c.keys[p] for p in order[:limit]], len(order), lines
    keys = [c.keys[p] for p in np.flatnonzero(ok)]
    if sort in RATING_ORDER:
        where, by = RATING_ORDER[sort]
        rows = fetch_all(conn, f"""select r.entity_key, count(*) over () as n, r.recommenders from entity_rating r
            where r.subreddit = %s and r.entity_key = any(%s) and {where} order by {by}, r.entity_key limit %s""", (c.sub, keys, limit))
        if sort == "recommended":
            lines = {r["entity_key"]: f"{r['recommenders']} people recommend it" for r in rows}
    elif sort == "longest_wait":
        rows = fetch_all(conn, """select r.entity_key, count(*) over () as n, r.neg from entity_category_rating r
            where r.subreddit = %s and r.entity_key = any(%s) and r.category = 'wait' and r.neg > 0
            order by r.neg desc, r.entity_key limit %s""", (c.sub, keys, limit))
        lines = {r["entity_key"]: f"{r['neg']} people complain of the wait or of getting in" for r in rows}
    else:
        rows = fetch_all(conn, """select r.entity_key, count(*) over () as n from entity_category_rating r
            where r.subreddit = %s and r.entity_key = any(%s) and r.category = %s and r.rankable
            order by r.lb desc, r.entity_key limit %s""", (c.sub, keys, sort, limit))
    return [r["entity_key"] for r in rows], rows[0]["n"] if rows else 0, lines
