"""The lists, the pins, the boards, the filters and the names, from memory.

Each worker holds every city's pack (app/pack.py) and the few small tables
that go beside it, and answers from them. STORE keeps them: a thread asks the
database every POLL seconds whether anything has moved, which is one small
query, and loads what has. Requests never do, so:

  * no visitor waits for a load or a rebuild; the old lists are served until
    the new ones stand ready, and are replaced a city at a time;
  * a database that is slow, rebuilding or gone does not touch these pages:
    they go on answering from what was last read.

What is exact and what is not. Counts, series and "open now" are worked out
for the moment they are asked about, from the time of every mention. An
answer is then kept a minute (app/ready.py). Everything that is not a count,
the scores, names and badges, is as of the last refresh, as it was in the
scoring views. A new refresh is here within POLL seconds, new summaries,
prices, hours and labels too.

Each function answers None where there is no pack to answer from: before the
first refresh that makes them, for a city without a board, with LISTS=off,
or when the scores have moved on without the city's pack (TOO_OLD). The routes then
ask the scoring views, as they always did (app/routers/ledger.py), and the
two must give the same answer: tests/test_app_lists.py.
"""

import ctypes
import json
import logging
import os
import string
import threading
import time

import subreddits

from . import brief, feeds, geo, hoods, narrow, pack, queries
from .db import KEEPER, connection, fetch_all, fetch_one, fetch_value
from .display import display_name
from .models import Health
from .pack import BADGES, BADGE_SHIFT, FLAGS, FORMAT, RATING_INTS
from .rankcache import RankCache
from .ready import ANSWERS, Answer, key_of

log = logging.getLogger("uvicorn.error")

# `off` answers everything from the scoring views, as before there were
# packs: for finding out whether a wrong number comes from here.
ON = os.environ.get("LISTS", "on").strip().lower() != "off"
POLL = float(os.environ.get("LISTS_POLL", "5"))
# How long a boot waits for the packs before it takes visitors without them.
BOOT_WAIT = float(os.environ.get("LISTS_BOOT_WAIT", "20"))
# The packs are made last in a refresh, so for the minutes that takes the
# scores are ahead of them. Much longer, and whoever moves the scores is not
# making this city's pack (an older poller, or a build that keeps failing):
# better slow than wrong.
TOO_OLD = 3 * 3600.0
# How long the database may be silent before /healthz says so. A look is every
# POLL seconds and one statement is given 15 (app/db.OwnConnection).
SILENT = 30.0
# A pack that cannot be read is tried again after this long, twice as long
# after every failure up to an hour; one made since, at once.
BAD_AGAIN = 300.0
# What is loaded beside the packs: small tables that change when they are
# loaded or written to, not with a refresh.
BESIDE = ("place_summaries", "restaurant_details", "place_labels")
# They are read again no more often than this: summaries are written one at
# a time over minutes, and each writes to the table.
BESIDE_EVERY = 60.0
# And at least this often, in case the counters that say they changed were
# reset in between.
BESIDE_AT_LEAST = 1800.0
# What the first page of the feed is read from; read again under the same two
# limits, and at once when a comment is found deleted (check_feeds).
FEED = ("comments", "threads", "mentions")


def _dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _give_back():
    """Hand the memory a load has let go of back to the system. glibc keeps
    it otherwise, some 30 MB a worker of the text the packs arrive as, and it
    would be paid for around the clock. Nothing to do on another libc."""
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass


# ------------------------------------------------------- what is beside a pack
class Beside:
    """What the small tables say of one city's places, by entity key."""

    def __init__(self, briefs, prices, weeks, labels):
        self.briefs, self.prices, self.weeks, self.labels = briefs, prices, weeks, labels
        # As hoods.names has it: what commenters say is taken only where it
        # is one of the city's neighborhoods, spelled as the filter does.
        self.real = {}

    def spell(self, sub):
        self.real = {n.casefold(): n for n in
                     (*self.labels.values(), *(hoods.BOROUGH if sub == subreddits.HOME else ()))}


