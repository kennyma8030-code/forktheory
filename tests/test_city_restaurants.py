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

    def test_every_city_with_a_loader_has_coordinates(self):
        # A city whose list is loaded is a city whose source names where each
        # place is, so it has a map too: one fetcher and one file per loader.
        import locations
        from app import geo
        self.assertEqual(set(C.SOURCES), set(locations.FETCHERS) - {subreddits.HOME})
        self.assertEqual(set(C.SOURCES), set(geo.FILES) - {subreddits.HOME})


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
        # A postal code cut short goes with its placeholder, and leaves no unit.
        self.assertEqual(C.toronto_address("361 SPADINA AVE None M5T 23"), ("361 SPADINA AVE", None))
        self.assertEqual(C.toronto_street_unit(C.toronto_address("361 SPADINA AVE None M5T 23")[0]),
                         ("361 SPADINA AVE", None))
        self.assertEqual(C.toronto_address("23 Milliken Blvd B18 M1V 5H7"), ("23 Milliken Blvd B18", "M1V 5H7"))

    def test_toronto_street_is_upper_case_without_its_unit(self):
        for raw, street in [("21 DALHOUSIE ST, Flr-MAIN", "21 DALHOUSIE ST"),
                            ("21 Dalhousie St Flr-MAIN", "21 DALHOUSIE ST"),
                            ("300 Borough Dr Unit FC-01", "300 BOROUGH DR"),
                            ("65 Front St W Bsmt-CRU-435B", "65 FRONT ST W"),
                            ("1883 Mcnicoll Ave 1-6", "1883 MCNICOLL AVE"),
                            ("23 Milliken Blvd B18", "23 MILLIKEN BLVD"),
                            ("2900 Warden Ave 224", "2900 WARDEN AVE"),
                            ("100 Yonge St PH", "100 YONGE ST"),
                            ("10 Bay St LL", "10 BAY ST"),
                            ("1122B The Queensway", "1122B THE QUEENSWAY"),
                            ("100 Queen St W", "100 QUEEN ST W"),
                            ("1 St Clair Ave W Unit-3", "1 ST CLAIR AVE W"),
                            ("2766 Victoria Park Ave", "2766 VICTORIA PARK AVE"),
                            ("5 Ste Anne Dr", "5 STE ANNE DR"),
                            ("5 Ste Anne Dr Ste-200", "5 STE ANNE DR"),
                            ("6 Highway 27", "6 HIGHWAY 27"),
                            ("6 Highway 27 Unit-4", "6 HIGHWAY 27"),
                            ("31 The Westway 105", "31 THE WESTWAY"),
                            ("1 Avenue Of The Islands", "1 AVENUE OF THE ISLANDS"),
                            ("", "")]:
            with self.subTest(raw=raw):
                self.assertEqual(C.toronto_street_unit(raw)[0], street)

    def test_toronto_units_compare_across_the_two_systems_spellings(self):
        unit = lambda raw: C.toronto_street_unit(raw)[1]
        self.assertEqual(unit("220 Yonge St Unit-FC12"), "FC12")
        self.assertNotEqual(unit("220 Yonge St Unit-FC12"), unit("220 Yonge St Unit-B105"))
        self.assertEqual(unit("1883 MCNICOLL AVE, Unit-1-6"), unit("1883 Mcnicoll Ave 1-6"))
        self.assertEqual(unit("5 Ste Anne Dr Ste-200"), "200")
        for none in ("100 Queen St W", "2151 St Clair Ave W Bldg-0", "1 Yonge St Bldg--", "5 Ste Anne Dr"):
            with self.subTest(raw=none):
                self.assertIsNone(unit(none))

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

    def toronto(self, *rows):
        with mock.patch.object(C, "_get", return_value=self.dinesafe(*rows)):
            return sorted(C.toronto(), key=lambda r: r["id"])

    @staticmethod
    def rec(est, old, name, address, date, status="Pass", lat="43.65", lng="-79.38"):
        return (est, old, name, address, status, date, lat, lng)

    def test_toronto_carries_coordinates_and_an_id_that_orders_by_age(self):
        out = self.toronto(
            self.rec("001VoAAAAAAAAAAAAA", "10500000", "CAFE", "1 Queen St W Unit-2 M5H 2N2", "2026-05-01"),
            self.rec("001VoAAAAAAAAAAAAA", "10500000", "CAFE", "1 Queen St W Unit-2 M5H 2N2", "2025-05-01"),
            self.rec("001VoBBBBBBBBBBBBB", "None", "NEW PLACE", "2 King St E None M5C 1E9", "2026-06-01",
                     lat="43.649", lng="-79.377"))
        # The table keeps the street as the source writes it; the pin shows it
        # without the unit, in upper case like the other cities.
        self.assertEqual([(r["dba"], r["id"], r["lat"], r["lng"], r["street"], r["pin_street"], r["boro"])
                          for r in out],
                         [("CAFE", "0" + "10500000".zfill(18), "43.65", "-79.38", "1 Queen St W Unit-2",
                           "1 QUEEN ST W", "Toronto"),
                          ("NEW PLACE", "0001VoBBBBBBBBBBBBB", "43.649", "-79.377", "2 King St E", "2 KING ST E",
                           "Toronto")])

    def test_toronto_counts_a_place_copied_into_the_new_system_twice_once(self):
        out = self.toronto(
            self.rec("001VoOLDOLDOLDOLDO", "10600000", "TACO SPOT", "5 BLOOR ST W None M4W 1A8", "2025-06-01"),
            self.rec("001VoNEWNEWNEWNEWN", "10600000", "Taco Spot", "5 Bloor St W None M4W 1A8", "2026-07-01",
                     lat="43.67012"))
        self.assertEqual([(r["dba"], r["street"], r["inspection_date"], r["lat"]) for r in out],
                         [("Taco Spot", "5 Bloor St W", "2026-07-01", "43.67012")])

    def test_toronto_takes_a_places_details_from_the_record_that_came_over_and_its_date_from_any(self):
        # The stale copy the move left behind, still under its old number as
        # its estId, was inspected last; the carried-over record names and
        # pins the place, and the place was last seen on the copy's date.
        out = self.toronto(
            self.rec("10600000", "10600000", "TACO SPOT", "5 BLOOR ST W None M4W 1A8", "2025-10-01", lat="43.6"),
            self.rec("001VoNEWNEWNEWNEWN", "10600000", "Taco Spot", "5 Bloor St W None M4W 1A8", "2025-08-01",
                     lat="43.67"))
        self.assertEqual([(r["id"], r["dba"], r["inspection_date"], r["lat"]) for r in out],
                         [("0" + "10600000".zfill(18), "Taco Spot", "2025-10-01", "43.67")])

    def test_toronto_keeps_a_place_active_on_a_newer_record_that_was_not_carried_over(self):
        # A record the move carried over, last inspected before ACTIVE_SINCE,
        # and the same name at the same door under an old number inspected
        # since: one place, still active, with the carried record's details.
        out = self.toronto(
            self.rec("001VoAAAAAAAAAAAAA", "10500000", "Bar Wellington", "520 Wellington St W None M5V 0P5",
                     "2023-06-01", lat="43.64"),
            self.rec("10900000", "10900000", "BAR WELLINGTON", "520 WELLINGTON ST W None M5V 0P5", "2025-09-01",
                     lat="43.6"))
        self.assertEqual([(r["id"], r["dba"], r["inspection_date"], r["lat"]) for r in out],
                         [("0" + "10500000".zfill(18), "Bar Wellington", "2025-09-01", "43.64")])

    def test_toronto_never_carried_over_places_stay_but_are_pinned_after_the_current_ones(self):
        import locations
        out = self.toronto(
            self.rec("9400000", "9400000", "TACO SPOT", "1 OLD RD None M1A 1A1", "2025-09-01"),
            self.rec("001VoNEWNEWNEWNEWN", "None", "Taco Spot", "5 Bloor St W None M4W 1A8", "2026-07-01"),
            self.rec("001VoCARRIEDCARRIE", "10800000", "Taco Spot", "9 King St W None M5H 1A1", "2026-07-01"))
        self.assertEqual(len(out), 3)
        pins = locations.group_by_name(out, locations.BOXES["FoodToronto"])["taco spot"]
        # Oldest current branch, then the one opened since the move, then the
        # one the move never carried over, whatever its number.
        self.assertEqual([p[2] for p in pins], ["9 KING ST W", "5 BLOOR ST W", "1 OLD RD"])

    def test_toronto_counts_a_place_registered_again_at_its_door_once(self):
        # A unit on one record and none on the other is one door.
        out = self.toronto(
            self.rec("001VoAAAAAAAAAAAAA", "10500000", "BAR WELLINGTON", "520 WELLINGTON ST W, Unit-1 None M5V 0P5",
                     "2025-04-01"),
            self.rec("001VoBBBBBBBBBBBBB", "None", "Bar Wellington", "520 Wellington St W None M5V 0P5",
                     "2026-08-01", lat="43.64351"),
            self.rec("001VoCCCCCCCCCCCCC", "None", "Bar Wellington", "9 Other St None M5V 0P5", "2026-08-01"))
        self.assertEqual([(r["id"], r["street"], r["inspection_date"], r["lat"]) for r in out],
                         [("0" + "10500000".zfill(18), "520 Wellington St W", "2026-08-01", "43.64351"),
                          ("0001VoCCCCCCCCCCCCC", "9 Other St", "2026-08-01", "43.65")])

    def test_toronto_keeps_two_units_of_one_building_apart(self):
        out = self.toronto(
            self.rec("001VoAAAAAAAAAAAAA", "None", "TIM HORTONS", "220 Yonge St Unit-FC12 M5B 2H1", "2026-05-01"),
            self.rec("001VoBBBBBBBBBBBBB", "None", "Tim Hortons", "220 Yonge St Unit-B105 M5B 2H1", "2026-06-01"))
        self.assertEqual([r["street"] for r in out], ["220 Yonge St Unit-FC12", "220 Yonge St Unit-B105"])
        # On the map each shows its unit, so the street is not listed twice.
        self.assertEqual([r["pin_street"] for r in out], ["220 YONGE ST UNIT-FC12", "220 YONGE ST UNIT-B105"])

    def test_toronto_pins_a_place_where_a_merged_record_has_coordinates(self):
        # The record that names the place has none; the stale copy does, and
        # its street goes with them.
        out = self.toronto(
            self.rec("10600000", "10600000", "TACO SPOT", "5 BLOOR ST W None M4W 1A8", "2025-06-01", lat="43.67",
                     lng="-79.39"),
            self.rec("001VoNEWNEWNEWNEWN", "10600000", "Taco Spot", "7 Bloor St W None M4W 1A8", "2026-07-01",
                     lat="", lng=""))
        self.assertEqual([(r["dba"], r["street"], r["lat"], r["lng"], r["pin_street"]) for r in out],
                         [("Taco Spot", "7 Bloor St W", "43.67", "-79.39", "5 BLOOR ST W")])

    def test_toronto_never_matches_records_on_a_blank_address(self):
        out = self.toronto(
            self.rec("001VoAAAAAAAAAAAAA", "None", "FOOD TRUCK", "", "2026-05-01"),
            self.rec("001VoBBBBBBBBBBBBB", "None", "Food Truck", "", "2026-06-01"))
        self.assertEqual(len(out), 2)

    def test_toronto_drops_a_place_only_when_its_latest_inspection_closed_it(self):
        # A closure order is an inspection's outcome: a place is closed when
        # its latest inspection, on whichever of its records, closed it.
        out = self.toronto(
            self.rec("001VoSHUTSHUTSHUTS", "10700000", "GONE", "9 Bay St None M5J 2X2", "2026-01-01", "Closed"),
            self.rec("001VoOPENOPENOPENO", "None", "Cafe", "1 A St None M5J 2X2", "2025-01-01", "Closed"),
            self.rec("10750000", "10750000", "CAFE", "1 A ST None M5J 2X2", "2024-06-01"),
            self.rec("001VoBACKBACKBACKB", "None", "Back", "2 B St None M5J 2X2", "2025-01-01", "Closed"),
            self.rec("001VoBACKBACKBACKB", "None", "Back", "2 B St None M5J 2X2", "2025-03-01"))
        self.assertEqual(sorted(r["dba"] for r in out), ["Back"])

if __name__ == "__main__":
    unittest.main()
