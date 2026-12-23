"""The neighborhood filter: where a place's neighborhood comes from
(app/hoods.py, neighborhoods.py) and what ?hood= does to the lists, the pins,
the filter's own values and /api/names.

The pure checks run anywhere; the rest need TEST_DATABASE_URL (tests/pgtest.py)."""

import json
import unittest
from unittest import mock

from psycopg2.errors import UndefinedTable

import apptest
import test_app_rating
from apptest import AppCase

import neighborhoods
import subreddits
from app import geo, hoods, queries
from app.routers import public

HOME = subreddits.HOME
LA = "FoodLosAngeles"


class Reading(unittest.TestCase):
    """What a commenter's hint says (neighborhoods.named, choose)."""

    def test_one_neighborhood_however_it_is_written(self):
        for hint, name in (("LES", "Lower East Side"), ("the lower east side", "Lower East Side"),
                           ("UWS", "Upper West Side"), ("the East Village", "East Village"), ("FiDi", "Financial District"),
                           ("Hells Kitchen", "Hell's Kitchen"), ("K-Town", "Koreatown"), ("Bedford-Stuyvesant", "Bed-Stuy"),
                           ("Williamsburg, Brooklyn", "Williamsburg"), ("5th Ave, Park Slope", "Park Slope"),
                           ("the village", "Greenwich Village"), ("Chelsea Market", "Chelsea"),
                           ("East Williamsburg", "East Williamsburg"), ("Murray Hill, Queens", "Murray Hill, Queens"),
                           ("Arthur Ave, Bronx", "Arthur Avenue"), ("Williamsburg, near the Lorimer stop", "Williamsburg")):
            with self.subTest(hint=hint):
                self.assertEqual(neighborhoods.named(hint), [name])

    def test_what_is_not_a_neighborhood_is_nothing(self):
        for hint in ("Brooklyn", "Manhattan", "NYC", "downtown", "46th Street", "38 Mott St", "Flushing Ave",
                     "near Times Square", "10 min walk from Chelsea", "Chinatown, Boston", "Long Island",
                     "Queens Village", "Waldorf Astoria", "upstairs", ""):
            with self.subTest(hint=hint):
                self.assertEqual(neighborhoods.named(hint), [])

    def test_the_spellings_are_added_up_and_two_names_share_a_vote(self):
        self.assertEqual(neighborhoods.choose({"East Village": 5, "LES": 3, "Lower East Side": 3}), "Lower East Side")
        self.assertEqual(neighborhoods.choose({"LES/East Village": 4, "East Village": 1}), "East Village")
        self.assertEqual(neighborhoods.choose({"Greenpoint/Williamsburg": 1}), "Greenpoint")
        self.assertIsNone(neighborhoods.choose({"Brooklyn": 9, "2nd Ave": 1}))

    def test_a_name_with_branches_gets_the_one_by_its_pin(self):
        katz = {"DeKalb Market": 40, "LES": 30}
        self.assertEqual(neighborhoods.choose(katz), "Downtown Brooklyn")
        self.assertEqual(neighborhoods.choose(katz, "Manhattan"), "Lower East Side")
        # A pin nobody's comments bear out is the doubtful one.
        self.assertEqual(neighborhoods.choose({"West Village": 43, "Arthur Avenue": 1}, "Bronx"), "West Village")

    def test_the_committed_file_holds_only_names_the_filter_groups(self):
        with open(hoods.FILES[HOME], encoding="utf-8") as f:
            data = json.load(f)
        self.assertGreater(len(data), neighborhoods.MIN_PLACES)
        self.assertLessEqual(set(data.values()), set(hoods.BOROUGH))
        self.assertEqual((data["katzs delicatessen"], data["lindustrie pizzeria"]), ("Lower East Side", "Williamsburg"))

    def test_a_thin_read_does_not_overwrite_the_file(self):
        with mock.patch.object(neighborhoods, "read", return_value={"a": {"LES": 1}}), \
                mock.patch.dict(hoods.FILES, {HOME: "/nowhere/at/all.json"}):
            with self.assertRaises(SystemExit):
                neighborhoods.write(HOME)


