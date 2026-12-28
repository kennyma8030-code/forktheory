"""Build what search reads: the packed arrays of serving_search.sql.

Runs after the scoring views are refreshed, and after new comments are
embedded. The web process keeps a city's arrays in files and answers a search
from them (app/searchpack.py); this is the only thing that writes them.

What it costs. The first build reads mentions, mention_weights and
comment_embeddings once each, from end to end. Later ones read
mention_weights once and only the mentions and vectors that are new, because a
mention's words and a comment's vector never change: the words are kept in the
`facts` pack, the vectors as codes in search_codes. When the scores say nothing
moved it stops after a look at the small tables. Nothing here waits for a lock
a visitor could hold, or holds one a visitor waits for.

    python serving_search.py            bring everything up to date
    python serving_search.py --full     read every mention again
    python serving_search.py --status   what is there; reads only
"""

import argparse
import hashlib
import json
import os
import time
import zlib
from collections import namedtuple

from app import arrays, heard, hoods, memory, queries, search, searchcodec      # before numpy: see app/__init__.py

import numpy as np

import db
import embedding
import serving
import subreddits

HERE = os.path.dirname(os.path.abspath(__file__))
SQL_FILE = "serving_search.sql"

# The layout of the packs. Raise it with any change app/searchpack.py has to
# know of; the old version of the site keeps reading the old one.
FORMAT = 1

RUN = 16384              # comments in one row of search_codes, about 6 MB
BEST = 3                 # comments named ahead for a place in a list with no text
# With more than this many new mentions or vectors the table is read from end
# to end; with fewer, each is looked up.
SCAN_OVER = 20_000
CHUNK = 5_000
NO_SCORE = -(1 << 31)    # a comment whose upvotes are not known: after all others

# Two builds at once would do the same work twice. The ASCII bytes "srchPack".
LOCK_KEY = 0x73726368_5061636B
# How long one waits for the other. A refresh waits here with its own lock in
# hand, and must not do so for as long as somebody's build by hand hangs.
LOCK_WAIT = "60s"


# --- reading -----------------------------------------------------------------

class _Rows:
    """The file COPY ... BINARY writes to: rows of fixed width, handed on in
    blocks as a numpy array of `dtype`. Every column must be not null."""

    def __init__(self, columns, take):
        self.dtype = np.dtype([("fields", ">i2")] + [x for name, t in columns
                                                     for x in ((f"_{name}", ">i4"), (name, t))])
        self.take, self.rest, self.header = take, bytearray(), True

    def write(self, data):
        self.rest += data
        if self.header:
            if len(self.rest) < 19:
                return
            # signature 11, flags 4, extension length 4 and the extension
            del self.rest[:19 + int.from_bytes(self.rest[15:19], "big")]
            self.header = False
        if len(self.rest) >= 1 << 20:
            self._hand_on()

    def _hand_on(self):
        cut = len(self.rest) // self.dtype.itemsize * self.dtype.itemsize
        if cut:
            self.take(np.frombuffer(bytes(self.rest[:cut]), self.dtype))
            del self.rest[:cut]

    def close(self):
        self._hand_on()
        if self.rest != b"\xff\xff":
            raise RuntimeError(f"COPY ended early or a row held a null: {len(self.rest)} bytes left")


def _copy(conn, sql, params, columns, take):
    with conn.cursor() as cur:
        out = _Rows(columns, take)
        cur.copy_expert(f"copy ({cur.mogrify(sql, params).decode()}) to stdout (format binary)", out, size=1 << 20)
        out.close()


WEIGHTS = (("city", ">i2"), ("id", ">i8"), ("comment", ">i8"), ("place", ">i8"),
           ("person", ">i8"), ("thread", ">i8"), ("up", ">i4"), ("at", ">i4"))


def _weights(conn, cities):
    """Every mention the board counts, as one structured array in order of id.
    Text ids arrive as 64-bit hashes: they are only ever compared, and two of
    a few million being the same is a one in a million accident."""
    kept, blocks = np.dtype([(n, t.replace(">", "<")) for n, t in WEIGHTS]), []

    def take(rows):
        out = np.empty(len(rows), kept)
        for n in kept.names:
            out[n] = rows[n]
        blocks.append(out)
    _copy(conn, """
        select array_position(%s::text[], subreddit)::int2, mention_id, hashtextextended(comment_id, 0),
               hashtextextended(entity_key, 0),
               hashtextextended(coalesce(nullif(author, '[deleted]'), comment_id), 0),
               hashtextextended(thread_id, 0), coalesce(score, %s)::int4, extract(epoch from created_utc)::int4
        from mention_weights where subreddit = any(%s)
    """, (cities, NO_SCORE, cities), WEIGHTS, take)
    rows = np.concatenate(blocks) if blocks else np.empty(0, kept)
    rows["city"] -= 1                                   # Postgres counts from one
    return rows[np.argsort(rows["id"], kind="stable")]


