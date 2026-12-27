"""The ledger echoes every filter it ranked under, so the frontend can tell a
stale list from a current one (frontend/src/lib/fresh.ts)."""

import threading
import unittest
from datetime import timedelta
from unittest import mock

from apptest import NOW, AppCase, build_views

import subreddits
from app import geo, queries
from app.routers import ledger


class LedgerEcho(AppCase):
    def test_ledger_echoes_every_filter(self):
        r = self.client.get("/api/ledger?category=top&window=7&cuisine=Pizza&borough=Brooklyn"
                            "&need=value&need=value&flaw=food&topic=%20slice%20&algo=v2").json()
        self.assertEqual((r["category"], r["window_days"], r["algo"], r["topic"]),
                         ("top", 7, "v2", "slice"))
        self.assertEqual((r["cuisine"], r["borough"], r["needs"], r["flaws"]),
                         ("Pizza", "Brooklyn", ["value"], ["food"]))

    def test_no_filters_echo_as_empty(self):
        r = self.client.get("/api/ledger").json()
        self.assertEqual((r["cuisine"], r["borough"], r["needs"], r["flaws"], r["topic"]),
                         (None, None, [], [], None))

    def test_trending_is_refused_like_any_unknown_category(self):
        """Trending was removed; asking for it gets the answer a made-up
        category gets, and no category at all means the most mentioned."""
        gone = self.client.get("/api/ledger?category=trending")
        made_up = self.client.get("/api/ledger?category=nonsense")
        self.assertEqual((gone.status_code, made_up.status_code), (422, 422))
        self.assertEqual(self.client.get("/api/ledger").json()["category"], "top")

    def test_a_list_is_read_a_page_at_a_time(self):
        """Pages by offset never overlap and add up to the whole list, so the
        frontend can scroll to its last place."""
        whole = self.client.get("/api/ledger?category=top&window=7").json()
        keys = [i["entity_key"] for i in whole["items"]]
        self.assertEqual((whole["total"], whole["limit"], whole["offset"]), (len(keys), 50, 0))
        self.assertGreater(len(keys), 1)
        paged = []
        for offset in range(len(keys)):
            page = self.client.get(
                f"/api/ledger?category=top&window=7&limit=1&offset={offset}").json()
            self.assertEqual((page["total"], page["offset"]), (len(keys), offset))
            paged += [i["entity_key"] for i in page["items"]]
        self.assertEqual(paged, keys)
        past_end = self.client.get(f"/api/ledger?category=top&window=7&offset={len(keys)}").json()
        self.assertEqual((past_end["items"], past_end["total"]), ([], len(keys)))

    def test_the_pages_of_a_list_are_cut_from_one_ranking(self):
        """A first page is one limited query and keeps nothing; the first
        page past it ranks the whole list once, and a list with other
        filters is ranked on its own."""
        url = "/api/ledger?category=top&window=7&limit=1"
        with mock.patch.object(queries, "ledger_ranking", wraps=queries.ledger_ranking) as rank:
            first = self.client.get(url).json()
            self.assertEqual((rank.call_count, len(queries.LEDGER_CACHE)), (0, 0))
            second = self.client.get(url + "&offset=1").json()
            self.assertEqual((rank.call_count, len(queries.LEDGER_CACHE)), (1, 1))
            self.client.get(url + "&offset=2")
            # The first page again, now cut from the cached ranking.
            again = self.client.get(url).json()
            self.assertEqual(rank.call_count, 1)
            self.client.get("/api/ledger?category=top&window=14&limit=1&offset=1")
            self.client.get(url + "&offset=1&algo=v2")
            self.assertEqual(rank.call_count, 3)
        self.assertEqual(again, first)
        self.assertNotEqual(first["items"][0]["entity_key"], second["items"][0]["entity_key"])
        # A page cut from the cache is the page the limited query gives.
        queries.LEDGER_CACHE.clear()
        whole =self.client.get("/api/ledger?category=top&window=7").json()
        self.assertEqual(second["items"], whole["items"][1:2])
        self.assertEqual(second["total"], whole["total"])

    def test_the_map_is_given_the_lists_places_in_the_lists_order(self):
        """A pin is a place of the list, numbered as the list numbers it and
        named as its row is; a place with no coordinates keeps its number
        and gets no pin, and the pins stop where the pool does."""
        url = "category=top&window=7"
        items = self.client.get(f"/api/ledger?{url}").json()["items"]
        self.assertGreater(len(items), 2)
        lost = items[1]["entity_key"]
        known = {i["entity_key"]: [[40.7 + n / 100, -74.0, "1 A ST", "Manhattan"], [1.0, 2.0, "", ""]]
                 for n, i in enumerate(items) if i["entity_key"] != lost}
        with mock.patch.dict(geo._LOCATIONS, {subreddits.HOME: known}):
            got = self.client.get(f"/api/ledger/pins?{url}")
            # [position, key, name, lat, lng, percent, cuisine]. apptest's
            # seed has too few voices for any percent and no city list to
            # give a cuisine; tests/test_app_rating.py checks both filled in.
            self.assertEqual(got.json(), [[n + 1, i["entity_key"], i["name"], 40.7 + n / 100, -74.0, None, None]
                                          for n, i in enumerate(items) if i["entity_key"] != lost])
            # Cached no longer than the rows they are numbered against, which say nothing.
            rows = self.client.get(f"/api/ledger?{url}")
            self.assertEqual(got.headers.get("cache-control"), rows.headers.get("cache-control"))
            self.assertEqual(got.headers.get("cache-control"), "no-cache")   # kept, and asked about each time
            with mock.patch.object(ledger, "PIN_POOL", 1):
                self.assertEqual([p[1] for p in self.client.get(f"/api/ledger/pins?{url}").json()],
                                 [items[0]["entity_key"]])
            # Filtered as the list is, and refused as the list is.
            self.assertEqual(self.client.get(f"/api/ledger/pins?{url}&cuisine=Nothing").json(), [])
        self.assertEqual(self.client.get("/api/ledger/pins?window=8").status_code, 422)
        self.assertEqual(self.client.get("/api/ledger/pins?need=value&flaw=value").status_code, 422)

    def test_the_pins_and_the_pages_are_cut_from_one_ranking(self):
        """The map asks for its pins beside the list's first page; a reader
        who then scrolls does not have the list ranked again."""
        url = "category=top&window=7"
        with mock.patch.object(queries, "ledger_ranking", wraps=queries.ledger_ranking) as rank:
            self.client.get(f"/api/ledger/pins?{url}")
            self.client.get(f"/api/ledger?{url}&limit=1&offset=1")
            self.client.get(f"/api/ledger/pins?{url}")
            self.assertEqual(rank.call_count, 1)


