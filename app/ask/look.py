"""What Ask's tools look things up with: a condition in a few words, the
comments about a place that speak to it, and the facts of a place on two lines.

All of the looking runs on the search box's arrays (app/searchpack.py), in this
process and in milliseconds, for every city. The first version of Ask asked
another company for a vector on each search, walked an index that holds one
city, and had a second model read sixty comments a place for every condition;
a question with four conditions took over a minute. Here the comments nearest a
condition are found among a place's own in a few milliseconds, and the model
that answers reads them itself.

What a comment was embedded as includes its thread's title. So a bare name in a
thread that asks for quiet places comes out near "quiet". That is worth
something, being a recommendation given for just that, but it is no
description. The two are told apart here: quotes are picked for what they say,
and the names given to such a thread are listed as that.
"""

import json
import re

import numpy as np

from .. import geo, lexicon, queryvec, search, searchcodec, searchpack
from ..db import fetch_all
from ..routers.ledger import display_name
from .tools import ToolUnavailable

DAY = 86400
YEAR = 365 * DAY
# A comment this near a condition is about it. By eye, over some hundred
# conditions: below it the comments drift to other subjects.               TUNE
NEAR = 0.52
# What it adds that the extraction noted the condition itself on the mention
# ("quiet" among its tags), and that the text uses the words.               TUNE
NOTED, WORDED = 0.10, 0.08
SURE = 0.64
# How many of the nearest comments are read from the database per place and
# condition, to pick the ones shown from.                                    TUNE
READ = 10
WORD = re.compile(r"[a-z0-9$]+")
MONEY = re.compile(r"\$ ?\d|\d ?(?:dollars|bucks|pp\b|per person)")
ABOUT_MONEY = re.compile(r"\b(?:price|prices|pricing|cost|costs|expensive|cheap|afford\w*|budget|\$\d+|per person|bill|spend|value|worth)\b|\$", re.I)
PRICES = {1: "$", 2: "$$", 3: "$$$", 4: "$$$$"}
CALENDAR = {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "today", "tonight", "tomorrow", "january",
            "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december", "christmas"}
QUIET = {"quiet", "loud"}
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def city(sub):
    """The city's arrays. Without them Ask has nothing to look in."""
    c = searchpack.current(sub)
    if c is None or not c.meaning:
        raise ToolUnavailable(f"the search data of {sub} is not loaded")
    return c


# --- a condition ---------------------------------------------------------------

class Wish:
    """One condition in the asker's or the model's words, ready to compare."""

    def __init__(self, text, vocab, subject=False):
        """`subject`: it is looked for among all comments and not at a place, so
        "cheap lunch by the station" is about lunch and not about a bill."""
        self.text = " ".join(str(text).split())[:160]
        self.money = bool(ABOUT_MONEY.search(self.text)) and not subject
        # "Price per person" is nearest to other questions about price. What
        # is wanted is somebody saying what they paid.
        self.ask = searchcodec.codec().ask(queryvec.vector("paid $80 per person for dinner, the bill" if self.money else self.text))
        found, _ = search.read_query(self.text, vocab)
        said = [p for t in found.terms for p in t]
        for name, (ways, tags) in lexicon.WISHES.items():
            if any(re.search(rf"\b{re.escape(w)}\b", self.text.lower()) for w in ways[:6]):
                said += tags
        if set(said) & QUIET or re.search(r"\b(?:quiet|noise|noisy|loud)\b", self.text.lower()):
            said += ["quiet", "loud", "noisy"]       # who says it is loud speaks to "quiet" too
        self.sound = bool(set(said) & QUIET)
        self.terms = tuple(dict.fromkeys(said))
        plain = search.fold(self.text).split()
        self.words = {search.stem(w) for w in plain if len(w) > 2 and w not in search.FILLER and w not in search.TEXT_STOP}
        self.words |= {search.stem(w) for t in self.terms for w in t.split() if len(w) > 3}

    def uses(self, text):
        """How many of the condition's words a text uses, and money if it is about that."""
        have = {search.stem(w) for w in WORD.findall(search.fold(text))}
        return min(2, len(self.words & have)) + (2 if self.money and MONEY.search(text) else 0)