class Facts:
    """What each mention says, remembered: whether it knocks its place, the
    words it uses (dishes, then descriptors, then what its notes say of how
    the place is: app/heard.py), where it puts the place and whether it says
    the place closed, opened or moved."""

    def __init__(self, blob=None):
        if blob is None:
            self.id, self.knock = np.empty(0, np.int64), np.empty(0, np.uint8)
            self.hint, self.start = np.empty(0, np.int32), np.zeros(1, np.int64)
            self.status = np.empty(0, np.uint8)
            self.term, self.terms, self.hints = np.empty(0, np.int32), [], []
        else:
            a = arrays.unpack(blob)
            self.id, self.knock, self.hint = a["id"], a["knock"], a["hint"]
            self.start, self.term, self.status = a["start"], a["term"], a["status"]
            words = json.loads(bytes(a["words"]))
            if words.get("notes") != NOTES:
                self.__init__()             # learned before the notes were read, or by other patterns
                return
            self.terms, self.hints = [(kind, t) for kind, t in words["terms"]], words["hints"]

    def blob(self):
        words = json.dumps({"terms": self.terms, "hints": self.hints, "notes": NOTES}).encode()
        return arrays.pack({"id": self.id, "knock": self.knock, "hint": self.hint, "start": self.start,
                            "term": self.term, "status": self.status, "words": np.frombuffer(words, np.uint8)})

    def new(self, ids):
        """Those of `ids` it does not know."""
        return ids[~np.isin(ids, self.id, assume_unique=True)]

    def add(self, rows):
        """rows: any number of (mention id, knock, dishes, descriptors, neighborhood hint, status, notes)."""
        terms = {t: i for i, t in enumerate(self.terms)}
        hints = {h: i for i, h in enumerate(self.hints)}
        ids, knock, hint, status, count, term = [], [], [], [], [], []
        for mid, k, dishes, tags, where, state, notes in rows:
            before = len(term)
            for kind, said in (("dish", dishes), ("tag", tags), ("heard", heard.hears(notes))):
                # A legacy row holds a bare string where the list goes
                # (queries.MENTION_COLUMNS): it reads as nothing said.
                for v in said if isinstance(said, list) else ():
                    if v is not None:
                        term.append(terms.setdefault((kind, str(v).lower()), len(terms)))
            ids.append(mid)
            knock.append(bool(k))
            hint.append(-1 if where is None else hints.setdefault(where, len(hints)))
            status.append(STATUS.index(state) if state in STATUS else 0)
            count.append(len(term) - before)
        if not ids:
            return
        self.terms, self.hints = list(terms), list(hints)
        n = np.concatenate([np.diff(self.start), np.array(count, np.int64)])
        self.id = np.concatenate([self.id, np.array(ids, np.int64)])
        self.knock = np.concatenate([self.knock, np.array(knock, np.uint8)])
        self.hint = np.concatenate([self.hint, np.array(hint, np.int32)])
        self.status = np.concatenate([self.status, np.array(status, np.uint8)])
        self.term = np.concatenate([self.term, np.array(term, np.int32)])
        self.start = np.concatenate([[0], np.cumsum(n)]).astype(np.int64)
        order = np.argsort(self.id, kind="stable")
        self.term = self.term[arrays.spans(self.start, order)]
        self.start = np.concatenate([[0], np.cumsum(n[order])]).astype(np.int64)
        self.id, self.knock = self.id[order], self.knock[order]
        self.hint, self.status = self.hint[order], self.status[order]


FACTS = f"""select m.id, {queries.SEARCH_KNOCK.replace('w.is_negated', 'm.is_negated')},
                   m.dishes, m.descriptors, m.neighborhood_hint, m.status, m.notes from mentions m"""

# Which patterns the notes were read by. Another number has every mention read
# again: raise it with any change to app/heard.py that is worth one scan.
NOTES = 1

# What Facts.status and Said.status hold: the index in this list.
STATUS = (None, "closed", "opened", "moved")