_NOTHING = Beside({}, {}, {}, {})


class _Days(dict):
    """Weeks of opening hours share their days: most places keep one of a few
    hundred stretches, and seven thousand weeks of lists would be the
    largest thing here."""

    def week(self, text):
        return {d: self.setdefault(r, r) for d, r in ((d, tuple(v)) for d, v in json.loads(text).items())}


def _written(conn, tables):
    """How much has been written to `tables`, to tell whether they changed:
    Postgres counts it as it goes, so asking reads none of them."""
    return [(r["id"], r["n"]) for r in fetch_all(conn, """
        select relid::bigint as id, n_tup_ins + n_tup_upd + n_tup_del as n from pg_stat_user_tables
        where schemaname = current_schema() and relname = any(%s) order by 1
    """, (list(tables),))]


# ------------------------------------------------------------------ the store
class Store:
    """The packs in this process, and the thread that keeps them current."""

    def __init__(self):
        self.cities = {}            # subreddit -> pack.City
        self.beside = {}            # subreddit -> Beside
        self.offsets = {}           # time zone -> seconds from UTC
        self.views = {}             # view -> populated, for /healthz
        self.seen_at = None         # when the database last answered (monotonic)
        self.boards = None          # the cities that have a board: the ones that should be here
        self.behind = {}            # subreddit -> why its pack is old; `late` ones are not served
        self.late = frozenset()
        self._bad = {}              # subreddit -> (version, tries, when to try again) of a pack that cannot be read
        self._said = {}             # part of a look -> what went wrong with it
        self.error = None
        self._cuts = {}             # hash of a summary -> its brief
        self._beside_mark = None
        self._beside_at = None
        self.feeds = {}             # subreddit -> the first page of its feed, an Answer
        self._feeds_mark = None
        self._feeds_at = None
        self._deleted = None        # place_version when the feeds were read
        self._slow_at = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._first = threading.Event()

    # ------------------------------------------------------------ running it
    def start(self):
        """From the app's lifespan. Loads before the worker takes its first
        request, so a deploy never shows a visitor a cold process; and gives
        up waiting, not loading, when that takes too long."""
        if not ON or self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="lists", daemon=True)
        self._thread.start()
        if not self._first.wait(BOOT_WAIT):
            log.warning("lists: not loaded after %gs, serving from the views until they are", BOOT_WAIT)

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None
            self._first.clear()

    def _run(self):
        while not self._stop.is_set():
            self.check()
            self._first.set()
            self.check_feeds()
            self._stop.wait(POLL)

    def forget(self):
        """Drop everything, for tests."""
        with self._lock:
            self.cities, self.beside, self.offsets, self.views = {}, {}, {}, {}
            self.feeds, self._feeds_mark, self._feeds_at, self._deleted = {}, None, None, None
            self._beside_mark = self._beside_at = self._slow_at = self.seen_at = None
            self.boards, self.behind, self.late = None, {}, frozenset()
            self._bad, self._said, self.error = {}, {}, None
            self._cuts.clear()
        ANSWERS.forget()
        _COUNTS.clear()
        _TOPICS.clear()

    # --------------------------------------------------------------- loading
    def check(self):
        """Look whether anything moved, and load what did. Never raises: a
        database that does not answer leaves everything as it is."""
        with self._lock:
            try:
                with KEEPER() as conn:
                    self._check(conn)
                if self.error:
                    log.info("lists: the database answers again")
                self.error = None
            except Exception as e:
                said = f"{type(e).__name__}: {str(e).strip()[:200]}"
                if self.error is None:
                    log.warning("lists: could not look for news, serving what is here: %s", said)
                self.error = said

    def _check(self, conn):
        loaded = self._look(conn)
        if loaded:
            _give_back()

    def _seen(self):
        self.seen_at = time.monotonic()

    def _apart(self, conn, what, do):
        """do(), a part of a look that the others do not wait on: what goes
        wrong in it is said once and tried again at the next look. Its result,
        or None. A lost connection is no part's own, and ends the look."""
        try:
            got = do()
        except Exception as e:
            if conn.closed:
                raise
            said = f"{type(e).__name__}: {str(e).strip()[:200]}"
            if self._said.get(what) != said:
                log.warning("lists: could not read %s, going on without: %s", what, said)
            self._said[what] = said
            return None
        self._said.pop(what, None)
        self._seen()
        return got

    def _look(self, conn):
        """Load what has moved; whether anything had."""
        now = time.monotonic()
        slow = self._slow_at is None or now - self._slow_at >= 60
        if slow:
            # First, and of no table, so that nothing can hold it up: every
            # city that is here can say what is open.
            self.offsets = self._read_offsets(conn)
        there = fetch_value(conn, "select to_regclass('list_packs') is not null", default=False)
        packs = {r["subreddit"]: r["built_at"] for r in fetch_all(conn, """
            select subreddit, built_at from list_packs where format = %s
        """, (FORMAT,))} if there else {}
        self._seen()
        loaded = bool(self._apart(conn, "the small tables", lambda: self._see_beside(conn, now)))
        if any(s not in packs for s in self.cities):
            # A new dict, not one changed under a request going through it.
            gone = [s for s in self.cities if s not in packs]
            self.cities = {s: c for s, c in self.cities.items() if s in packs}
            for s in gone:
                self._replaced(s)
        for sub in sorted(packs, key=lambda s: s != subreddits.HOME):
            have, bad = self.cities.get(sub), self._bad.get(sub)
            if have is not None and have.version == packs[sub]:
                continue
            if bad is not None and bad[0] == packs[sub] and now < bad[2]:
                continue
            loaded |= self._load_city(conn, sub, packs[sub])
            self._seen()
        if slow:
            # Not on every look: a rebuild of the scoring layer can hold these
            # tables locked, and the look for new packs should not wait on it.
            self._apart(conn, "how old the scores are", lambda: self._see_scores(conn))
            self._slow_at = now
        return loaded

    @staticmethod
    def _read_offsets(conn):
        zones = sorted(set(narrow.ZONES.values()))
        return {r["zone"]: r["seconds"] for r in fetch_all(conn, """
            select z as zone, extract(epoch from (now() at time zone z) - (now() at time zone 'UTC'))::int as seconds
            from unnest(%s::text[]) z
        """, (zones,))}

    def _see_scores(self, conn):
        """Which cities have a board, and whether each one's pack was made
        from the scores as they are now (serving_cities.scored_at against
        scoring_clock.as_of). By the scores and not by the newest mention:
        they fade every day, and are worked out again when names are merged or
        votes counted, with no new mention for weeks."""
        self.views = queries.view_health(conn, fetch_all)
        if self.views.get("entity_leaderboard"):
            self.boards = {r["sub"] for r in fetch_all(conn, """
                select s as sub from unnest(%s::text[]) s
                where exists (select 1 from entity_leaderboard l where l.subreddit = s)
            """, (list(subreddits.SUBREDDITS),))}
        behind, late = {}, set()
        if fetch_value(conn, "select to_regclass('scoring_clock') is not null and to_regclass('serving_cities') is not null",
                       default=False):
            for r in fetch_all(conn, """
                select k.subreddit as sub, coalesce(b.failures, 0) as failures,
                       extract(epoch from now() - k.as_of) as age
                from scoring_clock k
                left join serving_cities b on b.area = 'lists' and b.subreddit = k.subreddit
                where b.scored_at is distinct from k.as_of
            """):
                # Within the hours a refresh may take, only a failure is news.
                if r["age"] > TOO_OLD:
                    late.add(r["sub"])
                    behind[r["sub"]] = f"r/{r['sub']} is {r['age'] / 3600:.0f} hours behind the scores"
                elif r["failures"]:
                    behind[r["sub"]] = f"r/{r['sub']} could not be packed after the last refresh"
        self.behind, before, self.late = behind, self.late, frozenset(late)
        for sub in sorted(before ^ self.late):
            self._replaced(sub)
            log.warning("lists: the pack of r/%s %s", sub, "is hours behind the scores; answering from the views"
                        if sub in late else "is as new as the scores again")

    def _load_city(self, conn, sub, version):
        """Load one city's pack; whether it could be."""
        began = time.monotonic()
        row = fetch_one(conn, f"""
            select {", ".join(pack.COLUMNS)} from list_packs where subreddit = %s and format = %s
        """, (sub, FORMAT))
        if row is None:
            return False
        try:
            city = pack.City(sub, row)
        except Exception as e:
            # One that cannot be read must not stop the others; without it
            # the city is answered from the views.
            last = self._bad.get(sub)
            tries = last[1] + 1 if last is not None and last[0] == version else 1
            self._bad = {**self._bad, sub: (version, tries, began + min(3600.0, BAD_AGAIN * 2 ** (tries - 1)))}
            if tries == 1:
                log.warning("lists: the pack of r/%s cannot be read, answering from the views: %s: %s", sub,
                            type(e).__name__, str(e)[:200])
            self.cities = {s: c for s, c in self.cities.items() if s != sub}
            self._replaced(sub)
            return False
        self._bad = {s: b for s, b in self._bad.items() if s != sub}
        self.cities = {**self.cities, sub: city}
        self._replaced(sub)
        log.info("lists: r/%s loaded, %d places, %d mentions (%.2fs)", sub, len(city.keys), len(city.times),
                 time.monotonic() - began)
        return True

    @staticmethod
    def _replaced(sub=None):
        """A city's answers are from before now, or every city's: packs come
        in one by one, and each should cost only its own city's readers."""
        ANSWERS.forget(sub)
        for cache in (_COUNTS, _TOPICS):
            cache.drop(lambda key: sub is None or key[0] == sub)

    def _see_beside(self, conn, now):
        """Read the small tables again if they have changed."""
        mark = _written(conn, BESIDE)
        at = self._beside_at
        due = at is None or now - at >= BESIDE_AT_LEAST or (
            mark != self._beside_mark and now - at >= BESIDE_EVERY)
        if not due:
            return False
        new = {sub: Beside({}, {}, {}, {}) for sub in subreddits.SUBREDDITS}
        cuts, days = {}, _Days()
        if queries.summary_ready(conn, fetch_value):
            for r in fetch_all(conn, f"""
                select subreddit, resolved_key, {queries.SHOWN_SUMMARY} as summary
                from place_summaries where summary is not null
            """):
                # Cutting a line is a fraction of a millisecond, and there
                # are fifteen thousand: only the ones that changed.
                text = hash(r["summary"])
                line = cuts[text] = self._cuts[text] if text in self._cuts else brief.cut(r["summary"])
                if line and r["subreddit"] in new:
                    new[r["subreddit"]].briefs[r["resolved_key"]] = line
        if fetch_value(conn, "select to_regclass('restaurant_details') is not null", default=False):
            for r in fetch_all(conn, """
                select subreddit, entity_key, field, value from restaurant_details
                where field in ('price_tier', 'hours')
            """):
                if r["subreddit"] in new:
                    if r["field"] == "hours":
                        new[r["subreddit"]].weeks[r["entity_key"]] = days.week(r["value"])
                    else:
                        new[r["subreddit"]].prices[r["entity_key"]] = r["value"]
        for sub, b in new.items():
            b.labels = hoods.read(conn, sub, fetch_all)
            b.spell(sub)
        self.beside, self._cuts = new, cuts
        self._beside_mark, self._beside_at = mark, now
        self._replaced()
        return True

    def check_feeds(self):
        """Read the first page of every city's feed again if a comment came
        in. After the lists and not with them: it reads the comments, which
        can be slow, and no boot or new pack should wait for that."""
        try:
            with KEEPER() as conn:
                self._apart(conn, "the feeds", lambda: self._see_feeds(conn))
        except Exception:
            pass                # check() says when the database is away; the pages stand

    def _see_feeds(self, conn):
        deleted = (fetch_value(conn, "select version from place_version")
                   if fetch_value(conn, "select to_regclass('place_version') is not null") else None)
        if deleted != self._deleted:
            # A page here may hold the text of, and the link to, a comment that
            # is gone (db.settle_items): dropped before anything is read, so
            # that the feed is asked for live until the new ones are here.
            self.feeds, self._feeds_at = {}, None
        mark = (_written(conn, FEED), {s: c.version for s, c in self.cities.items()})
        now, at = time.monotonic(), self._feeds_at
        if not (at is None or now - at >= BESIDE_AT_LEAST
                or (mark != self._feeds_mark and now - at >= BESIDE_EVERY)):
            return
        new = {}
        for sub in list(self.cities):
            new[sub] = Answer(feeds.read(conn, sub, None, True, None, None, feeds.FIRST)
                              .model_dump_json().encode("utf-8"))
            self._seen()
        self.feeds, self._feeds_mark, self._feeds_at, self._deleted = new, mark, now, deleted

    # -------------------------------------------------------------- asking it
    def feed(self, sub):
        """The first page of a city's feed, or None where it is not held."""
        return self.feeds.get(sub) if ON else None

    def city(self, sub):
        """The city's pack, or None where the views must answer."""
        return None if not ON or sub in self.late else self.cities.get(sub)

    def missing(self):
        """The cities with a board and no pack here, or None before anyone has
        looked which have one."""
        return None if self.boards is None else sorted(self.boards - set(self.cities))

    def about(self, sub):
        return self.beside.get(sub, _NOTHING)


