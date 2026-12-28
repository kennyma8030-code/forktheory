"""A city's search data in this process: who said what where, as arrays.

A search compares a query with every comment of a city and groups what it
finds by place and by person. Done by the database that is a scan of a few
hundred megabytes; done here, over arrays that serving_search.py packed after
the last refresh, it is a few milliseconds and no database connection.

What is kept, and where:

  files      The arrays live in files in DIR, made from the database's packs
             and memory-mapped. Both web processes read the same files, so
             they are in memory once, and what no search asks for is not in
             memory at all. A file is named by its content's version and never
             changes; a new version is a new file, and City objects are
             swapped whole, so a search always sees one version.
  codes      (serving_search.RUN comments to a file) stay as they are for
             good but for the last, because a comment's code never changes.
  the rest   is read anew when a refresh changed the city.

One thread per process looks every CHECK seconds whether the packs moved. It
is the only thing here that touches the database, and it never holds a search
up: until a city is loaded current() says None and search.py uses the live
tables, and after that an old copy serves until the new one is ready.

It also looks whether the packs are as new as the scores, and which places have
been taken off the site since they were made (_see). An old pack still serves:
what search counts is who said what, which a day does not change as it does a
score, and the live tables know no meaning. But it shows no place that is gone,
and /healthz says how old it is (trouble).

A city nobody has searched for IDLE seconds gives its memory back (_rest), its
codes and its vocabulary: the memory of the site is paid by the hour, and the
next search there has both again in a tenth of a second.
"""

import gc
import json
import logging
import mmap
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import zlib
from contextlib import contextmanager

import numpy as np

import subreddits

from . import arrays, memory, searchcodec

log = logging.getLogger("uvicorn.error")

FORMAT = 1                        # serving_search.FORMAT, which writes them
DIR = os.environ.get("SEARCH_PACK_DIR") or os.path.join(tempfile.gettempdir(), "nyceats-search")
CHECK = 20.0
IDLE = 300.0
# How much of the files of the other cities stays in memory, those searched
# last first. Memory is paid for by the hour, all seven come to 550 MB, and a
# city that gave its own back answers its next search a tenth of a second later.
WARM = int(os.environ.get("SEARCH_WARM_MB", "150")) << 20
COMING = 8.0                      # how long a search waits for a city that is being loaded

# How a search decides which comments count. All measured on the judged
# queries of eval/search (nDCG@10 over seven cities), and flat around these.
#
# Comments whose codes are read after a look at everybody's signs. 2,000 and
# 8,000 give the same lists, and so does comparing the full vectors.
CANDIDATES = 4000
# Of the comments that use the query's own words, how many of the nearest are
# looked at even where the signs did not bring them up.
SAYING = 1500
# A mention counts when it is no further than BAND from the best one, and at
# most COUNTED do. A fixed number alone let a rare wish be answered with
# whatever came next; a band alone let a common one count thousands of
# comments that only touch on it.
BAND = 0.14
SHOWN = 4                      # TUNE: places to look for past the band, where it holds fewer; 8 let in more that break the wish
COUNTED = 300
# How far what everybody says about a place moves its mentions nearer or
# further: one comment about soup at a burger bar is not what the place is.
FIT = 0.2
# How much nearer a mention is that says the query's words itself, of this
# very place. A comment that names five places is as near for each of them.
SAID = 0.10
# How much nearer the mentions of a place are when MANY people or more have
# said the query's words of it, in whichever comment; with fewer, less so.
TOLD = 0.06
MANY = 5


SIGNS = searchcodec.SIGN_BYTES * 8


# --- one city ----------------------------------------------------------------

class Match:
    """One place in an answer: its index, the distinct people who count for
    it, how near the best of their comments is, and one mention per comment,
    nearest first."""
    __slots__ = ("place", "people", "best", "mentions", "comments")

    def __init__(self, place, people, best, mentions, comments=None):
        self.place, self.people, self.best, self.mentions = place, people, best, mentions
        self.comments = len(mentions) if comments is None else comments