# A city's counted mentions, one entry each: the place as an index of `keys`
# (-1: not on the board), the person and the comment as numbers that say only
# who is the same, the time in seconds, the status and whether it is a knock.
Said = namedtuple("Said", "keys place person comment at status knock")


def _learn(conn, facts, ids):
    """Read the mentions `ids` into facts, once and for all."""
    if len(ids) > SCAN_OVER:
        with conn.cursor("search_facts") as cur:        # a few at a time, never a whole corpus here
            cur.itersize = 20_000
            cur.execute(FACTS)
            want = set(ids.tolist())
            facts.add(r for r in cur if r[0] in want)
    else:
        ids = ids.tolist()
        facts.add(r for a in range(0, len(ids), CHUNK)
                  for r in db._read(conn, f"{FACTS} where m.id = any(%s)", (ids[a:a + CHUNK],)))
    conn.commit()


def _fetch_all(conn, sql, params=()):
    """app.db.fetch_all's shape, on this script's own connection."""
    from psycopg2.extras import RealDictCursor
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(sql, params)
        return [dict(r) for r in cur.fetchall()]


def _there(conn, table):
    return db._read(conn, "select to_regclass(%s) is not null", (table,))[0][0]


# --- one city ----------------------------------------------------------------

def _places(conn, sub):
    """The city's open places, most talked about first, which is the order a
    search with nothing to match ranks by (queries.search_board)."""
    summaries = _there(conn, "place_summaries")
    told = "coalesce(s.summary_v1, s.summary)" if summaries else "null::text"      # queries.SHOWN_SUMMARY
    join = ("left join place_summaries s on s.subreddit = l.subreddit and s.resolved_key = l.entity_key"
            " and s.summary is not null") if summaries else ""
    return _fetch_all(conn, f"""
        select l.entity_key as key, hashtextextended(l.entity_key, 0) as hash, l.official_name as official,
               l.cuisine, l.boroughs[1] as borough, coalesce(l.distinct_authors, 0)::int as people,
               coalesce(l.is_chain, false) as chain, {told} as told
        from entity_leaderboard l {join}
        where l.subreddit = %s and not coalesce(l.closed, false)
          and not exists (select 1 from excluded_entities x
                          where x.subreddit = l.subreddit and x.entity_key = l.entity_key)
        order by l.distinct_authors desc nulls last, l.entity_key
    """, (sub,))


def _find(sorted_values, wanted):
    """Where each of `wanted` is in `sorted_values`, -1 where it is not."""
    if not len(sorted_values):
        return np.full(len(wanted), -1, np.int64)
    at = np.minimum(np.searchsorted(sorted_values, wanted), len(sorted_values) - 1)
    return np.where(sorted_values[at] == wanted, at, -1)


def _distinct(*columns):
    """(the distinct rows of some integer columns, in order; how often each)."""
    order = np.lexsort(columns[::-1])
    cols = [c[order] for c in columns]
    new = np.ones(len(order), bool)
    if len(order):
        new[1:] = np.logical_or.reduce([c[1:] != c[:-1] for c in cols])
    first = np.flatnonzero(new)
    return [c[first] for c in cols], np.diff(np.append(first, len(order)))


def _hoods(conn, sub, places, m_place, m_hint, facts):
    """Each place's neighborhood as the lists show it (hoods.names): from the
    city's lookup, else what its commenters say most, where that is one."""
    known = hoods.lookup(conn, sub, _fetch_all)
    real = {n.casefold(): n for n in (*known.values(), *(hoods.BOROUGH if sub == subreddits.HOME else ()))}
    has, said = m_hint >= 0, {}
    (p, h), n = _distinct(m_place[has], m_hint[has])
    for i in sorted(range(len(p)), key=lambda i: (p[i], -n[i], facts.hints[h[i]])):
        said.setdefault(int(p[i]), facts.hints[h[i]])
    out = []
    for i, place in enumerate(places):
        name = known.get(place["key"])
        if name is None and i in said:
            name = real.get(said[i].casefold()) if real else said[i]
        out.append(name)
    return out