class Rising(AppCase):
    """category=rising: talked about more than the window before, by how
    unusual the rise is."""

    # place -> (mentions in the last 30 days, in the 30 before)
    COUNTS = {"steady": (6, 6), "few": (4, 0), "fresh": (5, 1), "loud": (12, 6), "falling": (5, 9)}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        n = 100
        with cls.conn.cursor() as cur:
            for key, counts in cls.COUNTS.items():
                for days, count in zip((10, 40), counts):
                    for _ in range(count):
                        n += 1
                        cur.execute("""insert into comments (id, thread_id, parent_id, author, body, permalink,
                                                             created_utc, score, score_settled)
                                       values (%s, 't3_a', 't3_a', %s, 'x', '/r/x/', %s, 1, true)""",
                                    (f"t1_r{n}", f"r{n}", NOW - timedelta(days=days, minutes=n)))
                        cur.execute("""insert into mentions (comment_id, restaurant_raw, entity_key,
                                                             model_version, prompt_hash)
                                       values (%s, %s, %s, 'm', 'p')""", (f"t1_r{n}", key, key))
        cls.conn.commit()
        build_views(cls.conn)

    def test_the_most_unusual_rise_is_first(self):
        # fresh: 4 / sqrt(2) = 2.8. loud: 6 / sqrt(7) = 2.3, though it rose by more.
        for algo in ("v1", "v2"):
            got = self.client.get(f"/api/ledger?category=rising&window=30&algo={algo}").json()
            self.assertEqual([(i["entity_key"], i["current"], i["previous"]) for i in got["items"]],
                             [("fresh", 5, 1), ("loud", 12, 6)])
            self.assertEqual((got["category"], got["total"]), ("rising", 2))

    def test_its_pages_and_its_pins_are_the_same_list(self):
        url = "category=rising&window=30"
        second = self.client.get(f"/api/ledger?{url}&limit=1&offset=1").json()
        self.assertEqual([i["entity_key"] for i in second["items"]], ["loud"])
        everywhere = {subreddits.HOME: {k: [[40.7, -74.0, "", ""]] for k in self.COUNTS}}
        with mock.patch.object(geo, "_LOCATIONS", everywhere):
            pins = self.client.get(f"/api/ledger/pins?{url}").json()
        self.assertEqual([p[:2] for p in pins], [[1, "fresh"], [2, "loud"]])


