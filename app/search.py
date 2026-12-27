"""Search: what a typed query means, and which places the comments back for it.

Three steps, and a model is in at most one of them.

  1. Match (the browser). The vocabulary below -- cuisines, areas, dishes and
     the commenters' own descriptors -- is sent whole, like /api/names, and
     matched locally on every keystroke.

  2. Understand (understand). Code reads the query (app/reading.py) into
     filters, exclusions and wishes, in a fraction of a millisecond. A model
     is asked only for a query with words the code can make nothing of, only
     where there is a key for one, and never by the first answer.

  3. Retrieve and rank (retrieve). What a city's commenters said is in this
     process as arrays, packed after every refresh (app/searchpack.py). The
     query becomes a vector here too (app/queryvec.py), so neither another
     company nor a table scan is waited for. The comments nearest to it in
     meaning count, those a little further when they say the query's own
     words or when the rest of what is said about the place fits; comments
     that knock a place never do. What counts is grouped by place and ranked
     by ONE number: how many different people wrote a comment that counts.
     Every result carries that number and the comments behind it: the first
     few in full, and the id of every one, so the whole count can be opened
     (comments()). With nothing to match, the rank is the board's own people
     count. Where a city's comments have no vectors the words are matched as
     text, as the ledger's topic is, on as many of them as any comment uses
     together, and the answer says which. Before a city's arrays are here at
     all (a new database, the first seconds of a process) the live tables
     are asked the same thing, more slowly.

Rules that hold throughout: results never wait on a model (mode=fast answers
from the vocabulary and from readings already kept, and the client asks for
mode=full only when a model could read more);
a model interprets and never picks or ranks; nothing here is evidence
(search_parses and search_log are a cache and a log); the query and the
comments are untrusted text, bound into SQL and wrapped as data for the
model.

Every number marked TUNE was set from a first look at production and has
not been measured against real searches yet.
"""

import difflib
import io
import logging
import os
import pathlib
import pickle
import queue
import re
import threading
import time
import unicodedata
import zlib
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, field, replace

import psycopg2
import psycopg2.errors

import subreddits

from . import brief, doubles, geo, lexicon
from . import parse as model_parse
from . import queries, queryvec, searchcodec, searchpack
from .db import POOL_TIMEOUT, STATEMENT_TIMEOUT_MS, PoolTimeout, connection, fetch_all, fetch_value
from .rankcache import RankCache
from .ratelimit import Window

log = logging.getLogger("uvicorn.error")

# A dish or descriptor is vocabulary once this many mentions used it.      TUNE
TERM_MIN = 5
# A neighbourhood, likewise; and a place belongs to one when at least this
# share of the mentions that place it anywhere place it there.            TUNE
AREA_MIN = 5
AREA_SHARE = 0.2
# A place is filed under a cuisine it has no official label for when at
# least this many people, and this share of everyone who brought it up,
# tagged it so. On production the share splits cleanly: a real second
# cuisine is tagged by a fifth of a place's people or more (Rubirosa as
# Italian, L'Artusi as Italian), a stray tag by under a twentieth (three of
# Breads Bakery's 293 said pizza).                                         TUNE
CUISINE_TAG_MIN = 2
CUISINE_TAG_SHARE = 0.1
EVIDENCE_PER_PLACE = 3
# How many of a place's matching comments a text match names by id. The count
# beside the place is of all of them; the rest are read a page at a time
# (matched_comments), so neither the answer nor the cache that keeps it
# carries an array as long as a popular word's comments.
TEXT_IDS = 50
# The most words one text match looks for. Each is three pattern matches on
# every mention of the city, in a scan no index serves.                    TUNE
TEXT_WORDS_MAX = 6
MAX_WORDS = 4                     # the longest vocabulary phrase looked for

# How long a vocabulary is served before asking whether the scoring views
# moved, and how long at most whatever they say (public.FACETS_MAX_AGE).
# For a city whose search data is here neither is asked: its vocabulary is
# replaced when that data is (_city_changed).
VOCAB_CHECK = 60
VOCAB_MAX_AGE = 1800

# Words that carry no meaning in a search box here, so they neither filter
# nor reach the model. This list never interprets a query: it only keeps
# "best pizza in brooklyn" from paying for a model call over "best" and
# "in". Anything that changes meaning ("not", "without", "near") is absent
# on purpose and goes to the model.
FILLER = frozenset("""
    a an the of in on at for to with and or
    best good great top favorite favourite
    restaurant restaurants place places spot spots food eats
    nyc ny
""".split())

# Words of a question that say nothing about a place. Only the text match
# (text_words) leaves them out: it looks for words literally, and "where
# should i take my parents for dinner" asked that way matches no comment at
# all. The model and the network still get the query whole.
TEXT_STOP = frozenset("""
    i me my mine we us our you your they them their he she it its
    is are was were be been am do does did can could should would will
    what where which who whom whose when why how
    that this these those there here any some anything something anywhere
    somewhere go going get getting find want looking look
    recommend recommendation recommendations suggestion suggestions
    please thanks from by as if so than then too very really just also
    about into around near nearby
    what's where's who's that's it's i'm i'd i've we're we'd
""".split())
# Words that turn a phrase round. They stay in a text match, and a query
# holding one is never loosened to some of its words: a comment that uses
# "crowded" is no answer to "not crowded".
NEGATIONS = frozenset("""
    not no without but except never non don't dont doesn't isn't aren't
""".split())

FILTER_KINDS = ("cuisine", "area", "restaurant")
TEXT_KINDS = ("tag", "dish")


# --- words -------------------------------------------------------------------

def fold(text):
    """Case, apostrophes (straight and curly), accents and punctuation folded
    away, so "Katz’s" and "katzs", "Café" and "cafe" meet in one form."""
    s = (text or "").lower().replace("'", "").replace("’", "").replace("‘", "")
    if not s.isascii():         # nearly all is, and a vocabulary folds a few hundred thousand
        s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    return " ".join(_PLAIN.findall(s))


_PLAIN = re.compile(r"[a-z0-9]+")


def stem(word):
    """A word of a fold()ed text without its plural s, so that "dumplings"
    finds what was said of a dumpling. Both sides of a comparison go through
    this, so it only has to be the same for both, not right."""
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def name_key(text):
    """fold(), then what extract.py's normalize_entity drops from a stored
    key: "and", a leading "the", a trailing "restaurant" or "nyc". The same
    folding as the browser's (frontend/src/lib/search.ts normalize)."""
    s = " ".join(w for w in fold(text).split() if w != "and")
    if s.startswith("the "):
        s = s[4:]
    for suffix in (" restaurant", " nyc"):
        if s.endswith(suffix):
            s = s[:-len(suffix)]
    return s.strip()


def normalize(query):
    """A query as the cache and the log key it: case and spacing only.
    Punctuation stays, because it can carry meaning to the model."""
    return " ".join((query or "").lower().split())


def _variants(word):
    """A phrase with its last word's plural toggled, so "bagel" finds
    "bagels" and "steakhouses" finds "steakhouse"."""
    out = [word]
    if word.endswith("es") and len(word) > 4:
        out.append(word[:-2])
    if word.endswith("s") and len(word) > 3:
        out.append(word[:-1])
    else:
        out.append(word + "s")
    return out