class City:
    """One version of a city's arrays (serving_search.make_city says what each
    is) and the questions search asks of them. Nothing in it ever changes."""

    def __init__(self, sub, version, serve, runs=(), joined=None, vocab=None):
        self.sub, self.version, self.vocab = sub, version, vocab
        self.used, self.rested, self.left = time.monotonic(), 0.0, 0.0       # by a search; _rest, its files, all of it
        self.files = set()
        self.a = a = serve
        self.places = len(a["place_people"])
        self._keys = self._index = None
        self.chain = a["place_chain"].astype(bool)
        # Codes: signs (16, n) and fine (n, 256) per run, and where each
        # run's first comment is in the row numbers of `joined`.
        self.runs = list(runs)
        self.starts = np.concatenate([[0], np.cumsum([r["fine"].shape[0] for r in self.runs])]).astype(np.int64)
        self.j = joined
        self.meaning = bool(self.runs) and joined is not None
        self.against = None                 # the mentions that knock a place, for Ask: a City of their own

    # -- places

    # The places' names as Python has them, made when a search needs them and
    # dropped while nobody searches the city: 25 MB for all seven.

    @property
    def keys(self):
        keys = self._keys
        if keys is None:
            keys = self._keys = _texts(self.a["place_key"], self.a["place_key_at"])
        return keys

    @property
    def index(self):
        index = self._index
        if index is None:
            index = self._index = {k: i for i, k in enumerate(self.keys)}
        return index

    def allowed(self, include=(), exclude=(), chains=False):
        """Which places a search may show: bool per place. include: one set of
        keys per kind of filter, all of which must hold."""
        ok = np.ones(self.places, bool) if chains else ~self.chain
        for keys in include:
            one = np.zeros(self.places, bool)
            one[[self.index[k] for k in keys if k in self.index]] = True
            ok &= one
        for keys in (exclude, hidden(self.sub)):
            if keys:
                ok[[self.index[k] for k in keys if k in self.index]] = False
        return ok

    def show(self, place):
        """What a result row shows of a place."""
        at = self.a["place_at"]
        row = json.loads(self.a["place"][at[place]:at[place + 1]].tobytes())
        return dict(zip(("official_name", "cuisine", "borough", "total_people", "neighborhood", "told"), row))

    def board(self, ok, limit):
        """The places with the most people, whatever was said: (matches, total)."""
        self.used = time.monotonic()
        rows = np.flatnonzero(ok)
        best = self.a["place_best"]
        return [Match(int(p), int(self.a["place_people"][p]), None, [int(m) for m in best[p] if m >= 0])
                for p in rows[:limit]], len(rows)

    def place_of(self, mention_ids):
        """{mention id: place} for those of `mention_ids` this city counts."""
        ids = np.asarray(mention_ids, np.int64)
        rows = np.flatnonzero(np.isin(self.a["m_id"], ids))
        ok = self.allowed(chains=True)
        return {int(self.a["m_id"][m]): int(self.a["m_place"][m]) for m in rows if ok[self.a["m_place"][m]]}

    # -- words

    def _mentions_of(self, terms):
        """bool per mention: uses one of these terms."""
        mark = np.zeros(len(self.a["m_id"]), bool)
        mark[self.a["term_m"][arrays.spans(self.a["term_m_at"], terms)]] = True
        return mark

    def _terms(self, index, text):
        i = arrays.find(self.a[index], self.a[f"{index}_at"], text)
        if i < 0:
            return np.empty(0, np.int32)
        at = self.a[f"{index}_t_at"]
        return self.a[f"{index}_t"][at[i]:at[i + 1]]

    def says(self, wishes):
        """What is said of the places in the query's own words. A wish is a
        tuple of phrases any of which will do, or a single word, which a
        longer term may hold. (the mentions that say every wish themselves, as
        a dish or a descriptor; per place, 0 to 1: how many people said each)."""
        a, mark, told = self.a, None, np.zeros(self.places, np.float32)
        for wish in wishes:
            if isinstance(wish, str):
                terms = self._terms("word", wish)
            else:
                terms = np.unique(np.concatenate([self._terms("phrase", p) for p in wish] or [np.empty(0, np.int32)]))
            one = self._mentions_of(terms)
            mark = one if mark is None else mark & one
            m = np.flatnonzero(one)
            both = np.unique(a["m_place"][m].astype(np.int64) << 32 | a["m_person"][m])
            people = np.bincount(both >> 32, minlength=self.places)
            told += np.minimum(1, np.log1p(people) / np.log1p(MANY)) / len(wishes)
        return np.flatnonzero(mark), told

    def term_places(self, phrase):
        """[(entity key, people)] who said this folded phrase of a place, as a
        tag or as a dish, most people first."""
        out = {}
        for t in self._terms("phrase", phrase):
            a, b = self.a["term_p_at"][t:t + 2]
            for p, n in zip(self.a["term_p"][a:b].tolist(), self.a["term_people"][a:b].tolist()):
                out[p] = max(out.get(p, 0), n)
        return [(self.keys[p], n) for p, n in sorted(out.items(), key=lambda x: (-x[1], x[0]))]

    # -- meaning

    def _distance(self, signs):
        """uint16 per row: how many signs differ from the query's."""
        out = np.empty(int(self.starts[-1]), np.uint16)
        for run, a in zip(self.runs, self.starts):
            s = run["signs"]
            n = s.shape[1]
            total = out[a:a + n]
            total[:] = 0
            part, x, c = np.empty(n, np.uint8), np.empty(n, np.uint64), np.empty(n, np.uint8)
            # Three counts of at most 64 fit a byte, and bytes add fastest.
            for i in range(0, len(signs), 3):
                part[:] = 0
                for j in range(i, min(i + 3, len(signs))):
                    np.bitwise_xor(s[j], signs[j], out=x)
                    np.bitwise_count(x, out=c)
                    np.add(part, c, out=part)
                np.add(total, part, out=total)
        return out

    def _similar(self, ask, rows):
        """The cosine of the query with some rows, in order of row."""
        cut = np.searchsorted(rows, self.starts)
        return ask.similarity(np.concatenate(
            [run["fine"][rows[a:b] - s] for run, s, a, b in zip(self.runs, self.starts, cut, cut[1:]) if b > a]
            or [np.empty((0, searchcodec.FINE_BYTES), np.uint8)]))

    def _fit(self, ask, places):
        """How near what is said about each place is to the query, against
        what is said about any: 0 for a place too few people mention."""
        row = self.j["place_profile"][places]
        z = self.j["profile"][row].astype(np.float32) @ (ask.along * self.j["profile_step"])
        return np.where(row >= 0, z, 0)

    def _candidates(self, far, ok):
        """The CANDIDATES rows with the smallest distances among those that
        speak of a place in `ok`. Whether they do is asked only of the
        nearest few thousand, and of more where a filter leaves too few:
        asking it of every row took longer than the distances themselves."""
        a, within = self.a, np.cumsum(np.bincount(far, minlength=SIGNS + 1))
        for n in (2 * CANDIDATES, 10 * CANDIDATES, len(far)):
            rows = np.flatnonzero(far <= np.searchsorted(within, min(n, len(far))))
            rows = rows[self.j["row_comment"][rows] < len(a["comment"])]
            comments = self.j["row_comment"][rows]
            shown = ok[a["m_place"][arrays.spans(a["comment_at"], comments)]]
            said = a["comment_at"][comments + 1] - a["comment_at"][comments]
            rows = rows[np.bincount(np.repeat(np.arange(len(rows)), said)[shown], minlength=len(rows)) > 0]
            if len(rows) >= CANDIDATES or n >= len(far):
                return _nearest(far, rows, CANDIDATES)

    def near(self, ask, ok, limit, wishes=()):
        """The places whose comments are nearest the query in meaning, by how
        many different people wrote one: (matches, total)."""
        self.used = time.monotonic()
        a, j = self.a, self.j
        says, told = self.says(wishes) if wishes else (np.empty(0, np.int64), None)
        far = self._distance(ask.signs)
        rows = self._candidates(far, ok)
        if len(says):
            says = says[ok[a["m_place"][says]]]
            own = np.unique(j["comment_row"][j["m_comment"][says]])
            rows = np.union1d(rows, _nearest(far, own[own >= 0], SAYING))
        if not len(rows):
            return [], 0
        similar = self._similar(ask, rows)
        comments = j["row_comment"][rows]
        m = arrays.spans(a["comment_at"], comments)
        near = np.repeat(similar, a["comment_at"][comments + 1] - a["comment_at"][comments])
        keep = ok[a["m_place"][m]]
        m, near = m[keep], near[keep]
        places, which = np.unique(a["m_place"][m], return_inverse=True)
        fit = FIT * self._fit(ask, places)
        if told is not None:
            fit += TOLD * told[places]
        score = near + fit[which]
        floor = score.max() - BAND
        # A narrow filter can leave one place inside the band. A few more
        # follow it then, from no further than as much again.
        best = np.full(len(places), -np.inf)
        np.maximum.at(best, which, score)
        if np.count_nonzero(best >= floor) < SHOWN and len(best) > 1:
            # Never higher than it was: where every place is inside the band
            # already, all of their comments in it still count.
            floor = min(floor, max(floor - BAND, np.sort(best)[-min(SHOWN, len(best))]))
        if len(says):
            score = score + SAID * np.isin(m, says)
        keep = np.flatnonzero(score >= floor)
        if len(keep) > COUNTED:
            keep = keep[np.argpartition(-score[keep], COUNTED)[:COUNTED]]
        return self._ranked(m[keep], score[keep], near[keep], limit)

    def _ranked(self, m, score, near, limit):
        """Mentions as places, by distinct people and then by the best score."""
        order = np.lexsort((self.a["m_id"][m], -score))
        found = {}
        for i in order.tolist():
            row = m[i]
            g = found.setdefault(int(self.a["m_place"][row]), [set(), float(score[i]), float(near[i]), {}])
            g[0].add(int(self.a["m_person"][row]))
            g[2] = max(g[2], float(near[i]))
            g[3].setdefault(int(self.j["m_comment"][row]), int(self.a["m_id"][row]))
        ranked = sorted(found.items(), key=lambda x: (-len(x[1][0]), -x[1][1], self.keys[x[0]]))
        return [Match(p, len(g[0]), g[2], list(g[3].values())) for p, g in ranked[:limit]], len(ranked)

    def like(self, place, ok, limit):
        """The places whose comments together are most like this one's,
        nearest first. None where too few people wrote about it."""
        if not self.meaning or self.j["place_profile"][place] < 0:
            return None
        self.used = time.monotonic()
        row = self.j["place_profile"]
        others = np.flatnonzero(ok & (row >= 0))
        z, step = self.j["profile"], self.j["profile_step"]
        ask = searchcodec.codec().length @ (z[row[place]] * step) * step
        score = z.astype(np.float32) @ ask / self.j["profile_size"]
        score = score[row[others]]
        return others[np.argsort(-score, kind="stable")[:limit]]

    # -- words as typed, for a city whose comments have no codes

    def typed(self, words, ok, loose, need=None):
        """What queries.text_matches finds: the mentions that use every word
        in the thread's title or among their dishes and descriptors or, with
        `loose`, as many of them as any does together. (mentions, need)."""
        self.used = time.monotonic()
        a = self.a
        count = np.zeros(len(a["m_id"]), np.int32)
        for w in words:
            w = w.lower()
            mark = self._mentions_of(_lines(a["term"], a["term_at"], w))
            titled = np.zeros(len(a["title_at"]), bool)
            titled[_lines(a["title"], a["title_at"], w)] = True
            count += mark | titled[a["m_thread"]]
        count[~ok[a["m_place"]]] = 0
        most = int(count.max()) if len(count) else 0
        need = need or (most if loose else len(words))
        return (np.flatnonzero(count >= need) if need and most >= need else np.empty(0, np.int64)), need or len(words)

    def by_words(self, words, ok, loose, limit, ids):
        """(matches, total, need) of typed(): places by how many different
        people, their mentions the most upvoted first and `ids` at most."""
        m, need = self.typed(words, ok, loose)
        a = self.a
        found = {}
        for row, comment in self._liked(m):
            g = found.setdefault(int(a["m_place"][row]), [set(), {}])
            g[0].add(int(a["m_person"][row]))
            g[1].setdefault(comment, int(a["m_id"][row]))
        ranked = sorted(found.items(), key=lambda x: (-len(x[1][0]), self.keys[x[0]]))
        return ([Match(p, len(g[0]), None, list(g[1].values())[:ids], len(g[1])) for p, g in ranked[:limit]],
                len(ranked), need)

    def page(self, words, need, place, offset, limit):
        """One page of the mentions by_words counts for a place, in the order
        its first ones were named in."""
        ok = np.zeros(self.places, bool)
        ok[place] = self.allowed(chains=True)[place]
        m, _ = self.typed(words, ok, False, need)
        ids = {}
        for row, comment in self._liked(m):
            ids.setdefault(comment, int(self.a["m_id"][row]))
        return list(ids.values())[offset:offset + limit]

    def _liked(self, m):
        """(mention, its comment), the most upvoted first."""
        a = self.a
        m = m[np.lexsort((a["m_id"][m], -a["m_at"][m].astype(np.int64), -a["m_up"][m].astype(np.int64)))]
        # In the type of the array: in any other numpy copies it whole first.
        comment = np.searchsorted(a["comment_at"], m.astype(a["comment_at"].dtype), "right")
        return zip(m.tolist(), comment.tolist())