INSIDE = (-74.1, 40.6, -73.9, 40.8)
BBOX = "bbox=" + ",".join(map(str, INSIDE))


def pinned(keys_in, keys_out):
    """A coordinates lookup with keys_in pinned inside INSIDE and keys_out
    pinned well outside it; anything else has no coordinates."""
    return {subreddits.HOME: {**{k: [[40.7, -74.0, "", ""]] for k in keys_in},
                              **{k: [[41.5, -73.0, "", ""]] for k in keys_out}}}


class LedgerArea(AppCase):
    """?bbox= keeps the places pinned in the map's visible area, picked out of
    the whole city's ranking: same order, same numbers, total the area's."""

    def whole(self, qs="category=top&window=7"):
        return self.client.get(f"/api/ledger?{qs}").json()

    def test_an_area_keeps_its_places_in_the_citys_order(self):
        whole = self.whole()
        keys = [i["entity_key"] for i in whole["items"]]
        self.assertGreaterEqual(len(keys), 3)
        inside, outside = keys[::2], keys[1:-1:2]   # the last odd one has no coordinates
        with mock.patch.object(geo, "_LOCATIONS", pinned(inside, outside)):
            area = self.client.get(f"/api/ledger?category=top&window=7&{BBOX}").json()
        self.assertEqual([i["entity_key"] for i in area["items"]], inside)
        self.assertEqual(area["total"], len(inside))
        self.assertEqual(area["bbox"], list(INSIDE))
        self.assertIsNone(whole["bbox"])
        # The rows are the city list's rows, not a re-ranking of the area.
        by_key = {i["entity_key"]: i for i in whole["items"]}
        for item in area["items"]:
            self.assertEqual({k: v for k, v in item.items() if k not in ("location", "location_count")},
                             {k: v for k, v in by_key[item["entity_key"]].items()
                              if k not in ("location", "location_count")})

    def test_an_area_is_read_a_page_at_a_time_from_one_ranking(self):
        keys = [i["entity_key"] for i in self.whole()["items"]]
        inside = keys[::2]
        queries.LEDGER_CACHE.clear()
        with mock.patch.object(geo, "_LOCATIONS", pinned(inside, [])), \
                mock.patch.object(queries, "ledger_ranking", wraps=queries.ledger_ranking) as rank:
            paged = []
            for offset in range(len(inside) + 1):
                page = self.client.get(
                    f"/api/ledger?category=top&window=7&limit=1&offset={offset}&{BBOX}").json()
                self.assertEqual(page["total"], len(inside))
                paged += [i["entity_key"] for i in page["items"]]
            # Another area of the same list is cut from the same ranking.
            self.client.get("/api/ledger?category=top&window=7&bbox=-80,30,-70,45")
        self.assertEqual(paged, inside)
        self.assertEqual(rank.call_count, 1)

    def test_an_area_with_nothing_in_it_is_an_empty_list(self):
        with mock.patch.object(geo, "_LOCATIONS", {}):
            r = self.client.get(f"/api/ledger?category=top&window=7&{BBOX}").json()
        self.assertEqual((r["items"], r["total"]), ([], 0))

    def test_a_bad_box_is_refused(self):
        for bbox in ("1,2,3", "nan,40,-73,41", "-74,41,-73,40", "170,40,-170,41", "x" * 121):
            with self.subTest(bbox=bbox):
                self.assertEqual(self.client.get(f"/api/ledger?bbox={bbox}").status_code, 422)
                self.assertEqual(self.client.get(f"/api/boards?bbox={bbox}").status_code, 422)
                self.assertEqual(self.client.get(f"/api/ledger/pins?bbox={bbox}").status_code, 422)
                self.assertEqual(self.client.get(f"/api/boards/pins?bbox={bbox}").status_code, 422)

    def test_an_areas_pins_are_its_rows_numbered_as_its_rows_are(self):
        """The map's pins inside an area are the area's places, numbered
        within it as the area's rows are, not by their place in the city."""
        keys = [i["entity_key"] for i in self.whole()["items"]]
        inside, outside = keys[1::2], keys[0::2]   # the city's first place is outside
        with mock.patch.object(geo, "_LOCATIONS", pinned(inside, outside)):
            rows = self.client.get(f"/api/ledger?category=top&window=7&{BBOX}").json()["items"]
            pins = self.client.get(f"/api/ledger/pins?category=top&window=7&{BBOX}").json()
            city = self.client.get("/api/ledger/pins?category=top&window=7").json()
        self.assertEqual([p[1] for p in pins], [r["entity_key"] for r in rows])
        self.assertEqual([p[0] for p in pins], list(range(1, len(rows) + 1)))
        self.assertEqual([p[1:3] for p in pins], [[r["entity_key"], r["name"]] for r in rows])
        # The whole city's pins still count over the whole city.
        self.assertEqual([p[0] for p in city if p[1] == inside[0]], [2])

    def test_an_areas_pins_and_pages_are_cut_from_one_ranking_however_it_pans(self):
        url = "/api/ledger?category=top&window=7"
        keys = [i["entity_key"] for i in self.whole()["items"]]
        queries.LEDGER_CACHE.clear()
        with mock.patch.object(geo, "_LOCATIONS", pinned(keys, [])), \
                mock.patch.object(queries, "ledger_ranking", wraps=queries.ledger_ranking) as rank:
            for box in (BBOX, "bbox=-74.05,40.65,-73.95,40.75", "bbox=-80,30,-70,45"):
                self.client.get(f"{url}&{box}")
                self.client.get(f"/api/ledger/pins?category=top&window=7&{box}")
        self.assertEqual(rank.call_count, 1)