# --- vocabulary --------------------------------------------------------------

@dataclass
class Term:
    kind: str                     # cuisine | area | tag | dish
    label: str                    # as shown: "Italian", "west village"
    n: int                        # places for a filter, mentions for text
    keys: frozenset = frozenset()  # the places a filter keeps; empty for text


@dataclass
class Vocabulary:
    """Everything one city's searches are matched against, built from the
    scoring views and kept per process (vocabulary())."""
    sub: str
    version: object
    terms: dict                   # kind -> {folded term: Term}
    names: dict                   # name_key -> entity_key
    labels: dict                  # entity_key -> display name
    boroughs: list
    built: float = field(default_factory=time.monotonic)
    checked: float = field(default_factory=time.monotonic)
    partial: bool = False         # built without the scans of the mentions (_load)
    twice: dict = field(default_factory=dict)     # {a place's second name in the data: its first}
    reader: object = None         # reading.Lexicon: what a query is read with
    _prompt: tuple = None         # (system prompt, its hash), made on first use

    def prompt(self):
        """The model's instructions for this city and their hash, which keys
        every kept parse. They depend on the vocabulary alone, so they are
        made once for it and not on every search with a word left over."""
        if self._prompt is None:
            system = model_parse.system_prompt(
                self.sub, [t.label for t in self.terms["cuisine"].values()], self.boroughs)
            self._prompt = (system, model_parse.prompt_hash(system))
        return self._prompt

    def lookup(self, phrase, kinds):
        """The first of `kinds` that knows `phrase` (already folded)."""
        for kind in kinds:
            for v in _variants(phrase):
                t = self.terms[kind].get(v)
                if t is not None:
                    return t
        return None

    def compact(self):
        """What the browser matches against: [label, n] rows by kind."""
        def rows(kind, limit):
            ts = sorted(self.terms[kind].values(), key=lambda t: (-t.n, t.label))
            return [[t.label, t.n] for t in ts[:limit]]
        return {"cuisines": rows("cuisine", 200), "areas": rows("area", 600),
                "dishes": rows("dish", 1500), "tags": rows("tag", 1500)}


def extra_rows(conn, sub, said=None):
    """What else the reading of a query needs from the database, as plain
    JSON. Kept with the vocabulary's rows and handed to build_vocabulary as
    rows["extra"].

    `said` is every mention of the city the board counts, as arrays, where a
    refresh calls this (serving_search.Said); a scan of `mentions` for the
    same would take minutes there. None inside a request."""
    from . import meaning
    return meaning.extra_rows(conn, sub, said, fetch_all, fetch_value)


def vocabulary_rows(conn, sub, scans=True):
    """The rows a vocabulary is made of, from the live tables. A refresh
    keeps the same rows ready made (serving_search.py), so this runs only
    where that has not happened yet. `scans` False leaves out all that is
    counted over the city's mentions: what is left, from the board alone, is
    the places' names, their official cuisines and the boroughs."""
    places = queries.vocab_places(conn, sub, fetch_all)
    if not scans:
        return {"places": places, "tags": [], "areas": [], "terms": [], "extra": {}}
    cuisines = {p["cuisine"].lower() for p in places if p["cuisine"]}
    return {"places": places,
            "tags": queries.vocab_cuisine_tags(conn, sub, cuisines, CUISINE_TAG_MIN, fetch_all),
            "areas": queries.vocab_areas(conn, sub, fetch_all),
            "terms": queries.vocab_terms(conn, sub, TERM_MIN, fetch_all),
            "extra": extra_rows(conn, sub)}


def build_vocabulary(sub, version, rows, term_places=None, partial=False, terms_of=None):
    """The vocabulary from its rows (vocabulary_rows), reading nothing else.

    term_places(term) answers which places a tag or dish was said of:
    [(entity key, people)], most people first. None where the city's search
    data is not here (app/searchpack.py)."""
    from .routers.ledger import display_name
    places = rows["places"]
    known = {p["entity_key"] for p in places}

    # Names: the most talked-about place wins a spelling two places share.
    names, labels = {}, {}
    for p in sorted(places, key=lambda p: (-p["people"], p["entity_key"])):
        labels[p["entity_key"]] = display_name(p["official_name"], p["entity_key"])
        for spelling in [p["entity_key"], p["official_name"], *p["aliases"]]:
            k = name_key(spelling)
            if k:
                names.setdefault(k, p["entity_key"])

    # Cuisines: the city's label, plus places commenters tagged with it.
    cuisine_keys, cuisine_label = {}, {}
    for p in places:
        if p["cuisine"] and fold(p["cuisine"]):
            f = fold(p["cuisine"])
            cuisine_label.setdefault(f, p["cuisine"])
            cuisine_keys.setdefault(f, set()).add(p["entity_key"])
    people = {p["entity_key"]: p["people"] for p in places}
    for r in rows["tags"]:
        f = fold(r["term"])
        if (f in cuisine_keys and r["entity_key"] in known
                and r["n"] >= CUISINE_TAG_SHARE * people[r["entity_key"]]):
            cuisine_keys[f].add(r["entity_key"])
    cuisines = {f: Term("cuisine", cuisine_label[f], len(keys), frozenset(keys))
                for f, keys in cuisine_keys.items()}

    # Areas: boroughs from the official record, neighbourhoods from what
    # commenters wrote. A place mentioned once "near soho" is not in SoHo,
    # hence the share.
    area_keys, area_label, boroughs = {}, {}, set()
    for p in places:
        for b in p["boroughs"] or []:
            if fold(b):
                boroughs.add(b)
                area_label.setdefault(fold(b), b)
                area_keys.setdefault(fold(b), set()).add(p["entity_key"])
    hinted, total = {}, {}
    said = [r for r in rows["areas"] if r["entity_key"] in known and fold(r["term"])]
    for r in said:
        hinted[r["entity_key"]] = hinted.get(r["entity_key"], 0) + r["n"]
        total[fold(r["term"])] = total.get(fold(r["term"]), 0) + r["n"]
    for r in said:
        f = fold(r["term"])
        if total[f] >= AREA_MIN and r["n"] / hinted[r["entity_key"]] >= AREA_SHARE:
            area_label.setdefault(f, r["term"])
            area_keys.setdefault(f, set()).add(r["entity_key"])
    areas = {f: Term("area", area_label[f], len(keys), frozenset(keys))
             for f, keys in area_keys.items()}

    # Dishes and descriptors are text to search for, not filters. One that
    # is also a cuisine or an area is that instead.
    text = {"tag": {}, "dish": {}}
    for r in rows["terms"]:
        f = fold(r["term"])
        if not f or f in cuisines or f in areas or f in FILLER:
            continue
        seen = text[r["kind"]].get(f)
        if seen is None:
            text[r["kind"]][f] = Term(r["kind"], r["term"], r["n"])
        else:
            seen.n += r["n"]
    for f in list(text["dish"]):
        if f in text["tag"]:
            text["tag"][f].n += text["dish"].pop(f).n

    vocab = Vocabulary(sub=sub, version=version,
                       terms={"cuisine": cuisines, "area": areas, **text},
                       names=names, labels=labels, boroughs=sorted(boroughs), partial=partial)
    from . import meaning, reading
    m = meaning.Meaning(sub, rows, term_places)
    vocab.reader = reading.Lexicon(vocab, m)
    if terms_of is not None:
        licensed = {p["entity_key"]: p["official_name"] for p in places}
        for a, b, _, sure, _ in doubles.pairs(m, licensed, terms_of):
            if sure:
                vocab.twice.setdefault(b, a)
    # A model's filters keep the same places as the code's, and one copy of
    # the sets does for both.
    for f, t in cuisines.items():
        t.keys = m.cuisines.get(m.cuisine_words.get(f), t.keys)
    for f, t in areas.items():
        t.keys = m.areas.get(m.area_words.get(f), t.keys)
    return vocab