def _heard(said, f, facts):
    """{what: {entity key: people}} for how a place is and what it lacks, over
    every mention of the city: search's own arrays leave out those that knock
    their place, and "too loud, never again" is evidence of loud."""
    keep = np.array([kind == "heard" and (t in heard.KEPT or t.startswith((heard.UNTIL, heard.LACKS)))
                     for kind, t in facts.terms] + [False])
    m_term = facts.term[arrays.spans(facts.start, f)]
    m_of = np.repeat(np.arange(len(f)), facts.start[f + 1] - facts.start[f])
    hit = keep[m_term] & (said.place[m_of] >= 0)
    (t, p, _), _ = _distinct(m_term[hit], said.place[m_of[hit]], said.person[m_of[hit]])
    (t, p), n = _distinct(t, p)
    out = {}
    for a, b, c in zip(t.tolist(), p.tolist(), n.tolist()):
        out.setdefault(facts.terms[a][1], {})[said.keys[b]] = c
    return out


def _line(text):
    """One entry of a list that is searched as one text: a line of its own."""
    return " ".join(text.split()) + "\n"


def _against(w, f, m_place, m_person, facts, renumber, terms, of):
    """The mentions that knock their place, as arrays of the same shape and in
    the numbers of the serve pack `of`. The search box never reads them, since
    a complaint recommends nothing. Ask does: "too loud, never again" is what
    somebody who asks whether a place is quiet has to be told, and without
    these every count of people was short by one in five."""
    o = np.lexsort((w["id"], w["comment"]))
    w, f, m_place, m_person = w[o], f[o], m_place[o], m_person[o]
    comments, first, m_comment = np.unique(w["comment"], return_index=True, return_inverse=True)
    m_term = renumber[facts.term[arrays.spans(facts.start, f)]]
    m_of = np.repeat(np.arange(len(f)), facts.start[f + 1] - facts.start[f])
    (t, m), _ = _distinct(m_term[m_term >= 0], m_of[m_term >= 0])
    return arrays.pack({
        "of": np.frombuffer(of.encode(), np.uint8),
        "comment": comments, "comment_at": arrays.groups(m_comment, len(comments)),
        "m_id": w["id"].astype(np.int32), "m_place": m_place, "m_person": m_person, "m_at": w["at"],
        "term_m_at": arrays.groups(t, terms), "term_m": m.astype(np.int32),
    }), (comments, w["id"][first])