STORE = Store()

# One city's counts over one window, and the two rankings made from them,
# kept as long as an answer is fresh: the one thing here that takes more than
# a few milliseconds, and the same for a list's pages, its pins and every
# filter on it. About 0.4 MB each for the largest city.
_COUNTS = RankCache(60.0, 14, 4.0)


class _Window:
    """A city's counts at one moment, with the orders worked out of them. Not
    the city itself, which it would keep in memory after a new one came."""

    def __init__(self, city, window):
        self.now = time.time()
        self.counts = city.counts(window, self.now)
        self.orders = {}

    def order(self, city, category):
        found = self.orders.get(category)
        if found is None:
            found = self.orders[category] = city.ledger_order(category, self.counts)
        return found


def _window(city, window, topic=None):
    def work_out():
        return _Window(city, window)
    return _COUNTS.get((city.sub, city.version, window, topic), work_out, on_timeout=work_out)


# The mentions under a topic (City.under), which every window, page and filter
# of its lists is counted from. They change only with a refresh, which their
# key names. What they are found in is let go of once they are: a topic is a
# rare thing to ask for, and each city's is a few megabytes.
_TOPICS = RankCache(3600.0, 8, 8.0)


def _city(sub, topic=None):
    """The city to answer from, with only its mentions under `topic` where
    one is given; None where the views must answer."""
    if topic is None:
        return STORE.city(sub)
    text, city = topic.lower(), None

    def find():
        with connection() as conn:
            row = fetch_one(conn, """
                select built_at, mention_ids, thread_of, titles_json from topic_packs where subreddit = %s
            """, (sub,))
            if row is None or row["built_at"] != city.version:
                return row is not None and row["built_at"] > city.version
            # The places where anyone said it; which of their mentions did is
            # quicker looked up here than sent as a row each.
            rows = fetch_all(conn, """
                select ids, words from list_places where subreddit = %s and words like %s
            """, (sub, queries.like_pattern(text)))
        return pack.Topics(row).under(city, text, pack.spoken(rows, text))
    for _ in range(int(2 * POLL) + 4):
        city = STORE.city(sub)
        if city is None:
            return None
        key = (sub, city.version, text)
        found = _TOPICS.get(key, find, on_timeout=find)
        if not isinstance(found, bool):
            return city.only(found)
        _TOPICS.discard(key)
        if not found:
            return None
        # Packed again since this city was loaded. The new pack is here at the
        # keeper's next look, and the views take longer than that.
        time.sleep(0.5)
    return None