# How long a request waits for another request's build of the same city's
# vocabulary. A waiter holds no connection (the search routes take none), so
# this can outlast one statement; past it the answer is 503, try again.
VOCAB_WAIT = 20.0
# One entry per city, never expiring here: a vocabulary is replaced in the
# background (_refresh), not dropped. The cache is what makes the first build
# one computation that every request for that city waits on and receives,
# result or failure alike, with no lock held while its queries run, so one
# city's build never blocks another's search (app/rankcache.py).
_VOCAB = RankCache(float("inf"), 64, VOCAB_WAIT,
                   timeout_error=lambda: psycopg2.errors.QueryCanceled(
                       "waited too long for the search vocabulary"))
_refreshing = set()
_refreshing_lock = threading.Lock()      # guards the set only; never held over a query


# How long each scan may take: inside a request, where somebody is waiting,
# and on the thread that rebuilds a vocabulary, where nobody is. The first is
# not left to the usual limit, which a slow database may have had raised. The
# second has to be far past it: on a database that has not been read for a
# while the scans take minutes, and a vocabulary held to a request's time
# would never be built.
VOCAB_FIRST_MS = 6_000
VOCAB_SCAN_MS = 600_000


@contextmanager
def _limited(conn, ms):
    """Runs statements on `conn` under another time limit, and gives the
    connection back its own: the pool hands it to a request next."""
    with conn.cursor() as cur:
        cur.execute("set statement_timeout = %s", (ms,))
    try:
        yield
    finally:
        # One that broke meanwhile is the pool's to throw away.
        if not conn.closed:
            with conn.cursor() as cur:
                cur.execute("reset statement_timeout")


class _Pickler(pickle.Pickler):
    """A vocabulary holds on to its city, which is not part of it."""
    def persistent_id(self, x):
        return "city" if isinstance(x, searchpack.City) else None


class _Slices:
    """A file read by the unpickler through Python, 64 KB at a time. Reading
    a city's words is one call into C, thirty milliseconds in which no other
    request of this process moves; between two slices they do."""
    def __init__(self, f):
        self.f = f

    def read(self, n=-1):
        return self.f.read(n)

    def readinto(self, b):
        return self.f.readinto(b)

    def readline(self):
        return self.f.readline()


class _Unpickler(pickle.Unpickler):
    city = None

    def persistent_load(self, x):
        return self.city


# The code a vocabulary was made by, so that none is read by other code.
_CODE = f"{zlib.crc32(b''.join(p.read_bytes() for p in sorted(pathlib.Path(__file__).parent.glob('*.py')))):08x}"


def _words_file(city):
    return os.path.join(searchpack.DIR, f"{city.sub}.words.{zlib.crc32(repr(city.version).encode()):08x}.{_CODE}")


def _read_words(city, path):
    """The vocabulary as a process left it in a file, or None."""
    if not searchpack.sound(path):
        return None
    try:
        with open(path, "rb") as f:
            reader = _Unpickler(_Slices(f))
            reader.city = city
            return searchpack.kept(reader.load)
    except Exception as e:                  # deleted this instant, or by code that is not this code
        log.warning("search vocabulary of %s made again: %s", city.sub, type(e).__name__)
        return None


# How long a search waits for another process that is making a city's files,
# before it makes the words itself.
LOCK_WAIT = 1.0


def _packed(city, wait=None):
    """The vocabulary from the rows a refresh counted, with no query. Making
    it takes a second or two and reading it back a fiftieth of that, so the
    first process to make it leaves it in a file for the other and for later.
    That file is whole or not there, so reading it waits for nobody."""
    path = _words_file(city)
    vocab = _read_words(city, path)
    if vocab is not None:
        return vocab
    with searchpack.one_at_a_time(f"lock.{city.sub}", wait):
        vocab = _read_words(city, path)     # made while this one waited
        if vocab is not None:
            return vocab
        vocab = searchpack.kept(lambda: build_vocabulary(
            city.sub, city.version, searchpack.vocab_rows(city), city.term_places, terms_of=doubles.terms_of(city)))
        out = io.BytesIO()
        _Pickler(out, 5).dump(vocab)
        try:
            searchpack.write(path, out.getvalue())
        except OSError as e:
            log.warning("search vocabulary of %s not kept: %s", city.sub, e)
        return vocab


def _city_changed(city):
    """On the thread that watches the search data: its words are ready before
    anybody asks, at boot as after a refresh. Read into memory are New York's
    and those of a city somebody is searching. The others stay in their files,
    a fiftieth of a second away: reading all seven and dropping six left 35 MB
    of holes in each process that nothing filled again."""
    path = _words_file(city)
    city.files.add(path)
    if city.sub == subreddits.HOME or _VOCAB.peek(city.sub) or not searchpack.sound(path):
        _VOCAB.put(city.sub, _packed(city))


searchpack.on_change(_city_changed)
searchpack.on_rest(_VOCAB.discard)


def _load(sub):
    """The first build, inside a request. Where the scans take longer than
    VOCAB_FIRST_MS it settles for what the board alone gives, so that search
    works at once if with fewer words of its own (the rest of a query is still
    matched), and vocabulary() has the whole one built behind it."""
    city = searchpack.current(sub)
    if city is not None:
        try:
            return _packed(city, LOCK_WAIT)
        except OSError as e:                # the folder of the files is gone; the next look makes it anew
            log.error("search vocabulary of %s comes from the database: %s", sub, e)
    with connection() as conn:
        rows = searchpack.vocab_rows(city, conn) if city is not None else None
        if rows is not None:
            return searchpack.kept(lambda: build_vocabulary(sub, city.version, rows, city.term_places,
                                                              terms_of=doubles.terms_of(city)))
        # By the city's version where there is one, or every search would find
        # that it is not that and scan again (vocabulary()).
        version = queries.facets_version(conn, fetch_value) if city is None else city.version
        try:
            with _limited(conn, VOCAB_FIRST_MS):
                return build_vocabulary(sub, version, vocabulary_rows(conn, sub))
        except psycopg2.errors.QueryCanceled:
            log.warning("search vocabulary for %s: the scans timed out, starting without them", sub)
        found = build_vocabulary(sub, version, vocabulary_rows(conn, sub, scans=False), partial=True)
        found.checked = float("-inf")       # due for a rebuild as soon as it is used
        return found


