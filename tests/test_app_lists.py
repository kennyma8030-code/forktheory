"""The lists from memory (serving_lists.sql, app/lists.py, app/pack.py,
app/ready.py): the same answers as from the scoring views, and answers still
when the packs or the database are not there.

The answers kept ready are tested on their own and run anywhere; the rest
needs TEST_DATABASE_URL (tests/pgtest.py)."""

import gzip
import io
import json
import random
import socket
import struct
import sys
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from array import array
from contextlib import redirect_stderr
from unittest import mock

import psycopg2

import apptest
import test_app_rating
from apptest import AppCase

import refresh
import serving
import subreddits
from app import db as appdb
from app import geo, lists, main, narrow, pack, pagecache, queries, ready
from app.ready import Answer, Answers

HOME = subreddits.HOME
WINDOWS = (7, 30, 365)
BOARDS = ("top", "popular", "gems", "taste", "value", "service", "atmosphere", "wait")
WHERE = {HOME: {"alpha": [[40.72, -73.99, "1 A ST", "Manhattan"], [40.75, -73.98, "", ""]],
                "beta": [[40.68, -73.95, "", ""]]}}


def build(conn):
    serving.apply(conn, verbose=False)
    if serving.rebuild(conn, only=["lists"], verbose=False):
        raise AssertionError("the packs were not made")


class MemoryCase(AppCase):
    """The rating tests' places, which have voices, badges and categories, and
    a little of everything the lists are kept to."""

    @classmethod
    def setUpClass(cls):
        with mock.patch.object(apptest, "seed", test_app_rating.seed):
            super().setUpClass()
        cur = cls.conn.cursor()
        cur.execute("""insert into restaurants (name, name_key, cuisine, boroughs)
                       values ('ALPHA''S BAR', 'alpha', 'Pizza', '{Manhattan,Queens}')""")
        for key, field, value in (("alpha", "price_tier", "$$"), ("beta", "hours", json.dumps(
                {d: ["00:00-24:00"] for d in narrow.DAYS}))):
            cur.execute("""insert into restaurant_details (subreddit, entity_key, field, value, source_url, confidence, checked_at)
                           values (%s, %s, %s, %s, 'https://a.example/', 'high', now())""", (HOME, key, field, value))
        cur.execute("""update mentions set tags = '["date night"]', neighborhood_hint = 'SoHo', dishes = '["Clam Pie", "50% off"]'
                       where id in (select mention_id from rating_mentions where entity_key = 'beta')""")
        # The first build has read these mentions, and one is read only once,
        # for the lists and for the places' pages (serving_places.sql).
        cur.execute("delete from list_places; delete from place_pages")
        cls.more(cur)
        # Reddit's times are whole seconds, and a pack holds them so.
        cur.execute("update comments set created_utc = date_trunc('second', created_utc)")
        cls.conn.commit()
        with mock.patch("builtins.print"):
            refresh.refresh_views(cls.conn, verbose=False)
        cls.conn.commit()

    @classmethod
    def more(cls, cur):
        """What a class seeds besides."""

    def setUp(self):
        queries.forget_rating_ready()
        where = mock.patch.dict(geo._LOCATIONS, WHERE)
        where.start()
        self.addCleanup(where.stop)
        # The views count to this second, so for these the clock steps by the second.
        step = mock.patch.object(ready, "STEP", 1)
        step.start()
        self.addCleanup(step.stop)
        lists.STORE.forget()
        self.addCleanup(lists.STORE.forget)

    def load(self):
        lists.STORE.check()
        self.assertIsNone(lists.STORE.error)

    def old_and_new(self, url):
        """`url` answered by the views and from memory."""
        lists.STORE.forget()
        queries.LEDGER_CACHE.clear()
        with mock.patch.object(lists, "_answer", side_effect=AssertionError("from memory")), \
                mock.patch.object(lists.STORE, "feeds", {}):
            old = self.client.get(url)
        self.load()
        with mock.patch.object(queries, "ledger_page", side_effect=AssertionError("from the views")), \
                mock.patch.object(queries, "board_items", side_effect=AssertionError("from the views")), \
                mock.patch.object(queries, "ledger_one", side_effect=AssertionError("from the views")):
            new = self.client.get(url)
        return old, new

    def assertSame(self, url):
        old, new = self.old_and_new(url)
        self.assertEqual((old.status_code, old.json()), (new.status_code, new.json()), url)
        return new


