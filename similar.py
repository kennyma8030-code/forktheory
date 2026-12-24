"""Similar places: for each restaurant, the ones people describe the same way.

    python similar.py --status                        what is built, and when
    python similar.py --city FoodSanDiego             work a city out and say what would be stored
    python similar.py --city FoodSanDiego --show "bica"    and print that place's answers
    python similar.py --write --max-usd 0.10          every city, stored
    python similar.py --city FoodNYC --write

Needs requirements-similar.txt. Like every pipeline script it reads
DATABASE_URL, which is production. Without --write nothing there changes, but
words never seen before are still bought from OpenRouter (all seven cities from
nothing cost about five cents), up to --max-usd.

How it ranks. SPEC.md, "Similar places", has the reasons; eval/similar has the
five methods this one was chosen from, and the exam it won.

  1. A place is the words people use for it and the dishes they name, each
     counted in people, so one enthusiast is one voice.
  2. Two places are compared word by word, and close words count as well as
     equal ones ("jewish deli", "delicatessen"): that is the embedding's part.
     A fifth of a written profile's likeness is added, which reads a
     combination whole.
  3. A place known for one thing is marked down beside one known for many.
  4. The place itself under another name is left out (similar_names.py), and so
     is a place people say has closed.
  5. A match is kept only when it can be explained: a word for each place, and
     a comment still up that says it.

There is one axis, how alike two places are described. Ratings, price and
distance have no say in it: they are shown beside a match, never mixed in.

A build reads a city, closes the connection, works for a minute or two, and
opens another to swap that city's rows in one transaction. Readers see the old
answers until then.
"""

import argparse
import concurrent.futures
import contextlib
import errno
import json
import os
import re
import threading
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from psycopg2.extras import Json, execute_values

import db
import embedding as E
import subreddits
from similar_names import SamePlace

if os.name == "nt":
    import msvcrt
else:
    import fcntl

PLACE_PEOPLE = 3        # a place this many people named gets suggestions
MATCH_PEOPLE = 10       # only a place this many named is ever suggested
TOP = 10                # kept for each place
WIDE = 50               # the nearest by words, which everything after chooses from
SPARE = 20              # chosen before the ones nobody's comment explains are dropped

WORDS = 40              # the heaviest words of a place that are compared
PROFILE_WORDS = 20      # and the ones its written profile is made of
DISH = 0.5              # a dish says less about the kind of place than what people call it
PROFILE_SHARE = 0.2     # how much the written profile's likeness adds
NARROW = 0.15           # the most that being known for one thing takes away
CLOSE = 0.5             # two different words explain a match only this near each other
REASONS = 3
HINT_MENTIONS = 20      # a neighborhood named this often is one, and not a remark

# Said of a place's fortunes, not of what it is: never compared.
STATUS = {"closed", "permanently closed", "temporarily closed", "closing", "reopened", "new", "opened", "opening soon",
          "coming soon", "moved", "relocated", "new location", "new opening"}
# What kind of business people took it for counts as one more word said of it.
# "restaurant" is left out: it is what the rest describes.
KINDS = {"bakery": "bakery", "bar": "bar", "cafe": "cafe", "deli": "deli", "food_hall": "food hall",
         "truck_or_cart": "food truck", "market_stall": "market stall"}
PREFIX = "Instruct: Identify the kind of restaurant and what people go there for\nQuery:"

CLOSED_SHARE = 0.25     # of those naming it as current since the first report, how many must say closed
CLOSED_ALONE = 50       # one person's word that a place closed is taken only below this many people


# --- reading a city ----------------------------------------------------------

PLACES = """
    select entity_key, distinct_authors from entity_leaderboard
    where subreddit = %s and distinct_authors >= %s and not coalesce(closed, false)
    order by entity_key"""

# Through mention_weights, so these are the mentions the board counts, under
# their resolved names.
MENTIONS = """
    select w.entity_key, coalesce(nullif(w.author, '[deleted]'), w.comment_id), w.comment_id, w.created_utc,
           w.is_negated, m.kind, m.neighborhood_hint, m.status, m.timeframe,
           case when jsonb_typeof(m.descriptors) = 'array' then m.descriptors end,
           case when jsonb_typeof(m.dishes) = 'array' then m.dishes end,
           coalesce(c.was_deleted_later, false)
    from mention_weights w
    join mentions m on m.id = w.mention_id
    join comments c on c.id = w.comment_id
    where w.subreddit = %s"""


