"""What was looked up on a restaurant's own site, as the detail endpoint gives
it: `researched`, null for a place nobody looked up and where the table is
absent. Every number and link here is made up.

The database tests need TEST_DATABASE_URL (tests/pgtest.py).
"""

import json
import unittest
from unittest import mock

from apptest import AppCase, build_views
import subreddits
from app import queries

HOME = subreddits.HOME
WEEK = {d: ["11:00-22:00"] for d in ("mon", "tue", "wed", "thu", "fri", "sat")} | {"sun": []}


class Wiring(unittest.TestCase):
    def test_an_absent_table_is_not_read(self):
        # Whether it is there is remembered, by this case for the next as well.
        queries.forget_tables_ready()
        self.addCleanup(queries.forget_tables_ready)
        never = mock.Mock(side_effect=AssertionError("queried"))
        self.assertEqual(queries.researched_details(mock.Mock(), HOME, "k", never, mock.Mock(return_value=False)), {})


class Details(AppCase):
    def setUp(self):
        self.q("delete from restaurant_details")

    def put(self, key, field, value, sub=HOME, branch=None):
        self.q("""insert into restaurant_details (subreddit, entity_key, field, value, source_url,
                                                  confidence, checked_at, branch_address)
                  values (%s, %s, %s, %s, 'https://diner.example/visit', 'high', '2026-12-23T12:00:00Z', %s)""",
               sub, key, field, value, branch)

    def researched(self, key="cellos"):
        r = self.client.get(f"/api/restaurants/{key}")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["researched"]


class Researched(Details):
    def test_each_detail_with_its_source_date_and_branch(self):
        self.put("cellos", "phone", "212-555-0123", branch="1 MADE UP ST, Manhattan")
        self.put("cellos", "hours", json.dumps(WEEK))
        self.put("cellos", "dishes", json.dumps(["Plain slice"]))
        found = self.researched()
        self.assertEqual(found["hours"]["value"], WEEK)
        self.assertEqual(found["dishes"]["value"], ["Plain slice"])
        self.assertIsNone(found["website"])
        self.assertIsNone(found["price_tier"])
        phone = found["phone"]
        self.assertTrue(phone.pop("checked_at").startswith("2026-12-23T12:00"))
        self.assertEqual(phone, {"value": "212-555-0123", "source_url": "https://diner.example/visit",
                                 "branch_address": "1 MADE UP ST, Manhattan"})

    def test_a_place_nobody_looked_up_is_null(self):
        self.put("cellos", "price_tier", "$")
        self.assertIsNone(self.researched("katzs"))

    def test_a_list_row_carries_the_price_looked_up(self):
        def price():
            r = self.client.get("/api/ledger/entity", params={"key": "cellos"})
            self.assertEqual(r.status_code, 200, r.text)
            return r.json()["price_tier"]

        self.assertIsNone(price())
        self.put("cellos", "price_tier", "$$$", sub="FoodLosAngeles")
        self.assertIsNone(price())
        self.put("cellos", "price_tier", "$$")
        self.assertEqual(price(), "$$")

    def test_another_citys_place_of_the_same_name_keeps_to_itself(self):
        self.put("cellos", "price_tier", "$", sub="FoodLosAngeles")
        self.assertIsNone(self.researched())


class Merged(Details):
    """A place decided to be another after its details were stored."""

    def test_details_stay_behind_until_they_are_loaded_under_the_kept_name(self):
        self.put("abc", "price_tier", "$$")
        self.q("insert into alias_overrides (entity_key, resolved_key, note) values ('abc', 'cellos', 't')")
        build_views(self.conn)
        # Not followed: it may be one branch's, and "cellos" the whole chain (SPEC.md, researched details).
        self.assertIsNone(self.researched())
        # How the ones to load again are found.
        behind = self.q("""select d.entity_key, o.resolved_key from restaurant_details d
                           join alias_overrides o using (subreddit, entity_key) where o.resolved_key <> o.entity_key""")
        self.assertEqual(behind, [("abc", "cellos")])
        self.put("cellos", "price_tier", "$$")
        self.assertEqual(self.researched()["price_tier"]["value"], "$$")


if __name__ == "__main__":
    unittest.main()
