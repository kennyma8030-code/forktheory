"""One city's lists, held in memory and ranked there.

serving_lists.sql packs what the lists are made of after every refresh; this
unpacks one city of it and answers what app/queries.py answers from the
scoring views: how often each place was mentioned in a window, the ledger's
rankings, the rating boards. Nothing here touches the database, so nothing
here waits.

The counts are exact, not kept: every mention's time is here, to the second,
so a window ends at the moment it is asked about, as `now()` did in SQL.

Everything is in arrays rather than objects because there are 164,000 places
and 1.7 million times, and each web worker holds them all: about 45 MB
packed like this, and several times that as Python tuples. A place is its
number `i`, its position in the pack, and because the pack is in the
database's own order of names, a lower number is what a tie goes to
wherever the SQL ends its ORDER BY with entity_key.

The rules (what is a gem, what a rise needs, where a flaw begins) are
queries.py's, written there as SQL and here as Python. The SQL still answers
where there is no pack, so the two must agree: tests/test_app_lists.py asks
both the same questions.
"""

import copy
import json
import math
import sys
from array import array
from bisect import bisect_left, bisect_right

from . import queries
from .queries import GOODS

assert array("i").itemsize == 4, "the packs hold four-byte integers"

# What serving_lists.sql writes and this reads. A pack of another format is
# left alone and the views are read, instead of misreading it.
FORMAT = 1
ASPECTS = ("food", "value", "service", "atmosphere", "wait")
RATING_INTS = ("pos", "neg", "neutral", "endorse", "superlative", "recommenders")
CATEGORIES = ("taste", "value", "service", "atmosphere", "wait")
BADGES = ("consensus", "overhyped_mixed", "hidden_gem")
# One int a place. `listed` is on the board; above these the badge, 0 for
# none, else one past its position in BADGES, in two bits; then one bit for
# each of queries.GOODS.
FLAGS = {"chain": 1, "closed": 2, "listed": 4, "rated": 8, "rankable": 16, "busy": 32}
BADGE_SHIFT = 6
GOODS_SHIFT = 8

DAY = 86_400
# Everything a list leaves out: chains, closed places, and what is not on the board.
_OPEN = FLAGS["chain"] | FLAGS["closed"] | FLAGS["listed"]
# The columns of list_packs an unpacked city is made of.
COLUMNS = ("built_at", "keys_json", "names_json", "cuisines_json", "areas_json", "flags", "mentions",
           "authors", "aspects", "time_counts", "times", "rating", "lb", "last_voice", "categories", "category_lb",
           "lines_json", "facets_json", "aliases_json", "said_json")
_RATING = len(RATING_INTS)
_RECOMMENDERS = RATING_INTS.index("recommenders")


# The places' numbers, the same objects for every city: Python makes a new one
# each time an integer above 256 is counted to, and seven cities' are 5 MB.
_NUMBERS = []


def _numbers(kind, data):
    out = array(kind)
    out.frombytes(data)
    if sys.byteorder == "little":
        out.byteswap()
    return out


def spoken(rows, text):
    """The ids of the mentions whose words hold `text`, in lower case, from
    rows of list_places: a line of `words` a mention, `ids` whose it is."""
    found = set()
    for r in rows:
        whose = _numbers("i", r["ids"])
        found.update(whose[n] for n, line in enumerate(r["words"].split("\n")) if text in line)
    return found


def _coded(text):
    """(the values, which each place has: its index, or -1)."""
    d = json.loads(text)
    return d["values"], array("h" if len(d["values"]) < 32_000 else "i",
                              [-1 if n is None else n for n in d["of"]])


class Topics:
    """One row of topic_packs: which of a city's mentions are under a topic."""

    def __init__(self, row):
        self.version = row["built_at"]
        self.mention_ids = _numbers("i", row["mention_ids"])
        self.thread_of = _numbers("i", row["thread_of"])
        self.titles = json.loads(row["titles_json"])

    def under(self, city, topic, said):
        """The city's mentions under `topic`, for City.only: made in a thread
        titled with it, or one of `said`, the ids of the mentions whose words
        hold it, or of a place the city files under it."""
        text = topic.lower()
        threads = {n for n, title in enumerate(self.titles) if title and text in title}
        of = [i for i, n in enumerate(city.cuisine_of) if n >= 0 and text in city.cuisines[n].lower()]
        found = {at for at, n in enumerate(self.thread_of) if n in threads}
        found.update(at for at, m in enumerate(self.mention_ids) if m in said)
        for i in of:
            found.update(range(city.starts[i], city.starts[i + 1]))
        return city.under(sorted(found))