# ------------------------------------------------------------- narrowing a list
def _open_now(city, about, now):
    local = time.gmtime(now + STORE.offsets[narrow.ZONES[city.sub]])
    at = f"{local.tm_hour:02d}:{local.tm_min:02d}"
    return [city.at[k] for k, week in about.weeks.items()
            if k in city.at and narrow.open_at(week, local.tm_wday, at)]


def _narrowed(city, order, cuisine=None, borough=None, needs=(), flaws=(), rated=False, box=None, hood=None,
              price=None, open_now=False, goods=()):
    """The places of `order` that are all that was asked, in its order: every
    filter picks from the whole city's list and changes nothing in it."""
    about = STORE.about(city.sub)
    kept = []
    if cuisine:
        kept.append(city.kept("cuisine", cuisine))
    if borough:
        kept.append(city.kept("borough", borough))
    kept += [city.kept("need", n) for n in needs]
    kept += [city.kept("flaw", f) for f in flaws]
    kept += [city.kept("good", g) for g in goods]
    if rated:
        kept.append(city.kept("rated", True))
    at = city.at
    if box is not None:
        kept.append({at[k] for k in geo.inside(city.sub, box) if k in at})
    if hood:
        want = hood.casefold()
        kept.append({at[k] for k, name in about.labels.items() if k in at and name.casefold() == want})
    if price:
        kept.append({at[k] for k, tier in about.prices.items() if k in at and tier == price})
    if open_now:
        kept.append(frozenset(_open_now(city, about, time.time())))
    if not kept:
        return order
    # The smallest first, so that the rest are asked about few places.
    kept.sort(key=len)
    within = kept[0].intersection(*kept[1:])
    return [i for i in order if i in within]


