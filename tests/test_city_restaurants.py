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


def lic(bfn, kind, trade, address, no_unit=None, x=3140000, y=1690000, entity="Some Company LLC"):
    """One licence as Denver's table gives it."""
    return {"BFN": bfn, "LICENSE_TYPE": kind, "TRADE_NAME": trade, "ENTITY_NAME": entity, "ADDRESS": address,
            "AddressNoUnit": no_unit if no_unit is not None else address, "ZIP": "80202-1234",
            "X_COORD": x, "Y_COORD": y}


def denver_page(*licences, error=None):
    """The ArcGIS answer for a page of Denver's licence table."""
    import json
    if error:
        return json.dumps({"error": error}).encode()
    return json.dumps({"features": [{"attributes": a} for a in licences]}).encode()


def by_key(rows):
    out = {}
    for r in rows:
        out.setdefault(C.extract.normalize_entity(r["dba"]), []).append(r)
    return out


class Denver(unittest.TestCase):
    """Denver's licences: its grid coordinates, its doors and its names."""

    def test_the_state_plane_point_is_where_the_city_puts_it(self):
        # Liquor licences the city serves both in its grid and reprojected to
        # degrees (ODC_BUSN_LIQUORLICENSES_P, outSR=2877 and outSR=4326).
        for (x, y), (lat, lng) in [((3144294.9999254644, 1686905.9999999702), (39.71824091145025, -104.98705669357159)),
                                   ((3158333.0000646412, 1694887.0001140535), (39.73992203241226, -104.93697946899557)),
                                   ((3140929.0000957996, 1692612.0000708997), (39.733956565249414, -104.99891010409378))]:
            got = C.colorado_central(x, y)
            self.assertAlmostEqual(got[0], lat, places=7)
            self.assertAlmostEqual(got[1], lng, places=7)
        self.assertEqual(C.colorado_central(None, 1686906), (None, None))
        self.assertEqual(C.colorado_central(0, 0), (None, None))

    def test_a_door_is_one_however_its_licences_spell_it_unless_both_say_otherwise(self):
        def door(address, no_unit=None):
            return C.denver_door(address, no_unit or address)
        self.assertEqual(door("8601 W CROSS DR F4", "8601 W CROSS DR"), ("8601", "W", "CROSS", "F4"))
        self.assertTrue(C.same_door(door("8601 W CROSS"), door("8601 W CROSS DR F4", "8601 W CROSS DR")))
        self.assertTrue(C.same_door(door("701 E 6TH Ave"), door("701 E 6TH AVE")))
        self.assertTrue(C.same_door(door("1085 BROADWAY"), door("1085 N BROADWAY")))      # one leaves it out
        self.assertFalse(C.same_door(door("1085 N BROADWAY"), door("1085 S BROADWAY")))
        self.assertFalse(C.same_door(door("701 E 6TH AVE"), door("703 E 6TH AVE")))
        self.assertTrue(C.same_door(door("535 16TH  110", "535 16TH"), door("535 16TH ST 110", "535 16TH ST")))
        self.assertFalse(C.same_door(door("535 16TH ST 110", "535 16TH ST"), door("535 16TH ST 240", "535 16TH ST")))
        self.assertFalse(C.same_door(door("8900 PENA BLVD BC-45", "8900 PENA BLVD"),
                                     door("8900 PENA BLVD BC-43", "8900 PENA BLVD")))

    def test_the_company_around_a_name_is_dropped(self):
        for raw, name in [("Sadboy Creamery LLC", "Sadboy Creamery"), ("Dijlah Restaurant LLC.", "Dijlah Restaurant"),
                          ("Jordans Deli LLC,", "Jordans Deli"), ("Foo Bar Inc LLC", "Foo Bar"),
                          ("7-ELEVEN, INC.", "7-ELEVEN"), ("Wendy's Properties, LLC", "Wendy's"),
                          ("SIDHU, INC & 7-ELEVEN,INC.", "7-ELEVEN"), ("Prime Now LLC- ZDV1", "Prime Now"),
                          ("O&B, LLC d/b/a Koco Street Food", "Koco Street Food"),
                          ("POWANCO INC dba Taste of Thailand", "Taste of Thailand"),
                          ("Denver Biscuit Co.", "Denver Biscuit Co."), ("Noodles Company", "Noodles Company"),
                          ("LLC", ""), (None, "")]:
            self.assertEqual(C.denver_name(raw), name, raw)

    def test_a_licence_for_several_concepts_names_each_of_them(self):
        self.assertEqual(C.denver_names("Beckon/Major Tom"), ["Beckon", "Major Tom"])
        self.assertEqual(C.denver_names("Atomic Cowboy/Denver Biscuit Co./Fat Sully's NY Pizza"),
                         ["Atomic Cowboy", "Denver Biscuit Co.", "Fat Sully's NY Pizza"])
        self.assertEqual(C.denver_names("DENCHU/DEN BAR; Kizaki at Denchu/Den Bar"),
                         ["DENCHU", "DEN BAR", "Kizaki", "Den Bar"])
        self.assertEqual(C.denver_names("SIDEBAR/REVISION COFFEE AT SIDEBAR"), ["SIDEBAR", "REVISION COFFEE"])
        # A slash beside a hotel, a hospital, a venue, a caterer, a fuel stop
        # or a company, or before only the city, leaves the name whole.
        for name in ("N/A", "MUSEUM OF CONTEMPORARY ART/DENVER", "VIB BY BEST WESTERN DENVER/RINO",
                     "HI/JH Speer Colorado LP", "HAMPTON INN & SUITES DENVER AIRPORT/GATEWAY PARK",
                     "PRESBYTERIAN/ST. LUKE'S MEDICAL CENTER", "Sodexo/Liberty Global", "JAS Food Mart / Conoco",
                     "DRI/MAPLE 20TH STREET STATION", "EXDO EVENT CENTER/TRACKS", "Hotel Teatro/The Nickel",
                     "Joe's Pizza"):
            self.assertEqual(C.denver_names(name), [name])

    def test_two_licences_for_one_door_are_one_location_and_its_units_and_directions_count(self):
        rows = C.denver_rows([
            lic("2024-BFN-0027388", "Retail Food", "Fontana Sushi", "8601 W CROSS DR F4", "8601 W CROSS DR",
                3114491.97, 1649478.29),
            lic("2008-BFN-1037639", "Combined License", "FONTANA SUSHI", "8601 W  CROSS ", None, 3114804, 1649146),
            lic("2023-BFN-0032205", "Retail Food", "Fontana Sushi", "534 E ALAMEDA AVE"),
            lic("2023-BFN-0000001", "Retail Food", "Torchy's Tacos", "1085 N BROADWAY"),
            lic("2023-BFN-0000002", "Retail Food", "Torchy's Tacos", "1085 S BROADWAY"),
            lic("2023-BFN-0000003", "Retail Food", "Admirals Club", "8900 PENA BLVD BC-45", "8900 PENA BLVD"),
            lic("2023-BFN-0000004", "Retail Food", "Admirals Club", "8900 PENA BLVD BC-43", "8900 PENA BLVD"),
            lic("2015-BFN-0004352", "Combined License", "Beckon/Major Tom", "2843 LARIMER ST")])
        by = by_key(rows)
        self.assertEqual(sorted(by), ["admirals club", "beckon", "fontana sushi", "major tom", "torchys tacos"])
        cross, alameda = by["fontana sushi"]
        # The older licence is the one kept, its coordinates with its own address.
        self.assertEqual((cross["id"], cross["street"], cross["cuisine_description"]),
                         ("2008-BFN-1037639", "8601 W CROSS", "Combined License"))
        self.assertEqual((cross["lat"], cross["lng"]), C.colorado_central(3114804, 1649146))
        self.assertEqual((cross["boro"], cross["zipcode"], cross["inspection_date"]), ("Denver", "80202", None))
        self.assertEqual(alameda["street"], "534 E ALAMEDA AVE")
        self.assertEqual(len(by["torchys tacos"]), 2)
        self.assertEqual(len(by["admirals club"]), 2)
        self.assertEqual(by["beckon"][0]["street"], by["major tom"][0]["street"])

    def test_a_commissary_never_takes_a_restaurants_pin_and_is_not_a_location(self):
        rows = C.denver_rows([
            # The commissary licence is the older, and still the restaurant's own wins the door.
            lic("2023-BFN-0050804", "Retail Food - Commissary", "SNOWFOX", "890 S MONACO STREET PKWY"),
            lic("2026-BFN-0010984", "Retail Food", "SNOWFOX", "890 S MONACO STREET PKWY 5", "890 S MONACO STREET PKWY"),
            lic("2023-BFN-0046245", "Retail Food - Commissary", "SNOWFOX", "2727 W EVANS AVE"),
            lic("2025-BFN-0028213", "Retail Food - Commissary", "Wild Taco", "1701 N BRYANT ST"),
            lic("2025-BFN-0028214", "Retail Food - Commissary", "Wild Taco", "707 N FEDERAL BLVD")])
        by = by_key(rows)
        (snowfox,) = by["snowfox"]
        self.assertEqual((snowfox["street"], snowfox["cuisine_description"]), ("890 S MONACO STREET PKWY 5", "Retail Food"))
        self.assertIsNotNone(snowfox["lat"])
        (truck,) = by["wild taco"]
        self.assertEqual((truck["street"], truck["zipcode"], truck["lat"], truck["lng"]), ("", None, None, None))
        groups = restaurants.group_by_name(rows)
        self.assertEqual(groups["snowfox"]["addresses"][0]["address"], "890 S MONACO STREET PKWY 5")
        self.assertEqual(len(groups["snowfox"]["addresses"]), 1)
        self.assertEqual(groups["wild taco"]["addresses"], [])           # a listed name, at no address
        self.assertEqual(C.rows_for("denverfood", "test", groups)[1][5], 1)

    def test_shops_and_institutional_kitchens_are_left_out_and_counters_inside_them_stay(self):
        lines = []
        rows = C.denver_rows([
            lic("1", "Retail Food", "Safeway Store 1614", "1 A ST"), lic("2", "Combined License", "7-ELEVEN #39504B", "2 A ST"),
            lic("3", "Retail Food", "Federal Shell", "3 A ST"), lic("4", "Retail Food", "Walgreens 00356", "4 A ST"),
            lic("5", "Combined License", "Joes Liquor Store", "5 A ST"), lic("6", "Retail Food", "Prime Now LLC- ZDV1", "6 A ST"),
            lic("7", "Retail Food", "Denver Health Medical Ctr", "7 A ST"),
            lic("8", "Retail Food", "Starbucks", "8 A ST", entity="Target Corporation"),
            lic("9", "Retail Food", "Crab Shell Cajun Seafood", "9 A ST"),
            lic("10", "Retail Food", "Oumi Sushi Sprouts 320", "10 A ST"),
            lic("11", "Retail Food", "The Crawford Hotel", "11 A ST"),
            lic("12", "Retail Food", None, "12 A ST", entity="99 INCORPORATED")], log=lines.append)
        self.assertEqual(sorted(by_key(rows)), ["crab shell cajun seafood", "crawford hotel", "oumi sushi sprouts 320",
                                                "starbucks"])
        self.assertEqual(lines, ["  left out 7 licences: not somewhere to eat",
                                 "  left out 1 licences: no name but a company's"])

    def test_a_licence_with_no_trade_name_is_listed_under_its_company_without_the_llc(self):
        (row,) = C.denver_rows([lic("1", "Retail Food", None, "1201 E COLFAX AVE 101", entity="Sadboy Creamery LLC")])
        self.assertEqual(row["dba"], "Sadboy Creamery")

    def test_the_fetch_pages_and_an_error_or_a_thin_answer_is_refused(self):
        urls = []

        def get(url, *a, **k):
            urls.append(url)
            return denver_page(lic("1", "Retail Food", "A Diner", "1 MAIN ST"))
        with mock.patch.object(C, "_get", get):
            self.assertEqual([r["dba"] for r in C.denver()], ["A Diner"])
        self.assertEqual(len(urls), 1)                     # a short page is the last
        with mock.patch.object(C, "_get", return_value=denver_page(error={"code": 400})):
            with self.assertRaises(SystemExit):
                C.denver()
        with mock.patch.object(C, "_get", get):
            with self.assertRaises(C.TooFew):
                C.checked(restaurants.group_by_name(C.denver()))


if __name__ == "__main__":
    unittest.main()