def make_city(conn, sub, w, facts):
    """(serve pack, vocab pack, against pack, (its comments' hashes, a mention
    id of each) for serve and for against) of one city. w is its part of
    _weights()."""
    places = _places(conn, sub)
    by_hash = np.array([p["hash"] for p in places], np.int64)
    order = np.argsort(by_hash).astype(np.int32)
    at = _find(by_hash[order], w["place"])
    m_place = np.full(len(w), -1, np.int32)
    m_place[at >= 0] = order[at[at >= 0]]
    f = _find(facts.id, w["id"])
    said = Said([p["key"] for p in places], m_place, w["person"], w["comment"], w["at"],
                facts.status[f], facts.knock[f])
    vocab = {**_vocab(conn, sub, w, f, facts),
             "extra": {**search.extra_rows(conn, sub, said), "heard": _heard(said, f, facts)}}
    on = m_place >= 0
    near = _hoods(conn, sub, places, m_place[on], facts.hint[f[on]], facts)

    # What a search may count: a mention of a place on the board that does not
    # knock it. In order of comment, since a search starts from comments.
    # People are numbered over both kinds, so that those who praise and those
    # who knock can be counted together.
    m_person = np.zeros(len(w), np.int32)
    m_person[on] = np.unique(w["person"][on], return_inverse=True)[1]
    ok, bad = on & (facts.knock[f] == 0), on & (facts.knock[f] != 0)
    knocks = w[bad], f[bad], m_place[bad], m_person[bad]
    w, f, m_place, m_person = w[ok], f[ok], m_place[ok], m_person[ok]
    o = np.lexsort((w["id"], w["comment"]))
    w, f, m_place, m_person = w[o], f[o], m_place[o], m_person[o]
    comments, first, m_comment = np.unique(w["comment"], return_index=True, return_inverse=True)
    threads, m_thread = np.unique(w["thread"], return_inverse=True)
    m_term = facts.term[arrays.spans(facts.start, f)]
    m_of = np.repeat(np.arange(len(f)), facts.start[f + 1] - facts.start[f])

    # The words, in the order of their text so that one can be looked up.
    names = sorted((" ".join(facts.terms[t][1].split()), facts.terms[t][0], int(t)) for t in np.unique(m_term))
    renumber = np.full(len(facts.terms) + 1, -1, np.int32)
    renumber[[t for _, _, t in names]] = np.arange(len(names))
    m_term = renumber[m_term]
    (t, m), _ = _distinct(m_term, m_of)
    (pt, pp, _), _ = _distinct(m_term, m_place[m_of], m_person[m_of])
    (tt, tp), people = _distinct(pt, pp)
    most = np.lexsort((tp, -people, tt))
    words, words_at = arrays.strings([_line(name) for name, _, _ in names])
    found = dict(db._read(conn, "select hashtextextended(id, 0), title from threads where subreddit = %s", (sub,)))
    titles, titles_at = arrays.strings([_line((found.get(int(h)) or "").lower()) for h in threads])
    keys, keys_at = arrays.strings([p["key"] for p in places])
    shown, shown_at = arrays.strings([json.dumps(
        [p["official"], p["cuisine"], p["borough"], p["people"], near[i], p["told"]], separators=(",", ":"))
        for i, p in enumerate(places)])
    texts = [name for name, _, _ in names]
    if len(w) and int(w["id"].max()) >= 1 << 31:
        raise RuntimeError("mention ids no longer fit the pack's int4: raise FORMAT and widen m_id")

    serve = {
        "place_key": keys, "place_key_at": keys_at, "place": shown, "place_at": shown_at,
        "place_chain": np.array([p["chain"] for p in places], np.uint8),
        "place_people": np.array([p["people"] for p in places], np.int32),
        "place_best": _best(w, m_place, len(places)),
        "comment": comments, "comment_at": arrays.groups(m_comment, len(comments)),
        "m_id": w["id"].astype(np.int32), "m_place": m_place, "m_person": m_person,
        "m_thread": m_thread.astype(np.int32), "m_up": w["up"], "m_at": w["at"],
        "title": titles, "title_at": titles_at,
        "term": words, "term_at": words_at, "term_dish": np.array([k == "dish" for _, k, _ in names], np.uint8),
        "term_m_at": arrays.groups(t, len(names)), "term_m": m.astype(np.int32),
        "term_p_at": arrays.groups(tt, len(names)), "term_p": tp[most].astype(np.int32),
        "term_people": people[most].astype(np.int32),
        # Which terms are a phrase once case, accents and punctuation are
        # folded away, and which hold a word, whatever its number.
        **_index("phrase", [{search.fold(t)} for t in texts]),
        **_index("word", [{search.stem(x) for x in search.fold(t).split()} for t in texts]),
    }
    serve = arrays.pack(serve)
    against, complained = _against(*knocks, facts, renumber, len(names), _sha(serve))
    return serve, json.dumps(vocab, separators=(",", ":")).encode(), against, (comments, w["id"][first]), complained


def _index(name, said):
    """What finds terms by a text: the texts in order as one blob, and the
    terms of each. said: a set of texts per term."""
    pairs = sorted((x, t) for t, xs in enumerate(said) for x in xs if x)
    order = {x: i for i, x in enumerate(dict.fromkeys(x for x, _ in pairs))}
    blob, at = arrays.strings(list(order))
    owner = np.array([order[x] for x, _ in pairs], np.int64)
    return {name: blob, f"{name}_at": at, f"{name}_t_at": arrays.groups(owner, len(order)),
            f"{name}_t": np.array([t for _, t in pairs], np.int32)}


def _best(w, m_place, n):
    """The most upvoted mentions of each place, in queries.board_evidence's
    order: int32 (n, BEST), -1 where there are fewer."""
    o = np.lexsort((w["id"], -w["at"].astype(np.int64), -w["up"].astype(np.int64), m_place))
    p = m_place[o]
    nth = np.arange(len(o)) - arrays.groups(p, n)[p]
    out, top = np.full((n, BEST), -1, np.int32), nth < BEST
    out[p[top], nth[top]] = w["id"][o][top]
    return out