@dataclass
class City:
    """What people said of a city's places, counted. Built by add(), one mention at a time."""
    people: dict                                                    # {place: people who named it}
    said: dict = field(default_factory=lambda: defaultdict(set))    # {(place, "said" or "dish", word): people}
    kinds: dict = field(default_factory=lambda: defaultdict(set))   # {(place, kind): people}
    comment: dict = field(default_factory=dict)                     # {(place, word): (when, the newest comment saying it)}
    plain: dict = field(default_factory=lambda: defaultdict(Counter))   # {place: how often each descriptor}
    fate: dict = field(default_factory=lambda: defaultdict(list))   # {place: (when, person, status, timeframe)}
    hints: Counter = field(default_factory=Counter)

    def add(self, key, person, comment_id, when, negated, kind, hint, status, timeframe, descriptors, dishes, deleted):
        if hint:
            self.hints[hint.lower()] += 1
        if key not in self.people:
            return
        self.fate[key].append((when, person, status, timeframe))
        for d in descriptors or ():
            if isinstance(d, str):
                self.plain[key][d.lower().rstrip("s")] += 1
        if negated:         # "not a deli" is no reason to call it one
            return
        if kind in KINDS:
            self.kinds[key, KINDS[kind]].add(person)
        for what, terms in (("said", descriptors), ("dish", dishes)):
            for t in {clean(t) for t in terms or () if isinstance(t, str)}:
                if not t:
                    continue
                self.said[key, what, t].add(person)
                if not deleted:
                    self.comment[key, t] = max(self.comment.get((key, t), (when, comment_id)), (when, comment_id))

    @property
    def places(self):
        return sorted(self.people)

    def one_thing(self):
        """How much of what is said of each place is one word: 0.9 for a cookie
        shop, 0.1 for a cafe whose cookies somebody also liked."""
        return {k: max(c.values()) / c.total() for k, c in self.plain.items()}

    def closed(self):
        return {k for k, m in self.fate.items() if is_closed(m)}


def clean(term):
    return " ".join(term.lower().replace("’", "'").split())


def read(conn, sub):
    """(the city, every city's names) from the database."""
    with conn.cursor() as cur:
        cur.execute(PLACES, (sub, PLACE_PEOPLE))
        city = City(dict(cur.fetchall()))
        cur.execute("""select entity_key from entity_leaderboard
                       where distinct_authors >= %s and not coalesce(closed, false)""", (PLACE_PEOPLE,))
        everywhere = [k for k, in cur]
    # Named, so the server hands over rows as they are read: New York is half
    # a million, and all of them at once would be a few gigabytes here.
    with conn.cursor(name="similar_mentions") as cur:
        cur.itersize = 20_000
        cur.execute(MENTIONS, (sub,))
        for row in cur:
            city.add(*row)
    conn.rollback()
    return city, everywhere


# --- has it closed? ----------------------------------------------------------