# ----------------------------------------------------------------- the answers
def _rating(city, i):
    """The place's rating as models.Rating is sent, or None (routers/ledger.build_rating)."""
    f, categories = city.flags[i], city.category_rows(i)
    rated = f & FLAGS["rated"]
    if not rated and not categories:
        return None
    at, n = i * len(RATING_INTS), len(RATING_INTS)
    counts = dict(zip(RATING_INTS, city.rating[at:at + n]))
    said, lb, last = counts["pos"] + counts["neg"], city.lb[i], city.last_voice[i]
    share = counts["pos"] / said if said else None
    badge = f >> BADGE_SHIFT & 3
    return {
        "window_days": city.lines["window_days"], **counts,
        "pct_pos": share, "lb": None if lb != lb else lb, "neg_share": None if share is None else 1 - share,
        "rankable": bool(f & FLAGS["rankable"]), "busy": bool(f & FLAGS["busy"]),
        "badge": BADGES[badge - 1] if badge else None,
        "last_voice": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(last)) if last else None,
        "categories": {name: {"pos": pos, "neg": neg, "neutral": neutral,
                              "pct_pos": pos / (pos + neg) if pos + neg else None, "lb": low, "rankable": rankable}
                       for name, rankable, pos, neg, neutral, low in categories},
    }