class Same(MemoryCase):
    def test_every_list_is_what_the_views_say(self):
        urls = [f"/api/ledger{pins}?category={c}&window={w}" for pins in ("", "/pins")
                for c in ("top", "rising", "gems") for w in WINDOWS]
        urls += [f"/api/boards{pins}?board={b}{w}" for b in BOARDS for pins, w in (("", "&window=30"), ("", "&rated=true"), ("/pins", ""))]
        urls += [f"/api/ledger/entity?key={k}&window={w}" for k in ("alpha", "beta") for w in WINDOWS]
        urls += ["/api/names", "/api/names?min_mentions=5", "/api/facets?places=true", "/api/neighborhoods", "/api/cities"]
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.assertSame(url).status_code, 200)

    def test_the_seed_puts_something_on_them(self):
        # Two empty lists are equal too.
        for url in ("/api/ledger?window=365", "/api/boards?board=top", "/api/boards?board=taste"):
            self.assertTrue(self.assertSame(url).json()["items"], url)
        item = self.assertSame("/api/ledger/entity?key=alpha").json()
        self.assertEqual((item["name"], item["cuisine"], item["borough"], item["price_tier"]),
                         ("Alpha's Bar", "Pizza", "Manhattan", "$$"))
        self.assertTrue(item["rating"]["categories"])

    def test_every_filter_and_page(self):
        some = 0
        for f in ("cuisine=Pizza", "cuisine=None", "borough=Queens", "borough=Bronx", "price=%24%24", "price=%24", "open_now=true",
                  "good=date", "good=drinks", "good=date&good=date", "need=food", "need=wait", "hood=SoHo", "hood=%20",
                  "bbox=-74,40.7,-73.985,40.73", "bbox=-1,-1,1,1", "limit=1", "limit=1&offset=1", "offset=9",
                  "cuisine=Pizza&price=%24%24&need=food"):
            for url in ("/api/ledger?window=365&", "/api/ledger/pins?window=365&", "/api/boards?", "/api/boards/pins?"):
                if "pins" in url and ("limit" in f or "offset" in f):
                    continue
                with self.subTest(url=url + f):
                    got = self.assertSame(url + f).json()
                    some += bool(got if isinstance(got, list) else got["items"])
        with self.subTest("flaw"):
            self.assertSame("/api/ledger?window=365&flaw=wait")
        self.assertGreater(some, 20)

    def test_a_topic(self):
        for topic, some in (("pizza", True), ("CLAM", True), ("50%25", True), ("nothing%20said", False), ("_", False), ("%20", True)):
            for url in ("/api/ledger?window=365", "/api/ledger?category=rising&window=30", "/api/ledger/pins?window=365",
                        "/api/ledger/entity?key=beta", "/api/ledger/entity?key=alpha"):
                with self.subTest(url=url, topic=topic):
                    got = self.assertSame(f"{url}&topic={topic}").json()
                    if url == "/api/ledger?window=365":
                        self.assertEqual(bool(got["items"]), some)

    def test_what_is_refused_is_refused_alike(self):
        for url, status in (("/api/ledger?window=31", 422), ("/api/ledger?need=food&flaw=food", 422), ("/api/boards?bbox=1,2", 422),
                            ("/api/ledger/entity?key=nobody", 404), ("/api/boards?subreddit=nowhere", 422)):
            with self.subTest(url=url):
                self.assertEqual(self.assertSame(url).status_code, status)

    def test_the_first_page_of_the_feed(self):
        url = "/api/feed?limit=30&places_only=true"
        old = self.client.get(url).json()
        self.assertTrue(old["items"])
        self.load()
        lists.STORE.check_feeds()
        with mock.patch.object(queries, "feed_items", side_effect=AssertionError("asked")):
            self.assertEqual(self.client.get(url).json(), old)
        before = old["items"][0]["cursor"].replace("+", "%2B")
        page = self.client.get(f"{url}&before={before}").json()
        self.assertEqual(page["items"][:29], old["items"][1:])
        self.assertEqual(self.client.get(f"{url}&before=yesterday").status_code, 422)