def _nearest(far, rows, k):
    """Those of `rows` with the smallest distances, about k of them (all that
    share the last distance), in order of row."""
    if len(rows) <= k:
        return rows
    d = far[rows]
    return rows[d <= np.searchsorted(np.cumsum(np.bincount(d, minlength=SIGNS + 1)), k)]


def _lines(blob, at, text):
    """The indexes of the strings that hold `text`, of strings each ending
    in a line break."""
    hits = [m.start() for m in re.finditer(re.escape(text.encode("utf-8")), memoryview(blob))]
    return np.unique(np.searchsorted(at, hits, "right") - 1) if hits else np.empty(0, np.int64)


def _texts(blob, at):
    raw = blob.tobytes()
    at = at.tolist()
    return [raw[a:b].decode("utf-8") for a, b in zip(at, at[1:])]


# --- making the files --------------------------------------------------------

def run_file(ids, codes):
    """One row of search_codes as it is searched: the signs by column, since
    a comparison reads the same eight bytes of every comment in turn."""
    codes = np.frombuffer(codes, np.uint8).reshape(-1, searchcodec.CODE_BYTES)
    signs = np.ascontiguousarray(codes[:, :searchcodec.SIGN_BYTES]).view(np.uint64)
    return arrays.pack({"signs": np.ascontiguousarray(signs.T), "fine": codes[:, searchcodec.SIGN_BYTES:],
                        "ids": np.frombuffer(ids, "<i8")})