def _rebuild(sub):
    with connection() as conn:
        version = queries.facets_version(conn, fetch_value)
        with _limited(conn, VOCAB_SCAN_MS):
            return build_vocabulary(sub, version, vocabulary_rows(conn, sub))


def _refresh(sub, old):
    """Runs on its own thread: rebuild when the scoring views took in new
    mentions, the copy is old or it is a partial one (_load), otherwise just
    note that it was checked."""
    try:
        with connection() as conn:
            version = queries.facets_version(conn, fetch_value)
        if old.partial or version != old.version or time.monotonic() - old.built > VOCAB_MAX_AGE:
            _VOCAB.put(sub, _rebuild(sub))
        else:
            old.checked = time.monotonic()
    except Exception as e:
        log.warning("search vocabulary refresh for %s failed: %s: %s", sub, type(e).__name__, e)
        old.checked = time.monotonic()      # try again in VOCAB_CHECK
    finally:
        with _refreshing_lock:
            _refreshing.discard(sub)


def vocabulary(sub):
    """The city's vocabulary. The first request builds it (several scans of
    the city's mentions) and every request that arrives meanwhile waits for
    that one build and gets what it got, its failure included, instead of
    queueing to run the scans again. After that a stale copy is served while
    a thread replaces it, so no later search waits on those scans. Where the
    city's search data is here none of that happens (_city_changed)."""
    v, city = _VOCAB.get(sub, lambda: _load(sub)), searchpack.current(sub)
    if city is not None:
        if v.version != city.version:       # read just before the city's data came or changed
            _VOCAB.discard(sub)
            v = _VOCAB.get(sub, lambda: _load(sub))
        return v
    if time.monotonic() - v.checked > VOCAB_CHECK:
        with _refreshing_lock:
            start = sub not in _refreshing
            _refreshing.add(sub)
        if start:
            threading.Thread(target=_refresh, args=(sub, v), daemon=True).start()
    return v


def forget():
    """Drop every cache in this module. For tests, which swap databases
    under a running process."""
    _VOCAB.clear()
    _RETRIEVED.clear()
    searchpack.forget()
    _parses.clear()
    _misses.clear()
    forget_vectors()
    for w in (REQUESTS, MODEL_CALLS, MODEL_CALLS_ALL):
        w.clear()


# --- understand --------------------------------------------------------------

@dataclass
class Filter:
    kind: str                     # cuisine | area | restaurant
    label: str
    keys: frozenset


@dataclass
class Parsed:
    """A query, understood: what to filter on, what to leave out, and what
    is left to match against the meaning of comments."""
    search_text: str = ""
    include: list = field(default_factory=list)
    exclude: list = field(default_factory=list)
    ignored: list = field(default_factory=list)   # exclusions that named nothing known
    no_data: list = field(default_factory=list)
    hard: bool = False
    # vocabulary: read by code. model / cache: the model's reading, new or
    # kept. unparsed: mode=fast, read by code but with words it did not know
    # and a model to ask. fallback: the model was asked and did not answer, so
    # the code's reading stands.
    source: str = "vocabulary"
    needs_model: bool = False
    # What to embed: the query as typed, slips put right. It says more than
    # the words left over, and is set even where the filters say everything:
    # the best Georgian place is the one the comments praise as one, not the
    # most talked-about of those that have the label.
    embed_text: str = ""
    # The wishes in the query, each as the tags and dishes that say it.
    terms: list = field(default_factory=list)
    similar: str = None           # an entity key: places like this one
    # For each thing asked for, the places somebody says it of: they come first.
    tell: list = field(default_factory=list)
    also: str = None              # a place named with the very words of a wish, listed first
    mood: bool = False            # read by the rules, which tell a dish or a cuisine from other wishes
    # Places left out without being shown among the filters: closed for good,
    # and the one a query asks for something like.
    drop: frozenset = frozenset()
    # {a place's lesser name in the data: the one most people write}. Not part
    # of what is asked for, so it keys nothing.
    twice: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)      # sentences on how far a filter can be trusted

    def as_json(self):
        def fs(xs):
            return [{"type": f.kind, "value": f.label} for f in xs]
        return {"search_text": self.search_text, "include": fs(self.include),
                "exclude": fs(self.exclude), "ignored": self.ignored,
                "no_data": self.no_data, "hard": self.hard, "similar": self.similar}


def _resolve(kind, value, vocab):
    """The Filter a name from the model stands for, or None. The declared
    kind is tried first, then the others, because "Chinatown" called a
    cuisine is still an area. Exact first; then a near spelling of the
    declared kind only, so a typo resolves and a guess does not."""
    order = (kind,) + tuple(k for k in FILTER_KINDS if k != kind)
    for k in order:
        if k == "restaurant":
            key = vocab.names.get(name_key(value))
            if key is not None:
                return Filter(k, vocab.labels.get(key, key), frozenset([key]))
        else:
            t = vocab.lookup(fold(value), (k,))
            if t is not None:
                return Filter(k, t.label, t.keys)
    if kind == "restaurant":
        want = name_key(value)
        pool = [n for n in vocab.names if n[:1] == want[:1] and abs(len(n) - len(want)) <= 2]
        near = difflib.get_close_matches(want, pool, n=1, cutoff=0.88) if want else []
        if near:
            key = vocab.names[near[0]]
            return Filter(kind, vocab.labels.get(key, key), frozenset([key]))
    else:
        near = difflib.get_close_matches(fold(value), list(vocab.terms[kind]), n=1, cutoff=0.88)
        if near:
            t = vocab.terms[kind][near[0]]
            return Filter(kind, t.label, t.keys)
    return None


def resolve(answer, vocab, query, source):
    """The model's answer (parse.clean's shape) as a Parsed.

    A wanted thing that names nothing known joins the search text: "ramen"
    called a cuisine still finds ramen by meaning. An unwanted thing that
    names nothing known cannot be excluded, and is reported rather than
    dropped in silence.
    """
    p = Parsed(search_text=answer["search_text"], no_data=list(answer["no_data"]),
               hard=answer["hard"], source=source)
    for f in answer["include"]:
        hit = _resolve(f["type"], f["value"], vocab)
        if hit is not None:
            p.include.append(hit)
        elif fold(f["value"]) not in fold(p.search_text):
            p.search_text = f"{p.search_text} {f['value']}".strip()
    for f in answer["exclude"]:
        hit = _resolve(f["type"], f["value"], vocab)
        if hit is not None:
            p.exclude.append(hit)
        else:
            p.ignored.append(f["value"])
    if not (p.search_text or p.include or p.exclude):
        p.search_text = query       # an empty reading of a non-empty query
    return p


# Searches per caller, and model calls per caller and in all. The last is
# the spending limit: past it every new query falls back to plain text until
# the hour moves on. Kept parses never count.                             TUNE
REQUESTS = Window([(int(os.environ.get("SEARCH_RATE_PER_MIN", "40")), 60)])
MODEL_CALLS = Window([(int(os.environ.get("SEARCH_PARSE_PER_MIN", "10")), 60)])
MODEL_CALLS_ALL = Window([(int(os.environ.get("SEARCH_PARSE_PER_HOUR", "1000")), 3600)])

