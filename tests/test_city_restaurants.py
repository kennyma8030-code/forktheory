"""The other cities' restaurant lists: parsing, grouping, and the load the
poller starts (which needs the throwaway database, tests/pgtest.py). No network."""

import os
import unittest
from unittest import mock

from fakes import ROOT
import pgtest

import city_restaurants as C
import restaurants
import subreddits


class Table(unittest.TestCase):
    def test_schema_sql_creates_the_table_the_loader_creates(self):
        with open(os.path.join(ROOT, "schema.sql"), encoding="utf-8") as f:
            self.assertIn(C.TABLE_SQL, f.read().replace("\r\n", "\n"))

    def test_new_york_is_not_loaded_here(self):
        self.assertNotIn(subreddits.HOME, C.SOURCES)
        for sub in C.SOURCES:
            subreddits.city(sub)


class Addresses(unittest.TestCase):
    def test_austin_splits_street_city_and_zip(self):
        self.assertEqual(C.austin_address("4301 W William Cannon Dr Ste B180 Austin, TX 78749-1480"),
                         ("4301 W William Cannon Dr Ste B180", "Austin", "78749"))
        self.assertEqual(C.austin_address("11200 Lakeline Mall Dr Cedar Park, TX 78613-1500"),
                         ("11200 Lakeline Mall Dr", "Cedar Park", "78613"))
        self.assertEqual(C.austin_address("8500 E US 290 HWY WB SVRD AUSTIN, TX 78754"),
                         ("8500 E US 290 HWY WB SVRD", "Austin", "78754"))
        self.assertEqual(C.austin_address("somewhere unparsed"), ("somewhere unparsed", None, None))

    def test_toronto_drops_the_unit_placeholder_and_keeps_the_postal_code(self):
        self.assertEqual(C.toronto_address("1871 O'Connor Dr None M4A 1X1"), ("1871 O'Connor Dr", "M4A 1X1"))
        self.assertEqual(C.toronto_address("100 Queen St W 2 M5H 2N2"), ("100 Queen St W 2", "M5H 2N2"))
        self.assertEqual(C.toronto_address("no postal code"), ("no postal code", None))
        self.assertEqual(C.toronto_address("19C Finch Ave W None None"), ("19C Finch Ave W", None))

    def test_toronto_street_is_upper_case_without_its_unit(self):
        for raw, street in [("21 DALHOUSIE ST, Flr-MAIN", "21 DALHOUSIE ST"),
                            ("21 Dalhousie St Flr-MAIN", "21 DALHOUSIE ST"),
                            ("300 Borough Dr Unit FC-01", "300 BOROUGH DR"),
                            ("65 Front St W Bsmt-CRU-435B", "65 FRONT ST W"),
                            ("1883 Mcnicoll Ave 1-6", "1883 MCNICOLL AVE"),
                            ("23 Milliken Blvd B18", "23 MILLIKEN BLVD"),
                            ("2900 Warden Ave 224", "2900 WARDEN AVE"),
                            ("1122B The Queensway", "1122B THE QUEENSWAY"),
                            ("100 Queen St W", "100 QUEEN ST W"),
                            ("6 Highway 27", "6 HIGHWAY 27"),
                            ("361 SPADINA AVE None M5T 23", "361 SPADINA AVE")]:
            with self.subTest(raw=raw):
                self.assertEqual(C.toronto_street(raw), street)