def join(serve, runs, codec, pause=0.0):
    """What ties a city's mentions to its codes, and each place's profile: the
    mean of the vectors of what is said about it, every comment shared among
    the places it names. `pause`: rest between runs, for a process that is
    answering requests meanwhile."""
    comment, at = serve["comment"], serve["comment_at"]
    n, places = len(comment), len(serve["place_people"])
    ids = np.concatenate([r["ids"] for r in runs])
    i = np.minimum(np.searchsorted(comment, ids), n - 1)
    row_comment = np.where(comment[i] == ids, i, n).astype(np.int32)    # n: no comment that counts any more
    comment_row = np.full(n + 1, -1, np.int32)
    comment_row[row_comment] = np.arange(len(ids))
    said = np.diff(at)
    # Only for places with two mentions or more, which is half of them: one
    # comment is no profile.
    has = np.flatnonzero(np.bincount(serve["m_place"], minlength=places) >= 2)
    place_profile = np.full(places, -1, np.int32)
    place_profile[has] = np.arange(len(has))
    mean, weight = np.zeros((len(has), searchcodec.KEPT), np.float32), np.zeros(len(has), np.float32)
    first = 0
    for r in runs:
        for a in range(0, len(r["ids"]), BLOCK):
            rows = np.arange(first + a, first + min(a + BLOCK, len(r["ids"])))
            c = row_comment[rows]
            on = np.flatnonzero((c < n) & (comment_row[c] == rows))
            m = arrays.spans(at, c[on])
            own = np.repeat(on, said[c[on]])
            p = place_profile[serve["m_place"][m]]
            o = np.argsort(p, kind="stable")
            o = o[np.searchsorted(p[o], 0):]
            if len(o):
                p, own = p[o], own[o]
                w = (1 / said[c[own]]).astype(np.float32)
                start = np.flatnonzero(np.r_[True, p[1:] != p[:-1]])
                z = codec.decode(r["fine"][a:a + BLOCK])[own]
                z *= w[:, None]
                mean[p[start]] += np.add.reduceat(z, start)
                weight[p[start]] += np.add.reduceat(w, start)
            time.sleep(pause / 8)
        first += len(r["ids"])
    # Each at unit length, as the vectors were before they were laid along the
    # kept directions: the length of z in there is that of z @ pinv(doc).
    mean /= np.maximum(weight, 1e-9)[:, None]
    for a in range(0, len(mean), BLOCK):
        z = mean[a:a + BLOCK]
        z /= np.sqrt(np.maximum(((z @ codec.length) * z).sum(1, keepdims=True), 1e-9))
    # What is left is how each differs from the middle of them all. A place
    # none of whose comments has a vector is the middle.
    if (weight > 0).any():
        mean -= mean[weight > 0].mean(0)
    mean[weight == 0] = 0
    step = np.maximum(mean.max(0, initial=0), -mean.min(0, initial=0)) / 127 + 1e-12
    mean /= step
    profile = np.rint(mean, out=mean).astype(np.int8)
    size = np.empty(len(profile), np.float32)           # how long each is, for City.like
    for a in range(0, len(profile), BLOCK):
        z = profile[a:a + BLOCK] * step
        size[a:a + BLOCK] = np.sqrt(((z @ codec.length) * z).sum(1)) + 1e-9
    return arrays.pack({
        "row_comment": row_comment, "comment_row": comment_row[:-1],
        "m_comment": np.repeat(np.arange(n, dtype=np.int32), said),
        "place_profile": place_profile, "profile": profile, "profile_size": size,
        "profile_step": step.astype(np.float32)})


