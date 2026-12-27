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
or when the views have moved on without the packs (TOO_OLD). The routes then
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
from .db import connection, fetch_all, fetch_one, fetch_value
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
# The packs are made last in a refresh, so for the quarter of an hour that
# takes the views are ahead of them. Much longer, and whoever refreshes the
# views is not making packs (an older poller, say): better slow than wrong.
TOO_OLD = 3 * 3600.0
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
# limits.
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
        self.whole = False          # every city that has a pack is here
        self.views = {}             # view -> populated, for /healthz
        self.seen_at = None         # when the database last answered (monotonic)
        self.error = None
        # For tests: look at the database before every answer, instead of
        # from a thread, so that what a test has written is there.
        self.eager = False
        self._cuts = {}             # hash of a summary -> its brief
        self._beside_mark = None
        self._beside_at = None
        self.feeds = {}             # subreddit -> the first page of its feed, an Answer
        self._feeds_mark = None
        self._feeds_at = None
        self._slow_at = None
        self._ahead = False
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
            self.cities, self.beside, self.whole = {}, {}, False
            self.feeds, self._feeds_mark, self._feeds_at = {}, None, None
            self._beside_mark = self._beside_at = self._slow_at = None
            self._ahead = False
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
                with connection() as conn:
                    self._check(conn)
                self.seen_at = time.monotonic()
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

    def _look(self, conn):
        """Load what has moved; whether anything had."""
        now = time.monotonic()
        there = fetch_value(conn, "select to_regclass('list_packs') is not null", default=False)
        packs = {r["subreddit"]: r["built_at"] for r in fetch_all(conn, """
            select subreddit, built_at from list_packs where format = %s
        """, (FORMAT,))} if there else {}
        loaded = self._see_beside(conn, now)
        if any(s not in packs for s in self.cities):
            # A new dict, not one changed under a request going through it.
            self.cities = {s: c for s, c in self.cities.items() if s in packs}
            self._replaced()
        for sub in sorted(packs, key=lambda s: s != subreddits.HOME):
            have = self.cities.get(sub)
            if have is None or have.version != packs[sub]:
                self._load_city(conn, sub)
                loaded = True
        self.whole = bool(packs) and set(packs) == set(self.cities)
        if self._slow_at is None or now - self._slow_at >= 60:
            # Not on every look: a rebuild of the scoring layer holds these
            # views locked, and the look for new packs should not wait on it.
            self._slow_at = now
            zones = sorted(set(narrow.ZONES.values()))
            self.offsets = {r["zone"]: r["seconds"] for r in fetch_all(conn, """
                select z as zone, extract(epoch from (now() at time zone z) - (now() at time zone 'UTC'))::int as seconds
                from unnest(%s::text[]) z
            """, (zones,))}
            self.views = queries.view_health(conn, fetch_all)
            # The newest of the packs speaks for all: a refresh may pack only
            # the cities that changed, and a quiet city's is then old and right.
            newest, last = self._newest(conn), max(self.cities.values(), key=lambda c: c.version, default=None)
            behind = (last is not None and newest is not None and newest > (last.scored_to or 0)
                      and time.time() - last.version.timestamp() > TOO_OLD)
            if behind != self._ahead:
                self._ahead = behind
                self._replaced()
                log.warning("lists: the packs %s", "are hours behind the scoring views; answering from the views"
                            if behind else "have caught up with the scoring views")
        return loaded

    @staticmethod
    def _newest(conn):
        """The newest mention the scoring layer has weighed; None without one."""
        if not fetch_value(conn, "select to_regclass('mention_weights') is not null", default=False):
            return None
        return queries.facets_version(conn, fetch_value)

    def _load_city(self, conn, sub):
        began = time.monotonic()
        row = fetch_one(conn, f"""
            select {", ".join(pack.COLUMNS)} from list_packs where subreddit = %s and format = %s
        """, (sub, FORMAT))
        if row is None:
            return
        try:
            city = pack.City(sub, row)
        except Exception:
            # One that cannot be read must not stop the others; without it
            # the city is answered from the views.
            log.exception("lists: the pack of r/%s could not be read", sub)
            self.cities = {s: c for s, c in self.cities.items() if s != sub}
            self._replaced(sub)
            return
        self.cities = {**self.cities, sub: city}
        self._replaced(sub)
        log.info("lists: r/%s loaded, %d places, %d mentions (%.2fs)", sub, len(city.keys), len(city.times),
                 time.monotonic() - began)

    @staticmethod
    def _replaced(sub=None):
        """A city's answers are from before now, or every city's: packs come
        in one by one, and each should cost only its own city's readers."""
        ANSWERS.forget(sub)

    def _see_beside(self, conn, now):
        """Read the small tables again if they have changed."""
        mark = _written(conn, BESIDE)
        at = self._beside_at
        due = at is None or self.eager or now - at >= BESIDE_AT_LEAST or (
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
            with connection() as conn:
                mark = (_written(conn, FEED), {s: c.version for s, c in self.cities.items()})
                now, at = time.monotonic(), self._feeds_at
                if not (at is None or now - at >= BESIDE_AT_LEAST
                        or (mark != self._feeds_mark and now - at >= BESIDE_EVERY)):
                    return
                for sub in list(self.cities):
                    self.feeds[sub] = Answer(feeds.read(conn, sub, None, True, None, None, feeds.FIRST)
                                             .model_dump_json().encode("utf-8"))
                self._feeds_mark, self._feeds_at = mark, now
        except Exception as e:
            # check() says when the database is away; the pages stand.
            if self.error is None:
                log.warning("lists: could not read the feeds: %s: %s", type(e).__name__, str(e).strip()[:200])

    # -------------------------------------------------------------- asking it
    def feed(self, sub):
        """The first page of a city's feed, or None where it is not held."""
        return None if not ON or self.eager else self.feeds.get(sub)

    def city(self, sub):
        """The city's pack, or None where the views must answer."""
        if self.eager:
            self.check()
        return None if not ON or self._ahead else self.cities.get(sub)

    def about(self, sub):
        return self.beside.get(sub, _NOTHING)


STORE = Store()

# One city's counts over one window, and the two rankings made from them,
# kept as long as an answer is fresh: the one thing here that takes more than
# a few milliseconds, and the same for a list's pages, its pins and every
# filter on it. About 0.4 MB each for the largest city.
_COUNTS = RankCache(60.0, 14, 4.0)


class _Window:
    """A city's counts at one moment, with the orders worked out of them."""

    def __init__(self, city, window):
        self.now = time.time()
        self.city, self.counts = city, city.counts(window, self.now)
        self.orders = {}

    def order(self, category):
        found = self.orders.get(category)
        if found is None:
            found = self.orders[category] = self.city.ledger_order(category, self.counts)
        return found


def _window(city, window, topic=None):
    def work_out():
        return _Window(city, window)
    return _COUNTS.get((city.sub, city.version, window, topic), work_out, on_timeout=work_out)


# The mentions under a topic, which every window, page and filter of its
# lists is counted from. They change only with a refresh, which their key
# names. What they are found in is let go of once they are: a topic is a rare
# thing to ask for, and each city's is a few megabytes.
_TOPICS = RankCache(3600.0, 8, 8.0)


def _city(sub, topic=None):
    """The city to answer from, with only its mentions under `topic` where
    one is given; None where the views must answer."""
    city = STORE.city(sub)
    if city is None or topic is None:
        return city

    def find():
        with connection() as conn:
            row = fetch_one(conn, """
                select built_at, mention_ids, thread_of, titles_json from topic_packs
                where subreddit = %s and built_at = %s
            """, (sub, city.version))
            if row is None:
                # Packed again since this city was loaded: the views, once.
                return None
            # Packed, because a common word is in a hundred thousand
            # mentions, and as many rows take longer to read than to find.
            said = pack.ids(fetch_value(conn, """
                select string_agg(int4send(mention_id::int), ''::bytea) from mention_words where words like %s
            """, (queries.like_pattern(topic.lower()),), default=b""))
        return pack.Topics(row).under(city, topic, said)
    key = (sub, city.version, topic.lower())
    found = _TOPICS.get(key, find, on_timeout=find)
    if found is None:
        _TOPICS.discard(key)
    return found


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
    order = _narrowed(city, view.order(category), cuisine, borough, needs, flaws, False, box, hood, price,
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
    order = _narrowed(city, _window(city, window, topic).order(category), cuisine, borough, needs, flaws, False, box, hood,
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
    a pack is here, or a missing one would vanish from the list."""
    held = [s for s in subreddits.SUBREDDITS if STORE.city(s) is not None]
    if not held or not STORE.whole:
        return None
    held.sort(key=lambda s: (s != subreddits.HOME, -STORE.cities[s].places))
    out = []
    for s in held:
        c, city = STORE.cities[s], subreddits.city(s)
        out.append({"subreddit": s, "name": city.name, "short": city.short, "home": s == subreddits.HOME,
                    "places": c.places, "averages": c.averages()})
    return _answer(out)


def health():
    """/healthz from memory, or None where the lists are not held."""
    if not ON or not STORE.whole or not STORE.views or STORE.eager:
        return None
    ready = STORE.views.get("entity_leaderboard", False)
    return Health(status="ok" if ready and not STORE.error else "degraded", database=STORE.error is None,
                  views_populated=STORE.views, leaderboard_rows=sum(c.places for c in STORE.cities.values()),
                  detail=None if not STORE.error else
                  "the database does not answer; the lists are served from memory")


def serve(request, sub, make, keep=True):
    """The response to `request` from make(), one of the functions above
    called with what was asked, or None (or False) where make() has none.
    `sub` is the city it is about, None for all of them. Kept for whoever asks the same next, unless `keep` is off: an answer that
    is only right this minute, or that one reader in thousands asks for."""
    if not ON:
        return None
    answer = ANSWERS.make(key_of(request.scope), make, sub) if keep and not STORE.eager else make()
    return answer.response(request.headers) if answer else answer