class Grouping(unittest.TestCase):
    def test_a_neighborhood_is_in_one_area_with_every_place_counted(self):
        known = {"a": "Astoria", "b": "Astoria", "c": "Astoria", "d": "SoHo", "e": "SoHo", "f": "SoHo", "g": "SoHo",
                 "h": "Noho", "i": "Flushing", "j": "Flushing", "k": "Flushing"}
        # Two of Astoria's have a Manhattan licence; it is in Queens all the same.
        places = [(k, "Manhattan" if k in "ab" else None) for k in known] + [("unknown", "Bronx")]
        self.assertEqual(hoods.grouped(HOME, places, known), [
            {"area": "Queens", "hoods": [{"name": "Astoria", "n": 3}, {"name": "Flushing", "n": 3}]},
            {"area": "Manhattan", "hoods": [{"name": "SoHo", "n": 4}]}])

    def test_areas_of_one_neighborhood_each_are_no_areas(self):
        towns = ("Pasadena", "Burbank", "Torrance")
        known = {f"{t}{i}": t for t in towns for i in range(3)}
        known.update({f"v{i}": "Venice" for i in range(4)})
        known.update({f"e{i}": "Echo Park" for i in range(5)})
        places = [(k, name if name in towns else "Los Angeles") for k, name in known.items()]
        got = hoods.grouped(LA, places, known)
        self.assertEqual([g["area"] for g in got], [""])
        self.assertEqual([h["name"] for h in got[0]["hoods"]], ["Echo Park", "Venice", "Burbank", "Pasadena", "Torrance"])

    def test_no_more_than_the_cap(self):
        known = {f"{n}-{i}": f"Hood {n}" for n in range(200) for i in range(3)}
        got = hoods.grouped(LA, [(k, "Los Angeles") for k in known], known)
        self.assertEqual(sum(len(g["hoods"]) for g in got), hoods.MAX_HOODS)


class Labels(unittest.TestCase):
    """The other cities' lookup, with the database faked."""

    def setUp(self):
        hoods.forget()
        self.addCleanup(hoods.forget)

    def test_read_once_and_a_missing_table_is_no_neighborhoods(self):
        rows = mock.Mock(return_value=[{"name_key": "a", "neighborhood": "Venice"}])
        self.assertEqual(hoods.lookup(None, LA, rows), {"a": "Venice"})
        self.assertEqual(hoods.inside(None, LA, "venice", rows), {"a"})
        rows.assert_called_once()
        conn, gone = mock.Mock(), mock.Mock(side_effect=UndefinedTable())
        self.assertEqual(hoods.lookup(conn, "austinfood", gone), {})
        self.assertEqual(hoods.lookup(conn, "austinfood", gone), {})
        conn.rollback.assert_called_once()
        gone.assert_called_once()

    def test_a_row_names_the_lookups_and_asks_the_comments_only_for_the_rest(self):
        with mock.patch.dict(hoods._FROM_FILE, {HOME: {"a": "SoHo"}}), \
                mock.patch.object(queries, "top_neighborhoods",
                                  return_value=[{"entity_key": "b", "name": "chinatown"},
                                                {"entity_key": "d", "name": "at the bar"}]) as ask:
            for _ in range(2):
                # What is no neighborhood of the city is left out, and one that is reads as the filter does.
                self.assertEqual(hoods.names(None, HOME, ["a", "b", "c", "d"], None), {"a": "SoHo", "b": "Chinatown"})
        # Asked once, "c" too, of which they said nothing.
        self.assertEqual([c.args[2] for c in ask.call_args_list], [["b", "c", "d"]])

    def test_a_city_with_no_neighborhoods_shows_what_is_said(self):
        with mock.patch.object(queries, "top_neighborhoods", return_value=[{"entity_key": "b", "name": "RiNo"}]):
            self.assertEqual(hoods.names(None, "denverfood", ["b"], mock.Mock(return_value=[])), {"b": "RiNo"})


class HoodCase(AppCase):
    def setUp(self):
        hoods.forget()
        queries.forget_rating_ready()
        public._HOODS_CACHE.clear()
        self.addCleanup(hoods.forget)

    def known(self, **names):
        patch = mock.patch.dict(hoods._FROM_FILE, {HOME: names})
        patch.start()
        self.addCleanup(patch.stop)

    def get(self, url):
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()