def _vocab(conn, sub, w, f, facts):
    """The rows the vocabulary is made of (search.build_vocabulary), as
    queries.vocab_* give them, but counted from the arrays in one go: those
    three statements read every mention of the city three times."""
    places = queries.vocab_places(conn, sub, _fetch_all)
    m_term = facts.term[arrays.spans(facts.start, f)]
    m_of = np.repeat(np.arange(len(f)), facts.start[f + 1] - facts.start[f])
    n = np.bincount(m_term, minlength=len(facts.terms))
    terms = [{"kind": kind, "term": t, "n": int(n[i])} for i, (kind, t) in enumerate(facts.terms)
             if n[i] >= search.TERM_MIN and kind != "heard"]
    keys = dict(db._read(conn, """select hashtextextended(entity_key, 0), entity_key
                                  from entity_leaderboard where subreddit = %s""", (sub,)))
    # A hint is counted by its lower case, whatever its spelling.
    low, of = {}, np.zeros(len(facts.hints) + 1, np.int64)
    for i, h in enumerate(facts.hints):
        of[i] = low.setdefault(h.lower(), len(low))
    low, has = list(low), facts.hint[f] >= 0
    (p, h), n = _distinct(w["place"][has], of[facts.hint[f][has]])
    areas = [{"entity_key": keys[int(a)], "term": low[b], "n": int(c)} for a, b, c in zip(p, h, n) if int(a) in keys]
    cuisines = {p["cuisine"].lower() for p in places if p["cuisine"]}
    want = np.array([kind == "tag" and t in cuisines for kind, t in facts.terms] + [False])
    hit = want[m_term]
    (t, p, _), _ = _distinct(m_term[hit], w["place"][m_of[hit]], w["person"][m_of[hit]])
    (t, p), n = _distinct(t, p)
    tags = [{"entity_key": keys[int(b)], "term": facts.terms[a][1], "n": int(c)} for a, b, c in zip(t, p, n)
            if c >= search.CUISINE_TAG_MIN and int(b) in keys]
    return {"places": places, "tags": tags, "areas": areas, "terms": terms}


# --- codes -------------------------------------------------------------------

VECTORS = (("comment", ">i8"),
           ("vector", np.dtype([("dims", ">i2"), ("zero", ">i2"), ("v", ">f2", (embedding.DIMS,))])))


# What each pack's comments are coded under: the codec's name, and for those
# that knock a name of their own beside it, so that no search reads them.
PARTS = {"serve": "", "against": searchcodec.AGAINST}


def coded(conn, sub, codec, part="serve"):
    """The hashes of the city's comments that have a code."""
    have = [np.frombuffer(r[0], "<i8") for r in db._read(
        conn, "select ids from search_codes where subreddit = %s and codec = %s",
        (sub, codec.version + PARTS[part]))]
    return np.concatenate(have) if have else np.empty(0, np.int64)


def _codes(conn, want, codec):
    """{city: (hashes, codes)} of the comments that have a vector and no code
    yet. want: {(city, part): (hashes in order, a mention id of each)}."""
    todo = {}
    for sub, (hashes, mentions) in want.items():
        new = ~np.isin(hashes, coded(conn, sub[0], codec, sub[1]))
        if new.any() and _embedded(conn, mentions[new]):
            todo[sub] = (hashes[new], mentions[new])
    found = {sub: ([], []) for sub in todo}

    def take(rows):
        for sub, (hashes, _) in todo.items():
            mine = _find(hashes, rows["comment"].astype(np.int64)) >= 0
            if mine.any():
                found[sub][0].append(rows["comment"][mine].astype("<i8"))
                found[sub][1].append(codec.encode(rows["vector"]["v"][mine]))
    if sum(len(h) for h, _ in todo.values()) > SCAN_OVER:
        _copy(conn, """select hashtextextended(comment_id, 0), halfvec_send(embedding)
                       from comment_embeddings where model = %s""", (embedding.MODEL_KEY,), VECTORS, take)
    else:
        for _, mentions in todo.values():
            for a in range(0, len(mentions), CHUNK):
                _copy(conn, """
                    select hashtextextended(e.comment_id, 0), halfvec_send(e.embedding)
                    from comment_embeddings e where e.model = %s and e.comment_id = any(array(
                        select w.comment_id from mention_weights w where w.mention_id = any(%s)))
                """, (embedding.MODEL_KEY, mentions[a:a + CHUNK].tolist()), VECTORS, take)
    conn.commit()
    return {sub: (np.concatenate(i), np.vstack(c)) for sub, (i, c) in found.items() if i}


def _embedded(conn, mentions):
    """Whether it is worth looking for these comments' vectors. A city nobody
    has embedded has hundreds of thousands without one, and would have the
    whole table read at every build: a look at a few hundred of them says so."""
    if len(mentions) <= CHUNK:
        return True
    some = mentions[np.linspace(0, len(mentions) - 1, 400).astype(int)].tolist()
    return db._read(conn, """
        select exists (select 1 from mention_weights w join comment_embeddings e on e.comment_id = w.comment_id
                       where w.mention_id = any(%s) and e.model = %s)""", (some, embedding.MODEL_KEY))[0][0]


