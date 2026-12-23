"""The other cities' restaurant lists: parsing, grouping, and the load the
poller starts (which needs the throwaway database, tests/pgtest.py). No network."""

import os
import unittest
from unittest import mock

from fakes import ROOT
import pgtest

import city_restaurants as C
import restaurants
import streets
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

    def test_toronto_reads_a_building_named_after_the_street_as_no_part_of_it(self):
        # Toronto's types are the words DineSafe ends a street with, not every
        # type the other cities know: "Ctr" and "Plz" there are buildings.
        self.assertEqual(C.TORONTO_STREET_TYPES, frozenset(
            "ST AVE RD BLVD DR CRES CRT CRCT CRCL CIR CIRCT WAY PL SQ LANE LN TRL GDNS HTS PKWY TER GATE GT GRN GRV "
            "MALL PARK PK LINE WALK ROW PATH QUAY ESPLANADE QUEENSWAY KINGSWAY BOARDWALK CROSS MEWS WHARF PROMENADE "
            "WOOD HILL".split()))
        self.assertLessEqual(C._NOT_TORONTO_TYPES, set(streets.TYPES.values()))
        for raw in ("220 Yonge St Eaton Ctr", "200 Bay St Royal Bank Plz", "1 Front St W Union Pt",
                    "161 Bay St BCE Place", "100 King St W First Canadian Ct"):
            with self.subTest(raw=raw):
                self.assertEqual(C.toronto_street_unit(raw)[0], " ".join(raw.upper().split()[:4 if " W " in raw else 3]))
        self.assertLessEqual(streets.HIGHWAYS, set(streets.TYPES.values()))