def noted(c, wish, only=None):
    """bool per mention: the extraction noted one of the wish's words on it, or
    one of `only`."""
    if not wish.terms:
        return np.zeros(len(c.a["m_id"]), bool)
    terms = np.unique(np.concatenate([c._terms("phrase", p) for p in only or wish.terms]))
    return c._mentions_of(terms)


# --- evidence ------------------------------------------------------------------

BODY_SQL = """
    select m.id as mention_id, m.comment_id, m.restaurant_raw as raw, m.overall_level as level, m.avoid, m.opinion, m.status,
           c.body, c.score as upvotes, c.created_utc, c.thread_id, t.title,
           case when length(c.body) < 140 then (select left(p.body, 300) from comments p where p.id = c.parent_comment_id) end as parent,
           array(select o.restaurant_raw from mentions o where o.comment_id = m.comment_id and o.id <> m.id limit 30) as others
    from mentions m join comments c on c.id = m.comment_id join threads t on t.id = c.thread_id
    where m.id = any(%s)"""


def bodies(conn, ids):
    return {r["mention_id"]: r for r in fetch_all(conn, BODY_SQL, ([int(i) for i in ids],))} if len(ids) else {}


def halves(c):
    """The city's mentions, and those that knock their place, which the search
    box leaves out of its own (serving_search._against)."""
    return [c] if c.against is None else [c, c.against]


def people(c, ok, lo, hi):
    """Per place, how many different people named it from `lo` to `hi`, in the
    places of `ok`: those who knock it too, as "most talked about" means."""
    who = []
    for h in halves(c):
        a = h.a
        rows = np.flatnonzero(ok[a["m_place"]] & (a["m_at"] >= lo) & (a["m_at"] < hi))
        who.append(a["m_place"][rows].astype(np.int64) << 32 | a["m_person"][rows])
    return np.bincount(np.unique(np.concatenate(who)) >> 32, minlength=c.places)


def everybody(c):
    """How many people named any place in the past year, and in the one before."""
    newest = int(c.a["m_at"].max())
    return [len(np.unique(np.concatenate([h.a["m_person"][(h.a["m_at"] > a) & (h.a["m_at"] <= b)] for h in halves(c)])))
            for a, b in ((newest - YEAR, newest), (newest - 2 * YEAR, newest - YEAR))]


def _own(h, places, wishes, since):
    """The mentions of some places in one half, as columns: id, place, person,
    time, whether their comment names many places, and per wish how near they
    are and whether they were noted as saying it, or as saying it is loud."""
    a, j = h.a, h.j
    mine = np.flatnonzero(np.isin(a["m_place"], np.asarray(places, a["m_place"].dtype)))
    if since is not None:
        mine = mine[a["m_at"][mine] >= since]
    said = np.searchsorted(a["comment_at"], mine.astype(a["comment_at"].dtype), "right") - 1
    row = j["comment_row"][said] if j is not None else np.full(len(mine), -1)
    known = row >= 0
    rows, back = np.unique(row[known], return_inverse=True)
    near = np.zeros((len(wishes), len(mine)), np.float32)
    for i, wish in enumerate(wishes):
        if len(rows):
            near[i, known] = h._similar(wish.ask, rows)[back]
    tagged = np.array([noted(h, w)[mine] for w in wishes], bool).reshape(len(wishes), len(mine))
    return (a["m_id"][mine], a["m_place"][mine], a["m_person"][mine], a["m_at"][mine],
            a["comment_at"][said + 1] - a["comment_at"][said] > 2, near, tagged,
            np.array([noted(h, w, ("loud", "noisy"))[mine] if w.sound else np.zeros(len(mine), bool) for w in wishes], bool).reshape(tagged.shape))