class Rows(unittest.TestCase):
    def test_branches_collapse_to_one_name_and_a_dozen_is_a_chain(self):
        places = [C._row("Joe's Pizza", "Chicago", f"{n} W Madison St", "60601", "Restaurant", "2026-01-0%d" % (n % 9 + 1))
                  for n in range(C.CHAIN_LOCATIONS)] + [C._row("JOES PIZZA #2", "Evanston", "1 Main St", "60201", "Restaurant", None),
                                                        C._row("Solo Cafe", "Chicago", "5 State St", "60601", None, "2025-05-05")]
        rows = {r[2]: r for r in C.rows_for("chicagofood", "test", restaurants.group_by_name(places))}
        self.assertEqual(set(rows), {"joes pizza", "joes pizza 2", "solo cafe"})
        sub, name, key, category, areas, n, _addresses, chain, last, source = rows["joes pizza"]
        self.assertEqual((sub, name, category, areas, n, chain, last, source),
                         ("chicagofood", "Joe's Pizza", "Restaurant", ["Chicago"], C.CHAIN_LOCATIONS, True, "2026-01-09", "test"))
        self.assertEqual(rows["solo cafe"][3:9], (None, ["Chicago"], 1, rows["solo cafe"][6], False, "2025-05-05"))
        self.assertIsNone(rows["joes pizza 2"][8])                    # no inspection date is no date, not ""


def source(sub, calls, n=1, fail=None):
    """A faked source for `sub`: n places, or `fail` raised."""
    def fetch():
        calls.append(sub)
        if fail:
            raise fail
        return [C._row(f"{sub} Diner {i}", "Somewhere", "1 Main St", "00000", "Restaurant", "2026-01-01")
                for i in range(n)]
    return ("test source", fetch)


class EnsureLoaded(pgtest.PgCase):
    """The poller loads a city's list once, and never fetches for a city
    that has one. The sources are always faked."""

    def test_only_cities_with_a_source_and_no_rows_are_loaded(self):
        calls = []
        # SystemExit is what the Los Angeles source raises when its layer is gone.
        fake = {"chicagofood": source("chicagofood", calls), "FoodLosAngeles": source("FoodLosAngeles", calls),
                "austinfood": source("austinfood", calls, fail=OSError("source is down")),
                "FoodToronto": source("FoodToronto", calls, fail=SystemExit("no inventory was found"))}
        self.q("""insert into city_restaurants (subreddit, name, name_key, source)
                  values ('FoodLosAngeles', 'Already Here', 'already here', 'earlier') returning 1""")
        lines = []
        names = ["FoodNYC", "FoodLosAngeles", "FoodSanDiego", "austinfood", "chicagofood", "FoodToronto"]
        with mock.patch.object(C, "SOURCES", fake), mock.patch.object(C, "MIN_NAMES", 1):
            self.assertEqual(C.ensure_loaded(names, connect=pgtest.connect, log=lines.append), {"chicagofood": 1})
            # Los Angeles has rows, San Diego and New York have no source here, Austin's and Toronto's are down.
            self.assertEqual(calls, ["austinfood", "chicagofood", "FoodToronto"])
            for sub in ("austinfood", "FoodToronto"):
                self.assertTrue(any(f"r/{sub}: LIST NOT LOADED" in line for line in lines), sub)
            self.assertEqual(C.ensure_loaded(["chicagofood", "FoodLosAngeles"], connect=pgtest.connect,
                                             log=lines.append), {})
            self.assertEqual(calls, ["austinfood", "chicagofood", "FoodToronto"])       # nothing fetched again
        self.assertEqual(sorted(self.q("select subreddit, name from city_restaurants")),
                         [("FoodLosAngeles", "Already Here"), ("chicagofood", "chicagofood Diner 0")])

    def test_a_list_too_short_to_be_a_city_is_not_loaded(self):
        # A source that answers with nothing, or a page of it, is a failure:
        # loaded, it would count as the city's list on every later boot.
        calls, lines = [], []
        fake = {"chicagofood": source("chicagofood", calls, n=0), "austinfood": source("austinfood", calls, n=3)}
        with mock.patch.object(C, "SOURCES", fake), mock.patch.object(C, "MIN_NAMES", 5):
            self.assertEqual(C.ensure_loaded(["chicagofood", "austinfood"], connect=pgtest.connect,
                                             log=lines.append), {})
        self.assertEqual(self.q("select count(*) from city_restaurants"), [(0,)])
        self.assertEqual(sum("LIST NOT LOADED (TooFew" in line for line in lines), 2)

    def test_the_callers_connection_is_never_used(self):
        # The poller's own connection is not passed in at all; the ones
        # opened here are closed again, none held across a download.
        opened = []

        def connect():
            opened.append(pgtest.connect())
            return opened[-1]

        def fetch():
            self.assertTrue(all(c.closed for c in opened))
            return [C._row("A Diner", "Somewhere", "1 Main St", "00000", None, None)]
        with mock.patch.object(C, "SOURCES", {"chicagofood": ("test source", fetch)}), \
                mock.patch.object(C, "MIN_NAMES", 1):
            self.assertEqual(C.ensure_loaded(["chicagofood"], connect=connect, log=lambda _: None),
                             {"chicagofood": 1})
        self.assertEqual(len(opened), 2)
        self.assertTrue(all(c.closed for c in opened))