class SanDiego(unittest.TestCase):
    """The county's permit list: which permits are places, and one row per place."""

    @staticmethod
    def permit(rid, name, kind="Restaurant Food Facility", address="3002 IMPERIAL AVE", city="SAN DIEGO",
               zipcode="92102-4128"):
        return {"record_id": rid, "record_name": name, "business_type": kind, "address": address,
                "city": city, "zip": zipcode}

    def fetch(self, permits):
        with mock.patch.object(C, "_socrata", return_value=iter(permits)) as socrata:
            out = C.san_diego()
        self.assertEqual(socrata.call_args[0][0], C.SAN_DIEGO)
        # The dataset keeps every permit since 2002: only those in force are asked for.
        self.assertIn("active_permit = true", socrata.call_args[0][2])
        return out

    def test_only_permits_that_serve_the_public_are_places(self):
        out = self.fetch([self.permit("DEH2002-FFPP-1", "FILIPPIS PIZZA GROTTO"),
                          self.permit("DEH2003-FFPP-2", "SAIGON COFFEE", "Low Risk Food Facility", "3994 30TH ST"),
                          self.permit("DEH2004-FFMP-3", "TACOS EL PRIMO", "Mobile Food Facility Prep Unit", "1 A ST"),
                          self.permit("DEH2005-FFPP-4", "BALBOA ELEMENTARY", "School Processing Food Facility"),
                          self.permit("DEH2006-FFPP-5", "QUICK STOP", "Pre-Packaged Retail Market"),
                          self.permit("DEH2007-FCFO-6", "GRANDMAS JAM", "Class A Cottage Food Operation"),
                          self.permit("DEH2008-FFPP-7", "A NEW KIND OF KITCHEN", "Some Type Added Later"),
                          self.permit("DEH2009-FFPP-8", "  ")])
        self.assertEqual([r["dba"] for r in out], ["FILIPPIS PIZZA GROTTO", "SAIGON COFFEE", "TACOS EL PRIMO"])

    def test_a_home_kitchen_is_not_listed_at_all(self):
        # A private home: neither its address nor its name may reach the site.
        out = self.fetch([self.permit("DEH2024-FFPP-1", "VEES MALAYSIAN KITCHEN", "Microenterprise Home Kitchen",
                                      "5240 GREAT MEADOW DR"),
                          self.permit("DEH2024-FCFO-2", "GRANDMAS JAM", "Class B Cottage Food Operation", "1 HOME CT")])
        self.assertEqual(out, [])
        for kind in ("Microenterprise Home Kitchen", "Class A Cottage Food Operation", "Class B Cottage Food Operation"):
            self.assertNotIn(kind, C.SAN_DIEGO_SERVES)

    def test_a_truck_keeps_its_name_but_not_its_commissarys_address(self):
        out = self.fetch([self.permit("DEH2019-FFMP-1", "LA PERLA", "Mobile Food Facility Prep Unit", "4637 MARKET ST"),
                          self.permit("DEH2020-FFMP-2", "LA PERLA", "Limited Food Prep Cart", "1680 HILLTOP DR",
                                      "CHULA VISTA"),
                          self.permit("DEH2021-FFMP-3", "TACOS EL PRIMO", "Mobile Food Facility Prep Unit",
                                      "4637 MARKET ST"),
                          self.permit("DEH2022-FFPP-4", "TACOS EL PRIMO", address="2100 LOGAN AVE")])
        groups = restaurants.group_by_name(out)
        self.assertEqual(set(groups), {"la perla", "tacos el primo"})
        # Two trucks of one name are one row, with no address, no area and nothing to geocode.
        self.assertEqual((groups["la perla"]["addresses"], groups["la perla"]["boroughs"]), ([], set()))
        self.assertEqual([(r["street"], r["boro"], r["zipcode"], r["geocode_street"]) for r in out
                          if r["dba"] == "LA PERLA"], [("", None, None, "")])
        (sub, _, _, _, areas, n, addresses, *_rest) = [r for r in C.rows_for("FoodSanDiego", "t", groups)
                                                       if r[2] == "la perla"][0]
        self.assertEqual((areas, n, addresses), (None, 1, "[]"))
        # A truck beside a restaurant of the same name adds nothing to it.
        self.assertEqual([a["address"] for a in groups["tacos el primo"]["addresses"]], ["2100 LOGAN AVE"])

    def test_a_row_carries_the_city_title_cased_the_zip_and_the_permit(self):
        (row,) = self.fetch([self.permit("DEH2002-FFPP-1", "MAL AL SHAM", address="388  E MAIN ST STE 4",
                                         city="EL CAJON ")])
        self.assertEqual((row["dba"], row["boro"], row["street"], row["zipcode"], row["cuisine_description"],
                          row["id"], row["inspection_date"], row["lat"], row["geocode_street"]),
                         ("MAL AL SHAM", "El Cajon", "388 E MAIN ST STE 4", "92102", "Restaurant Food Facility",
                          "DEH2002-FFPP-1", None, None, "388 E MAIN ST"))
        self.assertEqual(row["geocode_unit"], "4")         # for locations.accepted

    def test_the_address_splits_into_number_and_street_and_unit(self):
        for raw, want in (("5664 MISSION CENTER RD 401", ("5664 MISSION CENTER RD", "401")),
                          ("5664 MISSION CENTER RD", ("5664 MISSION CENTER RD", "")),
                          ("16719 BERNARDO CENTER DR A", ("16719 BERNARDO CENTER DR", "A")),
                          ("100 MAIN ST STE 200", ("100 MAIN ST", "200")),
                          ("100 MAIN ST #7", ("100 MAIN ST", "7")),
                          ("1410 N COAST HIGHWAY 101", ("1410 N COAST HIGHWAY 101", "")),
                          ("642 SOUTH COAST HWY 101 B", ("642 SOUTH COAST HWY 101", "B")),
                          ("12841 EL CAMINO REAL", ("12841 EL CAMINO REAL", "")),
                          # A street with no suffix ends before a unit with a digit or a lone letter...
                          ("609 BROADWAY B", ("609 BROADWAY", "B")),
                          ("6965 EL CAMINO REAL 104", ("6965 EL CAMINO REAL", "104")),
                          ("100 BROADWAY STE 5", ("100 BROADWAY", "5")),
                          ("123 STATE ROUTE 76", ("123 STATE ROUTE 76", "")),
                          # ...but not before a direction that is part of its name.
                          ("1652 CAMINO DEL RIO N", ("1652 CAMINO DEL RIO N", "")),
                          ("1652 CAMINO DEL RIO N FS16", ("1652 CAMINO DEL RIO N", "FS16")),
                          ("  2707 boston ave  K14 ", ("2707 BOSTON AVE", "K14")),
                          # The mall the county writes "PZ" for is a street type like any other.
                          ("689 PARKWAY PZ", ("689 PARKWAY PZ", ""))):
            with self.subTest(raw=raw):
                self.assertEqual(C.san_diego_address(raw), want)

    def test_a_direction_after_the_type_stays_on_the_streets_that_have_one(self):
        # Hotel Circle South is not Hotel Circle North: sent without its S the
        # geocoder may answer on either.
        for raw, want in (("635 HOTEL CIR S", ("635 HOTEL CIR S", "")),
                          ("500 HOTEL CIRCLE N 12", ("500 HOTEL CIRCLE N", "12")),
                          ("100 HARBOR DR N", ("100 HARBOR DR N", "")),
                          ("1838 COAST HIGHWAY S", ("1838 COAST HIGHWAY S", "")),
                          # After a highway's number as well, and before a suite.
                          ("937 COAST HWY 101 S", ("937 COAST HWY 101 S", "")),
                          ("937 COAST HWY 101 S B", ("937 COAST HWY 101 S", "B")),
                          ("13480 EVENING CREEK DR N 150", ("13480 EVENING CREEK DR N", "150")),
                          ("635 HOTEL CIR", ("635 HOTEL CIR", "")),
                          # On any other street the letter is a suite, and so it is
                          # where the street has its direction in front already.
                          ("6061 EL CAJON BLVD E", ("6061 EL CAJON BLVD", "E")),
                          ("10450 FRIARS RD S", ("10450 FRIARS RD", "S")),
                          ("879 W HARBOR DR E", ("879 W HARBOR DR", "E")),
                          ("401 N COAST HWY E", ("401 N COAST HWY", "E"))):
            with self.subTest(raw=raw):
                self.assertEqual(C.san_diego_address(raw), want)

    def test_the_splitter_knows_every_street_type_the_matcher_knows(self):
        # One table: a type only the matcher knew was split as a street with none.
        import locations
        self.assertIs(locations._STREET_TYPES, streets.TYPES)
        for kind in streets.TYPES:
            with self.subTest(kind=kind):
                self.assertEqual(C.san_diego_address(f"1 MAIN {kind} B"), (f"1 MAIN {kind}", "B"))
        self.assertEqual(C.san_diego_address("2445 HOTEL CIRCLE 12"), ("2445 HOTEL CIRCLE", "12"))

    def test_the_same_number_on_a_directed_street_and_its_plain_one_is_two_places(self):
        name = "HARBOR FISH"
        out = self.fetch([self.permit("DEH2002-FFPP-1", name, address="100 HARBOR DR"),
                          self.permit("DEH2003-FFPP-2", name, address="100 HARBOR DR N"),
                          self.permit("DEH2004-FFPP-3", name, address="100 HARBOR DR N 5")])
        # The N is the street's, so the second is a branch, and the third its suite.
        self.assertEqual([(r["id"], r["geocode_street"], r["geocode_unit"]) for r in out],
                         [("DEH2002-FFPP-1", "100 HARBOR DR", ""), ("DEH2003-FFPP-2", "100 HARBOR DR N", "")])
        (g,) = restaurants.group_by_name(out).values()
        self.assertEqual(len(g["addresses"]), 2)

    def test_one_address_is_one_place_unless_both_permits_name_different_units(self):
        name = "OLD TOWN MEXICAN CAFE"
        out = self.fetch([self.permit("DEH2002-FFPP-1", name, address="5664 MISSION CENTER RD"),
                          self.permit("DEH2003-FFPP-2", name, "Retail Market with Deli", "5664  MISSION CENTER RD 401"),
                          self.permit("DEH2004-FFPP-3", name, address="1 PLAZA WAY A"),
                          self.permit("DEH2005-FFPP-4", name, address="1 PLAZA WAY B"),
                          self.permit("DEH2006-FFPP-5", name, address="1 PLAZA WAY A"),
                          self.permit("DEH2007-FFPP-6", name, address="1 PLAZA WAY"),
                          self.permit("DEH2008-FFPP-7", name, address="5664 MISSION CENTER RD", city="EL CAJON")])
        # A suite on one permit and none on the other is one place; two
        # suites in one plaza are two; the same street in another city is another place.
        self.assertEqual([r["id"] for r in out], ["DEH2002-FFPP-1", "DEH2004-FFPP-3", "DEH2005-FFPP-4", "DEH2008-FFPP-7"])
        (g,) = restaurants.group_by_name(out).values()
        self.assertEqual(len(g["addresses"]), 4)

    def test_san_diego_has_a_source(self):
        self.assertIn("FoodSanDiego", C.SOURCES)
        self.assertIs(C.SOURCES["FoodSanDiego"][1], C.san_diego)


