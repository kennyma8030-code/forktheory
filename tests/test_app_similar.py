"""Similar places as the site reads them: GET /api/restaurants/{key}/similar and
the comments behind one match, from a real Postgres (tests/pgtest.py).

similar.py's own reading and storing are here too, on the same database, and
are skipped without requirements-similar.txt; the routes need neither.
"""

import os
import re
import unittest
from unittest import mock

from psycopg2.extras import Json

from apptest import AppCase
from fakes import ROOT
import subreddits

HOME = subreddits.HOME
LA = "FoodLosAngeles"


class SchemaCopies(unittest.TestCase):
    BEGIN, END = "-- similar-places-schema:begin", "-- similar-places-schema:end"

    def block(self, path):
        with open(os.path.join(ROOT, path), encoding="utf-8") as f:
            text = f.read()
        return text[text.index(self.BEGIN):text.index(self.END)]

    def test_same_block_in_both_files(self):
        self.assertEqual(self.block("schema.sql"), self.block("similar_schema.sql"))

    def test_only_new_tables(self):
        # It runs on every boot of the poller, against production.
        sql = re.sub(r"--[^\n]*", "", self.block("schema.sql")).lower()
        self.assertEqual(re.findall(r"create table if not exists (\w+)", sql), ["similar_places", "similar_builds"])
        self.assertNotRegex(sql, r"\balter\b|\bdrop\b|\bupdate\b|\bdelete\b|\binsert\b|\bindex\b|references")


def why(here, there, here_comment, there_comment):
    return {"here": here, "there": there, "here_comment": here_comment, "there_comment": there_comment}


class Routes(AppCase):
    """apptest.seed: cellos is said in t1_c1 to t1_c3 (t1_c2 deleted), abc in
    t1_c4, katzs in t1_c5 and t1_c6."""

    def setUp(self):
        self.q("delete from similar_places")

    def put(self, key, match, rank=1, reasons=None, sub=HOME):
        self.q("insert into similar_places (subreddit, entity_key, rank, match_key, score, reasons) values (%s, %s, %s, %s, 0.5, %s)",
               sub, key, rank, match, Json(reasons or [why("cash only", "cash only", "t1_c3", "t1_c4")]))

    def get(self, path, status=200):
        r = self.client.get(f"/api/restaurants/{path}")
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def test_in_order_with_reasons_and_no_number_for_likeness(self):
        self.put("cellos", "katzs", 2)
        self.put("cellos", "abc", 1)
        found = self.get("cellos/similar")
        self.assertEqual([p["entity_key"] for p in found], ["abc", "katzs"])
        self.assertEqual(found[0]["reasons"], [{"here": "cash only", "there": "cash only"}])
        self.assertEqual(set(found[0]), {"entity_key", "name", "cuisine", "area", "location", "pct", "reasons"})

    def test_a_place_with_none_is_an_empty_list_and_an_unknown_one_a_404(self):
        self.assertEqual(self.get("abc/similar"), [])
        self.get("no such place/similar", 404)

    def test_a_match_no_longer_on_the_board_is_left_out(self):
        self.put("cellos", "merged away", 1)
        self.put("cellos", "abc", 2)
        self.assertEqual([p["entity_key"] for p in self.get("cellos/similar")], ["abc"])

    def test_another_citys_place_of_the_same_name_keeps_to_itself(self):
        self.put("cellos", "abc", sub=LA)
        self.assertEqual(self.get("cellos/similar"), [])

    def test_the_comments_behind_a_match_in_the_reasons_order(self):
        self.put("katzs", "cellos", reasons=[why("cash only", "slice", "t1_c5", "t1_c3"), why("pastrami", "solid", "t1_c6", "t1_c1")])
        said = self.get("katzs/similar/cellos")
        self.assertEqual([m["comment_id"] for m in said["here"]], ["t1_c5", "t1_c6"])
        self.assertEqual([m["comment_id"] for m in said["there"]], ["t1_c3", "t1_c1"])
        self.assertTrue(all(m["permalink"] and m["body"] for m in said["here"] + said["there"]))

    def test_a_comment_deleted_since_is_not_shown(self):
        self.put("katzs", "cellos", reasons=[why("cash only", "slice", "t1_c5", "t1_c2")])
        said = self.get("katzs/similar/cellos")
        self.assertEqual(([m["comment_id"] for m in said["here"]], said["there"]), (["t1_c5"], []))

    def test_a_pair_that_is_not_matched_is_a_404(self):
        self.get("katzs/similar/cellos", 404)

    def test_without_the_table(self):
        self.q("alter table similar_places rename to similar_places_off")
        try:
            self.assertEqual(self.get("cellos/similar"), [])
            self.get("cellos/similar/abc", 404)
        finally:
            self.q("alter table similar_places_off rename to similar_places")


class Stored(AppCase):
    """What similar.py reads of the board and leaves behind."""

    @classmethod
    def setUpClass(cls):
        try:
            import similar
        except ImportError as e:
            raise unittest.SkipTest(f"{e}: pip install -r requirements-similar.txt")
        cls.similar = similar
        super().setUpClass()

    def test_it_reads_what_the_board_counts(self):
        # Every place, few as the seed's people are.
        with mock.patch.object(self.similar, "PLACE_PEOPLE", 1):
            city, everywhere = self.similar.read(self.conn, HOME)
        self.assertEqual(city.people, {"abc": 1, "cellos": 3, "katzs": 2})
        self.assertEqual(sorted(everywhere), ["abc", "cellos", "katzs"])
        self.assertEqual(city.said["katzs", "dish", "pastrami"], {"u5"})
        # A row of the wrong shape reads as nothing said, and what a deleted
        # comment said is counted but never pointed at.
        self.assertEqual({k for k in city.said if k[0] == "cellos"},
                         {("cellos", "said", "slice"), ("cellos", "said", "cash only"), ("cellos", "dish", "slice")})
        self.assertEqual(city.comment["cellos", "slice"][1], "t1_c3")

    def test_a_build_replaces_its_own_city_only(self):
        reasons = [why("a", "b", "t1_c3", "t1_c4")]
        store = self.similar.store
        store(self.conn, LA, {"x": [("y", 0.4, reasons)]}, 0)
        store(self.conn, HOME, {"cellos": [("abc", 0.9, reasons), ("katzs", 0.8, reasons)]}, 0.01)
        store(self.conn, HOME, {"cellos": [("katzs", 0.7, reasons)]}, 0.02)
        self.assertEqual(self.q("select subreddit, entity_key, rank, match_key from similar_places order by 1"),
                         [(LA, "x", 1, "y"), (HOME, "cellos", 1, "katzs")])
        self.assertEqual(self.q("select places, matches, cost_usd::float from similar_builds where subreddit = %s", HOME), [(1, 1, 0.02)])

    def test_nothing_found_leaves_what_was_there(self):
        self.similar.store(self.conn, HOME, {"cellos": [("abc", 0.9, [why("a", "b", "t1_c3", "t1_c4")])]}, 0)
        with self.assertRaises(SystemExit):
            self.similar.store(self.conn, HOME, {}, 0)
        self.assertEqual(self.q("select count(*) from similar_places where subreddit = %s", HOME), [(1,)])


if __name__ == "__main__":
    unittest.main()