def _append(conn, sub, codec, ids, codes, part="serve"):
    """Add codes to the city's last run, and to new ones as it fills."""
    name = codec.version + PARTS[part]
    with conn.cursor() as cur:
        cur.execute("""select run, n, ids, codes from search_codes where subreddit = %s and codec = %s
                       order by run desc limit 1""", (sub, name))
        last, run = cur.fetchone(), 0
        if last:
            run = last[0] + (last[1] >= RUN)
            if run == last[0]:
                ids = np.concatenate([np.frombuffer(last[2], "<i8"), ids])
                codes = np.vstack([np.frombuffer(last[3], np.uint8).reshape(-1, searchcodec.CODE_BYTES), codes])
        for a in range(0, len(ids), RUN):
            i, c = ids[a:a + RUN].astype("<i8").tobytes(), codes[a:a + RUN].tobytes()
            cur.execute("""
                insert into search_codes (subreddit, codec, run, version, n, ids, codes)
                values (%s, %s, %s, %s, %s, %s, %s)
                on conflict (subreddit, codec, run) do update
                  set version = excluded.version, n = excluded.n, ids = excluded.ids, codes = excluded.codes
            """, (sub, name, run + a // RUN, _sha(i + c), len(ids[a:a + RUN]), i, c))
            conn.commit()


# --- the build ---------------------------------------------------------------

def _sha(data):
    return hashlib.sha256(data).hexdigest()[:16]


def _store(conn, sub, part, blob, source=None):
    """Write one pack, unless the same one is there. True when it was written."""
    version, at = _sha(blob), (sub, part, FORMAT)
    old = db._read(conn, "select version from search_packs where subreddit = %s and part = %s and format = %s", at)
    with conn.cursor() as cur:
        if old and old[0][0] == version:
            cur.execute("""update search_packs set source = %s where subreddit = %s and part = %s and format = %s
                           and source is distinct from %s""", (source, *at, source))
        else:
            cur.execute("""
                insert into search_packs (subreddit, part, format, version, source, data) values (%s, %s, %s, %s, %s, %s)
                on conflict (subreddit, part, format) do update
                  set version = excluded.version, source = excluded.source, data = excluded.data, made_at = now()
            """, (*at, version, source, zlib.compress(blob, 6)))
    conn.commit()
    return not (old and old[0][0] == version)


def load_pack(conn, sub, part):
    rows = db._read(conn, "select data from search_packs where subreddit = %s and part = %s and format = %s",
                    (sub, part, FORMAT))
    return zlib.decompress(rows[0][0]) if rows else None


def _source(conn):
    """A fingerprint of all that is packed, from the small tables: the board
    moves with every mention that comes or goes and every person who writes.
    The code is part of it (`-- code:` in the .sql), so a release that builds
    differently builds."""
    parts = [serving.Area(os.path.join(HERE, SQL_FILE)).sha]
    for table, what in (("entity_leaderboard", "row(t.subreddit, t.entity_key, t.raw_mentions, t.distinct_authors,"
                                               " t.official_name, t.cuisine, t.boroughs, t.is_chain, t.closed)"),
                        ("entity_alias", "t"), ("excluded_entities", "t"), ("place_labels", "t"),
                        ("place_summaries", "row(t.subreddit, t.resolved_key, t.updated_at)"),
                        ("restaurant_details", "t"), ("similar_builds", "t")):
        if _there(conn, table):
            parts += map(str, db._read(
                conn, f"select count(*), sum(hashtextextended(({what})::text, 0)) from {table} t", ())[0])
    conn.commit()
    return _sha("|".join(parts).encode())


def apply(conn):
    """Create the tables where they are missing."""
    with open(os.path.join(HERE, SQL_FILE), encoding="utf-8") as f, conn.cursor() as cur:
        cur.execute(f.read())
    conn.commit()


def build(conn, verbose=True, full=False):
    """Bring the packs up to date with the scoring views as they are now.
    Returns the names of the cities whose packs or codes changed.

    A reader finds each pack whole, old or new. A city's codes are written
    before its pack, so the pack never names comments whose codes are still to
    come; a comment with no vector yet is simply not found by meaning.

    A city that fails keeps its old packs and stops no other. Which did is
    raised at the end, as serving.CitiesFailed."""
    say = (lambda s: print(s, flush=True)) if verbose else (lambda s: None)
    apply(conn)
    with conn.cursor() as cur:
        cur.execute("select set_config('lock_timeout', %s, true)", (LOCK_WAIT,))
        cur.execute("select pg_advisory_lock(%s)", (LOCK_KEY,))
        cur.execute("set max_parallel_workers_per_gather = 0")
    conn.commit()
    try:
        return _build(conn, say, full)
    finally:
        conn.rollback()
        with conn.cursor() as cur:
            cur.execute("reset max_parallel_workers_per_gather")
            cur.execute("select pg_advisory_unlock(%s)", (LOCK_KEY,))
        conn.commit()
        memory.give_back()              # the poller lives on, and needs none of it


def _comments(conn, sub, part="serve"):
    """What make_city gave _codes for a city, from its stored pack. None without one."""
    blob = load_pack(conn, sub, part)
    if blob is None:
        return None
    a = arrays.unpack(blob)
    return a["comment"], a["m_id"][a["comment_at"][:-1]].astype(np.int64)


def _build(conn, say, full):
    began, codec, source = time.time(), searchcodec.codec(), _source(conn)
    cities = [r[0] for r in db._read(conn, "select distinct subreddit from momentum_windows order by 1", ())]
    known = db._read(conn, "select source from search_packs where subreddit = '' and part = 'facts' and format = %s",
                     (FORMAT,))
    want, packs, facts, changed, failed = {}, {}, None, set(), {}

    def fails(sub, e):
        if conn.closed:
            raise e
        conn.rollback()
        failed[sub] = e
        say(f"  search: {sub} not packed: {type(e).__name__}: {str(e).strip()[:200]}")
    if known and known[0][0] == source and not full:
        want = {(sub, part): _comments(conn, sub, part) for sub in cities for part in PARTS}
    if not want or None in want.values():
        w = _weights(conn, cities)
        conn.commit()
        facts = Facts(None if full else load_pack(conn, "", "facts"))
        new = facts.new(w["id"])
        if len(new):
            _learn(conn, facts, new)
            # Scored by the last refresh and deleted since.
            w = w[np.isin(w["id"], facts.id)]
        say(f"  search: {len(new):,} new of {len(w):,} mentions read ({time.time() - began:.1f}s)")
        for i, sub in enumerate(cities):
            try:
                serve, vocab, against, *found = make_city(conn, sub, w[w["city"] == i], facts)
                conn.commit()
            except Exception as e:
                fails(sub, e)
                for part in PARTS:
                    want.pop((sub, part), None)
                continue
            want.update({(sub, part): x for part, x in zip(PARTS, found)})
            packs[sub] = tuple(zlib.compress(x, 1) for x in (vocab, serve, against))
    if _there(conn, "comment_embeddings"):
        try:
            fresh = _codes(conn, want, codec)
        except Exception as e:              # read for all of them at once
            fresh = {}
            for sub, _ in want:
                fails(sub, e)
        for (sub, part), (ids, codes) in fresh.items():
            try:
                _append(conn, sub, codec, ids, codes, part)
            except Exception as e:
                fails(sub, e)
                continue
            changed.add(sub)
            say(f"  search: {len(ids):,} comments of {sub} coded ({time.time() - began:.1f}s)")
    for sub, made in packs.items():
        try:
            for part, blob in zip(("vocab", "serve", "against"), made):
                if _store(conn, sub, part, zlib.decompress(blob)):
                    changed.add(sub)
        except Exception as e:
            fails(sub, e)
    if facts:
        # Last: until this says so, the next build does all of it again.
        _store(conn, "", "facts", facts.blob(), None if failed else source)
    say(f"  search: {len(changed)} of {len(cities)} cities changed ({time.time() - began:.1f}s)")
    if failed:
        raise serving.CitiesFailed(failed)
    return sorted(changed)


def status(conn):
    for r in db._read(conn, """
        select subreddit, part, format, version, length(data), made_at from search_packs
        union all select subreddit, 'codes ' || codec, count(*)::int, sum(n)::text, sum(length(codes)), null
        from search_codes group by 1, 2 order by 1, 2""", ()):
        print("  {:16} {:18} {:>4} {:>18} {:>12,} bytes  {}".format(r[0], r[1], r[2], r[3], r[4], r[5] or ""))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--full", action="store_true", help="read every mention again")
    ap.add_argument("--status", action="store_true", help="say what is there and stop")
    args = ap.parse_args()
    conn = db.connect()
    if args.status:
        return status(conn)
    build(conn, full=args.full)


if __name__ == "__main__":
    main()