class Ledger(HoodCase):
    """?hood= on the ledger, over apptest's seed."""

    def test_a_list_keeps_its_places_in_the_citys_order(self):
        url = "/api/ledger?category=top&window=7"
        whole = self.get(url)
        keys = [i["entity_key"] for i in whole["items"]]
        self.assertGreater(len(keys), 2)
        self.known(**{keys[0]: "SoHo", keys[-1]: "SoHo", keys[1]: "Tribeca"})
        kept = self.get(url + "&hood=%20soho%20")
        self.assertEqual([i["entity_key"] for i in kept["items"]], [keys[0], keys[-1]])
        self.assertEqual((kept["total"], kept["hood"], whole["hood"]), (2, "soho", None))
        self.assertEqual({i["neighborhood"] for i in kept["items"]}, {"SoHo"})
        self.assertEqual(kept["items"][0]["current"], whole["items"][0]["current"])
        self.assertEqual(self.get(url + "&hood=Nowhere")["total"], 0)
        self.assertIsNone(self.get(url + "&hood=%20")["hood"])
        self.assertEqual(self.client.get(url + "&hood=" + "x" * 81).status_code, 422)


class Boards(HoodCase):
    """?hood= on the boards and what counts them, over the rating tests' seed:
    alpha and beta, both on the Highest rated board."""

    @classmethod
    def setUpClass(cls):
        with mock.patch.object(apptest, "seed", test_app_rating.seed):
            super().setUpClass()

    def test_with_a_map_area_a_place_must_be_in_both(self):
        self.known(alpha="SoHo", beta="SoHo")
        pins = {HOME: {"alpha": [[40.7, -74.0, "", ""]], "beta": [[41.5, -73.0, "", ""]]}}
        with mock.patch.object(geo, "_LOCATIONS", pins):
            for url in ("/api/ledger?window=30", "/api/boards?window=30"):
                got = self.get(url + "&hood=SoHo&bbox=-74.1,40.6,-73.9,40.8")
                self.assertEqual([i["entity_key"] for i in got["items"]], ["alpha"])

    def test_a_board_and_its_pins_are_kept_alike(self):
        self.known(beta="Red Hook")
        self.assertEqual(self.get("/api/boards")["total"], 2)
        got = self.get("/api/boards?hood=red%20hook")
        self.assertEqual(([i["entity_key"] for i in got["items"]], got["total"], got["hood"]), (["beta"], 1, "red hook"))
        with mock.patch.object(geo, "_LOCATIONS", {HOME: {k: [[40.7, -74.0, "", ""]] for k in ("alpha", "beta")}}):
            for url in ("/api/boards/pins?", "/api/ledger/pins?window=30&"):
                self.assertEqual([p[:2] for p in self.get(url + "hood=Red%20Hook")], [[1, "beta"]])

    def test_the_filters_values_count_what_the_board_then_holds(self):
        self.known(alpha="Red Hook", beta="Red Hook", gone="Red Hook")
        with mock.patch.object(hoods, "MIN_PLACES", 2):
            got = self.get("/api/neighborhoods")
        # "gone" is in the file and no longer on the board.
        self.assertEqual(got, [{"area": "Brooklyn", "hoods": [{"name": "Red Hook", "n": 2}]}])
        self.assertEqual(self.get("/api/boards?hood=Red%20Hook")["total"], 2)
        self.assertEqual(self.get("/api/neighborhoods?subreddit=FoodToronto"), [])

    def test_another_citys_come_from_its_labels(self):
        self.q("insert into place_labels (subreddit, name_key, neighborhood) values (%s, 'alpha', 'Venice')", LA)
        try:
            self.assertEqual(self.get(f"/api/ledger?hood=Venice&subreddit={LA}")["items"], [])
            self.assertEqual(self.get("/api/ledger?hood=Venice")["items"], [])
            self.assertEqual(hoods._labels[LA][1], {"alpha": "Venice"})
        finally:
            self.q("delete from place_labels")

    def test_names_end_with_the_percent_and_the_neighborhood(self):
        self.known(alpha="SoHo")
        rows = {r[0]: r for r in self.get("/api/names?min_mentions=1&v=3")}
        self.assertEqual({len(r) for r in rows.values()}, {9})
        # 15 for and 6 against (test_app_rating.seed); beta has too few voices.
        self.assertEqual(rows["alpha"][7:], [71, "SoHo"])
        self.assertEqual(rows["beta"][7:], [None, None])


if __name__ == "__main__":
    unittest.main()