def _neighborhood(city, about, i):
    """As hoods.names: the label the filter goes by, else what commenters say
    most, where that is a neighborhood the city has."""
    found = about.labels.get(city.keys[i])
    if found is None:
        found = city.said(i)
        if found is not None and about.real:
            found = about.real.get(found.casefold())
    return found


def _item(city, about, i, window, bucket, now, current=None, previous=None):
    """One row of a list, as models.LedgerItem is sent."""
    if current is None:
        current, previous = city.place_counts(i, window, now)
    key = city.keys[i]
    series, before = city.series(i, window, bucket, now)
    places = geo.locations(city.sub, key)
    boroughs = city.boroughs(i)
    authors = city.authors[i]
    return {
        "entity_key": key, "name": display_name(city.names[i], key), "cuisine": city.cuisine(i),
        "borough": boroughs[0] if boroughs else None, "boroughs": boroughs,
        "neighborhood": _neighborhood(city, about, i), "brief": about.briefs.get(key),
        "price_tier": about.prices.get(key), "current": current, "previous": previous,
        "change_pct": round((current - previous) / previous * 100) if previous else None,
        "series": series, "previous_series": before, "total_mentions": city.mentions[i],
        "distinct_authors": None if authors < 0 else authors, "aspects": city.aspect_scores(i),
        "sentiment": city.sentiment(i), "people": None, "flagged": None, "strong_neg_people": None,
        "strong_neg_share": None, "rating": _rating(city, i), "location": places[0] if places else None,
        "location_count": len(places),
    }