class Without(MemoryCase):
    """What the site does when something it leans on is not there."""

    URLS = ("/api/ledger?window=365", "/api/ledger/pins?window=365", "/api/boards", "/api/boards/pins", "/api/names",
            "/api/facets?places=true", "/api/neighborhoods", "/api/cities", "/api/ledger/entity?key=alpha", "/healthz",
            "/api/ledger?window=365&topic=pizza")

    def answers(self):
        got = {u: self.client.get(u) for u in self.URLS}
        self.assertEqual({r.status_code for r in got.values()}, {200})
        return {u: r.json() for u, r in got.items()}

    def rebuilt(self):
        self.addCleanup(build, self.conn)

    def test_the_tables_are_not_there_yet(self):
        self.load()
        want = self.answers()
        self.rebuilt()
        self.q("drop table list_packs, topic_packs, list_places")
        self.q("delete from serving_files where area = 'lists'")
        lists.STORE.forget()
        self.load()
        self.assertIsNone(lists.STORE.city(HOME))
        self.assertEqual(self.answers(), want)

    def test_a_pack_of_another_format_or_a_broken_one_is_left_alone(self):
        for change in ("format = format + 1", "times = '\\x00'::bytea", "keys_json = '['"):
            with self.subTest(change):
                build(self.conn)
                self.q(f"update list_packs set {change}")
                lists.STORE.forget()
                with self.assertLogs("uvicorn.error") if "format" not in change else mock.MagicMock():
                    self.load()
                self.assertIsNone(lists.STORE.city(HOME))
                self.assertTrue(self.answers())
                if "format" not in change:
                    health = self.client.get("/healthz").json() if lists.STORE.cities else None
                    self.assertIsNone(health)       # nothing is held: the route asks the database itself
        self.rebuilt()

    def test_a_pack_that_cannot_be_read_is_left_alone_for_a_while(self):
        self.rebuilt()
        self.q("update list_packs set times = '\\x00'::bytea")
        clock = mock.patch.object(lists.time, "monotonic", side_effect=lambda: self.now)
        self.now = 1000.0
        with clock, mock.patch.object(pack, "City", side_effect=pack.City) as read:
            tries = []
            with self.assertLogs("uvicorn.error", "WARNING") as said:
                for self.now in (1000, 1005, 1000 + lists.BAD_AGAIN - 1, 1000 + lists.BAD_AGAIN, 1000 + 2 * lists.BAD_AGAIN,
                                 1000 + 3 * lists.BAD_AGAIN):
                    lists.STORE._slow_at = self.now
                    lists.STORE.offsets = {"x": 0}
                    lists.STORE.check()
                    tries.append(read.call_count)
            self.assertEqual(tries, [1, 1, 1, 2, 2, 3])
            self.assertEqual(len(said.output), 1)
            build(self.conn)                    # a new one is read at once
            lists.STORE.check()
            self.assertIsNotNone(lists.STORE.city(HOME))

    def test_scores_that_moved_on_without_the_pack(self):
        self.addCleanup(self.q, "update scoring_clock set as_of = (select scored_at from serving_cities where area = 'lists')")
        self.q("update scoring_clock set as_of = as_of + interval '1 second'")
        self.load()
        self.assertIsNotNone(lists.STORE.city(HOME))     # a refresh under way
        self.assertEqual(self.client.get("/healthz").json()["status"], "ok")
        # No mention is newer than the pack, as on a day when none arrive.
        self.q("update scoring_clock set as_of = now() - interval '4 hours'")
        lists.STORE._slow_at = None
        with self.assertLogs("uvicorn.error"):
            self.load()
        self.assertIsNone(lists.STORE.city(HOME))        # nobody is making packs
        self.assertTrue(self.answers())
        health = self.client.get("/healthz").json()
        self.assertEqual((health["status"], health["database"]), ("degraded", True))
        self.assertIn(f"r/{HOME} is 4 hours behind", health["detail"])
        self.q("update serving_cities set scored_at = (select as_of from scoring_clock) where area = 'lists'")
        lists.STORE._slow_at = None
        with self.assertLogs("uvicorn.error"):
            self.load()
        self.assertIsNotNone(lists.STORE.city(HOME))     # old scores, and the pack is of them
        self.assertEqual(self.client.get("/healthz").json()["status"], "ok")

    def test_one_city_behind_or_missing_is_named_and_leaves_the_others(self):
        self.load()
        with mock.patch.object(lists.STORE, "late", frozenset({"austinfood"})), \
                mock.patch.object(lists.STORE, "behind", {"austinfood": "r/austinfood is old"}), \
                mock.patch.object(lists.STORE, "cities", {**lists.STORE.cities, "austinfood": lists.STORE.cities[HOME]}), \
                mock.patch.object(lists.STORE, "boards", {HOME, "austinfood"}):
            self.assertIsNone(lists.STORE.city("austinfood"))
            self.assertIsNotNone(lists.STORE.city(HOME))
            self.assertIsNone(lists.cities())
            self.assertIn("r/austinfood is old", lists.health().detail)
        self.assertIsNotNone(lists.cities())
        with mock.patch.object(lists.STORE, "boards", {HOME, "chicagofood"}):
            self.assertIsNone(lists.cities())            # or Chicago would be gone from the site
            self.assertEqual(lists.health().status, "degraded")
            self.assertIn("r/chicagofood", lists.health().detail)

    def test_a_small_table_that_cannot_be_read_holds_up_nothing(self):
        with mock.patch.object(lists.hoods, "read", side_effect=psycopg2.errors.UndefinedColumn("no such")):
            with self.assertLogs("uvicorn.error", "WARNING") as said:
                self.load()
                self.load()
            self.assertEqual(len(said.output), 1)
            self.assertIsNotNone(lists.STORE.city(HOME))
            self.assertIn("small tables", self.client.get("/healthz").json()["detail"])
        self.load()
        self.assertEqual(self.client.get("/healthz").json()["status"], "ok")

    def test_open_now_in_a_boot_that_has_not_seen_the_scores_yet(self):
        with mock.patch.object(lists.Store, "_see_scores", side_effect=psycopg2.errors.QueryCanceled("locked")):
            with self.assertLogs("uvicorn.error"):
                self.load()
        self.assertIsNotNone(lists.STORE.city(HOME))
        self.assertEqual(self.client.get("/api/boards?open_now=true").status_code, 200)
        self.assertEqual(self.client.get("/api/cities").status_code, 200)

    def test_a_database_that_hangs(self):
        """Accepts the connection, or has it already, and then says nothing."""
        self.load()
        self.assertEqual(lists.health().status, "ok")
        own = appdb.OwnConnection(patience=0.5)
        with mock.patch.object(lists, "KEEPER", own):
            real = lists.fetch_value
            with mock.patch.object(lists, "fetch_value",
                                   side_effect=lambda conn, *a, **k: real(conn, "select pg_sleep(30)")):
                began = time.monotonic()
                with self.assertLogs("uvicorn.error"):
                    lists.STORE.check()
            if sys.platform != "win32":     # which wakes a read only when the server speaks
                self.assertLess(time.monotonic() - began, 5)
            self.assertEqual((lists.health().status, lists.health().database), ("degraded", False))
            lists.STORE.check()                         # on a new connection
            self.assertEqual(lists.health().status, "ok")
            own.close()
            with socket.create_server(("127.0.0.1", 0)) as deaf:
                url = f"postgresql://postgres@127.0.0.1:{deaf.getsockname()[1]}/x?sslmode=disable"
                with mock.patch.object(appdb.pipeline_db, "DATABASE_URL", url), self.assertLogs("uvicorn.error"):
                    lists.STORE.check()
            self.assertFalse(lists.health().database)
            lists.STORE.check()
            own.close()
        # And one whose look has not come back yet.
        with mock.patch.object(lists.STORE, "seen_at", time.monotonic() - lists.SILENT - 1):
            self.assertEqual((lists.health().status, lists.health().database), ("degraded", False))

    def test_the_database_is_gone(self):
        self.load()
        lists.STORE.check_feeds()
        urls = [u for u in self.URLS if "topic" not in u and u != "/healthz"] + ["/api/feed?limit=30&places_only=true"]
        want = {u: self.client.get(u).json() for u in urls}
        self.client.get("/api/ledger?window=365&topic=pizza")
        ready.ANSWERS.forget()
        with mock.patch.object(lists, "KEEPER", side_effect=psycopg2.OperationalError("gone")), \
                mock.patch.object(lists, "connection", side_effect=psycopg2.OperationalError("gone")):
            lists.STORE.check()
            lists.STORE.check_feeds()
            self.assertIn("gone", lists.STORE.error)
            for u in urls:
                with self.subTest(u):
                    self.assertEqual(self.client.get(u).json(), want[u])
            # A topic asked for before is remembered too.
            self.assertEqual(self.client.get("/api/ledger?window=365&topic=pizza").status_code, 200)
            health = self.client.get("/healthz")
            self.assertEqual((health.status_code, health.json()["status"], health.json()["database"]), (200, "degraded", False))
        self.load()
        self.assertEqual(self.client.get("/healthz").json()["status"], "ok")

    def test_a_build_that_fails_keeps_the_last_packs(self):
        before = self.q("select subreddit, built_at from list_packs")
        self.addCleanup(self.q, "alter table topic_packs drop constraint if exists full_disk")
        self.q("alter table topic_packs add constraint full_disk check (built_at < now() - interval '1 year') not valid")
        with redirect_stderr(io.StringIO()) as said:
            self.assertEqual(serving.rebuild(self.conn, only=["lists"], verbose=False), ["lists"])
        self.assertIn("ERROR", said.getvalue())
        self.assertEqual(self.q("select subreddit, built_at from list_packs"), before)

    def test_a_refresh_is_on_the_lists_at_the_next_look(self):
        self.load()
        url = "/api/ledger/entity?key=alpha&window=365"
        self.assertEqual(self.client.get("/api/ledger?window=365").json()["items"][0]["cuisine"] is None, False)
        self.addCleanup(refresh.refresh_views, self.conn, verbose=False)
        self.addCleanup(self.q, "update restaurants set cuisine = 'Pizza' where name_key = 'alpha'")
        self.q("update restaurants set cuisine = 'Thai' where name_key = 'alpha'")
        self.assertEqual(self.client.get(url).json()["cuisine"], "Pizza")
        refresh.refresh_views(self.conn, verbose=False)
        lists.STORE.check()
        self.assertEqual(self.client.get(url).json()["cuisine"], "Thai")

    def test_a_mention_is_read_once(self):
        def read():
            return self.q("select entity_key, sig, read_to, words, ids::text, hints, good_ids, good_bits from list_places order by 1")
        first = read()
        self.rebuilt()
        self.addCleanup(self.q, "delete from list_places")
        self.q("update list_places set words = 'kept'")
        build(self.conn)                                # nothing new, nothing read
        self.assertEqual({r[3] for r in read()}, {"kept"})
        self.q("update list_places set sig = sig + 1")  # as another rule or lost mention would
        build(self.conn)
        self.assertEqual(read(), first)

    def test_a_new_mention_is_added_to_what_was_read(self):
        def read():
            return self.q("select entity_key, sig, read_to, words, ids::text, hints, good_ids, good_bits from list_places order by 1")
        self.rebuilt()
        self.addCleanup(self.q, "delete from list_places")
        self.addCleanup(refresh.refresh_views, self.conn, verbose=False)
        self.addCleanup(self.q, "delete from mentions where restaurant_raw = 'new one'")
        self.q("update list_places set words = 'kept' || words where entity_key = 'beta'")
        cols = ", ".join(c for c, in self.q("select attname from pg_attribute where attrelid = 'mentions'::regclass and attnum > 0 "
                                            "and not attisdropped and attgenerated = '' and attidentity = '' and attname <> 'id'"))
        self.q(f"""insert into mentions ({cols}) select {cols.replace('entity_key', "'beta'")} from mentions
                   where id = (select max(mention_id) from mention_weights where entity_key = 'alpha')""")
        self.q("update mentions set restaurant_raw = 'new one', neighborhood_hint = 'Astoria', tags = '[\"beer\"]', "
               "dishes = '[\"Goulash\"]' where id = (select max(id) from mentions)")
        with mock.patch("builtins.print"):
            refresh.refresh_views(self.conn, verbose=False)
        added = read()
        beta, = (r for r in added if r[0] == "beta")
        self.assertTrue(beta[3].startswith("kept"))
        self.assertIn("goulash", beta[3].split("\n")[-1])
        self.assertEqual(beta[5]["Astoria"], 1)
        self.q("delete from list_places")
        build(self.conn)
        whole = read()
        self.assertEqual([(*r[:3], r[3].removeprefix("kept"), *r[4:]) for r in added], whole)

    def test_a_city_that_lost_its_board_loses_its_pack(self):
        self.q("insert into list_packs select 'gone', p.format, p.built_at, p.keys_json, p.names_json, p.cuisines_json, "
               "p.areas_json, p.flags, p.mentions, p.authors, p.aspects, p.time_counts, p.times, p.rating, p.lb, p.last_voice, "
               "p.categories, p.category_lb, p.lines_json, p.facets_json, p.aliases_json, p.said_json from list_packs p")
        build(self.conn)
        self.assertEqual(self.q("select subreddit from list_packs"), [(HOME,)])


