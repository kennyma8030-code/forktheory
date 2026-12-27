"""The lists from memory (serving_lists.sql, app/lists.py, app/pack.py,
app/ready.py): the same answers as from the scoring views, and answers still
when the packs or the database are not there.

The answers kept ready are tested on their own and run anywhere; the rest
needs TEST_DATABASE_URL (tests/pgtest.py)."""

import gzip
import io
import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
from unittest import mock

import psycopg2

import apptest
import test_app_rating
from apptest import AppCase

import refresh
import serving
import subreddits
from app import geo, lists, main, narrow, pack, queries, ready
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
        # The first build has read these mentions, and one is read only once.
        cur.execute("delete from mention_notes_state")
        # So has the places' (serving_places.sql), which knows a mention by its id.
        cur.execute("delete from place_pages")
        # Reddit's times are whole seconds, and a pack holds them so.
        cur.execute("update comments set created_utc = date_trunc('second', created_utc)")
        cls.conn.commit()
        with mock.patch("builtins.print"):
            refresh.refresh_views(cls.conn, verbose=False)
        cls.conn.commit()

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
        with mock.patch.object(lists, "_answer", side_effect=AssertionError("from memory")):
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
        self.q("drop table list_packs, topic_packs, mention_notes, mention_words, mention_notes_state")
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
        self.rebuilt()

    def test_views_that_moved_on_without_the_packs(self):
        self.rebuilt()
        self.q("update list_packs set scored_to = -1")
        self.load()
        self.assertIsNotNone(lists.STORE.city(HOME))     # a refresh under way
        self.q("update list_packs set built_at = now() - interval '4 hours'")
        lists.STORE.forget()
        self.load()
        self.assertIsNone(lists.STORE.city(HOME))        # nobody is making packs
        self.assertTrue(self.answers())
        # Another city's is newer and has seen the newest mention: this one
        # is old because nothing happened in it.
        self.q("create temp table other as select * from list_packs")
        self.q("update other set subreddit = 'austinfood', built_at = now(), scored_to = (select max(mention_id) from mention_weights)")
        self.q("insert into list_packs select * from other; drop table other")
        lists.STORE.forget()
        self.load()
        self.assertIsNotNone(lists.STORE.city(HOME))

    def test_the_database_is_gone(self):
        self.load()
        lists.STORE.check_feeds()
        urls = [u for u in self.URLS if "topic" not in u and u != "/healthz"] + ["/api/feed?limit=30&places_only=true"]
        want = {u: self.client.get(u).json() for u in urls}
        self.client.get("/api/ledger?window=365&topic=pizza")
        ready.ANSWERS.forget()
        with mock.patch.object(lists, "connection", side_effect=psycopg2.OperationalError("gone")):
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

    def test_notes_are_read_once_and_all_again_by_another_rule(self):
        def notes():
            return self.q("select count(*), max(mention_id) from mention_words"), self.q("select sum(goods) from mention_notes")
        first = notes()
        build(self.conn)
        self.assertEqual(notes(), first)
        self.q("update mention_notes set goods = 0")
        build(self.conn)                                # nothing new, nothing read
        self.assertNotEqual(notes(), first)
        self.q("update mention_notes_state set rule = 'another'")
        build(self.conn)
        self.assertEqual(notes(), first)

    def test_a_city_that_lost_its_board_loses_its_pack(self):
        self.q("insert into list_packs select 'gone', p.format, p.built_at, p.scored_to, p.keys_json, p.names_json, p.cuisines_json, "
               "p.areas_json, p.flags, p.mentions, p.authors, p.aspects, p.time_counts, p.times, p.rating, p.lb, p.last_voice, "
               "p.categories, p.category_lb, p.lines_json, p.facets_json, p.aliases_json, p.said_json from list_packs p")
        build(self.conn)
        self.assertEqual(self.q("select subreddit from list_packs"), [(HOME,)])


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