def _answer(value, **kw):
    return Answer(_dumps(value).encode("utf-8"), **kw)


def _pins(city, order, category=None):
    """routers/ledger._pins' rows for the first places of `order`."""
    rows = []
    pinned = geo.pins(city.sub)
    percents = None if category is None else city.category_percents(category)
    keys, names = city.keys, city.names
    for position, i in enumerate(order, 1):
        spots = pinned.get(keys[i])
        if spots:
            rows.append([position, keys[i], display_name(names[i], keys[i]), spots[0][0], spots[0][1],
                         city.percent(i) if percents is None else percents.get(i), city.cuisine(i)])
    return _answer(rows)


def ledger(sub, category, window, bucket, topic, cuisine, borough, needs, flaws, box, hood, price, open_now, goods,
           limit, offset):
    city = _city(sub, topic)
    if city is None:
        return None
    view = _window(city, window, topic)
    order = _narrowed(city, view.order(city, category), cuisine, borough, needs, flaws, False, box, hood, price,
                      open_now, goods)
    about, counts = STORE.about(sub), view.counts
    return _answer({
        "category": category, "window_days": window, "bucket_days": bucket, "algo": "v1", "topic": topic,
        "cuisine": cuisine, "borough": borough, "needs": needs, "flaws": flaws, "bbox": box, "hood": hood,
        "price": price, "open_now": open_now, "goods": goods, "total": len(order), "limit": limit, "offset": offset,
        "items": [_item(city, about, i, window, bucket, view.now, counts.current[i], counts.previous[i])
                  for i in order[offset:offset + limit]],
    })


def ledger_pins(sub, most, category, window, topic, cuisine, borough, needs, flaws, box, hood, price, open_now, goods):
    city = _city(sub, topic)
    if city is None:
        return None
    order = _narrowed(city, _window(city, window, topic).order(city, category), cuisine, borough, needs, flaws, False, box, hood,
                      price, open_now, goods)
    return _pins(city, order[:most])


def ledger_entity(sub, key, window, bucket, topic):
    """The place's row; False where the city has no such place."""
    city = _city(sub, topic)
    if city is None:
        return None
    i = city.at.get(key)
    if i is None or not city.flags[i] & FLAGS["listed"]:
        return False
    return _answer(_item(city, STORE.about(sub), i, window, bucket, time.time()))


def boards(sub, board, window, bucket, cuisine, borough, rated, needs, box, hood, price, open_now, goods,
           limit, offset):
    city = STORE.city(sub)
    if city is None:
        return None
    # A category's board holds only places rated on it as it is (queries.board_source).
    rated = rated and board not in pack.CATEGORIES
    order = _narrowed(city, city.board_order(board), cuisine, borough, needs, (), rated, box, hood, price, open_now,
                      goods)
    about, now = STORE.about(sub), time.time()
    return _answer({
        "board": board, "window_days": window, "bucket_days": bucket, "cuisine": cuisine, "borough": borough,
        "needs": needs, "bbox": box, "hood": hood, "price": price, "open_now": open_now, "goods": goods,
        "lines": city.lines, "total": len(order), "limit": limit, "offset": offset,
        "items": [_item(city, about, i, window, bucket, now) for i in order[offset:offset + limit]],
    })