class Many(MemoryCase):
    """Forty places drawn at random, close enough to each other that ties, the
    middle place and the lowest tenth decide who is listed."""

    @classmethod
    def more(cls, cur):
        draw = random.Random(7)
        cur.execute("insert into threads (id, subreddit, title, created_utc) values ('t3_m', %s, 'Where to?', now() - interval '2 years')",
                    (HOME,))
        n = 0
        for place in range(40):
            likes = draw.random()
            for _ in range(draw.choice((1, 2, 3, 3, 4, 6, 9, 12))):
                n += 1
                ago = draw.choice((3, 5, 10, 12, 20, 40, 45, 70, 300, 400, 600)) + draw.random()
                cur.execute("""insert into comments (id, thread_id, parent_id, author, body, permalink, created_utc, score, score_settled)
                               values (%s, 't3_m', 't3_m', %s, 'x', '/r/x', date_trunc('second', now() - make_interval(secs => %s)), 1, true)""",
                            (f"t1_m{n}", f"m{n}", ago * 86400))
                level = 1 if draw.random() < likes else -1
                cur.execute("""insert into mentions (comment_id, restaurant_raw, entity_key, descriptors, dishes, aspects, is_firsthand,
                                                     model_version, prompt_hash, schema_version, kind, opinion, overall_level, taste_level, wait_level)
                               select %s, %s, %s, '[]', '[]', %s, true, model_version, prompt_hash, schema_version, kind, 'stated', %s, %s, %s
                               from mentions where schema_version = 6 limit 1""",
                            (f"t1_m{n}", f"place {place:02d}", f"place {place:02d}",
                             json.dumps({"food": round(level * draw.random(), 1), "wait": round(draw.uniform(-1, 1), 1)}), level, level,
                             draw.choice((None, 1, -1))))
                cur.execute("""insert into extraction_state select (s2).* from (
                                 select jsonb_populate_record(s, jsonb_build_object('item_id', %s::text)) as s2
                                 from extraction_state s where s.version = 'v6' and s.item_id like 't1%%' limit 1) x""", (f"t1_m{n}",))

    def test_the_same_lists(self):
        listed = 0
        for c in ("top", "rising", "gems"):
            for w in (7, 30, 365):
                for f in ("", "&flaw=wait", "&flaw=food", "&need=food"):
                    with self.subTest(c=c, w=w, f=f):
                        listed += self.assertSame(f"/api/ledger?category={c}&window={w}{f}&limit=100").json()["total"]
        for b in BOARDS:
            with self.subTest(b):
                self.assertSame(f"/api/boards?board={b}&limit=100")
        self.assertGreater(listed, 100)