def evidence(conn, c, places, wishes, quotes=2, since=None):
    """{(place, i): {"noted", "quotes", "named"}} for each place (its number in
    the arrays) and each wish: how many people's comments were noted as saying
    it, the comments that speak to it best, one a person, and the threads that
    asked for it in which the place was named without another word.

    Where somebody knocks the place in speaking of the wish, one of the quotes
    is theirs: three people who found a room quiet and one who could not hear
    their mother is a different answer from three who found it quiet."""
    parts = [_own(h, places, wishes, since) for h in halves(c)]
    against = np.repeat(np.arange(len(parts)), [len(p[0]) for p in parts]) == 1
    ids, place, person, at, crowded, near, tagged, loud = (np.concatenate(x, axis=-1) for x in zip(*parts))
    newest = int(c.a["m_at"].max()) if len(c.a["m_at"]) else 0
    score = near + NOTED * tagged - 0.012 * (newest - at) / YEAR
    picked, want = {}, set()
    for i, wish in enumerate(wishes):
        for p in places:
            own = np.flatnonzero(place == p)
            own = own[(near[i, own] >= NEAR) | tagged[i, own]]
            order = own[np.argsort(-score[i, own], kind="stable")]
            best = order[:READ * (3 if wish.money else 1)]
            best = np.concatenate([best, [k for k in order[against[order]][:READ // 2] if k not in best]]).astype(np.int64)
            by = str(len(np.unique(person[own[tagged[i, own]]]))) + " people"
            if wish.sound:
                noisy = loud[i, own]
                by = f"{len(np.unique(person[own[tagged[i, own] & ~noisy]]))} as quiet and by {len(np.unique(person[own[noisy]]))} as loud"
            picked[p, i] = (best, by if tagged[i, own].any() else "")
            want.update(ids[best].tolist())
    texts = bodies(conn, list(want))
    out = {}
    for i, wish in enumerate(wishes):
        for p in places:
            best, noted_by = picked[p, i]
            found = []
            for k in best.tolist():
                r = texts.get(int(ids[k]))
                if r is None:
                    continue
                shown, uses, bare = snippet(r["body"], r["raw"], wish, crowded=bool(crowded[k]), others=r["others"])
                # It speaks to the wish when it uses its words, was noted for
                # it, or is so near that other words must say the same.
                speaks = uses or not bare and (score[i, k] > SURE or not wish.money and tagged[i, k])
                found.append((float(score[i, k]) + WORDED * uses, bool(speaks), shown, r, int(person[k]), bool(against[k])))
            found.sort(key=lambda x: -x[0])
            said, named, who = [], [], set()
            for x in found:
                _, speaks, shown, r, one, knocks = x
                if not speaks:
                    if wish.uses(r["title"]) and r["title"] not in [t for _, t in named]:
                        named.append((r["comment_id"], r["title"]))
                elif one not in who:
                    who.add(one)
                    said.append((shown, r, knocks))
            first, rest = said[:quotes], said[quotes:]
            if len(first) > 1 and not any(k for *_, k in first):
                first[-1:] = [x for x in rest if x[2]][:1] or first[-1:]
            out[p, i] = {"noted": noted_by, "quotes": [(shown, r) for shown, r, _ in first], "named": named[:2]}
    return out


# What a comment says of a place that changed, and what only sounds like it:
# "closed on Mondays", "they close at ten".
CHANGED = re.compile(r"\b(?:clos(?:ed|ing|ure)|shut(?:ting|tered)?(?: down)?|re-?open(?:ed|ing|s)|(?:is|are|be|its|it's) coming back|(?:will|to) (?:re-?)?open (?:in|soon|this|next)|rebuilt|(?:has|have|had|just|they|it|since|was|were|got|recently|now) moved|moved (?:locations?|from|across|down|up|into|a few|around the corner)|"
                     r"relocat\w+|new (?:owner\w*|location|spot|management|ownership)|(?:was|been|got|he|she|they|owners?) sold|changed (?:hands|owner\w*)|out of business|(?:being |getting |under |for )(?:remodel\w*|renovat\w*)|"
                     r"burn(?:ed|t) down|(?:because of|had a|after the|kitchen) fire|evicted|rip|gone now|is gone|last day)\b", re.I)
HOURLY = re.compile(r"\b(?:clos(?:ed|es|ing)|shut|open)\b (?:on |for |at |by |every |most |early|around |between |time|kitchen|right )*(?:mon|tue|wed|thu|fri|sat|sun|lunch|dinner|early|\d|noon|midnight|the day|time)|"
                    r"\b(?:i|we|we've|i've|i'd|friends?) (?:just |recently |had |have )?moved|closing time|closed the tab|\bclosed\W+until|glad (?:to know )?it'?s still open", re.I)
# What is said of a place that shut and is back.
BACK = re.compile(r"\b(?:re-?open(?:ed|s)?|rebuilt|open again|back open|are back|is back|still (?:open|there|good|just as|great|as good))\b", re.I)
_news_wish = {}


def _since(c, place, when):
    """How many people named a place after a date."""
    at = int(when.timestamp())
    return len(np.unique(np.concatenate([h.a["m_person"][(h.a["m_place"] == place) & (h.a["m_at"] > at)] for h in halves(c)])))


def told(change):
    """A line on a change: the comment, and who still talked of the place later."""
    shown, r, after = change
    return f"may have changed: [{r['comment_id']}] {r['created_utc']:%b %Y}: {shown} ({after} people named it since)"


def news(conn, c, keys, quotes=1):
    """{key: [(snippet, row)]}: what the comments of the past two years say of
    each place having closed, moved, reopened or changed hands, the newest
    first. Nobody asks for it, and a reader sent to a closed place has been
    told nothing of use, so every place that is shown is looked up."""
    if c.sub not in _news_wish:
        _news_wish[c.sub] = Wish("it closed for good, moved, was sold, reopened", search.vocabulary(c.sub))
    wish = _news_wish[c.sub]
    spots = [c.index[k] for k in keys if k in c.index]
    if not spots:
        return {}
    since = int(c.a["m_at"].max()) - 2 * YEAR
    best = {}
    for h in halves(c):
        ids, place, _, at, _, near, _, _ = _own(h, spots, [wish], since)
        for p in spots:
            own = np.flatnonzero((place == p) & (near[0] >= NEAR - 0.04))
            best.setdefault(p, []).extend(ids[own[np.argsort(-near[0, own], kind="stable")[:READ]]].tolist())
    flagged = fetch_all(conn, """select w.mention_id, w.entity_key from mention_weights w join mentions m on m.id = w.mention_id
        where w.subreddit = %s and w.entity_key = any(%s) and m.status in ('closed', 'moved') and w.created_utc > now() - interval '2 years'
        order by w.created_utc desc limit 200""", (c.sub, list(keys)))
    for r in flagged:
        best.setdefault(c.index.get(r["entity_key"]), []).append(r["mention_id"])
    texts = bodies(conn, list({i for v in best.values() for i in v}))
    some = np.zeros(c.places, bool)
    some[spots] = True
    lately, out = people(c, some, since + YEAR, 1 << 31), {}
    for k in keys:
        found = []
        for i in dict.fromkeys(best.get(c.index.get(k), ())):
            r = texts.get(i)
            if r is None:
                continue
            shown, _, _ = snippet(r["body"], r["raw"], wish, 170, others=r["others"])
            said = HOURLY.sub(" ", shown)
            if CHANGED.search(said):
                found.append((shown, r))
        found.sort(key=lambda x: x[1]["created_utc"], reverse=True)
        # One voice among the hundreds who talk of a famous place has mostly
        # another place in mind.
        if found and (len({r["thread_id"] for _, r in found}) > 1 or lately[c.index[k]] < 150):
            # "It burned down", said by one who has not been since, stands
            # beside the comment that tells of its return.
            shown_as = found[:quotes]
            if not any(BACK.search(x) for x, _ in shown_as):
                shown_as += [x for x in found[quotes:] if BACK.search(x[0])][:1]
            out[k] = [(shown, r, _since(c, c.index[k], r["created_utc"])) for shown, r in shown_as]
    return out


def latest(conn, c, key, most=4):
    """[(what it says, comment)]: the newest comments that say something of a
    place. Quotes are chosen for what they speak to, and a model that is shown
    only those calls the newest of them the latest word."""
    p, rows = c.index.get(key), []
    if p is None:
        return []
    for h in halves(c):
        own = np.flatnonzero(h.a["m_place"] == p)
        own = own[np.argsort(-h.a["m_at"][own], kind="stable")[:5 * most]]
        rows += [(int(h.a["m_at"][i]), int(h.a["m_id"][i])) for i in own]
    rows = [i for _, i in sorted(rows, reverse=True)[:5 * most]]
    texts, out = bodies(conn, rows), []
    for i in rows:
        r = texts.get(i)
        # A list of places says of each only that somebody listed it.
        if r is None or r["opinion"] == "none" and not r["status"] and not CHANGED.search(r["body"]) or len(r["others"] or ()) > 4:
            continue
        shown, _, bare = snippet(r["body"], r["raw"], None, 200, others=r["others"])
        if not bare and len(shown) > 25 and r["comment_id"] not in [x["comment_id"] for _, x in out]:
            out.append((shown, r))
    return out[:most]


def shut(conn, c, keys):
    """{key: "said to have closed, Apr 2026"} for the places of which that was
    said in the past two years and hardly anybody spoke since. For lists that
    have no room for the comment itself."""
    out = {}
    for r in fetch_all(conn, """select w.entity_key as key, max(w.created_utc) as at, count(*) as n from mention_weights w join mentions m on m.id = w.mention_id
            where w.subreddit = %s and w.entity_key = any(%s) and m.status = 'closed' and w.created_utc > now() - interval '2 years' group by 1""", (c.sub, list(keys))):
        if r["key"] in c.index and _since(c, c.index[r["key"]], r["at"]) <= 2 + r["n"]:
            out[r["key"]] = f"said to have closed, {r['at']:%b %Y}"
    return out


SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+|(?<=\s)[-*•]\s+")
SNIPPET = 260


def _mine(parts, name, others):
    """The parts of a comment that speak of the place called `name`: one that
    names another place, and what follows it up to the next name, is about
    that one. "Ask for the Bankers Room" is said of the steakhouse named just
    before it, and not of the one named above. All of them where the comment
    never spells the name, or names nobody else."""
    has = [set(search.fold(p).split()) for p in parts]
    rest = [w for w in (set(search.fold(o or "").split()) for o in others or ()) if w and not w <= name and not name <= w]
    if not name or not rest or not any(name <= h for h in has):
        return parts
    out, on = [], True
    for p, h in zip(parts, has):
        if name <= h:
            on = True
        elif any(w <= h for w in rest):
            on = False
        out.append(p if on else None)
    return out


def snippet(body, raw, wish=None, chars=SNIPPET, crowded=False, others=None):
    """(the part of a comment that says most, how well it speaks to the wish,
    whether it is a bare name). A long comment is cut around the sentence that
    uses the wish's words or, failing that, that names the place. In a comment
    about several places (`crowded`, or by the names in `others`) only what
    stands beside this one's name speaks of it."""
    body = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", body or "").strip()
    parts = [p.strip() for p in SENTENCE.split(body) if p and p.strip()]
    if not parts:
        return "", 0, True
    name = set(search.fold(raw or "").split())
    kept = _mine(parts, name, others)
    if None in kept:
        # Each stretch about this place, with a mark where others stood.
        parts = [p for n, p in enumerate(kept) if p is not None or (n and kept[n - 1] is not None)]
        parts = [p or "…" for p in parts]
        if parts[-1] == "…":
            parts.pop()
        body = " ".join(parts)
    worth = []
    for n, p in enumerate(parts):
        have = set(search.fold(p).split())
        worth.append((wish.uses(p) if wish else 0) * 2 + (1.5 if name and name <= have else 0))
    named_at = [n for n, p in enumerate(parts) if name and name <= set(search.fold(p).split())]
    if named_at and (crowded or len(parts) > 6):
        worth = [w - (2 if crowded else 0.7) * min(abs(n - x) for x in named_at) for n, w in enumerate(worth)]
    at = max(range(len(parts)), key=lambda n: (worth[n], -n))
    lo = hi = at
    text = parts[at]
    while True:
        after = parts[hi + 1] if hi + 1 < len(parts) else None
        before = parts[lo - 1] if lo else None
        if before is not None and lo == at and named_at and lo - 1 in named_at and len(before) + len(text) < chars:
            text, lo = before + " " + text, lo - 1
        elif after is not None and len(after) + len(text) < chars:
            text, hi = text + " " + after, hi + 1
        elif before is not None and len(before) + len(text) < chars:
            text, lo = before + " " + text, lo - 1
        else:
            break
    if len(text) > chars:
        text = text[:chars].rsplit(" ", 1)[0] + "…"
        hi = min(hi, len(parts) - 1)
    text = ("… " if lo else "") + text + (" …" if hi + 1 < len(parts) else "")
    words = len(search.fold(body).split())
    beside = " ".join(parts[max(0, at - 1):at + 2]) if crowded and named_at else text
    return text, wish.uses(beside) if wish else 0, words <= len(name) + 4 or (len(parts) >= 4 and words / len(parts) < 4)


def quote(shown, r):
    """A comment on one line: its id, when, how it judges the place, what it says."""
    level = r["level"]
    mood = "" if level is None else " praise" if level > 0 else " knock" if level < 0 else " mixed"
    if r["avoid"]:
        mood = " says avoid"
    return f"[{r['comment_id']}] {r['created_utc']:%b %Y}, {r['upvotes'] or 0} up{mood}: {shown}{besides(shown, r)}{answering(r)}"


def besides(shown, r):
    """Whom else a comment names, where the part of it shown does not name
    this place: "under $75 a person" may well be said of the other one."""
    name = set(search.fold(r.get("raw") or "").split())
    if not name or name <= set(search.fold(shown).split()):
        return ""
    rest = [o for o in {search.fold(o): o for o in r.get("others") or () if o}.values() if not set(search.fold(o).split()) <= name]
    return f" (the comment also names {', '.join(rest[:3])}: it may mean that one)" if rest else ""


def answering(r):
    """What a short reply answers. "It moved" says of nothing what moved."""
    said = " ".join(re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", r.get("parent") or "").split())
    if not said or said in ("[deleted]", "[removed]"):
        return ""
    return f" (answering: \"{said[:110].rsplit(' ', 1)[0] + '…' if len(said) > 110 else said}\")"


# --- facts ---------------------------------------------------------------------

FACTS_SQL = """
    select l.entity_key as key, l.official_name, l.cuisine, l.boroughs, l.is_chain, l.closed, l.distinct_authors as people,
           l.last_seen, l.first_seen, l.momentum_fired as rising, l.location_count,
           r.pos, r.neg, r.neutral, r.recommenders, r.rankable, r.badge,
           (select jsonb_object_agg(k.category, jsonb_build_array(k.pos, k.neg)) from entity_category_rating k
             where k.subreddit = l.subreddit and k.entity_key = l.entity_key and k.pos + k.neg >= 5) as categories,
           pl.neighborhood, pl.cuisine as kind,
           (select jsonb_object_agg(d.field, d.value) from restaurant_details d
             where d.subreddit = l.subreddit and d.entity_key = l.entity_key and d.value is not null) as details,
           (select min(d.branch_address) from restaurant_details d
             where d.subreddit = l.subreddit and d.entity_key = l.entity_key and d.field = 'hours') as hours_at,
           coalesce(s.summary_v1, s.summary) as summary
    from entity_leaderboard l
    left join entity_rating r on r.subreddit = l.subreddit and r.entity_key = l.entity_key
    left join place_labels pl on pl.subreddit = l.subreddit and pl.name_key = l.entity_key
    left join place_summaries s on s.subreddit = l.subreddit and s.resolved_key = l.entity_key
    where l.subreddit = %s and l.entity_key = any(%s)"""


def facts(conn, c, keys):
    """{key: what the site knows of the place}, with the people of this year
    and of the year before counted from the arrays."""
    out = {r["key"]: dict(r) for r in fetch_all(conn, FACTS_SQL, (c.sub, list(keys)))}
    vocab = search.vocabulary(c.sub)
    m = vocab.reader.m
    newest = int(c.a["m_at"].max()) if len(c.a["m_at"]) else 0
    for key, f in out.items():
        f["name"] = display_name(f["official_name"], key)
        place = c.index.get(key)
        f["details"] = f["details"] or {}
        f["gone"] = key in m.gone
        f["area"] = f["neighborhood"] or (c.show(place)["neighborhood"] if place is not None else None)
        f["kind"] = f["cuisine"] or f["kind"]
        f["seems"] = "spoken of as expensive" if key in m.seems_dear else "spoken of as cheap" if key in m.seems_cheap else None
        f["at"] = [p.get("address") for p in geo.locations(c.sub, key) if p.get("address")]
    spots = np.zeros(c.places, bool)
    spots[[c.index[k] for k in out if k in c.index]] = True
    year, before = people(c, spots, newest - YEAR, newest + 1), people(c, spots, newest - 2 * YEAR, newest - YEAR)
    for key, f in out.items():
        if key in c.index:
            f["year"], f["before"] = int(year[c.index[key]]), int(before[c.index[key]])
    return out


def percent(pos, neg):
    return f"{int(100 * pos / (pos + neg) + 0.5)}%"


def rated(f):
    """The rating in words: people for and against over the past year."""
    pos, neg = f["pos"] or 0, f["neg"] or 0
    if pos + neg == 0:
        return "no verdicts in the past year"
    if not f["rankable"]:
        return f"few verdicts in the past year ({pos} for, {neg} against)"
    return f"{percent(pos, neg)} positive ({pos} for, {neg} against, past year)"


BADGES = {"consensus": "a consensus pick", "hidden_gem": "a hidden gem", "overhyped_mixed": "much recommended, but rated below the city's middle"}


def head(f):
    """The place's first line. The area is where people put the place and the
    addresses are the official list's, so of several branches nobody knows
    which one is meant: "downtown, 556 Broadway" sent readers to a branch
    eight miles from downtown."""
    price = f["details"].get("price_tier") or f["seems"]
    area = f["area"] or ", ".join(f["boroughs"] or []) or None
    if area and len(f["at"]) != 1:
        area += " by what people say"
    bits = [f["kind"], area, price]
    if len(f["at"]) == 1:
        bits.append(_street(f["at"][0]))
    elif f["at"]:
        bits.append(f"{len(f['at'])} branches: " + "; ".join(_street(a) for a in f["at"][:3]) + (" and more" if len(f["at"]) > 3 else ""))
    marks = []
    if f["gone"]:
        marks.append("COMMENTERS SAY IT HAS CLOSED")
    elif f["closed"]:
        marks.append("the official list marks it closed")
    if f["is_chain"]:
        marks.append("chain")
    return "; ".join([", ".join(b for b in bits if b) or "nothing known of kind or area"] + marks)


def _street(address):
    return " ".join(w.capitalize() if w.isupper() and not w.isdigit() else w for w in address.split())


def crowd(f):
    out = f"{f['people']} people ever, {f.get('year', 0)} in the past year, {f.get('before', 0)} the year before"
    return out + (", talked about more just now" if f["rising"] else "")


def categories(f):
    got = f["categories"] or {}
    return ", ".join(f"{k} {percent(*got[k])} of {sum(got[k])}" for k in ("taste", "value", "service", "atmosphere", "wait") if k in got)


def hours(week):
    """{"mon": ["11:00-22:00"], ...} as "Mon-Thu 11:00-22:00, Sun closed"."""
    week = json.loads(week) if isinstance(week, str) else week
    said = [" and ".join(week.get(d) or []) or "closed" for d in DAYS]
    out, a = [], 0
    for b in range(1, 8):
        if b == 7 or said[b] != said[a]:
            out.append((DAYS[a].title() if b - a == 1 else f"{DAYS[a].title()}-{DAYS[b - 1].title()}") + " " + said[a])
            a = b
    return ", ".join(out)


# --- names in a sentence ---------------------------------------------------------

def places_named(text, vocab, most=6):
    """The places a sentence names, in order: the longest runs of its words
    that are a place's name. One that is also an everyday word or a dish counts
    only when it is typed as a name is, with capitals."""
    from .. import reading
    lx = vocab.reader
    raw = re.findall(r"[^\W_]+(?:['’&.-][^\W_]+)*", text)
    shouted = text.upper() == text
    words, out, i = [search.fold(w) for w in raw], [], 0
    big = [w[:1].isupper() for w in raw]
    while i < len(raw) and len(out) < most:
        for n in range(min(6, len(raw) - i), 0, -1):
            run = [x for w in words[i:i + n] for x in w.split()]
            if not run:
                continue
            if n == 1 and (run[0].isdigit() or run[0] in CALENDAR):
                break
            key = reading._name_at(run, lx, False)
            # A capital alone is a name; beside another capital it is a part
            # of a longer one ("Webster Hall", "Ma Po", "Mission Hills").
            alone = not (i > 1 and big[i - 1]) and not (i + n < len(raw) and big[i + n])
            if key is None and not shouted and big[i] and big[i + n - 1] and alone and (i > 0 or n > 1):
                spelled = lx.name_key(" ".join(run))
                key = lx.vocab.names.get(spelled)
                if key is not None and (lx.people(key) < 5 or spelled in lx.areas or spelled in lx.m.cuisine_words):
                    key = None
            if key is not None and key not in lx.m.areas and not key.isdigit():      # "the 6" is a train
                if key not in out:
                    out.append(key)
                i += n - 1
                break
        else:
            # "is naya still any good": a word of no language that begins a name.
            w = words[i]
            if len(w) > 3 and " " not in w and w not in lx.known and w not in lx.areas and w not in reading.common_words() \
                    and w not in reading.spelled_words() and lx.starts.get(w):
                key = max((lx.vocab.names[s] for s in lx.starts[w] if s.split()[0] == w), key=lx.people, default=None)
                if key is not None and lx.people(key) >= 5 and key not in out:
                    out.append(key)
        i += 1
    if out and re.search(r"\b(?:or|vs\.?|versus|and)\b|,", text):
        # "star kitchen, harbor or empress": what stands in a list with names is one.
        for part in re.split(r"[,.?!:;()\n]|\b(?:or|vs|versus|and)\b", text):
            run = search.fold(part).split()
            if 0 < len(run) <= 3 and len(out) < most and not (set(run) & CALENDAR) and not "".join(run).isdigit() and not places_named(part, vocab, 1):
                key = lx.vocab.names.get(lx.name_key(" ".join(run)))
                spelled = " ".join(run)
                if key is not None and key not in out and lx.people(key) >= 10 and spelled not in lx.areas and lx.term(spelled) is None \
                        and spelled not in lx.m.cuisine_words:
                    out.append(key)
    return out


class Reply:
    """A tool's answer as the model reads it: plain lines, a third shorter
    than the same as JSON, and beside it the ids they show, which are what the
    answer may cite."""

    def __init__(self, text, ids):
        self.text, self.ids = text, list(dict.fromkeys(ids))