_parses = OrderedDict()             # (sub, query, model, prompt_hash) -> answer
_misses = OrderedDict()             # the same key -> when search_parses last had nothing
_parses_lock = threading.Lock()     # guards both; never held over a query
PARSES_KEPT = 2000
# How long mode=fast trusts that a query has no kept parse before looking in
# search_parses again. Without it every keystroke-fast request with a word
# left over took a connection to learn the same nothing. Short, because the
# other worker may have kept one meanwhile; mode=full always looks.        TUNE
MISS_TTL = 60.0


def _remember(key, answer):
    with _parses_lock:
        _misses.pop(key, None)
        _parses[key] = answer
        _parses.move_to_end(key)
        while len(_parses) > PARSES_KEPT:
            _parses.popitem(last=False)


def _kept(key, trust_miss=False):
    """A parse from memory, else from search_parses, else None. Anything
    that goes wrong on the way reads as "not kept" -- a missing table, an
    unreadable row, and the pool being busy (PoolTimeout) alike: the cache
    is a saving, never a requirement, and no search fails for want of it.

    With `trust_miss` (mode=fast) a recent "not kept" is believed without
    asking the table again. mode=full never does that: it is about to pay
    for a model call, and the other worker may have kept the answer."""
    now = time.monotonic()
    with _parses_lock:
        if key in _parses:
            _parses.move_to_end(key)
            return _parses[key]
        if trust_miss and now - _misses.get(key, float("-inf")) < MISS_TTL:
            return None
    try:
        with connection() as conn:
            row = queries.search_parse_get(conn, *key, fetch_value)
        answer = model_parse.clean(row) if row is not None else None
    except Exception as e:
        log.debug("search parse not read: %s", type(e).__name__)
        answer = None
    if answer is not None:
        _remember(key, answer)
        return answer
    with _parses_lock:
        _misses[key] = now
        _misses.move_to_end(key)
        while len(_misses) > PARSES_KEPT:
            _misses.popitem(last=False)
    return None


def _keep(key, answer):
    _remember(key, answer)
    try:
        with connection() as conn:
            queries.search_parse_put(conn, *key, answer)
    except psycopg2.Error as e:
        # A read-only session (the local run, CLAUDE.md) or a database
        # without the table: the answer still serves this process.
        log.debug("search parse not stored: %s", type(e).__name__)


def read_query(query, vocab):
    """`query` as code reads it (reading.py): (Parsed, what it could not make
    sense of)."""
    from . import narrow, reading
    r = reading.read(query, vocab.reader, reading.clock(narrow.ZONES.get(vocab.sub)))

    def fs(found):
        return [Filter(*f) for f in found]
    if r.place is not None:
        return Parsed(include=[Filter("restaurant", vocab.labels.get(r.place, r.place), frozenset([r.place]))]), []
    include = fs(r.include)
    drop, notes = vocab.reader.m.gone, list(r.notes)
    if r.similar is not None:
        drop |= vocab.reader.family(r.similar)
        notes.insert(0, f"Places like {vocab.labels.get(r.similar, r.similar)}, which is left out itself.")
    text = " ".join(query.split())
    for typed, meant in r.fixed:
        text = re.sub(rf"\b{re.escape(typed)}\b", meant, text, flags=re.I)
    return Parsed(search_text=r.text, include=include, exclude=fs(r.exclude), ignored=r.ignored,
                  embed_text=text, terms=r.terms, similar=r.similar, also=r.also, tell=r.tell,
                  drop=(drop | r.unlike) - {r.also}, twice=vocab.twice, mood=True, notes=notes), r.unknown + r.ignored


def understand(sub, query, mode, vocab, caller=None):
    """What `query` means. Code reads it at once (read_query), and that is the
    answer. A model is only asked where there is one, for a query with words
    the code could make nothing of, and only in mode=full: mode=fast says
    `needs_model` with the code's own reading, so the first answer never
    waits. A model's reading that was kept is used by both.
    """
    parsed, unknown = read_query(query, vocab)
    # A misspelled dish or a word no comment uses is matched by meaning well
    # enough; what a model is for is a sentence.
    if not unknown or not model_parse.api_key():
        return parsed
    system, prompt_hash = vocab.prompt()
    key = (sub, normalize(query), model_parse.MODEL, prompt_hash)
    answer = _kept(key, trust_miss=mode == "fast")
    if answer is not None:
        return _with_reading(resolve(answer, vocab, query, "cache"), parsed)
    if mode == "fast":
        parsed.source, parsed.needs_model = "unparsed", True
        return parsed
    parsed.source = "fallback"
    if MODEL_CALLS.take(caller) or MODEL_CALLS_ALL.take("all"):
        return parsed
    try:
        answer = model_parse.ask(system, normalize(query))
    except model_parse.ParseUnavailable:
        return parsed
    except model_parse.ParseFailed as e:
        log.warning("search parse failed: %s", e)
        return parsed
    _keep(key, answer)
    return _with_reading(resolve(answer, vocab, query, "model"), parsed)


def _with_reading(found, parsed):
    """The model's reading with what only the code knows: the filters on
    price, hours and diet, the wishes' tags, the text to embed and the closed
    places."""
    ours = {f.kind for f in parsed.include + parsed.exclude} - {"cuisine", "area", "restaurant"}
    found.include += [f for f in parsed.include if f.kind in ours]
    found.exclude += [f for f in parsed.exclude if f.kind in ours]
    found.no_data = [x for x in found.no_data if x not in ours]
    found.embed_text, found.terms, found.similar = parsed.embed_text, parsed.terms, parsed.similar
    found.drop, found.notes, found.also, found.tell, found.twice, found.mood = parsed.drop, parsed.notes, parsed.also, parsed.tell, parsed.twice, parsed.mood
    return found


# --- retrieve ----------------------------------------------------------------

# Query vectors as pgvector literals, for Ask's search tool: its questions go
# to the large model, and a wording is not paid for twice. A search has no use
# for them (app/queryvec.py).
VECTORS_KEPT = 1024
_vectors = OrderedDict()
_vectors_lock = threading.Lock()


def peek_vector(text):
    """The kept vector for `text`, or None."""
    with _vectors_lock:
        vec = _vectors.get(text)
        if vec is not None:
            _vectors.move_to_end(text)
        return vec


def put_vector(text, vec):
    with _vectors_lock:
        _vectors[text] = vec
        _vectors.move_to_end(text)
        while len(_vectors) > VECTORS_KEPT:
            _vectors.popitem(last=False)


def forget_vectors():
    with _vectors_lock:
        _vectors.clear()


NO_DATA_WORDS = {"price": "prices", "hours": "opening hours",
                 "reservations": "reservations or availability",
                 "party_size": "what size of group a place takes",
                 "diet": "allergies or dietary needs"}

