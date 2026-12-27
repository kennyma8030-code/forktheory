"""The tables a place's page is served from (serving_places.sql) and the pages
kept from them (app/pagecache.py): the same answers as the live tables give,
only the changed places rewritten, and no link to a comment that is gone."""

import contextlib
import itertools
import re
import threading
import time
import unittest
from datetime import timedelta
from unittest import mock
from urllib.parse import quote

import psycopg2
from fastapi import Response
from fastapi.testclient import TestClient
from psycopg2.extras import Json

import db as pipeline_db
import refresh
import serving
import subreddits
from app import dishes, main, pagecache, placepages, queries
from app.db import PoolTimeout, fetch_all, fetch_one, fetch_value
from app.routers import restaurants
from apptest import NOW, AppCase, build_views

HOME, LA = subreddits.HOME, "FoodLosAngeles"
LEVELS = ("overall_level", "taste_level", "value_level", "service_level", "atmosphere_level", "wait_level",
          "price_level")
BIG = 230            # more mentions than one piece of text holds, and than TEXT_MIN


def add(conn, n, key, sub=HOME, days=None, body=None, score=None, deleted=False, settled=True, **m):
    """One comment and what was extracted from it, varied by `n`."""
    cid = f"t1_p{n}"
    level = [None, -2, -1, 0, 1, 2][n % 6]
    row = {"restaurant_raw": key.title(), "entity_key": key, "descriptors": Json(["cozy", "late night"][: n % 3]),
           "dishes": Json(["taco", "tacos", "salsa"][: n % 4]),
           "aspects": Json({"food": None if level is None else level / 2.5, "wait": -0.4 if n % 5 == 0 else None}),
           "is_firsthand": [True, False, None][n % 3], "is_negated": n % 11 == 0,
           "neighborhood_hint": [None, "Soho", "Chinatown", "Soho"][n % 4], "schema_version": 6, "kind": "restaurant",
           "opinion": ["none", "endorse", "stated"][n % 3], "avoid": n % 11 == 0, "experience": "firsthand",
           **{c: [None, -2, -1, 0, 1, 2][(n + i) % 6] for i, c in enumerate(LEVELS)}, **m}
    with conn.cursor() as cur:
        cur.execute("""insert into comments (id, thread_id, parent_id, author, body, permalink, created_utc, score,
                                             score_settled, was_deleted_later, subreddit)
                       values (%s, 't3_a', 't3_a', %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (cid, f"person{n % 60}", body or f"note {n} of the {'100% BEST' if n % 7 == 0 else 'fine'} soup_bowl É",
                     f"/r/{sub}/comments/a/p{n}/", NOW - timedelta(days=n % 900 if days is None else days, minutes=n // 2),
                     n % 9 if score is None else score, settled, deleted, sub))
        cur.execute(f"""insert into mentions (comment_id, model_version, prompt_hash, {", ".join(row)})
                        values (%s, 'm', 'v6', {", ".join(["%s"] * len(row))}) returning id""", (cid, *row.values()))
        mid = cur.fetchone()[0]
        cur.execute("""insert into extraction_state (item_id, kind, version, prompt_hash, extracted_at)
                       values (%s, 'comment', 'v6', 'v6', now())""", (cid,))
    conn.commit()
    return mid


def piece_by_piece(conn, sub, key, fetch_all, fetch_one, fetch_value, algo="v1"):
    """queries.place_detail as the page was put together before it was one
    statement: each part by the query of its own, from the live tables."""
    row = queries.board_row(conn, sub, key, fetch_one, algo)
    if row is None:
        return None
    return {"summary": row,
            "addresses": (queries.official_record(conn, sub, key, fetch_one) or {}).get("addresses"),
            "rating": queries.ratings_for(conn, sub, [key], fetch_all, fetch_value).get(key),
            "place_summary": queries.place_summary(conn, sub, key, fetch_one, fetch_value),
            "researched": queries.researched_details(conn, sub, key, fetch_all, fetch_value),
            "dishes": queries.top_dishes(conn, sub, key, fetch_all),
            "descriptors": queries.top_descriptors(conn, sub, key, fetch_all),
            "hoods": queries.neighborhoods(conn, sub, key, fetch_all)}


class Served(AppCase):
    """A big place under two spellings, a small one, its namesake in another
    city, and the tables built from them."""

    KEEPS_PAGES = True

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with cls.conn.cursor() as cur:
            cur.execute("update extraction_settings set read_version = 'v6'")
            cur.execute("""insert into alias_overrides (subreddit, entity_key, resolved_key)
                           values (%s, 'bigs', 'big place')""", (HOME,))
            # What is known of the big place from elsewhere, and of its
            # namesake something else, so that no part of the page is empty.
            cur.execute("""insert into restaurants (name, name_key, cuisine, boroughs, location_count, addresses)
                           values ('BIG PLACE', 'big place', 'Pizza', array['Queens'], 1, '[{"building": "1", "street": "Main St"}]')""")
            for sub, said in ((HOME, "Go for the tacos."), (LA, "Another one.")):
                cur.execute("""insert into place_summaries (subreddit, resolved_key, summary, input_comments, written_at)
                               values (%s, 'big place', %s, 5, '2026-10-03')""", (sub, said))
                cur.execute("""insert into restaurant_details (subreddit, entity_key, field, value, source_url,
                                                               confidence, checked_at)
                               values (%s, 'big place', 'phone', %s, 'https://big.example', 'high', '2026-12-23')""",
                            (sub, said))
        cls.conn.commit()
        for n in range(BIG):
            add(cls.conn, n, "bigs" if n % 10 == 0 else "big place", deleted=n % 13 == 0)
        for n in range(1000, 1007):
            add(cls.conn, n, "small place")
        for n in range(2000, 2004):
            add(cls.conn, n, "big place", sub=LA)
        build_views(cls.conn)

    def rows(self):
        return dict(self.q("select (subreddit, entity_key)::text, xmin::text from place_pages"))

    def rebuild(self):
        """Refresh the scores and what follows them. Returns the places rewritten."""
        before = self.rows()
        refresh.refresh_views(self.conn, verbose=False)
        pagecache.forget()
        return self.since(before)

    def changed(self, changes=None):
        """The build alone, from the scores as they are."""
        before = self.rows()
        self.assertEqual(serving.rebuild(self.conn, changes=changes, only=["places"], verbose=False), [])
        pagecache.forget()
        return self.since(before)

    def since(self, before):
        after = self.rows()
        return {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}

    def get(self, path, status=200, **params):
        r = self.client.get(f"/api/restaurants/{path}", params=params)
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def both(self, path, status=200, **params):
        """The answer from the lists, checked against the live tables', the
        page itself put together from the queries it used to be."""
        served = self.get(path, status, **params)
        with mock.patch.object(placepages, "ready", return_value=False), \
                mock.patch.object(queries, "place_detail", piece_by_piece), \
                mock.patch.object(pagecache, "version", return_value=None):
            live = self.get(path, status, **params)
        self.assertEqual(served, live, (path, params))
        return served


class SameAnswers(Served):
    PLACES = (("big place", HOME), ("small place", HOME), ("big place", LA))

    def test_the_tables_are_what_answers(self):
        with mock.patch.object(queries, "_require_on_board", side_effect=AssertionError("went to the live tables")):
            self.assertEqual(self.get("big place/mentions")["total"], BIG)
            self.get("big place/voices")
            self.get("big place/standout-negatives")

    def test_every_order_and_page_of_the_comments(self):
        sorts = [*queries.MENTION_SORTS, *queries.LEVEL_SORTS]
        for (key, sub), sort, order in itertools.product(self.PLACES, sorts, ("asc", "desc")):
            for offset in (0, 20, 220, 1000):
                self.both(f"{key}/mentions", subreddit=sub, sort=sort, order=order, limit=20, offset=offset)

    def test_every_filter(self):
        for (key, sub), (name, value) in itertools.product(self.PLACES, [
                *(("aspect", a) for a in ("food", "value", "service", "atmosphere", "wait")),
                *itertools.product(("negated", "firsthand", "include_deleted", "extraction"), ("true", "false"))]):
            self.both(f"{key}/mentions", subreddit=sub, sort="score", **{name: value})

    def test_words_looked_for_in_the_comments(self):
        for (key, sub), q in itertools.product(self.PLACES, [
                "best", "BEST fine", '"note 7"', "100%", "soup_bowl", "soupxbowl", "é", "nothing says this", "a"]):
            self.both(f"{key}/mentions", subreddit=sub, q=q, sort="score", limit=7)
            self.both(f"{key}/voices", subreddit=sub, q=q, voice="opinions", limit=7)

    def test_every_voice(self):
        for (key, sub), voice, sort in itertools.product(
                self.PLACES, queries.VOICE_SOURCES, ("recent", "oldest", "score", "overall", "taste")):
            self.both(f"{key}/voices", subreddit=sub, voice=voice, sort=sort, limit=10)
        for (key, sub), voice, category in itertools.product(
                self.PLACES, queries.CATEGORY_VOICE_SOURCES, queries.RATING_CATEGORIES):
            self.both(f"{key}/voices", subreddit=sub, voice=voice, category=category, sort=category, limit=10)

    def test_the_page_itself(self):
        for (key, sub), algo in itertools.product(self.PLACES, ("v1", "v2")):
            got = self.both(key, subreddit=sub, algo=algo, workings=False)
            self.assertTrue(got["top_dishes"] and got["top_descriptors"] and got["neighborhoods"] and got["rating"])
            for part in ("place_summary", "researched"):
                self.assertEqual(got[part] is not None, key == "big place", part)
            self.assertEqual(bool(got["addresses"]), (key, sub) == ("big place", HOME))
            for limit in (1, 5, 50):
                self.both(f"{key}/standout-negatives", subreddit=sub, limit=limit)
        self.assertTrue(self.get("big place/standout-negatives"))

    def test_a_place_that_is_not_on_the_board_is_a_404(self):
        for path in ("nowhere", "nowhere/mentions", "nowhere/voices", "nowhere/standout-negatives", "nowhere/similar"):
            self.both(path, 404)

    def test_what_a_lists_page_shows_of_its_places(self):
        with mock.patch.object(placepages, "ready", return_value=False):
            live = queries.top_neighborhoods(self.conn, HOME, ["big place", "small place", "nowhere"], fetch_all)
        self.conn.rollback()
        self.assertEqual(queries.top_neighborhoods(self.conn, HOME, ["big place", "small place", "nowhere"], fetch_all), live)
        self.assertEqual(len(live), 2)


class Workings(Served):
    def test_the_citys_mean_is_read_off_the_board(self):
        """aspect_detail works the mean out of the place's own score; the
        views it stands in for take it over every mention in the city."""
        for algo, view in (("v1", "aspect_scores"), ("v2", "aspect_scores_v2")):
            for key, sub in SameAnswers.PLACES:
                want = fetch_all(self.conn, f"select * from {view} where subreddit = %s and entity_key = %s", (sub, key))
                got = queries.aspect_detail(self.conn, sub, key, fetch_all, algo)
                self.assertEqual({w["aspect"] for w in want}, {g["aspect"] for g in got})
                self.assertTrue(want)
                for w in want:
                    g = next(g for g in got if g["aspect"] == w["aspect"])
                    self.assertEqual(g["n_obs"], w["n_obs"])
                    for k in ("aspect_weight", "raw_mean", "city_mean", "aspect_score"):
                        self.assertAlmostEqual(g[k], w[k], 9, (algo, key, w["aspect"], k))
        self.conn.rollback()

    def test_the_page_with_its_workings(self):
        got = self.get("big place", workings="true")
        self.assertEqual([(s["entity_key"], s["mentions"]) for s in got["spellings"]],
                         [("big place", BIG - BIG // 10), ("bigs", BIG // 10)])
        self.assertEqual([m["window_days"] for m in got["momentum"]], [14, 30, 90, 180])


class Rebuilds(Served):
    def test_only_what_changed_is_rewritten(self):
        self.assertEqual(self.rebuild(), set())
        n = self.get("small place/mentions")["total"]
        add(self.conn, 4000, "small place", days=0)
        self.assertEqual(self.rebuild(), {f'({HOME},"small place")'})
        self.assertEqual(self.both("small place/mentions")["total"], n + 1)
        # A score settled later is what the order by upvotes is made of.
        # New votes alone wait for the city's next refresh, a day at most.
        self.q("update comments set score = 900 where id = 't1_p1003'")
        self.q("update scoring_clock set as_of = as_of - interval '25 hours'")
        self.assertEqual(self.rebuild(), {f'({HOME},"small place")'})
        self.assertEqual(self.both("small place/mentions", sort="score")["items"][0]["score"], 900)

    def test_a_new_comment_rewrites_the_last_piece_of_text_only(self):
        def pieces():
            return dict(self.q("select part, xmin::text from place_texts where entity_key = 'big place'"))
        before = pieces()
        add(self.conn, 4100, "big place", days=0, body="an utterly singular remark")
        self.rebuild()
        after = pieces()
        self.assertEqual(before.keys(), after.keys())
        self.assertEqual([p for p in before if before[p] != after[p]], [1])
        self.assertEqual(self.both("big place/mentions", q="singular")["total"], 1)

    def test_places_that_merge_leave_or_shrink(self):
        add(self.conn, 4200, "smal place", days=3)
        self.rebuild()
        self.assertEqual(self.get("smal place/mentions")["total"], 1)
        self.q("insert into alias_overrides (subreddit, entity_key, resolved_key) values (%s, 'smal place', 'small place')", HOME)
        self.q("delete from alias_overrides where entity_key = 'bigs'")
        self.q("insert into excluded_entities (subreddit, entity_key) values (%s, 'bigs')", HOME)
        try:
            self.rebuild()
            self.get("smal place", 404)
            self.get("smal place/mentions", 404)
            self.get("bigs/mentions", 404)
            self.assertIn("t1_p4200", [m["comment_id"] for m in self.both("small place/mentions")["items"]])
            self.both("big place/mentions", limit=200)
        finally:
            self.q("delete from excluded_entities where entity_key = 'bigs'")
            self.q("insert into alias_overrides (subreddit, entity_key, resolved_key) values (%s, 'bigs', 'big place')", HOME)

    def test_a_place_too_small_to_keep_its_text_drops_it(self):
        pieces = "select count(*) from place_texts where entity_key = 'big place'"
        self.assertEqual(self.q(pieces)[0][0], 2)
        self.q("update mentions set entity_key = 'elsewhere' where entity_key = 'big place' and mod(id, 10) <> 0")
        try:
            self.rebuild()
            self.assertEqual(self.q(pieces)[0][0], 0)
            self.assertEqual(self.q("select count(*) from place_texts where entity_key = 'elsewhere'")[0][0], 1)
            self.both("big place/mentions", q="fine")
            self.both("elsewhere/mentions", q="fine")
        finally:
            self.q("update mentions set entity_key = 'big place' where entity_key = 'elsewhere'")
            self.rebuild()
        self.assertEqual(self.q(pieces)[0][0], 2)

    def test_a_dish_group_decided_since_shows_without_a_build(self):
        entry = {"big place": ({"taco": "Fish taco"}, {"salsa"})}
        with mock.patch.dict(dishes._PLACES, {HOME: entry}):
            pagecache.forget()
            self.assertEqual([d["name"] for d in self.both("big place", workings=False)["top_dishes"]], ["Fish taco"])
        pagecache.forget()

    def standouts(self):
        return [m["comment_id"] for m in self.both("big place/standout-negatives", limit=50)]

    def test_another_rule_for_a_standout_chooses_them_again(self):
        was = self.q("select pg_get_viewdef('scoring_v2_params'::regclass)")[0][0]
        few = self.standouts()
        self.q("create or replace view scoring_v2_params as " + was.replace("0.6", "0.3"))
        try:
            self.assertEqual(self.q("select strong_neg from scoring_v2_params"), [(-0.3,)])
            self.changed()   # as refresh.apply_sql does it: nothing was noted, but every place is built
            self.assertGreater(len(self.standouts()), len(few))
        finally:
            self.q("create or replace view scoring_v2_params as " + was)
            self.changed()
        self.assertEqual(self.standouts(), few)

    def test_another_scoring_file_rewrites_every_place(self):
        """The rule can change in the file's code and leave its numbers as
        they are. refresh.py leaves the file's hash on the views it makes."""
        views = [r[0] for r in self.q("""select objoid::regclass::text from pg_description
                                         where description like 'nyceats scoring_v2.sql sha256:%%'""")]
        kinds = dict(self.q("select oid::regclass::text, relkind from pg_class where relkind in ('v', 'm', 'r')"))
        self.assertIn("mention_v2", views)

        def mark(text):
            for v in views:
                self.q(f"comment on {refresh.KINDS[kinds[v]]} {v} is %s", text)
        real = self.q("select obj_description('mention_v2'::regclass)")[0][0]
        self.assertEqual(self.changed(), set())
        mark("nyceats scoring_v2.sql sha256:another")
        try:
            self.assertEqual(self.changed(), set(self.rows()))
        finally:
            mark(real)
            self.changed()

    def test_all_that_can_change_about_a_comment_rewrites_its_place(self):
        """The hash one input at a time, each changed alone."""
        add(self.conn, 4400, "small place", days=1, score=4, settled=False)
        self.rebuild()
        place = {f'({HOME},"small place")'}
        for what, change in (
                ("settled at the score it had", "score_settled = true"),
                ("another score", "score = 5"),
                ("deleted, long settled", "was_deleted_later = true"),
                ("not deleted after all", "was_deleted_later = false"),
                ("a parent that came late", "root_comment_id = 't1_p1001'")):
            self.q(f"update comments set {change} where id = 't1_p4400'")
            # Votes and a late parent wait for the city's next refresh, a day at most.
            self.q("update scoring_clock set as_of = as_of - interval '25 hours'")
            self.assertEqual(self.rebuild(), place, what)
            self.assertEqual(self.rebuild(), set(), what)

    def test_a_comment_deleted_after_it_was_settled_leaves_the_count(self):
        n = self.both("small place/mentions", include_deleted="false")["total"]
        self.q("update comments set was_deleted_later = true where id = 't1_p1004'")
        try:
            self.rebuild()
            self.assertEqual(self.both("small place/mentions", include_deleted="false")["total"], n - 1)
        finally:
            self.q("update comments set was_deleted_later = false where id = 't1_p1004'")
            self.rebuild()

    def test_only_the_places_named_are_looked_at(self):
        add(self.conn, 4300, "small place", days=0)
        add(self.conn, 4301, "big place", sub=LA, days=0)
        with mock.patch.object(serving, "rebuild"):
            refresh.refresh_views(self.conn, verbose=False)
        # As the refresh does it: these tables are of the scores before this one.
        self.q("update serving_cities set scored_at = (select as_of from scoring_clock k where k.subreddit = serving_cities.subreddit)")
        self.assertEqual(self.changed({LA: ["big place"], HOME: []}), {f'({LA},"big place")'})
        self.assertEqual(self.changed({HOME: ["big place"]}), set())
        self.assertEqual(self.changed(), {f'({HOME},"small place")'})

    def test_two_builds_at_once(self):
        self.q("update place_pages set sig = 0")
        failed = []

        def run():
            conn = psycopg2.connect(pipeline_db.DATABASE_URL)
            try:
                with conn, conn.cursor() as cur:
                    cur.execute("select serving_places(%s, null)", (HOME,))
            except Exception as e:
                failed.append(e)
            finally:
                conn.close()
        threads = [threading.Thread(target=run) for _ in range(3)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(failed, [])
        self.changed()
        self.assertEqual(self.changed(), set())

    def test_tables_not_filled_yet_are_not_read(self):
        self.q("update serving_files set built_sha = null where area = 'places'")
        self.q("delete from place_pages where entity_key = 'big place'")
        try:
            placepages.forget_ready()
            self.assertFalse(placepages.ready(self.conn, fetch_value))
            self.assertEqual(self.get("big place/mentions")["total"], self.both("big place/mentions")["total"])
        finally:
            self.conn.rollback()
            self.changed()
            placepages.forget_ready()


class Live(Served):
    """What may not wait for the next build, and what does without one."""

    def test_a_comment_deleted_since_the_build_is_not_linked(self):
        seen = self.get("big place/mentions", sort="recent")["items"]
        victim = next(m for m in seen if m["permalink"])
        pipeline_db.settle_items(self.conn, "comment", {victim["comment_id"]: {"body": "[deleted]", "score": 1}})
        with mock.patch.object(pagecache, "VERSION_TTL", 0.0):
            now = self.get("big place/mentions", sort="recent")["items"]
        found = next(m for m in now if m["mention_id"] == victim["mention_id"])
        self.assertTrue(found["was_deleted_later"])
        self.assertIsNone(found["permalink"])
        pagecache.forget()
        kept = self.get("big place/mentions", sort="recent", include_deleted="false")["items"]
        self.assertNotIn(victim["mention_id"], [m["mention_id"] for m in kept])

    def test_nor_is_it_in_an_older_page_of_the_feed(self):
        def page(before=None):
            r = self.client.get("/api/feed", params={"limit": 5, **({"before": before} if before else {})})
            self.assertEqual(r.status_code, 200, r.text)
            return r.json()["items"]
        cursor = page()[-1]["cursor"]
        victim = next(i for i in page(cursor) if i["permalink"] and i["id"].startswith("t1_"))
        self.assertGreater(len(pagecache.PAGES), 0)
        self.q("update comments set was_deleted_later = true where id = %s", victim["id"])
        try:
            with mock.patch.object(pagecache, "VERSION_TTL", 0.0):
                self.assertIsNone(next(i for i in page(cursor) if i["id"] == victim["id"])["permalink"])
        finally:
            self.q("update comments set was_deleted_later = false where id = %s", victim["id"])

    def moved(self, change):
        """How far the version of the links goes up over change()."""
        version = "select version from place_version"
        before = self.q(version)[0][0]
        change()
        self.conn.commit()
        return self.q(version)[0][0] - before

    def test_settling_nothing_deleted_leaves_the_pages_kept(self):
        self.assertEqual(self.moved(lambda: pipeline_db.settle_items(
            self.conn, "comment", {"t1_p5": {"body": "still here", "score": 5}})), 0)

    def test_whoever_marks_a_comment_the_pages_with_its_link_go(self):
        gone = {"body": "[deleted]", "author": "[deleted]", "score": 1}
        ways = {
            "found deleted": lambda: pipeline_db.settle_items(self.conn, "comment", {"t1_p7": gone, "t1_p8": gone}),
            # Asked for and not returned, for longer than one waits (its age is far past that).
            "given up as missing": lambda: pipeline_db.settle_items(self.conn, "comment", {}, ["t1_p9"]),
            "by hand": lambda: self.q("update comments set was_deleted_later = true where id = 't1_p10'"),
            "taken back by hand": lambda: self.q("update comments set was_deleted_later = false where id = 't1_p10'"),
            "a post": lambda: self.q("update threads set was_deleted_later = true where id = 't3_a'"),
        }
        for what, change in ways.items():
            self.assertEqual(self.moved(change), 1, what)
        self.assertEqual(self.moved(lambda: self.q("update comments set was_deleted_later = was_deleted_later, score = 3")), 0)
        self.q("update threads set was_deleted_later = false where id = 't3_a'")

    def test_a_comment_marked_by_hand_loses_its_link_on_a_kept_page(self):
        def top():
            return self.get("small place/mentions", sort="oldest", limit=1)["items"][0]
        with mock.patch.object(pagecache, "VERSION_TTL", 0.0):
            first = top()
            self.assertTrue(first["permalink"])
            self.q("update comments set was_deleted_later = true where id = %s", first["comment_id"])
            try:
                self.assertIsNone(top()["permalink"])
            finally:
                self.q("update comments set was_deleted_later = false where id = %s", first["comment_id"])

    def test_a_standout_too_old_since_the_build_makes_room_for_the_next(self):
        was = self.get("big place/standout-negatives", limit=50)
        self.assertGreater(len(was), 1)
        days = self.q("select recent_days from scoring_v2_params")[0][0]
        old = int(time.time()) - days * 86400 - 3600
        self.q("""update place_pages set times[array_position(ids, %s)] = %s
                  where subreddit = %s and entity_key = 'big place'""", was[0]["mention_id"], old, HOME)
        try:
            pagecache.forget()
            self.assertEqual(self.get("big place/standout-negatives", limit=50), was[1:])
            self.assertEqual(self.get("big place/standout-negatives", limit=1), was[1:2])
        finally:
            self.q("update place_pages set sig = 0")
            serving.rebuild(self.conn, only=["places"], verbose=False)

    def test_without_the_tables(self):
        want = [self.get(p, **k) for p, k in (("big place", {}), ("big place/mentions", {"q": "best"}), ("big place/voices", {}),
                                              ("big place/standout-negatives", {}))]
        tables = ("place_pages", "place_texts", "place_version", "serving_files", "serving_cities", "data_version")
        for t in tables:
            self.q(f"alter table {t} rename to {t}_off")
        try:
            # Gone a moment after they were looked for, and then known to be.
            for _ in range(2):
                pagecache.forget()
                got = [self.get(p, **k) for p, k in (("big place", {}), ("big place/mentions", {"q": "best"}), ("big place/voices", {}),
                                                     ("big place/standout-negatives", {}))]
                for g, w in zip(got, want):
                    if isinstance(g, dict):
                        g, w = ({k: v for k, v in x.items() if k not in ("aspects",)} for x in (g, w))
                    self.assertEqual(g, w)
            pipeline_db.settle_items(self.conn, "comment", {"t1_p6": {"body": "[deleted]", "score": 1}})
        finally:
            for t in tables:
                self.q(f"alter table {t}_off rename to {t}")

    def test_a_place_newer_than_the_build(self):
        add(self.conn, 5000, "brand new", days=0)
        refresh.refresh_views(self.conn, verbose=False)
        self.assertEqual(self.both("brand new/mentions")["total"], 1)
        self.both("brand new", workings=False)

    def test_without_the_rating(self):
        self.q("alter table entity_rating rename to entity_rating_off")
        try:
            queries.rating_ready(self.conn, fetch_value)
            for _ in range(2):
                self.assertIsNone(self.get("big place")["rating"])
                self.get("big place/similar")
                pagecache.forget()
        finally:
            self.conn.rollback()
            self.q("alter table entity_rating_off rename to entity_rating")
            queries.forget_rating_ready()


class Kept(Served):
    def fetch(self, path, **headers):
        return self.client.get(f"/api/restaurants/{path}", headers=headers)

    def test_the_second_reader_asks_nothing_of_the_database(self):
        first = self.fetch("big place/mentions")
        with mock.patch.object(pagecache, "connection", side_effect=AssertionError("asked the database")):
            second = self.fetch("big place/mentions")
        self.assertEqual(second.json(), first.json())
        self.assertEqual(second.headers["etag"], first.headers["etag"])
        self.assertEqual(second.headers["cache-control"], "no-cache")

    def test_a_browser_that_has_it_is_told_so(self):
        for path in ("big place", "big place/mentions", "big place/voices", "big place/standout-negatives",
                     "big place/mentions?q=best"):
            first = self.fetch(path)
            again = self.fetch(path, **{"If-None-Match": first.headers["etag"]})
            self.assertEqual((again.status_code, again.content), (304, b""), path)
            self.assertEqual(self.fetch(path, **{"If-None-Match": '"other"'}).status_code, 200)

    def test_a_client_that_cannot_unpack_gzip(self):
        plain = self.fetch("big place", **{"Accept-Encoding": "identity"})
        self.assertNotIn("content-encoding", plain.headers)
        self.assertEqual(plain.json(), self.fetch("big place").json())

    def test_a_new_version_is_a_new_page(self):
        with mock.patch.object(pagecache, "VERSION_TTL", 0.0):
            before = self.fetch("small place").json()
            self.q("update place_pages set hoods = '[[\"Elsewhere\", 9]]' where entity_key = 'small place'")
            self.assertEqual(self.fetch("small place").json(), before)
            self.q("update data_version set version = version + 1 where subreddit = %s", HOME)
            self.assertEqual(self.fetch("small place").json()["neighborhoods"], [{"name": "Elsewhere", "n": 9}])
        self.q("update place_pages set sig = 0 where entity_key = 'small place'")
        self.changed()

    def test_what_somebody_typed_is_answered_and_not_kept(self):
        self.fetch("big place")
        n = len(pagecache.PAGES)
        self.fetch("big place/mentions?q=best")
        self.fetch("big place/mentions?extraction=true")
        self.assertEqual(len(pagecache.PAGES), n)

    def test_a_refusal_is_not_kept(self):
        self.assertEqual(self.fetch("nowhere").status_code, 404)
        self.assertEqual(self.fetch("nowhere").status_code, 404)

    def test_a_version_table_without_a_row(self):
        for table in ("place_version", "data_version"):
            self.q(f"create table kept_{table} as select * from {table}")
            self.q(f"delete from {table}")
            try:
                pagecache.forget()
                self.assertIsNone(pagecache.version(HOME))
                self.assertEqual(self.fetch("big place").status_code, 200, table)
                self.assertEqual(len(pagecache.PAGES), 0)
            finally:
                self.q(f"insert into {table} select * from kept_{table}")
                self.q(f"drop table kept_{table}")

    def test_the_database_away_for_a_moment(self):
        first = self.fetch("big place")
        with mock.patch.object(pagecache, "VERSION_TTL", 0.0), \
                mock.patch.object(pagecache, "connection", side_effect=psycopg2.OperationalError("away")):
            self.assertEqual(self.fetch("big place").json(), first.json())
            with mock.patch.object(pagecache, "VERSION_GRACE", 0.0):
                self.assertEqual(self.fetch("big place").status_code, 503)

    def test_the_first_requests_of_a_worker_share_one_failure(self):
        """Ten at once, with no connection to be had: all are told so after
        one wait, not each after the one before."""
        asked, told, wait = [], [], 0.4

        @contextlib.contextmanager
        def crowded():
            asked.append(1)
            time.sleep(wait)
            raise PoolTimeout("none free")
            yield

        def ask():
            try:
                pagecache.version(HOME)
            except PoolTimeout:
                told.append(time.monotonic() - began)
        pagecache.forget()
        with mock.patch.object(pagecache, "connection", crowded):
            began = time.monotonic()
            threads = [threading.Thread(target=ask) for _ in range(10)]
            [t.start() for t in threads]
            [t.join() for t in threads]
        self.assertEqual(len(told), 10)
        self.assertLess(max(told), wait * 2.5)
        self.assertLessEqual(len(asked), 2)
        self.assertIsNotNone(pagecache.version(HOME))


class Keys(unittest.TestCase):
    """A kept page is found by its key, so a parameter left out of the key
    gives one reader the answer to another's question. Every parameter a
    route declares is changed here on its own, and a new one is not let past
    until it has a value below."""

    # What each parameter is first, and then instead.
    VALUES = {
        "entity_key": ("big place", "small place"), "match_key": ("one", "other"),
        "subreddit": (HOME, LA), "algo": ("v1", "v2"), "workings": ("true", "false"),
        "aspect": ("food", "wait"), "negated": ("true", "false"), "firsthand": ("true", "false"),
        "include_deleted": ("true", "false"), "voice": ("pos", "neg"), "category": ("taste", "value"),
        "sort": ("recent", "score"), "order": ("desc", "asc"), "limit": ("20", "21"), "offset": ("0", "20"),
        # These two are answered and never kept (_worth_keeping).
        "q": ("", "tacos"), "extraction": ("false", "true"),
    }
    KEEP = {"", "/mentions", "/voices", "/standout-negatives", "/similar", "/similar/{match_key}"}

    PREFIX = "/api/restaurants/{entity_key}"

    def ask(self, part, values):
        """(key, keep) as the route hands them to pagecache.serve."""
        seen = []

        def serve(request, key, make, keep=True):
            seen.append((key, keep))
            return Response("{}", media_type="application/json")
        path = whole = self.PREFIX + part
        for name in re.findall(r"{(\w+)}", whole):
            path = path.replace(f"{{{name}}}", quote(values[name]))
        query = {k: v for k, v in values.items() if f"{{{k}}}" not in whole}
        with mock.patch.object(pagecache, "serve", serve):
            r = TestClient(main.app).get(path, params=query)
        self.assertEqual((r.status_code, len(seen)), (200, 1), (path, query, r.text))
        return seen[0]

    def declared(self, part):
        """The names of the route's parameters, as the API's own description
        has them; one from a header or a cookie has no place in a key yet."""
        params = main.app.openapi()["paths"][self.PREFIX + part]["get"]["parameters"]
        self.assertEqual([p["name"] for p in params if p["in"] not in ("path", "query")], [], part)
        names = [p["name"] for p in params]
        self.assertEqual([n for n in names if n not in self.VALUES], [], "give the new parameter two values above")
        return names

    def test_every_parameter_is_in_the_key(self):
        for part in sorted(self.KEEP):
            names = self.declared(part)
            self.assertLessEqual({"entity_key", "subreddit"}, set(names))
            base = {n: self.VALUES[n][0] for n in names}
            key, keep = self.ask(part, base)
            self.assertTrue(keep, part)
            self.assertEqual(self.ask(part, base), (key, True))
            for name in names:
                with self.subTest(route=part, parameter=name):
                    other, keep = self.ask(part, {**base, name: self.VALUES[name][1]})
                    self.assertTrue(other != key or not keep, "another question, the same key")

    def test_no_two_routes_share_a_key(self):
        keys = [self.ask(part, {n: self.VALUES[n][0] for n in self.declared(part)})[0] for part in self.KEEP]
        self.assertEqual(len({k[0] for k in keys}), len(self.KEEP))

    def test_only_these_routes_keep_their_answers(self):
        """A route that starts to must join KEEP, and so the tests above."""
        with open(restaurants.__file__, encoding="utf-8") as f:
            self.assertEqual(f.read().count("pagecache.serve("), len(self.KEEP))