def percentile(values, share):
    """SQL's percentile_cont over `values`, or None for none."""
    if not values:
        return None
    values = sorted(values)
    at = share * (len(values) - 1)
    low, high = math.floor(at), math.ceil(at)
    if low == high:
        return values[low]
    return values[low] + (at - low) * (values[high] - values[low])


class Counts:
    """Every place's mentions in one window and in the window before it."""

    __slots__ = ("current", "previous", "median")

    def __init__(self, current, previous):
        self.current, self.previous = current, previous
        some = sorted(n for n in current if n)
        # percentile_disc(0.5): the first value half of them are at or below.
        self.median = some[math.ceil(0.5 * len(some)) - 1] if some else 0


class City:
    """One row of list_packs, unpacked. Never changed once made, apart from
    what it works out about itself and keeps: a new refresh is a new City."""

    def __init__(self, sub, row):
        self.sub = sub
        self.version = row["built_at"]
        self.keys = json.loads(row["keys_json"])
        n = len(self.keys)
        while len(_NUMBERS) < n:
            _NUMBERS.append(len(_NUMBERS))
        self.at = dict(zip(self.keys, _NUMBERS))
        self.names = json.loads(row["names_json"])                # official_name or None
        self.cuisines, self.cuisine_of = _coded(row["cuisines_json"])
        self.areas, self.areas_of = _coded(row["areas_json"])
        self.flags = _numbers("i", row["flags"])
        self.mentions = _numbers("i", row["mentions"])
        self.authors = _numbers("i", row["authors"])
        self.aspects = _numbers("d", row["aspects"])
        self.starts = array("i", [0])
        for c in _numbers("i", row["time_counts"]):
            self.starts.append(self.starts[-1] + c)
        self.times = _numbers("i", row["times"])
        self.rating = _numbers("i", row["rating"])
        self.lb = _numbers("d", row["lb"])
        self.last_voice = _numbers("i", row["last_voice"])
        self._categories = _numbers("i", row["categories"])       # five a row: serving_lists.sql
        self.category_place = self._categories[0::5]
        self.category_lb = _numbers("d", row["category_lb"])
        self.lines = json.loads(row["lines_json"])
        self.facets = json.loads(row["facets_json"])
        self.aliases_json = row["aliases_json"]
        said, self.said_names, numbered = json.loads(row["said_json"]), [], {}
        self.said_of = array("i", [-1]) * n
        for i, name in said.items():
            if name not in numbered:
                numbered[name] = len(self.said_names)
                self.said_names.append(name)
            self.said_of[int(i)] = numbered[name]
        if not (len(self.names) == len(self.cuisine_of) == len(self.areas_of) == len(self.flags)
                == len(self.mentions) == len(self.authors) == len(self.starts) - 1 == n
                and len(self.aspects) == n * len(ASPECTS) and len(self.rating) == n * _RATING
                and self.starts[-1] == len(self.times)):
            raise ValueError(f"the pack of r/{sub} does not add up")
        self.places = sum(1 for f in self.flags if f & FLAGS["listed"])
        self._boards = {}
        self._kept = {}
        self._averages = None

    # ------------------------------------------------------------ one place
    def cuisine(self, i):
        n = self.cuisine_of[i]
        return None if n < 0 else self.cuisines[n]

    def boroughs(self, i):
        n = self.areas_of[i]
        return None if n < 0 else self.areas[n]

    def said(self, i):
        """The neighborhood its commenters name most, in their words, or None."""
        n = self.said_of[i]
        return None if n < 0 else self.said_names[n]

    def aspect_scores(self, i):
        """The five scores by name, None where nobody spoke of it."""
        at = i * len(ASPECTS)
        return {a: None if v != v else v for a, v in zip(ASPECTS, self.aspects[at:at + len(ASPECTS)])}

    def sentiment(self, i):
        """The mean of the scores there are (queries._ledger_select, v1),
        added up in SQL's order and without the correction sum() makes, so
        that it is the same number to the last digit."""
        total, n = 0.0, 0
        at = i * len(ASPECTS)
        for v in self.aspects[at:at + len(ASPECTS)]:
            if v == v:
                total += v
                n += 1
        return total / n if n else None

    def percent(self, i):
        """The percent positive a pin shows (queries.pin_percents), or None."""
        if not self.flags[i] & FLAGS["rankable"]:
            return None
        pos, neg = self.rating[i * _RATING], self.rating[i * _RATING + 1]
        return round(pos / (pos + neg) * 100) if pos + neg else None

    def category_rows(self, i):
        """The place's category ratings as (category, rankable, pos, neg, neutral, lb)."""
        at, out = bisect_left(self.category_place, i), []
        while at < len(self.category_place) and self.category_place[at] == i:
            _, code, pos, neg, neutral = self._categories[at * 5:at * 5 + 5]
            lb = self.category_lb[at]
            out.append((CATEGORIES[code & 7], bool(code & 8), pos, neg, neutral, None if lb != lb else lb))
            at += 1
        return out

    def category_percents(self, category):
        """{place: percent} on one category, for its board's pins."""
        out = {}
        for i, (cat, rankable, pos, neg) in self._category(category):
            if rankable and pos + neg:
                out[i] = round(pos / (pos + neg) * 100)
        return out

    def _category(self, category):
        want, c = CATEGORIES.index(category), self._categories
        for at, i in enumerate(self.category_place):
            code = c[at * 5 + 1]
            if code & 7 == want:
                yield i, (at, code & 8, c[at * 5 + 2], c[at * 5 + 3])

    def averages(self):
        """The mean percent positive of the rated places, overall and for each
        category that has any (queries.city_averages, routers/public.cities)."""
        if self._averages is not None:
            return self._averages
        shares = {"overall": [], **{c: [] for c in CATEGORIES}}
        for i, f in enumerate(self.flags):
            pos, neg = self.rating[i * _RATING], self.rating[i * _RATING + 1]
            if f & FLAGS["rankable"] and pos + neg:
                shares["overall"].append(pos / (pos + neg))
        for at in range(len(self.category_place)):
            _, code, pos, neg, _ = self._categories[at * 5:at * 5 + 5]
            if code & 8 and pos + neg:
                shares[CATEGORIES[code & 7]].append(pos / (pos + neg))
        self._averages = {name: round(math.fsum(v) / len(v) * 100, 1) for name, v in shares.items() if v}
        return self._averages

    # ----------------------------------------------------------- the counts
    def place_counts(self, i, window, now):
        """(current, previous) for one place."""
        a, b = self.starts[i], self.starts[i + 1]
        since, before = math.floor(now - window * DAY), math.floor(now - 2 * window * DAY)
        m = bisect_right(self.times, since, a, b)
        return b - m, m - bisect_right(self.times, before, a, m)

    def counts(self, window, now):
        """Counts for every place: some 20 ms for New York, so the caller
        keeps them a while (app/lists.py)."""
        n = len(self.keys)
        current, previous = array("i", bytes(4 * n)), array("i", bytes(4 * n))
        since, before = math.floor(now - window * DAY), math.floor(now - 2 * window * DAY)
        times, a = self.times, 0
        for i, b in enumerate(memoryview(self.starts)[1:]):
            if a != b:
                last = times[b - 1]
                if last > before:
                    if last <= since:
                        previous[i] = b - bisect_right(times, before, a, b)
                    else:
                        m = bisect_right(times, since, a, b)
                        current[i] = b - m
                        if m != a:
                            previous[i] = m - bisect_right(times, before, a, m)
                a = b
        return Counts(current, previous)

    def series(self, i, window, bucket, now):
        """(this window's mentions a bucket, the window before's), oldest
        first, as app/routers/ledger._build_items counts them back from now."""
        a, b, times = self.starts[i], self.starts[i + 1], self.times
        n = math.ceil(window / bucket)
        out = []
        for start in (now, now - window * DAY):
            row, end = [0] * n, start - window * DAY
            low = bisect_right(times, math.floor(end), a, b)
            # The bucket nearest `start` takes what is newer still: a mention
            # stamped a moment ahead of the clock.
            high = b
            for back in range(n):
                if high == low:
                    break
                edge = max(end, start - (back + 1) * bucket * DAY)
                cut = max(low, bisect_right(times, math.floor(edge), low, high))
                row[n - 1 - back] = high - cut
                high = cut
            out.append(row)
            b = low
        return out

    def under(self, which):
        """`times` and `starts` of only some of the mentions: `which` are their
        positions in `times`, in order."""
        times = array("i", [self.times[at] for at in which])
        starts, at = array("i", [0]), 0
        for end in memoryview(self.starts)[1:]:
            at = bisect_left(which, end, at)
            starts.append(at)
        return times, starts

    def only(self, some):
        """This city as if only `some` of its mentions had been made, which
        under() gave. What a topic narrows is what is counted
        (queries.TOPIC_WHERE), so everything above works on what this returns
        as it does on the whole. Apart from under(), so that who keeps a
        topic's mentions keeps two arrays and not the city with them."""
        one = copy.copy(self)
        one.times, one.starts = some
        return one

    # --------------------------------------------------------- the rankings
    def ledger_order(self, category, counts):
        """Every place of one ledger list of the whole city, best first:
        queries.LEDGER_CATEGORIES over an open, non-chain place on the board."""
        current, previous, flags = counts.current, counts.previous, self.flags
        listed = FLAGS["listed"]
        if category == "top":
            found = [(-c, i) for i, c in enumerate(current) if c and flags[i] & _OPEN == listed]
        elif category == "rising":
            # (current - previous) / sqrt(previous + 1), squared: a rise is
            # above zero, so the order is the same, and two equal rises come
            # out as equal numbers.
            found = [(-(c - previous[i]) ** 2 / (previous[i] + 1), -c, i) for i, c in enumerate(current)
                     if c >= 5 and c > previous[i] and flags[i] & _OPEN == listed]
        else:
            found, most = [], counts.median
            for i, c in enumerate(current):
                if 1 <= c <= most and self.mentions[i] >= 3 and flags[i] & _OPEN == listed:
                    liked = self.sentiment(i)
                    if liked is not None and liked >= 0.25:
                        found.append((-liked, -c, i))
        found.sort()
        return array("i", [f[-1] for f in found])

    def board_order(self, board):
        """Every place of one rating board of the whole city, best first
        (queries.RATING_BOARDS, CATEGORY_BOARD)."""
        order = self._boards.get(board)
        if order is not None:
            return order
        flags, lb, rating, listed = self.flags, self.lb, self.rating, FLAGS["listed"]
        found = []
        if board in CATEGORIES:
            for i, (at, rankable, pos, neg) in self._category(board):
                if rankable and flags[i] & _OPEN == listed:
                    found.append((-self.category_lb[at], -(pos + neg), i))
        else:
            gem = (BADGES.index("hidden_gem") + 1) << BADGE_SHIFT
            line = self.lines["share_line"]
            for i, f in enumerate(flags):
                if f & _OPEN != listed or not f & FLAGS["rated"] or lb[i] != lb[i]:
                    continue
                likes = rating[i * _RATING + _RECOMMENDERS]
                if board == "top":
                    found.append((-lb[i], -likes, i))
                elif board == "popular":
                    if f & FLAGS["rankable"] and line is not None and lb[i] >= line:
                        found.append((-likes, -lb[i], i))
                elif f & (3 << BADGE_SHIFT) == gem:
                    found.append((-lb[i], -likes, i))
        found.sort()
        order = self._boards[board] = array("i", [f[-1] for f in found])
        return order

    # ---------------------------------------------------------- the filters
    def kept(self, what, value):
        """The places one filter keeps, as a set, kept for the next list that
        asks: `what` is cuisine, borough, need, flaw, good or rated."""
        key = (what, value)
        found = self._kept.get(key)
        if found is None:
            found = frozenset(self._filter(what, value))
            if len(self._kept) >= 40:
                # Whichever; each is a few milliseconds to work out again.
                self._kept.pop(next(iter(self._kept)), None)
            self._kept[key] = found
        return found

    def _filter(self, what, value):
        if what == "cuisine":
            if value not in self.cuisines:
                return ()
            n = self.cuisines.index(value)
            return (i for i, c in enumerate(self.cuisine_of) if c == n)
        if what == "borough":
            there = {n for n, names in enumerate(self.areas) if value in names}
            return (i for i, a in enumerate(self.areas_of) if a in there)
        if what in ("need", "flaw"):
            scores = self.aspects[ASPECTS.index(value)::len(ASPECTS)]
            if what == "need":
                least = queries.LEDGER_NEEDS[value]
                return (i for i, v in enumerate(scores) if v >= least)      # a NaN is not
            listed = FLAGS["listed"]
            most = percentile([v for i, v in enumerate(scores) if v == v and self.mentions[i] >= 3
                               and self.flags[i] & _OPEN == listed], queries.LEDGER_FLAW_SHARE)
            return () if most is None else (i for i, v in enumerate(scores) if v <= most)
        bit = (FLAGS["rankable"] if what == "rated"
               else 1 << GOODS_SHIFT + list(GOODS).index(value))
        return (i for i, f in enumerate(self.flags) if f & bit)