class Unreachable(unittest.TestCase):
    """No database: the load must survive one that cannot be reached."""

    def test_a_database_that_is_down_is_logged_and_nothing_is_fetched(self):
        calls, lines = [], []

        def connect():
            raise OSError("connection refused")
        with mock.patch.object(C, "SOURCES", {"chicagofood": source("chicagofood", calls)}):
            self.assertEqual(C.ensure_loaded(["chicagofood"], connect=connect, log=lines.append), {})
        self.assertEqual(calls, [])
        self.assertIn("could not see which lists are missing", lines[0])

    def test_a_connection_lost_before_the_load_costs_only_that_city(self):
        calls, lines = [], []
        conns = [mock.MagicMock()]
        conns[0].cursor.return_value.__enter__.return_value.fetchall.return_value = []

        def connect():
            if conns:
                return conns.pop()
            raise OSError("connection refused")
        fake = {"chicagofood": source("chicagofood", calls), "austinfood": source("austinfood", calls)}
        with mock.patch.object(C, "SOURCES", fake), mock.patch.object(C, "MIN_NAMES", 1):
            self.assertEqual(C.ensure_loaded(["chicagofood", "austinfood"], connect=connect, log=lines.append), {})
        self.assertEqual(calls, ["chicagofood", "austinfood"])
        self.assertEqual(sum("LIST NOT LOADED (OSError" in line for line in lines), 2)