BLOCK = 2048                      # comments whose codes are spread out at once: 5 MB of numbers


class _File:
    """A memory-mapped file of arrays, and the way to give its memory back."""

    def __init__(self, path):
        self.f = open(path, "rb")
        self.map = mmap.mmap(self.f.fileno(), 0, access=mmap.ACCESS_READ)
        self.arrays = arrays.unpack(self.map)

    def rest(self):
        # This process's share first, then the system's copy, which goes only
        # when the other process has let go of it too. Linux only.
        if hasattr(mmap, "MADV_DONTNEED") and hasattr(os, "posix_fadvise"):
            self.map.madvise(mmap.MADV_DONTNEED)
            os.posix_fadvise(self.f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)


def _uncache(path):
    """Have the system forget a file that is read once and kept as objects."""
    if hasattr(os, "posix_fadvise"):
        with open(path, "rb") as f:
            os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)


SUM = 4                           # bytes at the end of a file: the checksum of those before


def write(path, data):
    """Whole or not at all: another process may be looking for it. Nothing is
    left of one there was no room for."""
    tmp = f"{path}.{os.getpid()}"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.write(zlib.crc32(data).to_bytes(SUM, "little"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def sound(path):
    """Whether the file is there and is what write() was given. A disk can
    lose a page of a file and leave its length as it was; opened as it is, it
    would answer every search with nonsense and nobody would know."""
    try:
        with open(path, "rb") as f:
            left, crc = os.fstat(f.fileno()).st_size - SUM, 0
            while left > 0:
                part = f.read(min(left, 1 << 20))
                if not part:
                    return False
                crc, left = zlib.crc32(part, crc), left - len(part)
            good = left == 0 and f.read() == crc.to_bytes(SUM, "little")
    except FileNotFoundError:
        return False
    if not good:
        log.warning("search file %s is damaged and is made again", os.path.basename(path))
    return good


def read(path):
    """What write() was given for this file, or None where it is not there or
    damaged. The one way to have a file's content: opened as it is, it ends in
    a checksum the reader must know of."""
    if not sound(path):
        return None
    with open(path, "rb") as f:
        return f.read()[:-SUM]


@contextmanager
def one_at_a_time(name, wait=None):
    """Held while files are made, so that two processes starting together
    fetch each file once. A lock of the system's, gone with its holder.
    `wait`: go on without it after so many seconds, for a request. Both make
    the same file then, and either is right."""
    os.makedirs(DIR, exist_ok=True)
    with open(os.path.join(DIR, name), "a+") as f:
        try:
            import fcntl
        except ImportError:                 # Windows: both fetch, and both are right
            fcntl = None
        if fcntl is not None and wait is None:
            fcntl.flock(f, fcntl.LOCK_EX)
        elif fcntl is not None:
            until = time.monotonic() + wait
            while True:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= until:
                        break
                    time.sleep(0.05)
        yield


# --- keeping up --------------------------------------------------------------

def kept(make):
    """make(), whose result stays for hours: set apart from the garbage
    collector, which would otherwise go through a city's words, some hundred
    thousand small objects, again and again, and answers nobody while it
    does. Nothing in them points in a circle, so they go when they are let
    go of, without it."""
    gc.collect()                            # or what is garbage now would be set apart too
    gc.disable()
    try:
        return make()
    finally:
        gc.freeze()
        gc.enable()


_cities = {}                      # sub -> City; replaced whole, never changed
_files = {}                       # path -> _File in use
_thread = None
_stop = threading.Event()
_first = threading.Event()        # set once every city was tried
_coming = {}                      # sub -> Event, for a city whose first data is on its way here
_listeners = []
_resters = []
_again = {}                       # sub -> (version, tries, when to try again) of one that could not be loaded
AGAIN_AT_MOST = 3600.0
_why = {}                         # sub -> what went wrong with those, for people to read
_hidden = {}                      # sub -> the places of its pack that are not to be shown any more
_behind = {}                      # sub -> how its pack is behind the scores, for people to read
_missing = ()                     # the cities that are packed and not here
_unseen = None                    # why the packs could not be looked for, if so


def hidden(sub):
    """The places taken off the site since the city was packed, by key."""
    return _hidden.get(sub, frozenset())


def trouble():
    """What is not as it should be with search, a sentence each, for /healthz.
    Nothing where this process does not watch (a test, a script)."""
    if _thread is None or _stop.is_set():
        return []
    out = [_unseen] if _unseen else []
    if _missing:
        out.append("search answers by words, from the views, for " + ", ".join(f"r/{s}" for s in _missing))
    # A city that keeps its old data is not missing, and would say nothing.
    out += [f"search data of r/{s} could not be loaded: {why}" for s, why in sorted(dict(_why).items())]
    return out + [f"search: {why}" for _, why in sorted(dict(_behind).items())]


def current(sub):
    """The city's data, or None where there is none. One that is on its way
    is waited for: a second or two, where the live tables take longer and
    know less."""
    city = _cities.get(sub)
    coming = _coming.get(sub) if city is None else None
    if coming is not None:
        coming.wait(COMING)
        city = _cities.get(sub)
    return city


def on_change(fn):
    """fn(city) runs on the watching thread before a city's new data is used."""
    _listeners.append(fn)


def on_rest(fn):
    """fn(sub) runs on the watching thread when nobody has searched a city
    for a while, to let go of what can be had again."""
    _resters.append(fn)


def put(city):
    _cities[city.sub] = city


def forget():
    """For tests, which swap databases under a running process, and for the
    process that makes the files of one city after another."""
    for kept_here in (_cities, _files, _coming, _again, _why, _hidden, _behind):
        kept_here.clear()


def _versions(conn):
    """{sub: (serve version, vocab version, ((run, version), ...), and the same
    two of the mentions that knock a place)}, from the
    small columns: the packs themselves are stored beside the rows."""
    codec = searchcodec.codec().version
    with conn.cursor() as cur:
        cur.execute("select subreddit, part, version from search_packs where format = %s and part in ('serve', 'vocab', 'against')",
                    (FORMAT,))
        packs = {(sub, part): v for sub, part, v in cur.fetchall()}
        cur.execute("select subreddit, run, version from search_codes where codec = %s order by 1, 2", (codec,))
        runs, knocks = {}, {}
        for sub, run, v in cur.fetchall():
            runs.setdefault(sub, []).append((run, v))
        cur.execute("select subreddit, run, version from search_codes where codec = %s order by 1, 2", (codec + searchcodec.AGAINST,))
        for sub, run, v in cur.fetchall():
            knocks.setdefault(sub, []).append((run, v))
    # Nothing here stays in a transaction while files are made, for seconds or
    # minutes: what it has read it keeps locked against a build that alters the
    # tables, and the process that makes the files then waits behind that build.
    conn.commit()
    return {sub: (v, packs[(sub, "vocab")], tuple(runs.get(sub, ())), packs.get((sub, "against")), tuple(knocks.get(sub, ())))
            for (sub, part), v in packs.items() if part == "serve" and (sub, "vocab") in packs}


def _have(path):
    """Whether the file is there to be used. One already open here was looked
    at then; one that somebody deleted since is not there."""
    if not os.path.exists(path):
        _files.pop(path, None)
        return False
    return path in _files or sound(path)


def _open(path):
    f = _files.get(path)
    if f is None:
        f = _files[path] = _File(path)
    return f.arrays


def _load(conn, sub, version, pause):
    """The City for one version, its files fetched and made where missing."""
    serve_v, vocab_v, runs_v, against_v, knocks_v = version
    codec = searchcodec.codec()
    path = lambda name: os.path.join(DIR, f"{sub}.{name}")

    def fetch(sql, params):
        with conn.cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
        conn.commit()
        if row is None:
            raise LookupError(f"the search data of {sub} changed while it was read")
        return row
    pack = "select data from search_packs where subreddit = %s and part = %s and format = %s and version = %s"
    serve_at, vocab_at = path(f"serve.{serve_v}"), path(f"vocab.{vocab_v}")
    runs_at = [path(f"codes.{codec.version}.{run}.{v}") for run, v in runs_v]
    against_at = path(f"against.{against_v}") if against_v else None
    knocks_at = [path(f"codes.{codec.version}{searchcodec.AGAINST}.{run}.{v}") for run, v in knocks_v] if against_v else []
    join_at = path(f"join2.{serve_v}.{zlib.crc32(repr((codec.version, runs_v)).encode()):08x}")
    with one_at_a_time(f"lock.{sub}"):
        for at, part, v in ((serve_at, "serve", serve_v), (vocab_at, "vocab", vocab_v), (against_at, "against", against_v)):
            if at and not _have(at):
                write(at, zlib.decompress(fetch(pack, (sub, part, FORMAT, v))[0]))
        for at, name, (run, v) in [(at, codec.version, r) for at, r in zip(runs_at, runs_v)] \
                + [(at, codec.version + searchcodec.AGAINST, r) for at, r in zip(knocks_at, knocks_v)]:
            if not _have(at):
                write(at, run_file(*fetch("""select ids, codes from search_codes
                                              where subreddit = %s and codec = %s and run = %s and version = %s""",
                                           (sub, name, run, v))))
                time.sleep(pause)
        serve, runs = _open(serve_at), [_open(p) for p in runs_at]
        if runs and not _have(join_at):
            write(join_at, join(serve, runs, codec, pause))
    joined = _open(join_at) if runs else None
    city = City(sub, version, serve, runs, joined, vocab_at)
    city.files |= {serve_at, vocab_at, *runs_at, *([join_at] if runs else [])}
    if against_at:
        city.files |= {against_at, *knocks_at}
        city.against = _complaints(city, _open(against_at), [_open(p) for p in knocks_at])
    return city


def _complaints(city, a, runs):
    """The mentions that knock a place as a City of their own, with the places
    and the terms of the one they belong to. None where they were packed with
    another version of it, for the moment between the two being written."""
    if a["of"].tobytes().decode() != city.version[0]:
        return None
    n = len(a["comment"])
    ids = np.concatenate([r["ids"] for r in runs] or [np.empty(0, np.int64)])
    i = np.minimum(np.searchsorted(a["comment"], ids), max(n - 1, 0))
    row_comment = np.where(a["comment"][i] == ids, i, n).astype(np.int32) if n else np.zeros(len(ids), np.int32)
    comment_row = np.full(n + 1, -1, np.int32)
    comment_row[row_comment] = np.arange(len(ids))
    joined = {"row_comment": row_comment, "comment_row": comment_row[:-1],
              "m_comment": np.repeat(np.arange(n, dtype=np.int32), np.diff(a["comment_at"]))}
    return City(city.sub, city.version, {**city.a, **a}, runs, joined if runs else None)


def vocab_rows(city, conn=None):
    """The rows of the city's vocabulary (search.vocabulary_rows). With a
    connection they come from the database, for when the file is gone: None
    where a refresh has replaced them there."""
    if conn is None:
        text = read(city.vocab)
        if text is None:
            raise FileNotFoundError(city.vocab)
        return json.loads(text)
    with conn.cursor() as cur:
        cur.execute("""select data from search_packs
                       where subreddit = %s and part = 'vocab' and format = %s and version = %s""",
                    (city.sub, FORMAT, city.version[1]))
        row = cur.fetchone()
    return None if row is None else json.loads(zlib.decompress(row[0]))


_unused = {}                      # path -> when it was first seen that no city here needs it
KEEP_UNUSED = 180.0               # for the other process, which may be a few checks behind


def _tidy():
    """Let go of files no city needs any more, and delete them after a while.
    A process that still has one mapped keeps its own hold on it."""
    needed = {p for c in _cities.values() for p in c.files}
    for path in [p for p in _files if p not in needed]:
        del _files[path]
    now = time.monotonic()
    for name in os.listdir(DIR):
        path = os.path.join(DIR, name)
        if path in needed or name.split(".")[0] not in _cities:
            _unused.pop(path, None)
        elif now - _unused.setdefault(path, now) > KEEP_UNUSED:
            del _unused[path]
            try:
                os.remove(path)
            except OSError:
                pass                        # Windows, or gone already


def _prepare(version):
    """Have another process fetch and make the files, once for all that serve
    the site. It takes seconds of work that would otherwise be taken
    from whatever requests are answered here meanwhile, and memory that this
    process would keep holes of. Whatever goes wrong there, sync() makes here
    what is missing."""
    mark = os.path.join(DIR, "ready")
    want = f"{zlib.crc32(repr(sorted(version.items())).encode()):08x}"
    with one_at_a_time("preparing"):
        if read(mark) == want.encode():
            return
        try:
            done = subprocess.run([sys.executable, "-m", "app.searchprep", *sorted(version)], timeout=600, capture_output=True,
                                  cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        except (OSError, subprocess.SubprocessError) as e:
            log.warning("search data is made in the web process: %s", type(e).__name__)
            return
        if done.returncode:
            log.warning("search data is made in the web process: %s", done.stderr.decode("utf-8", "replace").strip()[-300:])
            return
        write(mark, want.encode())


def sync(conn, pause=0.0, helper=False, only=None):
    """Bring every city up to date. The home city first: nearly every search
    is there. A city that fails keeps its old copy and holds up no other.
    `helper`: leave the making of files to processes of their own. `only`:
    one city, for such a process."""
    global _missing
    os.makedirs(DIR, exist_ok=True)
    versions = _versions(conn)
    if only is not None:
        versions = {sub: v for sub, v in versions.items() if sub == only}
    stale = [s for s in sorted(versions, key=lambda s: (s != subreddits.HOME, s))
             if (s not in _cities or _cities[s].version != versions[s] or not _whole(_cities[s]))
             and not (s in _again and _again[s][0] == versions[s] and time.monotonic() < _again[s][2])]
    gone = [s for s in _cities if s not in versions]
    for sub in gone:
        del _cities[sub]
        _why.pop(sub, None)
    _coming.update({sub: threading.Event() for sub in stale if sub not in _cities})
    changed = []
    try:
        if stale and helper:
            try:
                _prepare({sub: versions[sub] for sub in stale})
            except Exception as e:          # it only saves this process work, and must never keep a pack from it
                log.warning("search data is made in the web process: %s: %s", type(e).__name__, str(e)[:200])
        for sub in stale:
            city = None
            try:
                city = _load(conn, sub, versions[sub], pause)
                for fn in _listeners:
                    fn(city)
            except Exception as e:
                log.warning("search data of %s not loaded: %s: %s", sub, type(e).__name__, str(e)[:200])
                if conn.closed:
                    raise
                conn.rollback()
                city = None
                # Each try fetches the city whole again, so a disk that stays
                # full, say, is not asked every CHECK seconds.
                tries = _again[sub][1] + 1 if sub in _again and _again[sub][0] == versions[sub] else 1
                _again[sub] = (versions[sub], tries, time.monotonic() + min(AGAIN_AT_MOST, CHECK * 2 ** tries))
                # "No space left on device" is for whoever can do something about it.
                _why[sub] = (getattr(e, "strerror", None) or type(e).__name__).lower()
            else:
                _again.pop(sub, None)
                _why.pop(sub, None)
            if city is None:
                _discard(sub)               # after the exception is gone, which still held its files
            else:
                if sub == subreddits.HOME or sub in _cities:
                    _uncache(city.vocab)
                else:
                    _rest(city)
                put(city)
                changed.append(sub)
            if sub in _coming:
                _coming.pop(sub).set()
    finally:
        for sub in list(_coming):
            _coming.pop(sub).set()
        if changed or gone:
            memory.give_back()
        _missing = tuple(s for s in versions if s not in _cities)
        _first.set()
    _tidy()
    return changed


def _whole(city):
    """Whether the files a city was loaded from are still there."""
    return all(os.path.exists(p) for p in city.files if p in _files or p == city.vocab)


TOO_OLD = 3 * 3600.0              # as app/lists.py has it: longer than any refresh takes


def _see(conn):
    """How far the packs are behind the scores, and which of their places are
    not on the site any more. A place that is excluded is gone at once,
    whenever the next refresh is; one that was merged into another or found
    closed, once the scores have moved on without the pack."""
    with conn.cursor() as cur:
        cur.execute("select to_regclass('excluded_entities') is not null, "
                    "to_regclass('scoring_clock') is not null and to_regclass('serving_cities') is not null")
        exclusions, clock = cur.fetchone()
        gone = {}
        if exclusions:
            cur.execute("select subreddit, entity_key from excluded_entities")
            for sub, key in cur.fetchall():
                gone.setdefault(sub, set()).add(key)
        behind, late = {}, []
        if clock:
            cur.execute("""
                select k.subreddit, extract(epoch from now() - k.as_of), coalesce(c.failures, 0), coalesce(c.distrusted, false)
                from scoring_clock k
                left join serving_cities c on c.area = 'search' and c.subreddit = k.subreddit
                where c.scored_at is distinct from k.as_of or c.distrusted
            """)
            for sub, age, failures, distrusted in cur.fetchall():
                if sub not in _cities:
                    continue
                if age > TOO_OLD:
                    behind[sub] = f"r/{sub} is {age / 3600:.0f} hours behind the scores"
                elif failures or distrusted:
                    behind[sub] = f"r/{sub} could not be packed after the last refresh"
                late += [sub] if sub in behind else []
        for sub in late:
            cur.execute("select entity_key from entity_leaderboard where subreddit = %s and not coalesce(closed, false)",
                        (sub,))
            there = {k for k, in cur.fetchall()}
            a = _cities[sub].a
            if there:                       # an empty board is one that is being made, not one without places
                gone.setdefault(sub, set()).update(
                    k for k in _texts(a["place_key"], a["place_key_at"]) if k not in there)
    conn.commit()
    for sub in sorted(behind.keys() - _behind.keys()):
        log.warning("search: %s", behind[sub])
    for held, new in ((_behind, behind), (_hidden, {s: frozenset(g) for s, g in gone.items()})):
        for sub in set(held) - set(new):
            del held[sub]
        for sub, value in new.items():
            if held.get(sub) != value:      # the same object for as long as it says the same: it keys answers
                held[sub] = value


def _discard(sub):
    """Delete the files of a city that could not be loaded, but for those in
    use: one of them may be damaged, and is fetched anew the next time."""
    used = _cities[sub].files if sub in _cities else ()
    for name in os.listdir(DIR):
        path = os.path.join(DIR, name)
        if name.startswith(sub + ".") and path not in used:
            _files.pop(path, None)
            try:
                os.remove(path)
            except OSError:
                pass


def _rest(city, files_only=False):
    """Give back the memory of a city nobody searches: its files', and of
    what was made from them. Its next search has it all back in a twentieth
    of a second."""
    for path in city.files:
        f = _files.get(path)
        if f is not None:
            f.rest()
        elif os.path.exists(path):
            _uncache(path)
    city.rested = time.monotonic()
    if files_only:
        return
    city._keys = city._index = None
    city.left = city.rested
    for fn in _resters:
        fn(city.sub)


def _rest_those_unused():
    """Cities nobody searched for IDLE seconds, and the files of those past
    WARM however lately they were. Only the files: letting go of the words of
    a city that is being searched, to read them again a moment later, left
    holes in this process's memory that were larger than the words."""
    now, room, tired = time.monotonic(), WARM, False
    for city in sorted(_cities.values(), key=lambda c: -c.used):
        if city.sub == subreddits.HOME:
            continue
        if now - city.used >= IDLE:
            if city.left < city.used:
                _rest(city)
                tired = True
        elif city.rested < city.used:
            room -= sum(os.path.getsize(p) for p in city.files if p in _files and os.path.exists(p))
            if room < 0:
                _rest(city, files_only=True)
    if tired:
        memory.give_back()


def patient(conn):
    """Settings for a connection that looks after the packs: no transaction
    outlasts its statement, and no statement waits for ever."""
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("set statement_timeout = '60s'")


def _watch(connect):
    global _unseen
    down = 0
    while not _stop.is_set():
        try:
            conn = connect()
            try:
                # In no hurry once the process answers requests.
                patient(conn)
                sync(conn, pause=0.05 if _first.is_set() else 0.0, helper=True)
                _see(conn)
                down, _unseen = 0, None
            finally:
                conn.close()
            _rest_those_unused()
        except Exception as e:
            # No tables yet, or a database that is starting: search goes on
            # with what it has. Said once, not every CHECK seconds.
            _first.set()
            down += 1
            _unseen = "search could not look for new data" + ("" if _cities else " and answers by words, from the views")
            if down == 1:
                log.warning("search data not checked: %s: %s", type(e).__name__, str(e).strip()[:200])
        _stop.wait(CHECK)


def start(connect, wait=0.0):
    """Begin watching, with connections from connect() that are this thread's
    alone: a city takes longer to fetch than a request may hold one. Waits up
    to `wait` seconds for every city, so that a process that says it is ready
    answers its first search from here."""
    global _thread
    if _thread is None or not _thread.is_alive():
        _stop.clear()
        _first.clear()
        _thread = threading.Thread(target=_watch, args=(connect,), name="searchpack", daemon=True)
        _thread.start()
    _first.wait(wait)


def stop():
    _stop.set()