class Merged(unittest.TestCase):
    def test_keys_tied_by_any_chain_of_groups_are_one_list_and_the_rest_their_own(self):
        got = C._merged("abcdef", [("a", "b"), ("c",), ("b", "d"), ("e", "f"), ()])
        self.assertEqual(sorted(sorted(g) for g in got), [["a", "b", "d"], ["c"], ["e", "f"]])
        self.assertEqual(C._merged([], []), [])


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

    def test_toronto_counts_a_place_once_with_and_without_its_buildings_name(self):
        out = self.toronto(
            self.rec("001VoAAAAAAAAAAAAA", "None", "Sushi Counter", "220 Yonge St None M5B 2H1", "2026-05-01"),
            self.rec("10910000", "10910000", "SUSHI COUNTER", "220 YONGE ST EATON CTR None M5B 2H1", "2025-06-01"))
        self.assertEqual([(r["dba"], r["pin_street"], r["inspection_date"]) for r in out],
                         [("Sushi Counter", "220 YONGE ST", "2026-05-01")])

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

    def test_toronto_counts_a_place_closed_and_passed_on_one_day_as_closed(self):
        out = self.toronto(
            # Closed by order and passed on its latest day, in either order of rows.
            self.rec("001VoPASSFIRSTPASS", "None", "Pass First", "3 C St None M5J 2X2", "2026-02-01"),
            self.rec("001VoPASSFIRSTPASS", "None", "Pass First", "3 C St None M5J 2X2", "2026-02-01", "Closed"),
            self.rec("001VoSHUTFIRSTSHUT", "None", "Shut First", "4 D St None M5J 2X2", "2026-02-01", "Closed"),
            self.rec("001VoSHUTFIRSTSHUT", "None", "Shut First", "4 D St None M5J 2X2", "2026-02-01"),
            # The order on one record of a place and the pass on the other.
            self.rec("10800000", "10800000", "TWO COPIES", "5 E ST None M5J 2X2", "2026-02-01", "Closed"),
            self.rec("001VoCOPYCOPYCOPYC", "10800000", "Two Copies", "5 E St None M5J 2X2", "2026-02-01"),
            # A pass on a later day is a place open again.
            self.rec("001VoLATERLATERLAT", "None", "Open Again", "6 F St None M5J 2X2", "2026-02-01", "Closed"),
            self.rec("001VoLATERLATERLAT", "None", "Open Again", "6 F St None M5J 2X2", "2026-02-02"))
        self.assertEqual([r["dba"] for r in out], ["Open Again"])

