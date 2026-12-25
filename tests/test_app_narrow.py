"""What keeps a list to some of its places besides an area: a price, being
open now and what people go for (app/narrow.py), on the lists and their pins.

The pure checks run anywhere; the rest need TEST_DATABASE_URL (tests/pgtest.py)."""

import json
import re
import unittest
from unittest import mock

import apptest
import test_app_rating
from apptest import AppCase
from fakes import ROOT

import subreddits
from app import geo, narrow, queries

HOME = subreddits.HOME
WEEK = {d: ["12:00-15:00", "17:00-02:00"] for d in narrow.DAYS} | {"mon": [], "sun": ["00:00-24:00"]}
SAT, SUN, MON, TUE = 5, 6, 0, 1


class Hours(unittest.TestCase):
    def test_open_from_the_first_minute_to_the_one_before_the_last(self):
        for day, at, want in ((TUE, "11:59", False), (TUE, "12:00", True), (TUE, "14:59", True), (TUE, "15:00", False),
                              (TUE, "17:00", True), (TUE, "23:59", True)):
            with self.subTest(day=day, at=at):
                self.assertEqual(narrow.open_at(WEEK, day, at), want)

    def test_a_night_runs_into_the_next_day_and_no_further(self):
        # Wednesday's small hours are Tuesday's night; Monday was shut.
        self.assertTrue(narrow.open_at(WEEK, 2, "01:59"))
        self.assertFalse(narrow.open_at(WEEK, 2, "02:00"))
        self.assertFalse(narrow.open_at(WEEK, TUE, "01:00"))
        # Sunday's day ends at midnight; Monday's own is shut.
        self.assertTrue(narrow.open_at(WEEK, SUN, "00:00"))
        self.assertFalse(narrow.open_at(WEEK, MON, "00:00"))
        self.assertTrue(narrow.open_at({"sun": ["20:00-03:00"]}, MON, "02:00"))

    def test_the_pages_clock_is_the_lists(self):
        with open(f"{ROOT}/frontend/src/lib/details.ts", encoding="utf-8") as f:
            page = dict(re.findall(r'^  (\w+): "(America/\w+)",$', f.read(), re.M))
        self.assertEqual(page, narrow.ZONES)


class Lists(AppCase):
    """Over the rating tests' seed: alpha and beta, both on every list here."""

    URLS = ("/api/ledger?window=30", "/api/boards?window=30")

    @classmethod
    def setUpClass(cls):
        with mock.patch.object(apptest, "seed", test_app_rating.seed):
            super().setUpClass()

    def setUp(self):
        queries.forget_rating_ready()
        self.q("delete from restaurant_details")

    def put(self, key, field, value, sub=HOME):
        self.q("""insert into restaurant_details (subreddit, entity_key, field, value, source_url, confidence, checked_at)
                  values (%s, %s, %s, %s, 'https://diner.example/', 'high', now())""", sub, key, field, value)

    def keys(self, url):
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200, r.text)
        return [i["entity_key"] for i in r.json()["items"]]

    def test_a_price_keeps_the_places_known_to_be_it(self):
        self.put("alpha", "price_tier", "$$")
        self.put("beta", "price_tier", "$$", sub="FoodToronto")
        for url in self.URLS:
            with self.subTest(url=url):
                self.assertEqual(set(self.keys(url)), {"alpha", "beta"})
                got = self.client.get(url, params={"price": "$$"}).json()
                self.assertEqual(([i["entity_key"] for i in got["items"]], got["total"], got["price"]), (["alpha"], 1, "$$"))
                self.assertEqual(self.client.get(url, params={"price": "$"}).json()["total"], 0)
                self.assertEqual(self.client.get(url, params={"price": "cheap"}).status_code, 422)

    def test_open_now_goes_by_the_citys_clock(self):
        self.put("alpha", "hours", json.dumps(WEEK))
        self.put("beta", "hours", json.dumps({d: ["09:00-11:00"] for d in narrow.DAYS}))
        for clock, want in (({"day": TUE, "at": "13:00"}, ["alpha"]), ({"day": TUE, "at": "10:00"}, ["beta"]),
                            ({"day": TUE, "at": "16:00"}, [])):
            with mock.patch.object(queries, "city_clock", return_value=clock):
                for url in self.URLS:
                    with self.subTest(url=url, clock=clock):
                        self.assertEqual(self.keys(url + "&open_now=true"), want)

    def test_the_clock_is_a_day_and_a_time(self):
        got = queries.city_clock(self.conn, "America/Denver", lambda c, sql, a: dict(zip(("day", "at"), self.q(sql, *a)[0])))
        self.assertIn(got["day"], range(7))
        self.assertRegex(got["at"], r"^[0-2]\d:[0-5]\d$")

    def test_what_two_people_went_for(self):
        """One person twice, one who warns people off, and a tag that only
        starts like one are none of them two people."""
        rows = self.q("""select m.id, r.entity_key, r.person, r.voice from rating_mentions r join mentions m on m.id = r.mention_id
                         where r.voice is not null order by r.entity_key, r.person, m.id""")
        by = {}
        for i, key, person, voice in rows:
            if voice != "neg":
                by.setdefault(key, {}).setdefault(person, i)
        against, key = next((i, key) for i, key, _, voice in rows if voice == "neg")
        self.assertEqual(key, "alpha")
        alpha, beta = list(by["alpha"].values()), list(by["beta"].values())
        self.addCleanup(self.q, "update mentions set tags = null")
        for i, tags in ((beta[0], ["Date Night"]), (beta[1], ["romantic", "slice"]), (beta[2], ["wine bar"]),
                        (alpha[0], ["cocktails", "beer hall"]), (against, ["cocktails"]), (alpha[1], ["up to date"])):
            self.q("update mentions set tags = %s where id = %s", json.dumps(tags), i)
        for url in self.URLS:
            with self.subTest(url=url):
                self.assertEqual(self.keys(url + "&good=date"), ["beta"])
                self.assertEqual(self.keys(url + "&good=drinks"), [])
                self.assertEqual(self.keys(url + "&good=date&good=drinks"), [])
        self.assertEqual(self.client.get(self.URLS[0] + "&good=lunch").status_code, 422)

    def test_the_pins_are_the_lists(self):
        self.put("beta", "price_tier", "$")
        where = {HOME: {k: [[40.7, -74.0, "", ""]] for k in ("alpha", "beta")}}
        with mock.patch.object(geo, "_LOCATIONS", where):
            for url in ("/api/boards/pins", "/api/ledger/pins?window=30"):
                with self.subTest(url=url):
                    r = self.client.get(url + ("&" if "?" in url else "?") + "price=%24")
                    self.assertEqual([p[:2] for p in r.json()], [[1, "beta"]])


if __name__ == "__main__":
    unittest.main()