class Fresh(MemoryCase):
    """What was changed is on the page, and what was deleted is off it."""

    FEED = "/api/feed?limit=30&places_only=true"

    def test_the_small_tables_are_read_again_when_they_change(self):
        self.load()
        url = "/api/ledger/entity?key=alpha&window=365"
        self.assertEqual(self.client.get(url).json()["price_tier"], "$$")
        still = mock.patch.object(ready.ANSWERS, "clock", return_value=time.time())
        still.start()
        self.addCleanup(still.stop)

        def price():
            return next(i["price_tier"] for i in self.client.get("/api/ledger?window=365").json()["items"] if i["entity_key"] == "alpha")
        self.assertEqual(price(), "$$")
        self.addCleanup(self.q, "update restaurant_details set value = '$$' where field = 'price_tier'")
        self.q("update restaurant_details set value = '$$$' where field = 'price_tier'")
        self.q("select pg_stat_force_next_flush()")
        self.load()
        self.assertEqual(self.client.get(url).json()["price_tier"], "$$")    # not at every look
        lists.STORE._beside_at -= lists.BESIDE_EVERY
        self.load()
        self.assertEqual(self.client.get(url).json()["price_tier"], "$$$")
        # And no list that was kept goes on saying the old one, a second later
        # or in the same (the clock stands still here).
        self.assertEqual(price(), "$$$")

    def test_a_new_pack_drops_only_its_own_citys_answers(self):
        # The other two reasons to drop an answer are kept out of it: the
        # clock's next step, and a small table written to by another case.
        for what in (mock.patch.object(ready.ANSWERS, "clock", return_value=time.time()),
                     mock.patch.object(lists, "BESIDE_EVERY", 1e9), mock.patch.object(lists, "BESIDE_AT_LEAST", 1e9)):
            what.start()
            self.addCleanup(what.stop)
        self.load()
        url = "/api/ledger?window=365"
        self.client.get(url)
        ready.ANSWERS.make("other", lambda: Answer(b"x"), "austinfood")
        self.client.get("/api/ledger/entity?key=alpha&window=365&topic=pizza")
        self.assertTrue(len(lists._COUNTS._entries) and len(lists._TOPICS._entries))
        self.q("update list_packs set built_at = built_at + interval '1 second', names_json = replace(names_json, 'ALPHA', 'OMEGA')")
        self.addCleanup(build, self.conn)
        self.load()
        self.assertEqual((len(lists._COUNTS._entries), len(lists._TOPICS._entries)), (0, 0))
        self.assertIsNotNone(ready.ANSWERS.get("other"))
        self.assertIn("Omega's Bar", {i["name"] for i in self.client.get(url).json()["items"]})

    def test_a_topic_asked_for_between_a_new_pack_and_its_loading(self):
        self.load()
        url = "/api/ledger?window=365&topic=pizza"
        want = self.client.get(url).json()
        lists.STORE._replaced()
        build(self.conn)
        # The look comes while the reader waits, who is then not sent to the views.
        with mock.patch.object(lists.time, "sleep", side_effect=lambda _: self.load()) as waited, \
                mock.patch.object(queries, "ledger_page", side_effect=AssertionError("from the views")):
            self.assertEqual(self.client.get(url).json(), want)
        self.assertEqual(waited.call_count, 1)
        # One that never comes is not waited for: the topics are the older.
        self.q("update topic_packs set built_at = built_at - interval '1 hour'")
        self.addCleanup(build, self.conn)
        lists.STORE._replaced()
        with mock.patch.object(lists.time, "sleep", side_effect=AssertionError("waited")):
            self.assertEqual(self.client.get(url).json()["items"], want["items"])

    def test_a_topic_kept_does_not_keep_the_city(self):
        self.load()
        self.client.get("/api/ledger?window=365&topic=pizza")
        for cache in (lists._TOPICS, lists._COUNTS):
            for _, kept in cache._entries.values():
                self.assertNotIsInstance(kept, pack.City)
                self.assertFalse([v for v in getattr(kept, "__dict__", {}).values() if isinstance(v, pack.City)])

    def test_the_feeds_first_page_follows_its_comments(self):
        self.load()
        lists.STORE.check_feeds()
        first = self.client.get(self.FEED).json()["items"][0]
        self.addCleanup(self.q, "update comments set body = %s where id = %s", first["body"], first["id"])
        self.q("update comments set body = 'changed' where id = %s", first["id"])
        self.q("select pg_stat_force_next_flush()")
        lists.STORE.check_feeds()
        self.assertEqual(self.client.get(self.FEED).json()["items"][0]["body"], first["body"])
        lists.STORE._feeds_at -= lists.BESIDE_EVERY
        lists.STORE.check_feeds()
        self.assertEqual(self.client.get(self.FEED).json()["items"][0]["body"], "changed")

    def deleted(self, comment):
        self.addCleanup(self.q, "update comments set was_deleted_later = false where id = %s", comment)
        self.q("update comments set was_deleted_later = true where id = %s", comment)
        self.q("update place_version set version = version + 1")

    def test_a_deleted_comment_is_off_the_first_page_at_the_next_look(self):
        self.load()
        lists.STORE.check_feeds()
        first = self.client.get(self.FEED).json()["items"][0]
        self.assertTrue(first["permalink"])
        self.deleted(first["id"])
        # Even when the page cannot be read again: then it is asked for live.
        with mock.patch.object(lists.feeds, "read", side_effect=psycopg2.errors.QueryCanceled("slow")), \
                self.assertLogs("uvicorn.error"):
            lists.STORE.check_feeds()
        self.assertIsNone(lists.STORE.feed(HOME))
        lists.STORE.check_feeds()
        self.assertIsNotNone(lists.STORE.feed(HOME))
        now = self.client.get(self.FEED).json()["items"]
        self.assertTrue(all(i["permalink"] is None for i in now if i["id"] == first["id"]))
        self.assertTrue(any(i["permalink"] for i in now))

    def test_a_deleted_comment_is_off_the_pages_below(self):
        items = self.client.get(self.FEED).json()["items"]
        url = f"{self.FEED}&before={items[0]['cursor'].replace('+', '%2B')}"
        with mock.patch.object(pagecache, "version", side_effect=lambda sub: self.q("select version from place_version")[0][0]):
            second = self.client.get(url).json()["items"][0]
            self.assertTrue(second["permalink"])
            with mock.patch.object(queries, "feed_items", side_effect=AssertionError("asked")):
                self.assertEqual(self.client.get(url).json()["items"][0], second)       # kept
            self.deleted(second["id"])
            now = self.client.get(url).json()["items"]
        self.assertTrue(all(i["permalink"] is None for i in now if i["id"] == second["id"]))

    def test_open_now_goes_by_the_citys_clock(self):
        # An hour either side of now in New York, which in UTC is hours off.
        (day, start, end), = self.q("""
            select extract(dow from t)::int, to_char(greatest(t - interval '1 hour', date_trunc('day', t)), 'HH24:MI'),
                   case when (t + interval '1 hour')::date > t::date then '24:00' else to_char(t + interval '1 hour', 'HH24:MI') end
            from (select now() at time zone 'America/New_York' as t) x""")
        week = {d: [] for d in narrow.DAYS}
        week[narrow.DAYS[(day - 1) % 7]] = [f"{start}-{end}"]
        self.q("""insert into restaurant_details (subreddit, entity_key, field, value, source_url, confidence, checked_at)
                  values (%s, 'alpha', 'hours', %s, 'https://a.example/', 'high', now())""", HOME, json.dumps(week))
        self.addCleanup(self.q, "delete from restaurant_details where entity_key = 'alpha' and field = 'hours'")
        got = self.assertSame("/api/ledger?window=365&open_now=true").json()
        self.assertIn("alpha", {i["entity_key"] for i in got["items"]})