# How long one retrieval is kept and shared: the fast and full passes of one
# search often ask for the same thing, and so do the many people typing "date
# night". Derived and short-lived, like the ledger's rankings
# (queries.LEDGER_CACHE), and because it holds comments: one found deleted
# must lose its link soon. About 100 kB each.                            TUNE
RETRIEVED_TTL = 60.0
RETRIEVED_ENTRIES = 24
# How long a request waits for another's retrieval of the same thing: the
# longest that can take on the live tables, one statement run to its timeout,
# a wait for a connection and a little for the small statements after it. A
# waiter holds no connection meanwhile.
RETRIEVED_WAIT = POOL_TIMEOUT + STATEMENT_TIMEOUT_MS / 1000 + 5
_RETRIEVED = RankCache(RETRIEVED_TTL, RETRIEVED_ENTRIES, RETRIEVED_WAIT,
                       timeout_error=lambda: psycopg2.errors.QueryCanceled(
                           "waited too long for another request's search"))


def _filters(parsed):
    """(include, exclude, show_chains) as queries.py takes them, in tuples
    so they can key a cache. Filters of one kind are alternatives ("italian
    or french"); different kinds must all hold ("italian" and "in
    brooklyn")."""
    by_kind = {}
    for f in parsed.include:
        by_kind.setdefault(f.kind, set()).update(f.keys)
    exclude = set()
    for f in parsed.exclude:
        exclude |= f.keys
    named = "restaurant" in by_kind
    if not named:                       # a place that was named is shown, closed or not
        exclude |= parsed.drop
    return (tuple(tuple(sorted(by_kind[k])) for k in sorted(by_kind)),
            tuple(sorted(exclude)), named)


# A word: letters and digits, with an apostrophe or a hyphen only between
# them ("katz's", "pan-fried").
_WORD = re.compile(r"[^\W_]+(?:['’-][^\W_]+)*")


def text_words(text):
    """The words of `text` to look for as typed when it cannot be matched by
    meaning: lower case, each once, at most TEXT_WORDS_MAX.

    Only what has a letter or a digit is a word: the "&" of "mac & cheese"
    and the dash of "pizza - cheap" are in no comment's dishes, and asking
    for them matched nothing. A single letter is left out because it is in
    nearly everything, and filler and the words of a question (TEXT_STOP)
    because they describe no place. Accents and inner apostrophes stay: the
    comments' own words have them."""
    out = []
    for w in _WORD.findall(text.lower()):
        plain = w.replace("’", "'")
        if len(w) < 2 or plain in FILLER or plain in TEXT_STOP or w in out:
            continue
        out.append(w)
    return out[:TEXT_WORDS_MAX]


def _wishes(parsed):
    """What a comment may say itself to count from a little further away: the
    dishes and descriptors the query names or, where nothing named them, every
    word of its text, whatever its number. Nothing for a query that turns a
    phrase round: "not crowded" is not said by who says "crowded". A cuisine
    alone is one too: many have the label, few are praised as that."""
    if parsed.terms:
        return tuple(tuple(t) for t in parsed.terms)
    for f in parsed.include:
        if f.kind == "cuisine" and f.label in lexicon.CUISINES:
            return (tuple(lexicon.CUISINES[f.label][1]),)
    words = fold(parsed.search_text).split()
    if NEGATIONS.intersection(words):
        return ()
    return tuple(dict.fromkeys(stem(w) for w in words if w not in FILLER and w not in TEXT_STOP))


@dataclass(frozen=True)
class _Wanted:
    """All that decides what a retrieval finds, and so what keys it."""
    text: str                     # as shown, and matched by its words
    meaning: str                  # what is matched by meaning
    wishes: tuple
    include: tuple
    exclude: tuple
    named: bool
    similar: str                  # a place, for those most like it
    tell: tuple                   # for each thing asked for, the places somebody says it of
    also: str                     # a place to list first, before what the words find
    mood: bool                    # a wish was understood, and it is no dish or cuisine
    limit: int


def _wanted(parsed, limit):
    return _Wanted(parsed.search_text, parsed.embed_text or parsed.search_text, _wishes(parsed),
                   *_filters(parsed), parsed.similar, tuple(parsed.tell), parsed.also,
                   parsed.mood and bool(parsed.terms) and not parsed.tell and not any(f.kind == "cuisine" for f in parsed.include), limit)


# How many searches of a process go over the arrays at once. It is all
# processor and memory, fifteen milliseconds of it: forty threads doing it
# together took five seconds each and four times the memory, where in turn the
# last of them waits a third of a second.
_TURN = threading.BoundedSemaphore(2)


# How many more places are looked up than are shown, for those that turn out to
# be one of the others under a second name.
SPARE = 6


def _once(city, want, found, total, twice):
    """The list with each place in it once: of two names for one place, the
    one that more people write (app/doubles.py). Only where both came up, so
    nobody misses a place because it is known by another name too."""
    shown = {city.keys[f.place] for f in found}
    if want.similar:
        shown = shown - {twice.get(want.similar)} | {want.similar}
    double = lambda k: k in twice and twice[k] in shown or bool(want.similar) and k == twice.get(want.similar)
    kept = [f for f in found if not double(city.keys[f.place])]
    return kept[:want.limit], total - (len(found) - len(kept))


def _find(city, want, twice=None):
    """(matches, total, semantic, ranked_by, matched) from a city's arrays."""
    if twice and not want.named:
        found, total, *how = _find(city, replace(want, limit=want.limit + SPARE))
        return *_once(city, want, found, total, twice), *how
    vector = None
    if want.meaning and city.meaning:       # before the turn: it may have to be asked for
        try:
            vector = queryvec.vector(want.meaning)
        except OSError as e:
            log.error("search has no encoder, so it matches words only: %s", e)
    with _TURN:
        found, total, *how = _look(city, want, vector)
        if want.also in city.index:
            rest = [f for f in found if f.place != city.index[want.also]]
            total += len(rest) == len(found)
            found = city.board(city.allowed([{want.also}], (), True), 1)[0] + rest[:want.limit - 1]
        return found, total, *how


def _look(city, want, vector):
    ok = city.allowed(want.include, want.exclude, want.named)
    if want.similar in city.index:
        # Being alike decides which places are listed. The order stays the
        # one number a reader can open: how many people brought each up.
        like = city.like(city.index[want.similar], ok, ALIKE)
        if like is not None:
            ok[:] = False
            ok[like] = True
            return (*city.board(ok, want.limit), "ok", "people", None)
    if vector is not None:
        ask = searchcodec.codec().ask(vector)
        found, total = city.near(ask, ok, city.places if want.tell or want.mood else want.limit, want.wishes)
        if want.mood:
            known = [f for f in found if f.people >= KNOWN_FOR * city.a["place_people"][f.place]]
            found, total = (known, len(known)) if len(known) >= TOLD_ENOUGH else (found, total)
            found = found[:want.limit]
        if want.tell:
            found = _told_first(city, found, want.tell)
            total, found = len(found), found[:want.limit]
        return found, total, "ok", "matching_people", None
    words = text_words(want.text)
    if words:
        found, total, need = city.by_words(words, ok, not NEGATIONS.intersection(words), want.limit, TEXT_IDS)
        return found, total, "text", "matching_people", {"words": words, "need": need}
    return (*city.board(ok, want.limit), "unavailable" if want.text else "none", "people", None)