def board_pins(sub, most, board, cuisine, borough, needs, box, hood, price, open_now, goods):
    city = STORE.city(sub)
    if city is None:
        return None
    order = _narrowed(city, city.board_order(board), cuisine, borough, needs, (), False, box, hood, price, open_now,
                      goods)
    return _pins(city, order[:most], board if board in pack.CATEGORIES else None)


def names(sub, min_mentions):
    """/api/names' rows, most mentioned first."""
    city = STORE.city(sub)
    if city is None:
        return None
    labels, aliases = STORE.about(sub).labels, json.loads(city.aliases_json)
    listed, rows = FLAGS["listed"], []
    for i in sorted((i for i, n in enumerate(city.mentions) if n >= min_mentions and city.flags[i] & listed),
                    key=lambda i: (-city.mentions[i], i)):
        key, f, boroughs = city.keys[i], city.flags[i], city.boroughs(i)
        name = display_name(city.names[i], key)
        rows.append([key, None if name == string.capwords(key) else name, city.cuisine(i),
                     boroughs[0] if boroughs else None, city.mentions[i], aliases.get(str(i)),
                     (1 if f & FLAGS["chain"] else 0) | (2 if f & FLAGS["closed"] else 0),
                     city.percent(i), labels.get(key)])
    return _answer(rows, cache_control="public, max-age=300")


def facets(sub):
    city = STORE.city(sub)
    return None if city is None else _answer({"cuisines": city.facets["cuisines"], "boroughs": city.facets["boroughs"],
                                              "statuses": [], "descriptors": []})


def neighborhoods(sub):
    city = STORE.city(sub)
    if city is None:
        return None
    places = [(city.keys[i], (city.boroughs(i) or [None])[0]) for i in city.board_order("top")]
    return _answer(hoods.grouped(sub, places, STORE.about(sub).labels))


def cities():
    """Every city's name, size and averages; None unless every city that has
    a board is here, or a missing one would vanish from the list."""
    held = [s for s in subreddits.SUBREDDITS if STORE.city(s) is not None]
    if not held or STORE.boards is None or not STORE.boards <= set(held):
        return None
    held.sort(key=lambda s: (s != subreddits.HOME, -STORE.cities[s].places))
    out = []
    for s in held:
        c, city = STORE.cities[s], subreddits.city(s)
        out.append({"subreddit": s, "name": city.name, "short": city.short, "home": s == subreddits.HOME,
                    "places": c.places, "averages": c.averages()})
    return _answer(out)


def health():
    """/healthz from memory, or None where the lists are not held. `degraded`
    also where the site works but not as it should: a city answered from the
    views, or lists older than the scores. Whoever reads it sees which."""
    seen = STORE.seen_at
    if not ON or not STORE.views or not STORE.cities or seen is None:
        return None
    wrong = []
    # By when it last answered and not only by the last error: a database that
    # hangs gives none.
    answers = STORE.error is None and time.monotonic() - seen <= SILENT
    if not answers:
        wrong.append("the database does not answer; the lists are served from memory")
    if not STORE.views.get("entity_leaderboard", False):
        wrong.append("entity_leaderboard is missing or unpopulated")
    missing = STORE.missing()
    if missing:
        wrong.append("not in memory, answered from the views: " + ", ".join(f"r/{s}" for s in missing))
    wrong += [why for sub, why in sorted(STORE.behind.items()) if sub not in (missing or ())]
    wrong += [f"could not read {what}" for what in sorted(STORE._said)]
    return Health(status="degraded" if wrong else "ok", database=answers, views_populated=STORE.views,
                  leaderboard_rows=sum(c.places for c in STORE.cities.values()), detail="; ".join(wrong) or None)


def serve(request, sub, make, keep=True):
    """The response to `request` from make(), one of the functions above
    called with what was asked, or None (or False) where make() has none.
    `sub` is the city it is about, None for all of them. Kept for whoever asks
    the same next, unless `keep` is off: an answer that is only right this
    minute, or that one reader in thousands asks for."""
    if not ON:
        return None
    answer = ANSWERS.make(key_of(request.scope), make, sub) if keep else make()
    return answer.response(request.headers) if answer else answer