def packed(times, mentions=None, wait=None, likes=None):
    """A row of list_packs by hand: `times` is a list of times a place, all of
    them open and on the board."""
    n = len(times)
    nothing = json.dumps({"values": [], "of": [None] * n})

    def ints(values):
        return struct.pack(f">{len(values)}i", *values)

    def floats(values):
        return struct.pack(f">{len(values)}d", *values)
    nan = float("nan")
    wait, likes = wait or [nan] * n, likes or [(nan, 0)] * n
    rated = pack.FLAGS["rated"] | pack.FLAGS["rankable"]
    return pack.City(HOME, {
        "built_at": None, "keys_json": json.dumps([f"p{i}" for i in range(n)]), "names_json": json.dumps([None] * n),
        "cuisines_json": nothing, "areas_json": nothing, "flags": ints([pack.FLAGS["listed"] | rated] * n),
        "mentions": ints(mentions or [len(t) for t in times]), "authors": ints([1] * n),
        "aspects": floats([v for w in wait for v in (0.5, nan, nan, nan, w)]),
        "time_counts": ints([len(t) for t in times]), "times": ints([t for each in times for t in sorted(each)]),
        "rating": ints([v for _, r in likes for v in (0, 0, 0, 0, 0, r)]), "lb": floats([lb for lb, _ in likes]),
        "last_voice": ints([0] * n), "categories": b"", "category_lb": b"", "lines_json": '{"share_line": 0.4}',
        "facets_json": "{}", "aliases_json": "{}", "said_json": "{}"})