def lic(bfn, kind, trade, address, no_unit=None, x=3140000, y=1690000, entity="Some Company LLC"):
    """One licence as Denver's table gives it."""
    return {"BFN": bfn, "LICENSE_TYPE": kind, "TRADE_NAME": trade, "ENTITY_NAME": entity, "ADDRESS": address,
            "AddressNoUnit": no_unit if no_unit is not None else address, "ZIP": "80202-1234",
            "X_COORD": x, "Y_COORD": y}


def arcgis_page(*attributes, error=None, more=False):
    """The ArcGIS answer for a page of a layer or table."""
    import json
    if error:
        return json.dumps({"error": error}).encode()
    return json.dumps({"features": [{"attributes": a} for a in attributes],
                       "exceededTransferLimit": more}).encode()


def by_key(rows):
    out = {}
    for r in rows:
        out.setdefault(C.extract.normalize_entity(r["dba"]), []).append(r)
    return out


FEET = 3937 / 1200      # US survey feet in a metre, the grid's unit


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

    def test_a_unit_is_its_tokens_without_its_label(self):
        unit = C.denver_unit
        self.assertEqual(unit("5075 LEETSDALE DR UNIT C", "5075 LEETSDALE DR"), unit("5075 LEETSDALE DR C", "5075 LEETSDALE DR"))
        self.assertEqual(unit("1 BROADWAY  B100", "1 BROADWAY "), unit("1 N BROADWAY 100B", "1 N BROADWAY"))
        self.assertEqual(unit("1201 16TH ST #100", "1201 16TH ST"), frozenset({"100"}))
        self.assertIsNone(unit("1745 -61 WAZEE ST ", "1745 -61 WAZEE ST"))
        self.assertTrue(C.units_agree(unit("200 N QUEBEC St 800-119", "200 N QUEBEC St"), frozenset({"800"})))
        self.assertTrue(C.units_agree(unit("2817 E 3RD AVE F&G", "2817 E 3RD AVE"), frozenset({"F"})))
        self.assertFalse(C.units_agree(frozenset({"BC", "45"}), frozenset({"BC", "43"})))

    def test_business_file_numbers_sort_by_year_then_number(self):
        bfns = ["2005-BFN-43790", "2002-BFN-100000", "2002-BFN-43790", "2024-BFN-0000001"]
        self.assertEqual(sorted(bfns, key=C._bfn_order),
                         ["2002-BFN-43790", "2002-BFN-100000", "2005-BFN-43790", "2024-BFN-0000001"])
        ids = [C._bfn_id(b) for b in bfns]
        self.assertEqual(sorted(ids), [C._bfn_id(b) for b in sorted(bfns, key=C._bfn_order)])
        self.assertEqual(len(set(map(len, ids))), 1)       # locations.group_by_name orders by length first

    def test_a_door_is_decided_by_the_point_and_the_unit_not_the_spelling(self):
        def doors(*licences):
            return [[a["BFN"] for a in d] for d in C.denver_doors(list(licences))]
        x, y = 3141000, 1699000
        # S and N Tejon at one point; "UNIT 150" and "150"; a block-number range.
        self.assertEqual(doors(lic("2011-BFN-1", "Combined License", "W", "3160 S TEJON ST", x=x, y=y),
                               lic("2024-BFN-2", "Retail Food", "W", "3160 N TEJON ST", x=x + 0.2, y=y + 0.4)),
                         [["2011-BFN-1", "2024-BFN-2"]])
        self.assertEqual(doors(lic("2005-BFN-1", "Combined License", "I", "1801 WYNKOOP ST UNIT 150", "1801 WYNKOOP ST", x, y),
                               lic("2024-BFN-2", "Retail Food", "I", "1801 WYNKOOP ST 150", "1801 WYNKOOP ST", x, y)),
                         [["2005-BFN-1", "2024-BFN-2"]])
        self.assertEqual(doors(lic("2001-BFN-1", "Combined License", "R", "1745 -61 WAZEE ST", x=x, y=y),
                               lic("2024-BFN-2", "Retail Food", "R", "1745 WAZEE ST", x=x + 30, y=y + 40)),
                         [["2001-BFN-1", "2024-BFN-2"]])
        # Two units at one address are two doors, and so are two points too far apart.
        self.assertEqual(len(C.denver_doors([
            lic("2023-BFN-1", "Retail Food", "A", "535 16TH ST 110", "535 16TH ST", x, y),
            lic("2023-BFN-2", "Retail Food", "A", "535 16TH ST 240", "535 16TH ST", x, y)])), 2)
        far = (C.DENVER_DOOR_METRES + 5) * FEET
        self.assertEqual(len(C.denver_doors([lic("2023-BFN-1", "Retail Food", "A", "6751 TOWER RD", x=x, y=y),
                                             lic("2023-BFN-2", "Retail Food", "A", "6751 N TOWER RD", x=x + far, y=y)])), 2)
        # The very same address is one door however far apart the city puts its points.
        self.assertEqual(len(C.denver_doors([lic("2023-BFN-1", "Retail Food", "A", "700 WATER ST ", x=x, y=y),
                                             lic("2023-BFN-2", "Retail Food", "A", "700 WATER ST", x=x + far, y=y)])), 1)

    def test_a_licence_with_no_unit_joins_a_door_only_when_it_has_one_choice(self):
        x, y = 3232500, 1738700
        bc45 = lic("2023-BFN-28485", "Retail Food", "Club", "8900 PENA BLVD BC-45", "8900 PENA BLVD", x, y)
        bc43 = lic("2023-BFN-39916", "Retail Food", "Club", "8900 PENA BLVD BC-43", "8900 PENA BLVD", x + 60, y)
        bare = lic("2020-BFN-00001", "Retail Food", "Club", "8900 PENA BLVD", None, x + 30, y)
        self.assertEqual(len(C.denver_doors([bc45, bc43, bare])), 3)
        self.assertEqual([[a["BFN"] for a in d] for d in C.denver_doors([bc45, bare])],
                         [["2020-BFN-00001", "2023-BFN-28485"]])
        # The answer does not depend on the order the licences come in.
        import itertools
        for order in itertools.permutations([bc45, bc43, bare]):
            self.assertEqual(sorted(sorted(a["BFN"] for a in d) for d in C.denver_doors(list(order))),
                             [["2020-BFN-00001"], ["2023-BFN-28485"], ["2023-BFN-39916"]])

    def test_units_that_agree_only_through_a_third_stay_separate_doors(self):
        import itertools
        x, y = 3141000, 1699000

        def doors(*licences):
            return sorted(sorted(a["BFN"] for a in d) for d in C.denver_doors(list(licences)))
        one = lic("2020-BFN-1", "Retail Food", "Counter", "1 MALL WAY 1", "1 MALL WAY", x, y)
        two = lic("2021-BFN-2", "Retail Food", "Counter", "1 MALL WAY 2", "1 MALL WAY", x + 20, y)
        both = lic("2022-BFN-3", "Retail Food", "Counter", "1 MALL WAY 1 & 2", "1 MALL WAY", x + 10, y)
        again = lic("2023-BFN-4", "Combined License", "Counter", "1 MALL WAY UNIT 2", "1 MALL WAY", x + 20, y)
        # "1 & 2" agrees with both counters, which do not agree with each
        # other: it cannot make one door of them, whatever order they come in.
        for order in itertools.permutations([one, two, both, again]):
            self.assertEqual(doors(*order), [["2020-BFN-1"], ["2021-BFN-2", "2023-BFN-4"], ["2022-BFN-3"]])
        # With one door to be the same as, it is that door.
        self.assertEqual(doors(one, both), [["2020-BFN-1", "2022-BFN-3"]])

    def test_units_inside_one_plain_unit_are_that_units_door(self):
        import itertools
        x, y = 3141000, 1699000

        def doors(*licences):
            return sorted(sorted(a["BFN"] for a in d) for d in C.denver_doors(list(licences)))

        def club(n, unit):
            return lic(f"202{n}-BFN-{n}", "Retail Food", "Club", f"200 N QUEBEC ST {unit}".strip(), "200 N QUEBEC ST",
                       x + n, y)
        plain, a119, a120, deeper = club(1, "800"), club(2, "800-119"), club(3, "800-120"), club(4, "800-119-B")
        # "800" is the suite the others are in: one restaurant, one pin, in any order.
        for order in itertools.permutations([plain, a119, a120, deeper]):
            self.assertEqual(doors(*order), [["2021-BFN-1", "2022-BFN-2", "2023-BFN-3", "2024-BFN-4"]])
        self.assertEqual(doors(plain, a119), [["2021-BFN-1", "2022-BFN-2"]])
        # Without the plain one, 119 and 120 are two doors, as BC-43 and BC-45 are.
        self.assertEqual(doors(a119, a120), [["2022-BFN-2"], ["2023-BFN-3"]])
        # A licence with no unit still joins the one door there is.
        self.assertEqual(doors(plain, a119, a120, club(5, "")),
                         [["2021-BFN-1", "2022-BFN-2", "2023-BFN-3", "2025-BFN-5"]])

    def test_the_company_around_a_name_is_dropped(self):
        for raw, name in [("Sadboy Creamery LLC", "Sadboy Creamery"), ("Dijlah Restaurant LLC.", "Dijlah Restaurant"),
                          ("Jordans Deli LLC,", "Jordans Deli"), ("Foo Bar Inc LLC", "Foo Bar"),
                          ("7-ELEVEN, INC.", "7-ELEVEN"), ("Wendy's Properties, LLC", "Wendy's"),
                          ("SIDHU, INC & 7-ELEVEN,INC.", "7-ELEVEN"), ("Prime Now LLC- ZDV1", "Prime Now"),
                          ("O&B, LLC d/b/a Koco Street Food", "Koco Street Food"),
                          ("POWANCO INC dba Taste of Thailand", "Taste of Thailand"),
                          ("Rosie's Ice Cream, Limited Liability Company", "Rosie's Ice Cream"),
                          ("Sushi Limited Express", "Sushi Limited Express"), ("LP's Tavern", "LP's Tavern"),
                          ("Inc Burgers", "Inc Burgers"),
                          ("Denver Biscuit Co.", "Denver Biscuit Co."), ("Noodles Company", "Noodles Company"),
                          ("LLC", ""), ("Inc.", ""), (None, ""),
                          # A name that starts with a company word is not cut to nothing...
                          ("Inc-redible Pizza", "Inc-redible Pizza"), ("LLC & Sons Deli", "LLC & Sons Deli"),
                          # ...and a company's other words are ordinary ones without its company word.
                          ("Bar Management", "Bar Management"), ("Joint Ventures", "Joint Ventures"),
                          ("Smooth Operations", "Smooth Operations"), ("Bar Management LLC", "Bar")]:
            self.assertEqual(C.denver_name(raw), name, raw)
        # In the licence's company field they are the company's.
        self.assertEqual(C.denver_name("Delectable Egg Enterprises", company=True), "Delectable Egg")
        self.assertEqual(C.denver_name("Bash Limited", company=True), "Bash")
        # ...but what follows a "dba" there is a trade name again.
        self.assertEqual(C.denver_name("Good Food LLC dba Smooth Operations", company=True), "Smooth Operations")
        self.assertEqual(C.denver_name("Taco Holdings Inc dba Taco Enterprises", company=True), "Taco Enterprises")
        self.assertEqual(C.denver_name("Taco Holdings Inc dba Taco Enterprises LLC", company=True), "Taco")
        self.assertEqual(C.denver_listed({"TRADE_NAME": None, "ENTITY_NAME": "Good Food LLC dba Smooth Operations"}),
                         ["Smooth Operations"])

    def test_a_licence_for_several_concepts_names_each_of_them(self):
        self.assertEqual(C.denver_names("Beckon/Major Tom"), ["Beckon", "Major Tom"])
        self.assertEqual(C.denver_names("Atomic Cowboy/Denver Biscuit Co./Fat Sully's NY Pizza"),
                         ["Atomic Cowboy", "Denver Biscuit Co.", "Fat Sully's NY Pizza"])
        self.assertEqual(C.denver_names("DENCHU/DEN BAR; Kizaki at Denchu/Den Bar"),
                         ["DENCHU", "DEN BAR", "Kizaki", "Den Bar"])
        self.assertEqual(C.denver_names("SIDEBAR/REVISION COFFEE AT SIDEBAR"), ["SIDEBAR", "REVISION COFFEE"])
        self.assertEqual(C.denver_names("Hotel Teatro/The Nickel"), ["Hotel Teatro", "The Nickel"])
        self.assertEqual(C.denver_names("Union Station/Park Club Inn"), ["Union Station", "Park Club Inn"])
        # A slash beside a company, a caterer or a hotel's Suites leaves the
        # name whole, and so does one with no piece that is a name by itself.
        for name in ("N/A", "HI/JH Speer Colorado LP", "HAMPTON INN & SUITES DENVER AIRPORT/GATEWAY PARK",
                     "Sodexo/Liberty Global", "DRI/MAPLE 20TH STREET STATION LLC", "Joe's Pizza",
                     "Breakfast/Lunch Cafe", "Kitchen/Bar", "Denver/RiNo", "Sodexo/Highlands"):
            self.assertEqual(C.denver_names(name), [name])
        # A piece that is only a neighbourhood or a word for any place is not
        # a restaurant of its own: it is left out, and the others are the names.
        for name, names in (("MUSEUM OF CONTEMPORARY ART/DENVER", ["MUSEUM OF CONTEMPORARY ART"]),
                            ("VIB BY BEST WESTERN DENVER/RINO", ["VIB BY BEST WESTERN DENVER"]),
                            ("Bodega Denver/Highlands", ["Bodega Denver"]),
                            ("Cart-Driver RiNo / LoHi", ["Cart-Driver RiNo"]),
                            ("The Kitchen/Upstairs", ["Upstairs"]), ("Baker/Beckon", ["Beckon"]),
                            ("Food Hall/Golden", ["Food Hall"]),
                            ("Beckon/Bar/Major Tom", ["Beckon", "Major Tom"])):
            self.assertEqual(C.denver_names(name), names)
        self.assertEqual(C.denver_names("BAR 38; THE BAR AT PLAZA 38; PLAZA 38"),
                         ["BAR 38", "THE BAR AT PLAZA 38", "PLAZA 38"])
        # A place or a plain word inside a longer name is still that name.
        self.assertEqual(C.denver_names("Highland Tap & Burger/Bar Dough"), ["Highland Tap & Burger", "Bar Dough"])

    def test_one_restaurants_licences_are_one_location(self):
        x, y = 3141000, 1699000
        rows = C.denver_rows([
            lic("2024-BFN-0027388", "Retail Food", "Fontana Sushi", "701 E 6TH AVE", None, x + 0.06, y + 0.08),
            lic("2017-BFN-0008688", "Combined License", "FONTANA SUSHI", "701 E 6TH Ave", None, x, y),
            lic("2023-BFN-0032205", "Retail Food", "Fontana Sushi", "534 E ALAMEDA AVE", None, x + 5000, y - 5000),
            lic("2015-BFN-0004352", "Combined License", "Beckon/Major Tom", "2843 LARIMER ST")])
        by = by_key(rows)
        self.assertEqual(sorted(by), ["beckon", "fontana sushi", "major tom"])
        sixth, alameda = by["fontana sushi"]
        # The older licence is the one kept, its coordinates with its own address.
        self.assertEqual((sixth["id"], sixth["street"], sixth["cuisine_description"]),
                         (C._bfn_id("2017-BFN-0008688"), "701 E 6TH Ave", "Combined License"))
        self.assertEqual((sixth["lat"], sixth["lng"]), C.colorado_central(x, y))
        self.assertEqual((sixth["boro"], sixth["zipcode"], sixth["inspection_date"]), ("Denver", "80202", None))
        self.assertEqual(alameda["street"], "534 E ALAMEDA AVE")
        self.assertEqual(by["beckon"][0]["street"], by["major tom"][0]["street"])

    def test_a_commissary_never_takes_a_restaurants_pin_and_is_not_a_location(self):
        x, y = 3160000, 1680000
        rows = C.denver_rows([
            # The commissary licence is the older, and still the restaurant's own wins the door.
            lic("2023-BFN-0050804", "Retail Food - Commissary", "SNOWFOX", "890 S MONACO STREET PKWY", None, x, y),
            lic("2026-BFN-0010984", "Retail Food", "SNOWFOX", "890 S MONACO STREET PKWY 5", "890 S MONACO STREET PKWY", x, y),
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
        self.assertEqual([a["address"] for a in groups["snowfox"]["addresses"]], ["890 S MONACO STREET PKWY 5"])
        self.assertEqual(groups["wild taco"]["addresses"], [])           # a listed name, at no address
        self.assertEqual({r[2]: r[5] for r in C.rows_for("denverfood", "test", groups)}["wild taco"], 1)

    def test_shops_and_institutional_kitchens_are_left_out_by_the_name_listed(self):
        lines, dropped = [], []
        names = ["Safeway Store 1614", "7-ELEVEN #39504B", "Federal Shell", "Walgreens 00356", "Joes Liquor Store",
                 "Federal Liquors", "Prime Now LLC- ZDV1", "Denver Health Medical Ctr", "Target",
                 "JAS Food Mart / Conoco", "PRESBYTERIAN/ST. LUKE'S MEDICAL CENTER", "Capitol Heights Pharmacy",
                 "Capitol Convenience", "Parliament Apartments",
                 # these stay
                 "Target Corporation dba Starbucks", "Crab Shell Cajun Seafood", "Oumi Sushi Sprouts 320",
                 "The Crawford Hotel", "Health Nut Cafe", "Pizza Academy", "Liquor Lounge", "Grocery Bar & Grill",
                 "Crab Shell", "The Pharmacy Bar", "Lucky's Liquor", "Apartments Bar", "El Tamarindo"]
        licences = [lic(f"2020-BFN-{i}", "Retail Food", n, f"{i} A ST", x=3140000 + 1000 * i) for i, n in enumerate(names)]
        licences += [lic("2020-BFN-90", "Retail Food", "LLC", "90 A ST", entity="Safeway Inc"),
                     lic("2020-BFN-91", "Retail Food", None, "91 A ST", entity="99 INCORPORATED")]
        # A shop's word that a restaurant can be named for leaves a licence
        # out only where its address also holds a tobacco licence: by the
        # address for these, by the city's address id for the last, which a
        # bar holds too without being left out for it.
        at = {n: f"{i} A ST" for i, n in enumerate(names)}
        licences += [lic(f"2020-BFN-8{i}", "Retail Tobacco Store", None, at[n] + suite, at[n])
                     for i, (n, suite) in enumerate([("Federal Shell", ""), ("Federal Liquors", " UNIT B"),
                                                     ("Capitol Heights Pharmacy", "")])]
        for n, dadid in (("Capitol Convenience", 501), ("El Tamarindo", 502)):
            licences[names.index(n)]["DADID"] = dadid
            licences.append(dict(lic("2020-BFN-89", "Retail Tobacco Store", None, "1 ELSEWHERE ST"), DADID=dadid))
        rows = C.denver_rows(licences, log=lines.append, dropped=dropped)
        self.assertEqual(sorted(by_key(rows)), ["apartments bar", "crab shell", "crab shell cajun seafood",
                                                "crawford hotel", "el tamarindo", "grocery bar grill",
                                                "health nut cafe", "liquor lounge", "luckys liquor",
                                                "oumi sushi sprouts 320", "pharmacy bar", "pizza academy",
                                                "starbucks"])
        # A tobacco licence is never a place itself, and is not counted as one left out.
        self.assertEqual(lines, ["  left out 15 licences: not somewhere to eat",
                                 "  left out 1 licences: no name but a company's"])
        self.assertIn("Safeway", [n for n, _ in dropped])             # its company, cleaned, checked too
        self.assertFalse(C.denver_not_food("Federal Shell"))
        self.assertTrue(C.denver_not_food("Federal Shell", tobacco=True))
        self.assertFalse(C.denver_not_food("Crab Shell"))
        self.assertFalse(C.denver_not_food("The Pharmacy Bar"))

    def test_a_tobacco_licence_elsewhere_in_the_building_makes_no_shop_of_a_counter(self):
        def food(n, name, unit, entity="Some Company LLC", dadid=158181):
            return dict(lic(f"2021-BFN-{n}", "Retail Food", name, f"8500 PENA BLVD {unit}".strip(), "8500 PENA BLVD",
                            entity=entity), DADID=dadid)

        def tobacco(n, name, unit, dadid=158181):
            return dict(lic(f"2022-BFN-{n}", "Retail Tobacco Store", name, f"8500 PENA BLVD {unit}".strip(),
                            "8500 PENA BLVD", entity=f"Tobacco Holder {n} Inc"), DADID=dadid)
        rows = C.denver_rows([
            tobacco(1, "Concourse Cigars", "B-40"), tobacco(2, "Hudson Liquor", "A-2 & A-3"),
            tobacco(3, "Gateway Liquor", ""), tobacco(4, "Nobody", "", dadid=None),
            food(1, "The Pharmacy", "B-12"),                    # a bar: the cigar shop is another unit
            food(2, "Concourse Pharmacy", "B-40"),              # the same unit as a tobacco licence
            food(3, "Hudson Liquor", "A-3"),                    # a unit that shares a number with one
            food(4, "Gateway Liquor", "C-7"),                   # the tobacco licence names no unit, but is its own
            food(5, "Terminal Liquor", ""),                     # no unit: the address is all there is
            food(6, "Crab Shell", "9", dadid=None),             # no id on either side is not the same id
            food(7, "Zero Liquors", "5", dadid=0)])
        self.assertEqual(sorted(by_key(rows)), ["crab shell", "pharmacy", "zero liquors"])
        sites = C.denver_tobacco_sites([tobacco(1, "X", "", dadid=0), tobacco(2, "Y", "", dadid=None),
                                        dict(tobacco(3, "Z", "", dadid=""), ADDRESS="", AddressNoUnit="")])
        self.assertEqual(set(sites), {("at", "8500 PENA BLVD")})

    def test_a_blank_written_as_a_trade_name_is_not_a_name(self):
        self.assertEqual(C.denver_listed({"TRADE_NAME": "N/A", "ENTITY_NAME": "Good Tacos LLC"}), ["Good Tacos"])
        rows = C.denver_rows([lic("2024-BFN-1", "Retail Food", "N/A", "1 A ST", entity="Good Tacos LLC"),
                              lic("2024-BFN-2", "Retail Food", "NONE", "900 B ST", x=3190000, entity="Pho Place Inc"),
                              lic("2024-BFN-3", "Retail Food", "none", "950 C ST", x=3195000, entity="N/A")])
        # Each under its company, none in a chain called N/A; with no company either, not listed.
        self.assertEqual(sorted(by_key(rows)), ["good tacos", "pho place"])

    def test_a_licence_with_no_trade_name_is_listed_under_its_company_without_the_llc(self):
        (row,) = C.denver_rows([lic("2024-BFN-1", "Retail Food", None, "1201 E COLFAX AVE 101",
                                    entity="Sadboy Creamery LLC")])
        self.assertEqual(row["dba"], "Sadboy Creamery")

    def test_the_fetch_pages_and_an_error_or_a_thin_answer_is_refused(self):
        urls = []

        def get(url, *a, **k):
            urls.append(url)
            return arcgis_page(lic("2024-BFN-1", "Retail Food", "A Diner", "1 MAIN ST"))
        with mock.patch.object(C, "_get", get):
            self.assertEqual([r["dba"] for r in C.denver()], ["A Diner"])
        self.assertEqual(len(urls), 1)                     # a short page is the last
        with mock.patch.object(C, "_get", return_value=arcgis_page(error={"code": 400})):
            with self.assertRaises(SystemExit):
                C.denver()
        with mock.patch.object(C, "_get", get):
            with self.assertRaises(C.TooFew):
                C.checked(restaurants.group_by_name(C.denver()))

    def test_the_arcgis_pager_stops_on_an_empty_page_whatever_it_says(self):
        pages = [arcgis_page({"n": 1}, {"n": 2}, more=True), arcgis_page(more=True), arcgis_page({"n": 3})]
        urls = []

        def get(url, *a, **k):
            urls.append(url)
            return pages[len(urls) - 1]
        with mock.patch.object(C, "_get", get), mock.patch.object(C.time, "sleep"):
            got = [f["attributes"]["n"] for f in C._arcgis("http://x/0", "test", {"where": "1=1"}, size=2)]
        self.assertEqual(got, [1, 2])
        self.assertEqual(len(urls), 2)
        self.assertIn("resultOffset=2", urls[1])


if __name__ == "__main__":
    unittest.main()