def is_closed(mentions):
    """Whether people say this place has closed. Nothing else knows: the board's
    own `closed` is never set.

    A report may be about Mondays, one branch of six, a rumour, or a closing
    since undone. A place counts as closed when those who say so, with those
    who since speak of it only in the past, outnumber the people who came
    after the last report and spoke of it as open; when they are not a small
    part of the talk, as they are when one branch of a chain shuts; and when
    two people or more have not since said it is back.

    Of a place many know, it also takes two people. One person's word with
    nobody after it was right 10 times in 46 there: mostly it was one branch,
    or a slip of the model that read it. Of a place few know it was right 20
    times in 33, and often nobody else will ever say it, so there it stands
    until somebody speaks of the place as open.

    Right on 82% of the hard cases it was checked on (eval/similar/combined),
    which is enough to stop recommending a place and not enough to tell a
    reader that it closed. Nothing on the site should say so from this.
    """
    m = sorted(mentions, key=lambda x: x[0])
    first = {}
    for when, person, status, _ in m:
        if status == "closed":
            first.setdefault(person, when)
            last = when
    if not first:
        return False
    since = [x for x in m if x[0] >= next(iter(first.values()))]
    now = [x for x in since if x[2] != "closed" and x[3] != "past"]
    live = {x[1] for x in now} - set(first)
    past = {x[1] for x in since if x[3] == "past"} - set(first) - live
    here = {x[1] for x in now if x[0] > last}
    if len(first) + len(past) < 2 and len({x[1] for x in m}) >= CLOSED_ALONE:
        return False
    # Back only counts after half of the closing reports were in, so that a
    # farewell week's confusion is not taken for a return.
    half = list(first.values())[len(first) // 2]
    back = [x for x in m if x[2] == "opened" and x[0] > half]
    if len({x[1] for x in back}) >= 2:
        again = {x[1] for x in m if x[2] == "closed" and x[0] > max(b[0] for b in back)}
        if len({x[1] for x in back}) > len(again):
            return False
    return len(first) + len(past) > len(here) and len(first) >= CLOSED_SHARE * (len(first) + len(live))


# --- what a place is, in words -----------------------------------------------

_words = {}


def words(term):
    """The words of a term, singular, so "asada tacos" and "asada taco" are the same two."""
    if term not in _words:
        _words[term] = frozenset(
            w if len(w) < 4 or w.endswith("ss") else re.sub(r"(?<=[^aeiou])ies$", "y", w).rstrip("s")
            for w in re.findall(r"[^\W_]+", term))
    return _words[term]


def weighed(city, count, rarity, dish, kinds):
    """{place: [(word, "said" or "dish", weight)]}, heaviest first.

    A word weighs more the more people say it of the place and the fewer
    places it is said of. One said both as a description and as a dish counts
    once, as whichever more people meant."""
    best = {}
    rows = [(k, what, t, len(p)) for (k, what, t), p in city.said.items()]
    if kinds:
        rows += [(k, "said", t, len(p)) for (k, t), p in city.kinds.items()]
    for k, what, t, n in rows:
        had = best.get((k, t))
        if had is None or (n, what) > had:
            best[k, t] = (n, what)
    places = Counter(t for _, t in best)
    total, out = len(city.people), defaultdict(list)
    for (k, t), (n, what) in best.items():
        w = count(n) * max(0.0, float(np.log(total / places[t]))) ** rarity * (dish if what == "dish" else 1)
        out[k].append((w, n, t, what))
    # Ties go to the word more people said, then to the alphabet, so that a
    # rerun writes the same profile and buys nothing.
    return {k: [(t, what, w) for w, _, t, what in sorted(v, key=lambda x: (-x[0], -x[1], x[2]))] for k, v in out.items()}


def bags(city):
    """{place: its heaviest words and their weights}, for comparing word by word."""
    out = {}
    for k, v in weighed(city, np.sqrt, 0.5, DISH, True).items():
        v = [(t, w) for t, _, w in v if t not in STATUS and w > 0][:WORDS]
        if v:
            out[k] = v
    return out


def profiles(city):
    """{place: a few lines on it, to be read whole}. The name is left out, or
    places would match because they are called alike."""
    out = {}
    for k, v in weighed(city, lambda n: 1 + np.log(n), 1.0, 1.0, False).items():
        v = v[:PROFILE_WORDS]
        said, dishes = [t for t, what, _ in v if what == "said"], [t for t, what, _ in v if what == "dish"]
        parts = [said[0][:1].upper() + said[0][1:] + "."] if said else []
        parts += ["Described as: " + ", ".join(said[1:]) + "."] if said[1:] else []
        parts += ["Dishes: " + ", ".join(dishes) + "."] if dishes else []
        out[k] = PREFIX + " ".join(parts)
    return out


# --- vectors -----------------------------------------------------------------

ROW = E.DIMS * 2        # bytes of one vector in vectors.f16


@contextlib.contextmanager
def alone(path):
    """Hold a file so that no other run does, waiting for one that has it. The
    system keeps the hold and drops it when the process ends, however it ends,
    so a run that was killed leaves nothing to clear away; the file itself
    stays and means nothing."""
    with open(path, "a+b") as f:
        told = False
        while True:
            try:
                if os.name == "nt":
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as e:
                if e.errno not in (errno.EACCES, errno.EAGAIN):
                    raise
            if not told:
                print("another run is buying vectors; waiting for it", flush=True)
                told = True
            time.sleep(0.2)
        try:
            yield
        finally:
            if os.name == "nt":
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(f, fcntl.LOCK_UN)


class Vectors:
    """Embeddings kept on this machine by the hash of their text, so a rebuild
    buys only what is new. Not in the database: they are half a gigabyte that
    only this script reads, and a few cents replaces them.

    Line n of vectors.keys names row n of vectors.f16, so a line lost or cut
    short would give every later text its neighbor's vector. Both files only
    grow, by one run at a time (alone), and a run that needs nothing new
    writes to neither.
    """

    BATCH, THREADS = E.DOC_BATCH, 6

    def __init__(self, folder, budget):
        # A folder for each model, so a change of model can never mix the two.
        self.folder = Path(folder) / re.sub(r"[^\w.-]+", "-", E.MODEL_KEY)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.budget, self.lock = budget, threading.Lock()
        self.vec, self.keys = self.folder / "vectors.f16", self.folder / "vectors.keys"
        self._load()

    def _load(self):
        """Take as many rows as both files hold whole. A run killed while it
        wrote leaves a vector or a name cut short, or vectors without names;
        what is past the last good row is cut off by the next write."""
        names = self.keys.read_bytes() if self.keys.exists() else b""
        held = self.vec.stat().st_size // ROW if self.vec.exists() else 0
        self.at, self.rows, self.end = {}, 0, 0         # {hash: row}, how many rows, and the bytes of names they take
        # \r: the files written on Windows before this have it.
        for line in re.compile(rb"([0-9a-f]{64})\r?\n").finditer(names):
            if self.rows == held or line.start() != self.end:
                break
            self.at[line[1].decode()] = self.rows
            self.rows, self.end = self.rows + 1, line.end()

    def get(self, texts):
        """One unit vector for each text, in order."""
        hashes = [E.input_hash(t) for t in texts]
        if any(h not in self.at for h in hashes):
            with alone(self.folder / "vectors.lock"):
                self._load()        # another run may have bought them since
                new = list({h: t for h, t in zip(hashes, texts) if h not in self.at}.items())
                if new:
                    self._buy(new)
        rows = np.array([self.at[h] for h in hashes])
        out = np.empty((len(rows), E.DIMS), np.float32)
        with open(self.vec, "rb") as f:
            for i in np.argsort(rows):
                f.seek(int(rows[i]) * ROW)
                out[i] = np.frombuffer(f.read(ROW), np.float16)
        return out / np.linalg.norm(out, axis=1, keepdims=True)

    def _buy(self, new):
        batches = [new[i:i + self.BATCH] for i in range(0, len(new), self.BATCH)]
        pool = concurrent.futures.ThreadPoolExecutor(self.THREADS)
        try:
            for f in concurrent.futures.as_completed([pool.submit(self._one, b) for b in batches]):
                f.result()
        finally:
            # The first failure ends the run: what is waiting is not sent.
            pool.shutdown(cancel_futures=True)
        missing = sum(h not in self.at for h, _ in new)
        if missing:
            raise SystemExit(f"{missing} of {len(new)} texts came back without a usable vector; run again")

    def _one(self, batch):
        got = E.embed_batch([t for _, t in batch], self.budget)
        good = [(h, v) for (h, _), (v, _) in zip(batch, got) if v is not None]
        with self.lock:
            # Vectors first, names second: a crash between them leaves vectors
            # nothing names, never a name with no vector.
            self._append(self.vec, self.rows * ROW, np.asarray([v for _, v in good], np.float16).tobytes())
            names = "".join(h + "\n" for h, _ in good).encode()
            self._append(self.keys, self.end, names)
            for h, _ in good:
                self.at[h] = self.rows
                self.rows += 1
            self.end += len(names)

    @staticmethod
    def _append(path, size, data):
        """Write after the first `size` bytes, dropping whatever a killed run left past them."""
        with open(path, "r+b" if path.exists() else "w+b") as f:
            f.truncate(size)
            f.seek(size)
            f.write(data)


def unit(x):
    n = np.linalg.norm(x, axis=1, keepdims=True)
    return x / np.where(n > 0, n, 1)


# --- how alike ---------------------------------------------------------------

def nearness(a, b):
    """How much two words count as one: nothing unless they are close."""
    return np.clip(a @ b.T, 0, 1) ** 2


def word_scores(bag, rows, t, seeds, cands):
    """seeds x cands: every word of one against every word of the other, both
    weights, times how near the words are; over what each place scores against
    itself, so a much-discussed place is not everybody's match.

    Worked out word by word and not place by place: a city's places share most
    of their words, and this does each one once."""
    def size(k):
        v, w = t[rows[k]], np.array([w for _, w in bag[k]], np.float32)
        return np.sqrt(w @ nearness(v, v) @ w)

    out = np.zeros((len(seeds), len(cands)), np.float32)
    full = [i for i, k in enumerate(cands) if k in bag]
    if not full:
        return out
    flat = np.concatenate([rows[cands[i]] for i in full])
    weight = np.concatenate([[w for _, w in bag[cands[i]]] for i in full]).astype(np.float32)
    start = np.cumsum([0] + [len(bag[cands[i]]) for i in full])[:-1]
    held, back = np.unique(flat, return_inverse=True)
    theirs = t[held]
    users = defaultdict(list)       # {word: (the seeds that have it, its weight there)}
    for r, k in enumerate(seeds):
        for row, (_, w) in zip(rows.get(k, ()), bag.get(k, ())):
            users[int(row)].append((r, w))
    own = np.zeros((len(seeds), len(full)), np.float32)
    every, step = sorted(users), 128
    for i in range(0, len(every), step):
        block = every[i:i + step]
        near = nearness(t[block], theirs)
        got = np.add.reduceat(near[:, back] * weight, start, axis=1)
        for j, row in enumerate(block):
            for r, w in users[row]:
                own[r] += w * got[j]
    ours = np.array([size(k) if k in bag else 1 for k in seeds], np.float32)[:, None]
    own /= ours * np.array([size(cands[i]) for i in full], np.float32)
    out[:, full] = own
    return out


def spread(v, at, drop=3):
    """Take away what every profile in the city shares: the mean of the places
    that may be suggested, and their strongest common directions. Short texts
    in one format sit close together, and the format is most of why."""
    c = v[at]
    mean = c.mean(0)
    axes = np.linalg.svd(c - mean, full_matrices=False)[2][:drop]
    y = v - mean
    return unit(y - (y @ axes.T) @ axes)


def likeness(city, vectors, seeds, cands):
    """(scores seeds x cands, the bags, each bag's rows, the words' vectors)."""
    bag = bags(city)
    terms = sorted({t for v in bag.values() for t, _ in v})
    at = {t: i for i, t in enumerate(terms)}
    t = vectors.get(terms)
    t = unit(t - t.mean(0))         # so that unrelated words score near zero
    rows = {k: np.array([at[x] for x, _ in v]) for k, v in bag.items()}
    s = word_scores(bag, rows, t, seeds, cands)

    text = profiles(city)
    has = [k for k in seeds if k in text]
    row = {k: i for i, k in enumerate(has)}
    v = spread(vectors.get([text[k] for k in has]), [row[k] for k in cands if k in row])
    v = np.vstack([v, np.zeros((1, v.shape[1]), np.float32)])     # the last is a place nobody described
    read = v[[row.get(k, -1) for k in seeds]] @ v[[row.get(k, -1) for k in cands]].T
    read *= PROFILE_SHARE
    read += s
    read[s <= 0] = 0        # it only reorders places that share something to begin with
    return read, bag, rows, t


# --- choosing, and saying why --------------------------------------------------

def add(kept, m, score, people, same, n):
    """Put a match on the list, each place once under the name most people
    use: that name takes the place of the first of its twins, and the others
    go. False when it is one too many."""
    twins = [i for i, (k, _) in enumerate(kept) if same(k, m)]
    if not twins:
        if len(kept) == n:
            return False
        kept.append((m, score))
    elif people[m] > max(people[kept[i][0]] for i in twins):
        kept[twins[0]] = (m, kept[twins[0]][1])
        for i in reversed(twins[1:]):
            del kept[i]
    return True


def echoes(cands, shut, people, same):
    """The places that are a closed one under a name fewer people use. Nobody
    reports a misspelling closed, so without this it would be suggested once
    the name it stands for is gone. The name more people use decides, so a
    closed misspelling still says nothing of the place. Only a respelling
    counts: the looser tests took open places off for sounding like closed ones."""
    gone = [c for c in shut if c in people]
    return {m for m in cands if m not in shut and any(people[c] > people[m] and same.respelled(c, m) for c in gone)}


def nearest(row, cands, seed, same, people, shut):
    """The first WIDE by score. What has closed goes before names are
    compared, or a closed twin would stand in for the place and then take it
    off the list with it."""
    out = []
    for i in np.argsort(-row, kind="stable"):
        if row[i] <= 1e-6:
            break
        m = cands[i]
        if m == seed or m in shut or same.by_rarity(m, seed):
            continue
        if not add(out, m, float(row[i]), people, same.by_rarity, WIDE):
            break
    return out


def choose(seed, found, people, same, n):
    """The best n, and never the seed under another name."""
    kept = []
    for m, s in sorted(found, key=lambda x: (-x[1], -people[x[0]], x[0])):
        if s <= 0 or same(seed, m):
            continue
        if not add(kept, m, s, people, same, n):
            break
    return kept


def reasons(seed, match, bag, rows, t, comment):
    """The word pairs that did most to match two places, strongest first. One
    repeating words already given is skipped, for "taco" after "tacos" tells a
    reader nothing, and so is one no comment stands behind. Each side keeps
    the form its own comment has, "taco" or "tacos", since that is what is
    looked for in it to mark."""
    a, b = bag.get(seed), bag.get(match)
    if not a or not b:
        return []
    near = t[rows[seed]] @ t[rows[match]].T
    weight = np.outer([w for _, w in a], [w for _, w in b])
    part = np.where(near >= CLOSE, weight * np.clip(near, 0, 1) ** 2, 0)
    out, seen = [], set()
    for f in np.argsort(-part, axis=None, kind="stable")[:200]:
        i, j = np.unravel_index(f, part.shape)
        if len(out) == REASONS or part[i, j] <= 0:
            break
        x, y = a[i][0], b[j][0]
        if words(x) <= seen or words(y) <= seen or (seed, x) not in comment or (match, y) not in comment:
            continue
        seen |= words(x) | words(y)
        out.append({"here": x, "there": y,
                    "here_comment": comment[seed, x][1], "there_comment": comment[match, y][1]})
    return out


def answers(city, everywhere, vectors):
    """{place: [(match, score, reasons)]}, best first, at most TOP each."""
    seeds = city.places
    cands = [k for k in seeds if city.people[k] >= MATCH_PEOPLE]
    if not cands:
        return {}
    same = SamePlace(seeds, everywhere, [h for h, n in city.hints.items() if n >= HINT_MENTIONS])
    scores, bag, rows, t = likeness(city, vectors, seeds, cands)
    one, shut, out = city.one_thing(), city.closed(), {}
    shut |= echoes(cands, shut, city.people, same)
    for i, k in enumerate(seeds):
        found = []
        for m, s in nearest(scores[i], cands, k, same, city.people, shut):
            narrow = max(0.0, one[m] - one[k]) if k in one and m in one else 0.0
            found.append((m, min(s, 1.0) - NARROW * narrow))
        kept = ((m, s, reasons(k, m, bag, rows, t, city.comment)) for m, s in choose(k, found, city.people, same, SPARE))
        kept = [x for x in kept if x[2]][:TOP]
        if kept:
            out[k] = kept
    return out


# --- storing, and the command line --------------------------------------------

def store(conn, sub, found, cost):
    """Swap a city's answers in one transaction, so a reader sees the old ones
    or the new ones and never a city half done."""
    rows = [(sub, k, r, m, s, Json(why)) for k, ms in found.items() for r, (m, s, why) in enumerate(ms, 1)]
    if not rows:
        raise SystemExit(f"r/{sub}: nothing was matched, so the stored answers were left alone")
    with conn, conn.cursor() as cur:
        cur.execute("select pg_advisory_xact_lock(hashtext('similar_places'))")
        cur.execute("delete from similar_places where subreddit = %s", (sub,))
        execute_values(cur, """insert into similar_places (subreddit, entity_key, rank, match_key, score, reasons)
                               values %s""", rows, page_size=2000)
        cur.execute("""insert into similar_builds (subreddit, places, matches, cost_usd) values (%s, %s, %s, %s)
                       on conflict (subreddit) do update set built_at = now(), places = excluded.places,
                           matches = excluded.matches, cost_usd = excluded.cost_usd""", (sub, len(found), len(rows), cost))
    return len(rows)


def has_tables(conn):
    with conn.cursor() as cur:
        cur.execute("select to_regclass('similar_places') is not null and to_regclass('similar_builds') is not null")
        found = cur.fetchone()[0]
    conn.rollback()
    return found


def status(conn):
    if not has_tables(conn):
        print("not set up: this database has no similar_places (similar_schema.sql)")
        return
    with conn.cursor() as cur:
        cur.execute("select subreddit, built_at, places, matches, cost_usd from similar_builds order by subreddit")
        rows = cur.fetchall()
    conn.rollback()
    for sub, at, places, matches, cost in rows:
        print(f"r/{sub}: {places:,} places, {matches:,} matches, built {at:%Y-%m-%d %H:%M} UTC, ${cost:.4f}")
    for sub in subreddits.SUBREDDITS:
        if sub not in {r[0] for r in rows}:
            print(f"r/{sub}: never built")


def show(key, found):
    print(f"\n{key}")
    for m, s, why in found.get(key, []):
        print(f"  {s:.3f}  {m}: " + "; ".join(
            w["here"] if words(w["here"]) == words(w["there"]) else f"{w['here']} / {w['there']}" for w in why))
    if key not in found:
        print("  no answers")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--city", action="append", choices=list(subreddits.SUBREDDITS), help="only this one (repeatable; default: all)")
    ap.add_argument("--write", action="store_true", help="store the answers; without it nothing in the database changes")
    ap.add_argument("--max-usd", type=float, default=0.10, help="spend cap for embeddings, checked before every request (default 0.10)")
    ap.add_argument("--show", action="append", default=[], metavar="KEY", help="print this place's answers (repeatable)")
    ap.add_argument("--status", action="store_true", help="when each city was built; reads only")
    ap.add_argument("--cache", default=os.environ.get("SIMILAR_CACHE") or Path.home() / ".cache" / "forktheory" / "similar",
                    help="where vectors are kept between runs ($SIMILAR_CACHE)")
    args = ap.parse_args()

    conn = db.connect()
    if args.status:
        return status(conn)
    if args.write and not has_tables(conn):
        raise SystemExit("this database has no similar_places: apply similar_schema.sql first")
    conn.close()
    if not E.api_key_var():
        raise SystemExit(f"no OpenRouter key: set {' or '.join(E.KEY_VARS)} (in .env next to DATABASE_URL)")

    budget = E.Budget(args.max_usd)
    vectors = Vectors(args.cache, budget)
    for sub in args.city or list(subreddits.SUBREDDITS):
        before = budget.spent
        # Closed before the work starts: the proxy in front of the database
        # drops a connection left idle for the minutes that takes.
        conn = db.connect()
        try:
            city, everywhere = read(conn, sub)
        finally:
            conn.close()
        try:
            found = answers(city, everywhere, vectors)
        except (E.BudgetExceeded, E.ServiceError) as e:
            # What was bought is kept, so the next run starts from there.
            raise SystemExit(f"r/{sub}: stopped before anything of it was stored: {e}")
        for key in args.show:
            if key in city.people:
                show(key, found)
        matches = sum(map(len, found.values()))
        if args.write:
            conn = db.connect()
            try:
                store(conn, sub, found, budget.spent - before)
            finally:
                conn.close()
        print(f"r/{sub}: {len(found):,} of {len(city.people):,} places have answers, {matches:,} matches, "
              f"${budget.spent - before:.4f}; {'stored' if args.write else 'not stored (no --write)'}", flush=True)


if __name__ == "__main__":
    main()