class Ranked(unittest.TestCase):
    """The rules where one mention more or less decides (app/pack.py)."""

    NOW = 1_000_000_000

    def test_a_window_ends_to_the_second(self):
        week = 7 * pack.DAY
        ages = (0, week - 1, week, week + 1, 2 * week - 1, 2 * week, 2 * week + 1)
        city = packed([[self.NOW - a for a in ages], []])
        # Later than, as `created_utc > now() - interval` has it: a mention
        # exactly a week old is in the window before.
        self.assertEqual(city.place_counts(0, 7, self.NOW), (2, 3))
        counts = city.counts(7, self.NOW)
        self.assertEqual((list(counts.current), list(counts.previous)), ([2, 0], [3, 0]))
        now, before = city.series(0, 7, 1, self.NOW)
        self.assertEqual((sum(now), sum(before)), (2, 3))
        self.assertEqual((now[0], now[-1], before[-1], before[0]), (1, 1, 2, 1))

    def test_the_middle_place_of_the_gems(self):
        # percentile_disc: the lower of the middle two, and silent places left out.
        for counts, middle in (((1, 2, 3, 4), 2), ((1, 2, 3), 2), ((0, 0, 5, 9), 5), ((0,), 0)):
            self.assertEqual(pack.Counts(array("i", counts), None).median, middle)
        city = packed([[self.NOW - 5] * n for n in (1, 2, 3, 4)], mentions=[3, 3, 3, 3])
        self.assertEqual(list(city.ledger_order("gems", city.counts(7, self.NOW))), [1, 0])

    def test_a_gem_has_been_spoken_of_three_times(self):
        city = packed([[self.NOW - 5]] * 3, mentions=[2, 3, 4])
        self.assertEqual(list(city.ledger_order("gems", city.counts(7, self.NOW))), [1, 2])

    def test_the_flaw_line_is_drawn_among_the_places_spoken_of(self):
        # Ten places with little said, all worse, would move the line below everyone.
        city = packed([[]] * 20, mentions=[2] * 10 + [3] * 10, wait=[-0.9] * 10 + [v / 10 for v in range(10)])
        line = pack.percentile([v / 10 for v in range(10)], queries.LEDGER_FLAW_SHARE)
        self.assertEqual(city.kept("flaw", "wait"),
                         set(range(10)) | {10 + v for v in range(10) if v / 10 <= line})

    def test_ties_on_the_popular_board(self):
        city = packed([[]] * 4, likes=[(0.5, 7), (0.6, 7), (0.6, 7), (0.3, 99)])
        self.assertEqual(list(city.board_order("popular")), [1, 2, 0])


class Sending(MemoryCase):
    def setUp(self):
        super().setUp()
        # A clock that does not step between two requests of a test.
        still = mock.patch.object(ready.time, "time", return_value=ready.time.time())
        still.start()
        self.addCleanup(still.stop)
        self.load()

    def test_the_second_answer_is_the_first_one_kept(self):
        url = "/api/boards?board=top"
        first = self.client.get(url)
        with mock.patch.object(lists, "boards", side_effect=AssertionError("worked out again")):
            second = self.client.get(url)
        self.assertEqual((first.content, first.headers["etag"]), (second.content, second.headers["etag"]))
        again = self.client.get(url, headers={"If-None-Match": first.headers["etag"]})
        self.assertEqual((again.status_code, again.content), (304, b""))
        self.assertEqual(self.client.get(url, headers={"If-None-Match": '"other"'}).status_code, 200)

    def test_two_workers_say_the_same_bytes_all_hour(self):
        # A mention leaves a window every few seconds in a large city, so to
        # the second no two answers would be alike, and no browser told so.
        hour = 1_800_000_000 // 3600 * 3600
        urls = ("/api/ledger?window=365", "/api/boards?board=top&window=30", "/api/ledger/pins?window=7",
                "/api/ledger/entity?key=alpha&window=90", "/api/names", "/api/cities")
        said = []
        with mock.patch.object(ready, "STEP", 3600), mock.patch.object(ready.time, "time") as clock:
            for at in (hour + 1, hour + 3599):
                clock.return_value = at
                lists.STORE.forget()
                self.load()
                said.append([(self.client.get(u).headers["etag"], ready.moment()) for u in urls])
        self.assertEqual(said[0], said[1])
        self.assertEqual({at for _, at in said[0]}, {hour})

    def test_compressed_once_and_only_for_those_who_take_it(self):
        url = "/api/ledger?window=365"
        for _ in range(2):
            plain = self.client.get(url, headers={"Accept-Encoding": "identity"})
            self.assertNotIn("content-encoding", plain.headers)
            packed = self.client.get(url, headers={"Accept-Encoding": "gzip"})
            self.assertEqual(packed.headers["content-encoding"], "gzip")
            self.assertEqual(plain.json(), packed.json())

    def test_what_is_open_and_one_readers_map_are_not_kept(self):
        for f in ("open_now=true", "bbox=-75,40,-72,42"):
            self.client.get("/api/boards?" + f)
            self.client.get("/api/ledger/pins?window=30&" + f)
        self.assertEqual(len(ready.ANSWERS), 0)

    def test_what_a_caller_makes_up_is_not_worked_out_or_kept_again(self):
        plain = self.client.get("/api/ledger?window=365")
        with mock.patch.object(lists, "ledger", side_effect=AssertionError("worked out again")):
            for made_up in ("window=365&junk=1", "junk=" + "x" * 5000 + "&window=365", "&&window=365&=&a"):
                self.assertEqual(self.client.get("/api/ledger?" + made_up).content, plain.content)
        self.assertEqual(len(ready.ANSWERS), 1)
        # One the route does read, said a hundred times, is only answered.
        self.assertEqual(self.client.get("/api/ledger?window=365&" + "need=food&" * 200).status_code, 200)
        self.assertEqual(len(ready.ANSWERS), 1)
        for kept in ("/api/ledger?window=365&cuisine=Pizza&subreddit=" + HOME, "/api/cities", "/api/names?v=3&min_mentions=2"):
            self.client.get(kept)
        self.assertEqual({path for path, _ in ready.ANSWERS._by}, {"/api/ledger", "/api/cities", "/api/names"})
        self.assertIn(("/api/names", b"v=3&min_mentions=2"), ready.ANSWERS._by)

    def test_the_gate_and_the_limit_come_first(self):
        order = [m.cls.__name__ for m in main.app.user_middleware]
        self.assertEqual(order[-1], "Ready")
        for name in ("SignInGate", "ReadLimit", "Wire"):
            self.assertTrue(any(name in o for o in order[:-1]), order)


