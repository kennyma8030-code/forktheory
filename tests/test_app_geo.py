"""Where the map pins a place: the static lookup behind the API (app/geo.py)
and the script that writes it (locations.py). No database: the lookup is a file."""

import json
import os
import tempfile
import unittest
from unittest import mock

from fakes import ROOT  # noqa: F401  (puts the repo root on sys.path)

import locations
import subreddits
from app import geo

PLACES = {
    subreddits.HOME: {
        "joes pizza": [[40.73058, -74.00213, "7 CARMINE STREET", "Manhattan"],
                       [40.71692, -73.95899, "216 BEDFORD AVENUE", "Brooklyn"]],
        "no address": [[40.7, -73.9, "", ""]],
    },
    "chicagofood": {"joes pizza": [[41.88, -87.63, "1 W MADISON ST", "Chicago"]]},
}


class Locations(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(geo, "_LOCATIONS", PLACES)
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_first_location_is_the_pin(self):
        found = geo.locations(subreddits.HOME, "joes pizza")
        self.assertEqual(found[0], {"lat": 40.73058, "lng": -74.00213,
                                    "address": "7 CARMINE STREET", "borough": "Manhattan"})
        self.assertEqual(len(found), 2)

    def test_an_unknown_place_has_no_location(self):
        self.assertEqual(geo.locations(subreddits.HOME, "nowhere"), [])

    def test_a_city_is_looked_up_in_its_own_file(self):
        self.assertEqual(geo.locations("chicagofood", "joes pizza"),
                         [{"lat": 41.88, "lng": -87.63, "address": "1 W MADISON ST", "borough": "Chicago"}])

    def test_the_same_name_in_another_city_is_another_place(self):
        # A city with no entry for a name must not answer with New York's.
        self.assertEqual(geo.locations("austinfood", "joes pizza"), [])
        self.assertEqual(geo.locations("FoodLosAngeles", "joes pizza"), [])
        self.assertNotEqual(geo.locations("chicagofood", "joes pizza")[0]["lat"],
                            geo.locations(subreddits.HOME, "joes pizza")[0]["lat"])
        self.assertEqual(geo.locations("chicagofood", "no address"), [])

    def test_an_unknown_subreddit_has_no_location(self):
        self.assertEqual(geo.locations("nowhere", "joes pizza"), [])

    def test_blank_fields_are_null(self):
        self.assertEqual(geo.locations(subreddits.HOME, "no address"),
                         [{"lat": 40.7, "lng": -73.9, "address": None, "borough": None}])


class Boxes(unittest.TestCase):
    """The map's visible area as the city view sends it (?bbox=), and which
    places it holds."""

    def test_a_box_is_four_numbers_west_south_east_north(self):
        self.assertEqual(geo.parse_box("-74.02,40.70,-73.95,40.76"), (-74.02, 40.70, -73.95, 40.76))
        self.assertEqual(geo.parse_box(" -74 , 40 , -73 , 41 "), (-74.0, 40.0, -73.0, 41.0))

    def test_anything_else_is_refused_with_a_reason(self):
        for text in ("", "1,2,3", "1,2,3,4,5", "a,40,-73,41", "-74,40,,41",
                     "nan,40,-73,41", "-74,40,inf,41", "-74,-inf,-73,41",
                     "-181,40,-73,41", "-74,40,181,41", "-74,-91,-73,41", "-74,40,-73,91",
                     "-74,41,-73,40", "-74,40,-73,40", "-73,40,-74,41", "-74,40,-74,41",
                     "170,40,-170,41"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                geo.parse_box(text)

    def test_the_whole_world_is_a_box(self):
        self.assertEqual(geo.parse_box("-180,-90,180,90"), (-180.0, -90.0, 180.0, 90.0))

    def test_only_the_pin_decides_and_the_edges_are_inside(self):
        with mock.patch.object(geo, "_LOCATIONS", PLACES):
            # Joe's pins at Carmine Street; its Bedford Avenue branch is not
            # enough to put it in a box around Williamsburg.
            village = (-74.01, 40.72, -73.99, 40.74)
            williamsburg = (-73.97, 40.71, -73.95, 40.72)
            self.assertEqual(geo.inside(subreddits.HOME, village), {"joes pizza"})
            self.assertEqual(geo.inside(subreddits.HOME, williamsburg), set())
            edge = (-74.00213, 40.73058, -73.0, 41.0)
            self.assertEqual(geo.inside(subreddits.HOME, edge), {"joes pizza"})
            self.assertEqual(geo.inside(subreddits.HOME, (-74.1, 40.6, -73.8, 40.8)),
                             {"joes pizza", "no address"})

    def test_a_box_holds_only_its_own_citys_places(self):
        with mock.patch.object(geo, "_LOCATIONS", PLACES):
            loop = (-87.7, 41.8, -87.6, 41.9)
            self.assertEqual(geo.inside("chicagofood", loop), {"joes pizza"})
            self.assertEqual(geo.inside(subreddits.HOME, loop), set())
            self.assertEqual(geo.inside("nowhere", (-180, -90, 180, 90)), set())

    def test_a_place_with_no_rows_is_never_inside(self):
        with mock.patch.object(geo, "_LOCATIONS", {subreddits.HOME: {"ghost": []}}):
            self.assertEqual(geo.inside(subreddits.HOME, (-180, -90, 180, 90)), set())


class Loading(unittest.TestCase):
    def test_a_missing_or_broken_file_is_an_empty_lookup(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(geo._load(os.path.join(d, "absent.json")), {})
            broken = os.path.join(d, "broken.json")
            with open(broken, "w", encoding="utf-8") as f:
                f.write("{not json")
            self.assertEqual(geo._load(broken), {})

    def test_a_city_whose_file_is_missing_has_no_pins_and_the_others_keep_theirs(self):
        with tempfile.TemporaryDirectory() as d:
            ny = os.path.join(d, "ny.json")
            with open(ny, "w", encoding="utf-8") as f:
                json.dump({"joes pizza": [[40.7, -73.9, "1 A ST", "Queens"]]}, f)
            files = {subreddits.HOME: ny, "austinfood": os.path.join(d, "absent.json")}
            loaded = {sub: geo._load(path) for sub, path in files.items()}
            with mock.patch.object(geo, "_LOCATIONS", loaded):
                self.assertEqual(len(geo.locations(subreddits.HOME, "joes pizza")), 1)
                self.assertEqual(geo.locations("austinfood", "joes pizza"), [])

    def test_every_city_has_a_file_of_its_own(self):
        self.assertEqual(len(set(geo.FILES.values())), len(geo.FILES))
        self.assertTrue(set(geo.FILES) <= set(subreddits.SUBREDDITS))

    def test_the_committed_files_load_and_are_shaped_as_the_lookup_reads_them(self):
        for sub, path in geo.FILES.items():
            with self.subTest(sub=sub):
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                self.assertGreater(len(data), 500)
                south, north, west, east = locations.BOXES[sub]
                for rows in data.values():
                    for lat, lng, address, area in rows:
                        self.assertTrue(south < lat < north and west < lng < east)
                        self.assertIsInstance(address, str)
                        self.assertIsInstance(area, str)


class Grouping(unittest.TestCase):
    """locations.group_by_name: the keys and the pin order."""

    BOX = (41.6, 42.1, -88.0, -87.5)

    @staticmethod
    def rows():
        def r(i, name, lat, lng, street="1 MAIN ST", boro="Chicago"):
            return {"id": i, "dba": name, "boro": boro, "street": street, "lat": lat, "lng": lng}
        return [r("200", "Joe's Pizza", "41.9", "-87.7", "2 B ST"),
                r("30", "JOES PIZZA", "41.8", "-87.6", "1 A ST"),
                r("5", "Nowhere", "0", "0"),
                r("6", "Far Away", "34.05", "-118.2"),
                r("7", "No Coordinates", None, None),
                r("8", "", "41.9", "-87.7")]

    def test_keys_are_the_boards_and_the_oldest_licence_is_first(self):
        out = locations.group_by_name(self.rows(), self.BOX)
        self.assertEqual(list(out), ["joes pizza"])
        self.assertEqual(out["joes pizza"][0], [41.8, -87.6, "1 A ST", "Chicago"])
        self.assertEqual(len(out["joes pizza"]), 2)

    def test_ungeocoded_and_out_of_area_rows_are_dropped(self):
        out = locations.group_by_name(self.rows(), locations.BOXES["FoodLosAngeles"])
        self.assertEqual(list(out), ["far away"])


class Writing(unittest.TestCase):
    def test_the_area_is_title_case_and_the_pin_street_is_the_one_measured(self):
        rows = [{"id": "1", "dba": "Cafe", "boro": "SANTA MONICA", "street": "2 NEW ST", "pin_street": "1 OLD ST",
                 "lat": "34.0", "lng": "-118.5"}]
        self.assertEqual(locations.group_by_name(rows, locations.BOXES["FoodLosAngeles"]),
                         {"cafe": [[34.0, -118.5, "1 OLD ST", "Santa Monica"]]})

    def test_a_thin_source_answer_does_not_overwrite_the_committed_file(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "chicago.json")
            with open(out, "w", encoding="utf-8") as f:
                f.write('{"keep": []}')
            thin = {"chicagofood": lambda: [{"id": "1", "dba": "A", "lat": "41.9", "lng": "-87.6"}]}
            with mock.patch.object(locations, "FETCHERS", thin), \
                    mock.patch.dict(geo.FILES, {"chicagofood": out}):
                with self.assertRaises(locations.TooFew):
                    locations.write("chicagofood", every=True)
            with open(out, encoding="utf-8") as f:
                self.assertEqual(f.read(), '{"keep": []}')

    def test_importing_locations_does_not_load_the_other_cities_loader(self):
        # city_restaurants is imported when a city's fetch runs, so the New York
        # fetch and --all do not load its table code. (extract, which keys the
        # names, imports db itself, as locations.py always has.)
        import subprocess
        import sys
        code = "import sys; import locations; assert 'city_restaurants' not in sys.modules"
        done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)


def sd_row(rid, name, street, city="San Diego", zipcode="92101", lat=None, lng=None, geocode_street=None):
    """A row as city_restaurants.san_diego gives it: no coordinates."""
    return {"id": rid, "dba": name, "boro": city, "street": street, "pin_street": street,
            "zipcode": zipcode, "lat": lat, "lng": lng,
            "geocode_street": street if geocode_street is None else geocode_street}


class Geocoding(unittest.TestCase):
    """San Diego's addresses, placed by the Census geocoder (never called here)."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.cache = os.path.join(d.name, "cache", "census.json")
        self.asked = []

    def ask(self, chunk):
        """A geocoder that knows only Main Street."""
        self.asked.append(list(chunk))
        return {i: (32.79499, -116.95758) for i, a in enumerate(chunk) if a[0] == "388 E MAIN ST"}

    def geocode(self, rows):
        return locations.geocode(rows, "CA", cache_path=self.cache, ask=self.ask, pause=0)

    def test_the_address_is_sent_as_the_geocoder_reads_it(self):
        self.assertEqual(locations.census_address(sd_row("1", "A", "3980  03rd Ave", "san diego ", "92103-1234"), "CA"),
                         ("3980 3RD AVE", "SAN DIEGO", "CA", "92103"))
        # Only an ordinal's padding goes: a house number or a unit keeps its zeros.
        self.assertEqual(locations.census_address(sd_row("1", "A", "1007 05TH AVE 101"), "CA")[0], "1007 5TH AVE 101")
        self.assertEqual(locations.census_address(sd_row("1", "A", "0100 PARK BLVD"), "CA")[0], "0100 PARK BLVD")

    def test_the_street_without_its_suite_is_what_is_sent_and_the_pin_keeps_the_suite(self):
        row = sd_row("1", "MAL AL SHAM", "388 E MAIN ST STE 4", "El Cajon", "92020", geocode_street="388 E MAIN ST")
        self.assertEqual(locations.census_address(row, "CA")[0], "388 E MAIN ST")
        out = locations.group_by_name(self.geocode([row]), locations.BOXES["FoodSanDiego"])
        self.assertEqual(out, {"mal al sham": [[32.79499, -116.95758, "388 E MAIN ST STE 4", "El Cajon"]]})

    def test_a_truck_with_no_address_is_never_sent_and_never_pinned(self):
        out = self.geocode([sd_row("1", "LA PERLA", "", None, None)])
        self.assertEqual(self.asked, [])
        self.assertEqual(locations.group_by_name(out, locations.BOXES["FoodSanDiego"]), {})

    def test_matches_are_pinned_and_misses_drop_out_of_the_map(self):
        rows = [sd_row("DEH2002-FFPP-1", "MAL AL SHAM", "388 E MAIN ST", "El Cajon", "92020"),
                sd_row("DEH2003-FFPP-2", "NOWHERE CAFE", "1 NO ST")]
        out = locations.group_by_name(self.geocode(rows), locations.BOXES["FoodSanDiego"])
        self.assertEqual(out, {"mal al sham": [[32.79499, -116.95758, "388 E MAIN ST", "El Cajon"]]})
        self.assertIsNone(rows[0]["lat"])                  # the fetcher's rows are not changed in place

    def test_each_address_is_asked_once_and_only_misses_are_asked_again(self):
        rows = [sd_row("1", "MAL AL SHAM", "388 E MAIN ST", "El Cajon", "92020"),
                sd_row("2", "MAL AL SHAM BAKERY", "388 E MAIN ST", "El Cajon", "92020"),
                sd_row("3", "NOWHERE CAFE", "1 NO ST"),
                sd_row("4", "HAS ITS OWN", "2 OWN ST", lat="32.7", lng="-117.1")]
        self.geocode(rows)
        self.assertEqual([len(c) for c in self.asked], [2])    # one Main Street, one miss, no row with coordinates
        self.asked.clear()
        again = self.geocode(rows)
        self.assertEqual(self.asked, [[("1 NO ST", "SAN DIEGO", "CA", "92101")]])
        self.assertEqual([(r["lat"], r["lng"]) for r in again],
                         [(32.79499, -116.95758)] * 2 + [(None, None), ("32.7", "-117.1")])

    def test_addresses_go_in_batches(self):
        rows = [sd_row(str(n), f"PLACE {n}", f"{n} A ST") for n in range(5)]
        with mock.patch.object(locations, "CENSUS_BATCH", 2):
            self.geocode(rows)
        self.assertEqual([len(c) for c in self.asked], [2, 2, 1])

    def test_a_failed_geocoder_leaves_the_cache_it_had(self):
        self.geocode([sd_row("1", "MAL AL SHAM", "388 E MAIN ST", "El Cajon", "92020")])
        with open(self.cache, encoding="utf-8") as f:
            before = f.read()

        def down(chunk):
            raise OSError("census is down")
        with self.assertRaises(OSError):
            locations.geocode([sd_row("2", "NEW", "9 NEW ST")], "CA", cache_path=self.cache, ask=down, pause=0)
        with open(self.cache, encoding="utf-8") as f:
            self.assertEqual(f.read(), before)

    def test_the_census_answer_is_read_for_exact_matches_only(self):
        answer = ('"0","388 E MAIN ST, EL CAJON, CA, 92020",Match,Exact,"388 E MAIN ST, EL CAJON, CA, 92020",'
                  '"-116.957581,32.794990","1","L"\n'
                  '"1","1 NO ST, SAN DIEGO, CA, 92101",No_Match\n'
                  '"2","100 PARK BLVD, SAN DIEGO, CA, 92101",Tie\n'
                  '"3","2469 E BROADWAY, SAN DIEGO, CA, 92102",Match,Non_Exact,"2469 BROADWAY, SAN DIEGO, CA, 92102",'
                  '"-117.140980,32.715750","2","R"\n')
        sent = []

        def urlopen(request, timeout):
            # A stalled batch must fail in minutes and be retried, not hang.
            self.assertLessEqual(timeout, 300)
            sent.append(request.data.decode())
            response = mock.MagicMock()
            response.__enter__.return_value.read.return_value = answer.encode()
            return response
        addresses = [("388 E MAIN ST", "EL CAJON", "CA", "92020"), ("1 NO ST", "SAN DIEGO", "CA", "92101"),
                     ("100 PARK BLVD", "SAN DIEGO", "CA", "92101"), ("2469 E BROADWAY", "SAN DIEGO", "CA", "92102")]
        with mock.patch.object(locations.urllib.request, "urlopen", urlopen):
            self.assertEqual(locations.census_batch(addresses), {0: (32.79499, -116.957581)})
        self.assertIn("Public_AR_Current", sent[0])
        self.assertIn("0,388 E MAIN ST,EL CAJON,CA,92020\n1,1 NO ST,SAN DIEGO,CA,92101\n", sent[0])

    def test_san_diegos_fetcher_is_the_countys_list_geocoded(self):
        # A stand-in for city_restaurants, which the fetcher imports when it
        # runs (locations._city): these tests never load the real one.
        import sys
        import types
        rows = [sd_row("1", "MAL AL SHAM", "388 E MAIN ST", "El Cajon", "92020")]
        loader = types.SimpleNamespace(san_diego=lambda: rows)
        with mock.patch.dict(sys.modules, {"city_restaurants": loader}), \
                mock.patch.object(locations, "geocode", return_value=["geocoded"]) as geocode:
            self.assertEqual(locations.FETCHERS["FoodSanDiego"](), ["geocoded"])
        geocode.assert_called_once_with(rows, "CA")


if __name__ == "__main__":
    unittest.main()