# A place that two thousand people write about has a dozen who found it
# relaxed, and is not what somebody means who asks for a relaxed place. Where
# a wish was understood and it is no dish or cuisine, this share of all who
# write about a place has to match, as long as that leaves enough. With a dish
# or a cuisine it does no good: a dish is on the menu however few mention it.
# With no wish at all ("open on mondays") there is nothing to be known for.  TUNE
KNOWN_FOR = 0.03


# Where this many of the places have all that was asked for, the others are
# left off the list; and where as many have some of it, those without any.  TUNE
TOLD_ENOUGH = 8


def _told_first(city, found, tell):
    """The places where somebody names what was asked for before those whose
    comments only come near it: by meaning alone the plain dish, which many
    people write of, comes before the few places that have the exact one."""
    has = {f.place: sum(city.keys[f.place] in keys for keys in tell) for f in found}
    whole = [f for f in found if has[f.place] == len(tell)]
    if len(whole) >= TOLD_ENOUGH:
        return whole
    some = sorted((f for f in found if has[f.place]), key=lambda f: -has[f.place])
    return some if len(some) >= TOLD_ENOUGH else some + [f for f in found if not has[f.place]]


# How many places are listed as like another. With 15 the list is as good as
# in the order of likeness itself.
ALIKE = 15


# How long an answer waits for the text of its comments, a free connection
# included: two milliseconds as a rule. On a database that was rebuilding all
# it had, fifty visitors waited seven seconds for them, with the places long
# since known. Those are shown without comments then, and say so.
EVIDENCE_WAIT = 1.2


def _evidence(city, places, wait=None):
    """{mention id: its comment} for {mention id: place}. Read when shown and
    not packed, so that a comment deleted since has lost its link."""
    if not places:
        return {}
    wait = EVIDENCE_WAIT if wait is None else wait
    until = time.monotonic() + wait
    with connection(timeout=wait, patience=wait + 0.5) as conn:
        rows = queries.mentions_by_id(conn, list(places), fetch_all, max(100, (until - time.monotonic()) * 1000))
    return {r["mention_id"]: {"entity_key": city.keys[places[r["mention_id"]]], **r} for r in rows}


def _from_pack(city, want, twice=None):
    """The ranked places for one retrieval, with the comments first shown for
    each. The one statement it makes is for the text of those comments."""
    from .routers.ledger import display_name
    found, total, semantic, ranked_by, matched = _find(city, want, twice)
    unread = False
    try:
        comments = _evidence(city, {m: f.place for f in found for m in f.mentions[:EVIDENCE_PER_PLACE]})
    except (psycopg2.OperationalError, psycopg2.InterfaceError, PoolTimeout) as e:
        # The places and their counts are right whether or not the database
        # answers just now, and every count can still be opened later. A
        # statement that ran out of time is one of these too.
        log.warning("search shows no comments: %s: %s", type(e).__name__, str(e).strip()[:200])
        comments, unread = {}, True
    whole = ranked_by == "people"               # `people` is everyone, and the row opens the place
    items = []
    for f in found:
        key, shown = city.keys[f.place], city.show(f.place)
        pins = geo.locations(city.sub, key)
        items.append({"entity_key": key, "name": display_name(shown["official_name"], key),
                      # Pinned where the ledger pins it, so a search's list is
                      # on the map as a ranking's is.
                      "location": pins[0] if pins else None,
                      "cuisine": shown["cuisine"], "borough": shown["borough"],
                      "neighborhood": shown["neighborhood"], "people": f.people,
                      "total_people": shown["total_people"],
                      "best_similarity": None if f.best is None else round(f.best, 4),
                      "comment_count": None if whole else f.comments,
                      "mention_ids": None if whole else f.mentions,
                      "comments": [comments[m] for m in f.mentions[:EVIDENCE_PER_PLACE] if m in comments],
                      # The comments of a board's own count say nothing of why
                      # a place is here: they are its best liked, and several
                      # places share a thread's list of them all. Its line on
                      # the ranking does.
                      "brief": brief.cut(shown["told"]) if whole else None})
    return {"semantic": semantic, "ranked_by": ranked_by, "total": total, "items": items, "matched": matched,
            "why": "city" if semantic in ("text", "unavailable") else None, "slow": False, "unread": unread}


def _from_tables(sub, want):
    """The same from the live tables, by words only, for a city whose arrays
    are not in this process yet."""
    from .routers.ledger import display_name
    limit = want.limit
    top, total, matched, slow = None, 0, None, False
    semantic, ranked_by = ("unavailable" if want.text else "none"), "people"
    words, filters = text_words(want.text), (want.include, want.exclude, want.named)
    with connection() as conn:
        if words:
            # The words still filter the list, as the ledger's topic match
            # does in every city: places by how many different people used
            # them about the place.
            try:
                rows = queries.text_matches(conn, sub, words, not NEGATIONS.intersection(words),
                                            *filters, limit, TEXT_IDS, fetch_all)
            except psycopg2.errors.QueryCanceled as e:
                # Too slow, not broken, and the connection is still good
                # under autocommit: the board below is an answer, where a
                # 503 after ten seconds is none.
                log.warning("search text match timed out: %s", str(e).strip()[:200])
                slow = True
            else:
                top = [{"entity_key": r["entity_key"], "people": r["people"],
                        "best_similarity": None, "comment_count": r["comments"],
                        "mention_ids": r["mention_ids"]} for r in rows]
                total = rows[0]["total"] if rows else 0
                matched = {"words": words, "need": rows[0]["need"] if rows else len(words)}
                semantic, ranked_by = "text", "matching_people"
        if top is None:
            rows, total = queries.search_board(conn, sub, *filters, limit, fetch_all, fetch_value)
            # The board's count is everyone who brought the place up, and
            # the row opens the place, where all of those comments are.
            top = [{"entity_key": r["entity_key"], "people": r["people"], "best_similarity": None,
                    "comment_count": None, "mention_ids": None} for r in rows]
            evidence = queries.board_evidence(conn, sub, [t["entity_key"] for t in top],
                                              EVIDENCE_PER_PLACE, fetch_all)
        else:
            evidence = queries.search_evidence(
                conn, sub, [m for t in top for m in t["mention_ids"][:EVIDENCE_PER_PLACE]], fetch_all)
        keys = [t["entity_key"] for t in top]
        info = {r["entity_key"]: r for r in queries.search_places(conn, sub, keys, fetch_all)}
        hoods = {r["entity_key"]: r["name"]
                 for r in queries.top_neighborhoods(conn, sub, keys, fetch_all)}
        told = queries.summaries_for(conn, sub, keys, fetch_all, fetch_value) if ranked_by == "people" else {}

    by_place = {}
    for e in evidence:
        by_place.setdefault(e["entity_key"], {})[e["mention_id"]] = e
    items = []
    for t in top:
        k, i = t["entity_key"], info.get(t["entity_key"], {})
        mine = by_place.get(k, {})
        comments = ([mine[m] for m in t["mention_ids"][:EVIDENCE_PER_PLACE] if m in mine]
                    if t["mention_ids"] is not None
                    else sorted(mine.values(), key=lambda e: e["rn"]))
        pins = geo.locations(sub, k)
        items.append({"entity_key": k, "name": display_name(i.get("official_name"), k),
                      "location": pins[0] if pins else None,
                      "cuisine": i.get("cuisine"), "borough": i.get("borough"),
                      "neighborhood": hoods.get(k), "people": t["people"],
                      "total_people": i.get("total_people"),
                      "best_similarity": t["best_similarity"],
                      "comment_count": t["comment_count"],
                      "mention_ids": t["mention_ids"], "comments": comments,
                      "brief": brief.cut(told.get(k))})
    return {"semantic": semantic, "ranked_by": ranked_by, "total": total, "items": items,
            "matched": matched, "why": "loading" if want.text else None, "slow": slow, "unread": False}