class Agreed(unittest.TestCase):
    def test_the_file_and_the_app_mean_the_same(self):
        with open(f"{refresh.HERE}/serving_lists.sql", encoding="utf-8") as f:
            sql = f.read()
        for pattern in queries.GOODS.values():
            self.assertIn(f"text := '{pattern}';", sql)
        self.assertIn(f"having count(distinct r.person) >= {queries.GOOD_PEOPLE}\n", sql)
        self.assertIn(f"select p_city, {pack.FORMAT}, now()", sql)
        for names in (pack.BADGES, pack.CATEGORIES):
            self.assertIn("'{%s}'::text[]" % ",".join(names), sql)
        self.assertIn(f"interval '{2 * max(WINDOWS) + 1} days'", sql)


class Kept(unittest.TestCase):
    """app/ready.Answers, on a clock of its own."""

    def setUp(self):
        self.now = 0.0
        self.kept = Answers(max_bytes=10_000, clock=lambda: self.now)
        self.made = 0
        self.done = threading.Event()

    def make(self):
        self.made += 1
        self.done.set()
        return Answer(b"answer %d" % self.made)

    def test_an_answer_stands_until_the_clock_steps(self):
        self.kept.make("k", self.make)
        self.now = ready.STEP - 1
        self.assertEqual(self.kept.get("k").body(), b"answer 1")
        # Not even once more: a list and its pins must be of the same step.
        self.now = ready.STEP
        self.assertIsNone(self.kept.get("k"))
        self.assertEqual((len(self.kept), self.kept._bytes), (0, 0))

    def test_a_step_while_it_is_worked_out_has_it_made_again(self):
        def slow():
            self.now = ready.STEP
            return self.make()
        self.kept.make("k", slow)
        self.assertIsNone(self.kept.get("k"))

    def test_another_citys_new_pack_does_not_throw_away_what_is_being_made(self):
        def slow(sub):
            self.kept.forget(sub)
            return self.make()
        self.kept.make("a", lambda: slow("y"), "x")
        self.kept.make("b", lambda: slow("x"), "x")
        self.kept.make("cities", lambda: slow("y"))
        self.assertEqual([self.kept.get(k) is not None for k in ("a", "b", "cities")], [False, False, False])
        self.kept.make("a", lambda: slow("y"), "x")
        self.assertIsNotNone(self.kept.get("a"))

    def test_what_may_not_be_kept_is_only_made(self):
        self.assertEqual(self.kept.make(None, self.make).body(), b"answer 1")
        self.assertEqual((len(self.kept), self.kept._making), (0, {}))

    def test_many_at_once_have_it_worked_out_once(self):
        going, go = threading.Event(), threading.Event()

        def slow():
            going.set()
            go.wait(5)
            return self.make()
        with ThreadPoolExecutor(8) as readers:
            first = readers.submit(self.kept.make, "k", slow)
            going.wait(5)
            rest = [readers.submit(self.kept.make, "k", slow) for _ in range(6)]
            # One who asks after a new pack does not wait for what is out of date.
            self.kept.forget()
            self.assertEqual(self.kept.make("k", lambda: Answer(b"new")).body(), b"new")
            go.set()
            self.assertEqual({r.result(5).body() for r in (first, *rest)} - {b"new", b"answer 1", b"answer 2"}, set())
        self.assertLessEqual(self.made, 2)
        self.assertEqual((self.kept.get("k").body(), self.kept._making), (b"new", {}))

    def test_a_working_out_that_fails_fails_for_all_and_is_tried_again(self):
        with self.assertRaises(RuntimeError):
            self.kept.make("k", mock.Mock(side_effect=RuntimeError("no")))
        self.assertEqual(self.kept.make("k", self.make).body(), b"answer 1")

    def test_nothing_from_before_a_refresh_is_kept_after_it(self):
        def slow():
            self.kept.forget()              # a refresh lands meanwhile
            return Answer(b"old")
        self.assertEqual(self.kept.make("k", slow).body(), b"old")
        self.assertIsNone(self.kept.get("k"))

    def test_a_citys_new_pack_leaves_the_others_answers(self):
        for key, of in (("a", "x"), ("b", "y"), ("cities", None)):
            self.kept.make(key, self.make, of)
        self.kept.forget("x")
        self.assertEqual([self.kept.get(k) is not None for k in ("a", "b", "cities")], [False, True, False])
        self.assertEqual(self.kept._bytes, 8 + 1 + ready.OVERHEAD)
        self.kept.forget()
        self.assertEqual((len(self.kept), self.kept._bytes), (0, 0))

    def test_no_more_than_its_share_of_memory(self):
        for n in range(40):
            self.kept.make(f"{n:02}", lambda: Answer(b"x" * 900))
        self.assertLessEqual(self.kept._bytes, 10_000)
        self.assertEqual(len(self.kept), 5)
        self.assertIsNone(self.kept.get("00"))
        self.assertIsNotNone(self.kept.get("39"))

    def test_a_long_question_weighs_what_it_is_and_small_ones_are_counted(self):
        self.kept.make("k" * 20_000, self.make)
        self.kept.make("next", self.make)
        self.assertIsNone(self.kept.get("k" * 20_000))
        few = Answers(max_entries=3, clock=lambda: self.now)
        for n in range(9):
            few.make(str(n), self.make)
        self.assertEqual(len(few), 3)

    def test_a_large_answer_is_gzip_and_a_small_one_is_not(self):
        body = b"a list " * 1000
        large = Answer(body)
        self.assertEqual((gzip.decompress(large.packed), large.body()), (body, body))
        self.assertEqual(Answer(b"[]").packed, b"[]")


if __name__ == "__main__":
    unittest.main()