class LedgerAreaPaging(unittest.TestCase):
    """ledger_page's area path without a database: the ranking and the rows
    are stand-ins, so this runs where the database tests skip."""

    RANKED = tuple((k, 10 - n, 0, None) for n, k in enumerate("abcdef"))

    def page(self, within, limit=50, offset=0, gone=()):
        queries.LEDGER_CACHE.clear()

        def rows(conn, sub, chunk, algo, fetch_all):
            return [{"entity_key": r[0]} for r in chunk if r[0] not in gone]
        with mock.patch.object(queries, "facets_version", return_value=1), \
                mock.patch.object(queries, "ledger_ranking", return_value=self.RANKED), \
                mock.patch.object(queries, "ledger_first_page") as first, \
                mock.patch.object(queries, "_ledger_rows", side_effect=rows):
            out, total = queries.ledger_page(None, subreddits.HOME, "top", 7, None, None, [], [],
                                             limit, None, None, offset=offset, within=within)
        self.assertFalse(first.called, "an area's first page is cut from the ranking")
        return [r["entity_key"] for r in out], total

    def test_the_area_keeps_the_rankings_order(self):
        self.assertEqual(self.page(frozenset("fbd")), (["b", "d", "f"], 3))

    def test_pages_and_totals_are_the_areas(self):
        self.assertEqual(self.page(frozenset("bdf"), limit=2), (["b", "d"], 3))
        self.assertEqual(self.page(frozenset("bdf"), limit=2, offset=2), (["f"], 3))
        self.assertEqual(self.page(frozenset("bdf"), limit=2, offset=3), ([], 3))

    def test_a_place_gone_from_the_board_is_topped_up_from_the_area(self):
        self.assertEqual(self.page(frozenset("bdf"), limit=2, gone={"d"}), (["b", "f"], 3))

    def test_an_empty_area(self):
        self.assertEqual(self.page(frozenset()), ([], 0))

    def test_an_area_ranks_the_list_itself_rather_than_fail_behind_a_slow_one(self):
        """A plain first page never waits on the cache; an area's must cut
        from a whole ranking, so one stuck behind another request's ranking
        of the same list ranks it itself instead of answering 503. A deeper
        page of the whole city still times out as it always has."""
        cache = queries.RankCache(60, 4, 0.05, timeout_error=lambda: queries.QueryCanceled("busy"))
        key = (1, subreddits.HOME, "top", 7, None, None, (), (), "v1", None)
        started, release = threading.Event(), threading.Event()

        def slow():
            started.set()
            release.wait(5)
            return self.RANKED

        def rows(conn, sub, chunk, algo, fetch_all):
            return [{"entity_key": r[0]} for r in chunk]
        with mock.patch.object(queries, "LEDGER_CACHE", cache), \
                mock.patch.object(queries, "facets_version", return_value=1), \
                mock.patch.object(queries, "ledger_ranking", return_value=self.RANKED), \
                mock.patch.object(queries, "_ledger_rows", side_effect=rows):
            leader = threading.Thread(target=lambda: cache.get(key, slow))
            leader.start()
            started.wait(5)
            try:
                out, total = queries.ledger_page(None, subreddits.HOME, "top", 7, None, None, [], [],
                                                 50, None, None, within=frozenset("bd"))
                self.assertEqual(([r["entity_key"] for r in out], total), (["b", "d"], 2))
                with self.assertRaises(queries.QueryCanceled):
                    queries.ledger_page(None, subreddits.HOME, "top", 7, None, None, [], [],
                                        50, None, None, offset=50)
            finally:
                release.set()
                leader.join(5)