class Coordinates(unittest.TestCase):
    """What the fetchers carry for locations.py, without changing the table's rows."""

    def test_austin_pins_the_newest_row_that_has_coordinates_with_its_own_street(self):
        rows = [  # newest first, as the query orders them
            {"facility_id": "1", "restaurant_name": "Cafe", "address": "2 New St Austin, TX 78701",
             "inspection_date": "2026-02-01"},
            {"facility_id": "1", "restaurant_name": "Cafe", "address": "1 Old St Austin, TX 78701",
             "inspection_date": "2025-02-01", "lat": "30.3", "lng": "-97.7"},
            {"facility_id": "1", "restaurant_name": "Cafe", "address": "0 Older St Austin, TX 78701",
             "inspection_date": "2024-02-01", "lat": "30.9", "lng": "-97.9"},
        ]
        with mock.patch.object(C, "_socrata", return_value=iter(rows)):
            (row,) = C.austin()
        self.assertEqual((row["lat"], row["lng"], row["pin_street"]), ("30.3", "-97.7", "1 Old St"))
        self.assertEqual(row["street"], "2 New St")        # the table keeps the newest

    def test_chicago_falls_back_to_an_older_row_for_coordinates_only_when_the_licence_is_kept(self):
        def r(lic, date, addr, lat=None, kind="Restaurant", results="Pass"):
            return {"license_": lic, "aka_name": f"Place {lic}", "facility_type": kind, "address": addr,
                    "inspection_date": date, "results": results, "latitude": lat,
                    "longitude": "-87.6" if lat else None}
        rows = [r("1", "2026-03-01", "9 NEW ST"), r("1", "2025-03-01", "8 OLD ST", "41.9"),
                r("2", "2026-03-01", "1 X ST", None, "School"), r("2", "2025-03-01", "1 X ST", "41.8", "School"),
                r("3", "2026-03-01", "3 Y ST", None, results="Out of Business"),
                r("3", "2025-03-01", "3 Y ST", "41.8")]
        with mock.patch.object(C, "_socrata", return_value=iter(rows)):
            out = C.chicago()
        self.assertEqual([x["id"] for x in out], ["1"])
        self.assertEqual((out[0]["lat"], out[0]["pin_street"], out[0]["street"]), ("41.9", "8 OLD ST", "9 NEW ST"))

    def test_los_angeles_asks_for_geometry_only_when_told_to(self):
        urls = []

        def get(url, *a, **k):
            urls.append(url)
            return b'{"features": []}'
        with mock.patch.object(C, "la_service", return_value="http://x/0"), mock.patch.object(C, "_get", get):
            C.los_angeles()
            C.los_angeles(geometry=True)
        self.assertIn("returnGeometry=false", urls[0])
        self.assertIn("returnGeometry=true", urls[1])

    @staticmethod
    def dinesafe(*rows):
        """A DineSafe dump with these rows, in the columns toronto() reads."""
        import csv
        import io
        out = io.StringIO()
        writer = csv.writer(out)        # quotes the old system's "21 DALHOUSIE ST, Flr-MAIN"
        writer.writerow(["estId", "oldEstId", "estName", "address", "inspectionStatus", "inspectionDate",
                         "latitude", "longitude"])
        writer.writerows(rows)
        # The real dump starts with a byte-order mark, which toronto() strips.
        return ("\ufeff" + out.getvalue()).encode("utf-8")

    def test_toronto_carries_coordinates_and_the_old_number_as_its_id(self):
        dump = self.dinesafe(
            ("001VoAAAAAAAAAAAAA", "10500000", "CAFE", "1 Queen St W Unit-2 M5H 2N2", "Pass", "2026-05-01",
             "43.65", "-79.38"),
            ("001VoAAAAAAAAAAAAA", "10500000", "CAFE", "1 Queen St W Unit-2 M5H 2N2", "Pass", "2025-05-01",
             "43.65", "-79.38"),
            ("001VoBBBBBBBBBBBBB", "None", "NEW PLACE", "2 King St E None M5C 1E9", "Pass", "2026-06-01",
             "43.649", "-79.377"))
        with mock.patch.object(C, "_get", return_value=dump):
            out = sorted(C.toronto(), key=lambda r: r["dba"])
        # The table keeps the street as the source writes it; the pin shows it
        # without the unit, in upper case like the other cities.
        self.assertEqual([(r["dba"], r["id"], r["lat"], r["lng"], r["street"], r["pin_street"], r["boro"])
                          for r in out],
                         [("CAFE", "10500000", "43.65", "-79.38", "1 Queen St W Unit-2", "1 QUEEN ST W", "Toronto"),
                          ("NEW PLACE", "001VoBBBBBBBBBBBBB", "43.649", "-79.377", "2 King St E", "2 KING ST E",
                           "Toronto")])

    def test_toronto_counts_a_place_copied_into_the_new_system_twice_once(self):
        # The same place under two new estIds shares its old number: one
        # location, as it was last inspected.
        dump = self.dinesafe(
            ("001VoOLDOLDOLDOLDO", "10600000", "TACO SPOT", "5 BLOOR ST W None M4W 1A8", "Pass", "2025-06-01",
             "43.67", "-79.39"),
            ("001VoNEWNEWNEWNEWN", "10600000", "Taco Spot", "5 Bloor St W None M4W 1A8", "Pass", "2026-07-01",
             "43.67012", "-79.38995"))
        with mock.patch.object(C, "_get", return_value=dump):
            out = C.toronto()
        self.assertEqual([(r["dba"], r["street"], r["inspection_date"], r["lat"]) for r in out],
                         [("Taco Spot", "5 Bloor St W", "2026-07-01", "43.67012")])

    def test_toronto_folds_a_stale_copy_into_the_record_that_came_over(self):
        # The copy the move left behind, still under its old number as its
        # estId, is the carried-over place even when its last inspection is
        # the later one.
        dump = self.dinesafe(
            ("10600000", "10600000", "TACO SPOT", "5 BLOOR ST W None M4W 1A8", "Pass", "2025-10-01",
             "43.67", "-79.39"),
            ("001VoNEWNEWNEWNEWN", "10600000", "Taco Spot", "5 Bloor St W None M4W 1A8", "Pass", "2025-08-01",
             "43.67012", "-79.38995"))
        with mock.patch.object(C, "_get", return_value=dump):
            out = C.toronto()
        self.assertEqual([(r["id"], r["dba"], r["inspection_date"], r["pin_last"]) for r in out],
                         [("10600000", "Taco Spot", "2025-08-01", False)])

    def test_toronto_keeps_a_place_never_carried_over_but_pins_it_last(self):
        # Not being carried over is no proof of closing, so the place stays,
        # marked for locations.py to pin only when its name has nothing newer.
        dump = self.dinesafe(
            ("9400000", "9400000", "TACO SPOT", "1 OLD RD None M1A 1A1", "Pass", "2025-09-01", "43.7", "-79.3"),
            ("001VoNEWNEWNEWNEWN", "None", "Taco Spot", "5 Bloor St W None M4W 1A8", "Pass", "2026-07-01",
             "43.67", "-79.39"))
        with mock.patch.object(C, "_get", return_value=dump):
            out = sorted(C.toronto(), key=lambda r: r["id"])
        self.assertEqual([(r["id"], r["pin_last"]) for r in out],
                         [("001VoNEWNEWNEWNEWN", False), ("9400000", True)])

    def test_toronto_counts_a_place_registered_again_at_its_address_once(self):
        # A new record for the same name at the same street, written in the
        # other system's case and with a unit, is the same location: its
        # latest record's details, and the oldest record's id for its age.
        dump = self.dinesafe(
            ("001VoAAAAAAAAAAAAA", "10500000", "BAR WELLINGTON", "520 WELLINGTON ST W, Unit-1 None M5V 0P5", "Pass",
             "2025-04-01", "43.6435", "-79.3990"),
            ("001VoBBBBBBBBBBBBB", "None", "Bar Wellington", "520 Wellington St W None M5V 0P5", "Pass",
             "2026-08-01", "43.64351", "-79.39901"),
            ("001VoCCCCCCCCCCCCC", "None", "Bar Wellington", "9 Other St None M5V 0P5", "Pass", "2026-08-01",
             "43.65", "-79.40"))
        with mock.patch.object(C, "_get", return_value=dump):
            out = sorted(C.toronto(), key=lambda r: r["street"])
        self.assertEqual([(r["id"], r["street"], r["inspection_date"], r["lat"]) for r in out],
                         [("10500000", "520 Wellington St W", "2026-08-01", "43.64351"),
                          ("001VoCCCCCCCCCCCCC", "9 Other St", "2026-08-01", "43.65")])

    def test_toronto_still_drops_a_place_whose_latest_inspection_closed_it(self):
        # Unchanged from before coordinates: a closure order at the latest
        # inspection leaves the place out.
        dump = self.dinesafe(
            ("001VoSHUTSHUTSHUTS", "10700000", "GONE", "9 Bay St None M5J 2X2", "Closed", "2026-01-01",
             "43.64", "-79.37"))
        with mock.patch.object(C, "_get", return_value=dump):
            self.assertEqual(C.toronto(), [])

if __name__ == "__main__":
    unittest.main()