def _quoted(words):
    """“a”, “b” and “c”."""
    q = [f"“{w}”" for w in words]
    return q[0] if len(q) == 1 else ", ".join(q[:-1]) + " and " + q[-1]


def _matched_note(matched):
    """What a text match looked for, in the reader's terms."""
    words, need = matched["words"], matched["need"]
    if len(words) == 1:
        return f", so these are the places whose comments use the word {_quoted(words)}."
    if need >= len(words):
        return f", so these are the places whose comments use the words {_quoted(words)}."
    some = "any of them" if need == 1 else f"at least {need} of them"
    return (f", and no comment uses all of the words {_quoted(words)}, so these are the "
            f"places whose comments use {some}.")


def retrieve(sub, parsed, limit):
    """The places for a Parsed query, each with its count and its comments,
    and the sentences that say how far the answer can be trusted."""
    want, city = _wanted(parsed, limit), searchpack.current(sub)
    # Shared between requests, so nothing in it may be changed by a caller.
    key = (sub, city.version if city else None, searchpack.hidden(sub), want)
    found = _RETRIEVED.get(key, lambda: _from_pack(city, want, parsed.twice) if city else _from_tables(sub, want))
    why, slow = found["why"], found["slow"]
    if found["unread"]:
        # Whoever was waiting on this shares it; the next search asks the
        # database again rather than living with a hiccup for a minute.
        _RETRIEVED.discard(key)
    out = {k: v for k, v in found.items() if k not in ("why", "slow")}
    semantic, items = out["semantic"], out["items"]

    notes = []
    if why is not None:
        missing = ("Matching by meaning is not available for this city yet" if why == "city"
                   else "Matching by meaning is not available right now")
        if semantic == "text":
            notes.append(missing + _matched_note(out["matched"]))
        else:
            if slow:
                missing += ", and looking for the words as typed took too long just now"
            notes.append(missing + ", so this is the most talked-about places"
                         + (" for the filters shown." if parsed.include or parsed.exclude else "."))
    if found["unread"]:
        notes.append("The comments could not be read just now. The counts are right; try again in a moment.")
    notes.extend(parsed.notes)
    for x in parsed.ignored:
        notes.append(f"Could not find “{x}” to leave out.")
    if parsed.no_data:
        words = [NO_DATA_WORDS[x] for x in parsed.no_data]
        notes.append("This site has no data on " + " or ".join(words)
                     + ". Results are only what commenters happened to say.")
    if parsed.hard:
        notes.append("This is more of a question than a search. These are the closest "
                     "matches, not an answer.")
    if semantic == "ok" and not items:
        notes.append("No comments match that closely enough.")
    elif semantic == "text" and not items:
        notes.append("No comments use those words.")
    elif not items:
        notes.append("No places match those filters.")
    out["notes"] = notes
    return out


def matched_comments(sub, entity_key, words, need, offset, limit):
    """One page of the comments a text match counts for a place, past the
    ones the answer named by id: the same match and the same order as
    queries.text_matches, for one place. The words pass through text_words
    again, so a request can ask for no more than a search could."""
    words = text_words(" ".join(words))
    if not words:
        return []
    need = max(1, min(need, len(words)))
    city = searchpack.current(sub)
    if city is not None:
        place = city.index.get(entity_key)
        if place is None:
            return []
        ids = city.page(words, need, place, offset, limit)
        rows = _evidence(city, dict.fromkeys(ids, place), STATEMENT_TIMEOUT_MS / 1000)
        return [rows[m] for m in ids if m in rows]
    with connection() as conn:
        ids = [r["mention_id"] for r in queries.text_match_ids(
            conn, sub, entity_key, words, need, offset, limit, fetch_all)]
        rows = {r["mention_id"]: r for r in queries.search_evidence(conn, sub, ids, fetch_all)}
    return [rows[m] for m in ids if m in rows]


def comments(sub, mention_ids):
    """The comments behind a result's count that the search itself did not
    load, in the order asked for. Only the city's own mentions answer,
    whatever ids are sent."""
    city = searchpack.current(sub)
    rows = _evidence(city, city.place_of(mention_ids), STATEMENT_TIMEOUT_MS / 1000) if city is not None else {}
    left = [m for m in mention_ids if m not in rows]
    if left:
        # Named by an answer from before the last refresh, perhaps.
        with connection() as conn:
            rows.update((r["mention_id"], r) for r in queries.search_evidence(conn, sub, left, fetch_all))
    return [rows[m] for m in dict.fromkeys(mention_ids) if m in rows]


def run(sub, query, mode, limit, caller=None):
    """One search, start to finish. Holds no database connection while it
    waits on the model."""
    started = time.monotonic()
    vocab = vocabulary(sub)
    parsed = understand(sub, query, mode, vocab, caller)
    out = retrieve(sub, parsed, limit)
    out.update(query=query, mode=mode, source=parsed.source,
               needs_model=parsed.needs_model, parse=parsed.as_json())
    if parsed.needs_model:
        # A provisional answer: the browser asks again in full at once, and
        # that request is the row for this search. Logging both counted
        # every such search twice.
        return out
    _log(sub, normalize(query), mode, parsed.source, out["parse"], len(out["items"]),
         int((time.monotonic() - started) * 1000))
    return out


# --- the log -----------------------------------------------------------------

# Searches wait here to be written down, so that no answer waits on a write.
# Bounded: with the database away the log loses lines, never the site memory.
_lines = queue.Queue(maxsize=1000)
_writer = None
_writer_lock = threading.Lock()


def _log(*line):
    global _writer
    try:
        _lines.put_nowait(line)
    except queue.Full:
        return
    with _writer_lock:
        if _writer is None or not _writer.is_alive():
            _writer = threading.Thread(target=_write_log, name="searchlog", daemon=True)
            _writer.start()


def _write_log():
    while True:
        lines = [_lines.get()]
        time.sleep(0.2)                     # and what else comes in that time, on one connection
        while len(lines) < 200 and not _lines.empty():
            lines.append(_lines.get())
        try:
            with connection() as conn:
                for line in lines:
                    queries.search_log_put(conn, *line)
        except Exception as e:
            # As _keep: a read-only session, no table, a busy pool. A search
            # is never failed for not being logged.
            log.debug("search not logged: %s", type(e).__name__)
        finally:
            for _ in lines:
                _lines.task_done()