class BoardAreaStatement(unittest.TestCase):
    """board_items' area path without a database: the board's order is read
    by key, the area's keys kept, and the page asked for by its keys as a
    bound parameter, never spliced into the SQL."""

    ORDER = ["a", "b", "c", "d", "e"]

    def setUp(self):
        queries.BOARD_ORDER.clear()
        self.addCleanup(queries.BOARD_ORDER.clear)

    def run_board(self, within, limit=50, offset=0, version=1, board="top", window=30, cuisine=None,
                  needs=()):
        calls = []

        def fetch_all(conn, sql, params):
            calls.append((sql, dict(params)))
            if "keys" not in params:
                return [{"entity_key": k} for k in self.ORDER]
            return [{"entity_key": k} for k in params["keys"]]

        def fetch_value(conn, sql, params=(), default=None):
            self.assertIn("mention_weights", sql, "only the version is read, never a count")
            return version
        rows, total = queries.board_items(None, subreddits.HOME, board, window, cuisine, None, limit, offset,
                                          fetch_all, fetch_value, within=within, needs=needs)
        return [r["entity_key"] for r in rows], total, calls

    @staticmethod
    def order_reads(calls):
        return sum("keys" not in params for _, params in calls)

    def test_the_page_is_the_areas_slice_of_the_boards_order(self):
        keys, total, calls = self.run_board(frozenset("eca"), limit=2)
        self.assertEqual((keys, total), (["a", "c"], 3))
        sql, params = calls[-1]
        self.assertEqual((params["keys"], params["offset"]), (["a", "c"], 0))
        self.assertIn("any(%(keys)s)", sql)
        self.assertNotIn("'a'", sql)
        keys, total, _ = self.run_board(frozenset("eca"), limit=2, offset=2)
        self.assertEqual((keys, total), (["e"], 3))

    def test_a_page_past_the_area_asks_for_no_rows(self):
        keys, total, calls = self.run_board(frozenset("ab"), offset=5)
        self.assertEqual((keys, total, len(calls)), ([], 2, 1))

    def test_the_boards_order_is_read_once_for_every_pan_and_page(self):
        _, _, first = self.run_board(frozenset("ab"))
        _, _, panned = self.run_board(frozenset("cd"))
        _, _, paged = self.run_board(frozenset("abcde"), limit=2, offset=2)
        # The window only sets the counts beside each row, not the order.
        _, _, other_window = self.run_board(frozenset("ab"), window=7)
        self.assertEqual([self.order_reads(c) for c in (first, panned, paged, other_window)], [1, 0, 0, 0])

    def test_an_areas_pins_are_cut_from_the_same_order_as_its_pages(self):
        """A pan asks for the area's page and its pins; the board's order is
        read for neither more than once, and the pins are numbered within
        the area, in the board's order."""
        self.run_board(frozenset("bd"))
        calls = []

        def fetch_all(conn, sql, params):
            calls.append(sql)
            if "keys" not in params:
                return [{"entity_key": k} for k in self.ORDER]
            return [{"entity_key": k, "official_name": k.upper()} for k in params["keys"]]
        top = queries.board_top(None, subreddits.HOME, "top", None, None, 3000, fetch_all,
                                lambda *a, **k: 1, within=frozenset("eb"))
        self.assertEqual([(n, r["entity_key"]) for n, r in top], [(1, "b"), (2, "e")])
        self.assertEqual(len(calls), 1, "only the names are read: the order is the page's")

    def test_what_changes_the_order_reads_it_afresh(self):
        self.run_board(frozenset("ab"))
        for change in ({"board": "gems"}, {"cuisine": "Pizza"}, {"version": 2}, {"needs": ["value"]}):
            with self.subTest(**change):
                _, _, calls = self.run_board(frozenset("ab"), **change)
                self.assertEqual(self.order_reads(calls), 1)

    def test_a_reader_who_waits_too_long_for_anothers_read_reads_it_too(self):
        cache = queries.RankCache(60, 4, 0.05)
        started, release = threading.Event(), threading.Event()

        def slow():
            started.set()
            release.wait(5)
            return ("a",)
        leader = threading.Thread(target=lambda: cache.get("k", slow))
        leader.start()
        started.wait(5)
        self.assertEqual(cache.get("k", slow, on_timeout=lambda: ("own",)), ("own",))
        release.set()
        leader.join(5)
        self.assertEqual(cache.peek("k"), ("a",), "the fallback's answer is not cached")
