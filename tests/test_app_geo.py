"""Where the map pins a place: the static lookup behind the API (app/geo.py)
and the script that writes it (locations.py). No database: the lookup is a file."""

import http.client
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

    def test_denvers_box_holds_the_city_from_the_southwest_corner_to_the_airport(self):
        # Union Station, a Concourse B counter at the airport, and Southwest
        # Plaza on the city's far edge, each where its licence's grid point puts it.
        rows = [{"id": "1", "dba": "Station", "lat": 39.7527, "lng": -105.0002},
                {"id": "2", "dba": "Concourse", "lat": 39.8597, "lng": -104.6737},
                {"id": "3", "dba": "Plaza", "lat": 39.6150, "lng": -105.0925},
                {"id": "4", "dba": "Boulder", "lat": 40.0150, "lng": -105.2705}]
        self.assertEqual(set(locations.group_by_name(rows, locations.BOXES["denverfood"])),
                         {"station", "concourse", "plaza"})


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
        return {i: (32.79499, -116.95758, True, "388 E MAIN ST, EL CAJON, CA, 92020")
                for i, a in enumerate(chunk) if a[0] == "388 E MAIN ST"}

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
        with self.assertRaises(locations.NotGeocoded):
            locations.geocode([sd_row("2", "NEW", "9 NEW ST")], "CA", cache_path=self.cache, ask=down, pause=0)
        with open(self.cache, encoding="utf-8") as f:
            self.assertEqual(f.read(), before)

    def test_a_batch_the_geocoder_fails_on_is_skipped_and_asked_again_next_run(self):
        rows = [sd_row("1", "CUT SHORT", "1 BAD ST"), sd_row("2", "MAL AL SHAM", "388 E MAIN ST", "El Cajon", "92020")]

        def ask(chunk):
            if chunk[0][0] == "1 BAD ST":
                self.asked.append(list(chunk))
                # A reply that ends before its length: not an OSError.
                raise http.client.IncompleteRead(b"")
            return self.ask(chunk)
        # No rows come back: a city with addresses unasked is not written.
        with mock.patch.object(locations, "CENSUS_BATCH", 1), self.assertRaises(locations.NotGeocoded):
            locations.geocode(rows, "CA", cache_path=self.cache, ask=ask, pause=0)
        # The batch after the bad one was still sent and cached.
        self.assertEqual([[a[0] for a in c] for c in self.asked], [["1 BAD ST"], ["388 E MAIN ST"]])
        with open(self.cache, encoding="utf-8") as f:
            self.assertEqual(list(json.load(f)), ["388 E MAIN ST|EL CAJON|CA|92020"])
        self.asked.clear()
        out = self.geocode(rows)
        self.assertEqual([[a[0] for a in c] for c in self.asked], [["1 BAD ST"]])
        self.assertEqual([r["lat"] for r in out], [None, 32.79499])

    def test_a_city_with_a_skipped_batch_keeps_its_file_and_the_run_fails_after_the_others(self):
        def half(chunk):
            if chunk[0][0] == "1 BAD ST":
                raise OSError("census is down")
            return self.ask(chunk)
        rows = [sd_row("1", "CUT SHORT", "1 BAD ST"), sd_row("2", "MAL AL SHAM", "388 E MAIN ST", "El Cajon", "92020")]
        fetchers = {"FoodSanDiego": lambda: locations.geocode(rows, "CA", cache_path=self.cache, ask=half, pause=0),
                    "chicagofood": lambda: [{"id": "1", "dba": "A Diner", "boro": "Chicago", "street": "1 W MADISON ST",
                                             "lat": "41.88", "lng": "-87.63"}]}
        d = os.path.dirname(os.path.dirname(self.cache))
        files = {sub: os.path.join(d, sub + ".json") for sub in fetchers}
        with open(files["FoodSanDiego"], "w", encoding="utf-8") as f:
            f.write('{"keep": []}')
        # The floors are passed on purpose: only the skipped batch refuses the file.
        with mock.patch.object(locations, "FETCHERS", fetchers), mock.patch.dict(geo.FILES, files), \
                mock.patch.object(locations, "CENSUS_BATCH", 1), \
                mock.patch.dict(locations.MIN_NAMES, {"FoodSanDiego": 1, "chicagofood": 1}), \
                mock.patch("sys.argv", ["locations.py", "--all", "--subreddit", "FoodSanDiego",
                                        "--subreddit", "chicagofood"]):
            with self.assertRaises(SystemExit) as stop:
                locations.main()
        self.assertIn("FoodSanDiego", str(stop.exception))
        self.assertNotIn("chicagofood", str(stop.exception))
        with open(files["FoodSanDiego"], encoding="utf-8") as f:
            self.assertEqual(f.read(), '{"keep": []}')
        with open(files["chicagofood"], encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"a diner": [[41.88, -87.63, "1 W MADISON ST", "Chicago"]]})
        with open(self.cache, encoding="utf-8") as f:
            self.assertEqual(list(json.load(f)), ["388 E MAIN ST|EL CAJON|CA|92020"])

    def test_an_answer_for_an_address_that_was_not_sent_is_left_out(self):
        def ask(chunk):
            hit = (32.79499, -116.95758, True, "388 E MAIN ST, EL CAJON, CA, 92020")
            return {0: hit, 1: hit, -1: hit}
        out = locations.geocode([sd_row("1", "MAL AL SHAM", "388 E MAIN ST", "El Cajon", "92020")], "CA",
                                cache_path=self.cache, ask=ask, pause=0)
        self.assertEqual(out[0]["lat"], 32.79499)
        with open(self.cache, encoding="utf-8") as f:
            self.assertEqual(list(json.load(f)), ["388 E MAIN ST|EL CAJON|CA|92020"])

    def test_the_census_reply_is_not_trusted(self):
        # Ids the reply echoes that were never sent, and a body cut short once.
        answer = ('"1","x",Match,Exact,"388 E MAIN ST, EL CAJON, CA, 92020","-116.957581,32.794990","1","L"\n'
                  '"-1","x",Match,Exact,"388 E MAIN ST, EL CAJON, CA, 92020","-116.957581,32.794990","1","L"\n'
                  '"0","x",Match,Exact,"388 E MAIN ST, EL CAJON, CA, 92020","-116.957581,32.794990","1","L"\n')
        replies = [http.client.IncompleteRead(b'"0","x",Mat'), answer.encode()]

        def urlopen(request, timeout):
            response = mock.MagicMock()
            response.__enter__.return_value.read.side_effect = [replies.pop(0)]
            return response
        with mock.patch.object(locations.urllib.request, "urlopen", urlopen), \
                mock.patch.object(locations.time, "sleep") as sleep:
            found = locations.census_batch([("388 E MAIN ST", "EL CAJON", "CA", "92020")])
        self.assertEqual(list(found), [0])
        self.assertEqual(sleep.call_count, 1)              # retried once, then answered
        self.assertEqual(replies, [])

    def test_the_census_answer_keeps_every_match_and_whether_it_was_exact(self):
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
            # Ties and misses are dropped; whether a Non_Exact one pins is decided later (accepted).
            self.assertEqual(locations.census_batch(addresses),
                             {0: (32.79499, -116.957581, True, "388 E MAIN ST, EL CAJON, CA, 92020"),
                              3: (32.71575, -117.14098, False, "2469 BROADWAY, SAN DIEGO, CA, 92102")})
        self.assertIn("Public_AR_Current", sent[0])
        self.assertIn("0,388 E MAIN ST,EL CAJON,CA,92020\n1,1 NO ST,SAN DIEGO,CA,92101\n", sent[0])

    def test_a_non_exact_match_pins_only_where_it_is_the_address_sent(self):
        def ask(chunk):
            # The Census's answer for each street sent, all Non_Exact.
            answers = {"2469 E BROADWAY": "2469 BROADWAY, SAN DIEGO, CA, 92102",
                       "872 EASTLAKE PKWY": "872 EASTLAKE DR, CHULA VISTA, CA, 91914",
                       "2591 UNIVERSITY AVE": "2591 UNIVERSITY AVE, SAN DIEGO, CA, 92104"}
            return {i: (32.7, -117.1, False, answers[a[0]]) for i, a in enumerate(chunk)}
        rows = [sd_row("1", "KINGFISHER", "2469 E BROADWAY", zipcode="92102"),
                sd_row("2", "LUSCIOUS DUMPLINGS", "872 EASTLAKE PKWY", "Chula Vista", "91914"),
                sd_row("3", "BLACK RADISH", "2591 UNIVERSITY AVE", zipcode="92103")]
        out = locations.geocode(rows, "CA", cache_path=self.cache, ask=ask, pause=0)
        # The Broadway match is the address, and University Avenue in another zip of the same city;
        # the Parkway is another street.
        self.assertEqual([r["dba"] for r in out if r["lat"] is not None], ["KINGFISHER", "BLACK RADISH"])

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


class SameAddress(unittest.TestCase):
    """When a Non_Exact Census match is the address sent, spelled another way.
    The cases are real San Diego answers from 2026-12."""

    @staticmethod
    def same(street, matched, zipcode, city="SAN DIEGO"):
        return locations.same_address((street, city, "CA", zipcode), matched)

    def test_a_direction_or_type_one_side_leaves_out_is_the_same_address(self):
        for street, matched, zipcode in (
                ("2469 E BROADWAY", "2469 BROADWAY, SAN DIEGO, CA, 92102", "92102"),
                ("2445 HOTEL CIRCLE PL", "2445 HOTEL CIRCLE PL N, SAN DIEGO, CA, 92108", "92108"),
                ("635 S HOTEL CIRCLE", "635 HOTEL CIR S, SAN DIEGO, CA, 92108", "92108"),
                ("1461 N SANTA FE", "1461 N SANTA FE AVE, VISTA, CA, 92084", "92084"),
                ("5059 FEDERAL BLVD BLVD", "5059 FEDERAL BLVD, SAN DIEGO, CA, 92102", "92102"),
                ("3603 1/2 OCEAN RANCH BLVD", "3603 1/2 OCEAN RANCH BL, OCEANSIDE, CA, 92056", "92056"),
                ("1652 CAMINO DEL RIO N", "1652 CAM DEL RIO N, SAN DIEGO, CA, 92108", "92108"),
                ("1923 CALLE BARCELONA", "1923 CLL BARCELONA, CARLSBAD, CA, 92009", "92009"),
                ("3980 03RD AVE", "3980 3RD AVE, SAN DIEGO, CA, 92103", "92103"),
                ("100 E ST", "100 E ST, CHULA VISTA, CA, 91910", "91910")):
            with self.subTest(street=street):
                self.assertTrue(self.same(street, matched, zipcode))

    def test_another_number_street_type_direction_or_zip_is_refused(self):
        for street, matched, zipcode in (
                ("2470 E BROADWAY", "2469 BROADWAY, SAN DIEGO, CA, 92102", "92102"),
                ("3999 MISSION BLVD", "3999 MISSION BAY DR, SAN DIEGO, CA, 92109", "92109"),
                ("12011 SCRIPPS HIGHLANDS DR", "12011 SCRIPPS HIGHLAND DR, SAN DIEGO, CA, 92131", "92131"),
                ("872 EASTLAKE PKWY", "872 EASTLAKE DR, CHULA VISTA, CA, 91914", "91914"),
                ("639 E FELICITA AVE", "639 FELICITA PL, ESCONDIDO, CA, 92025", "92025"),
                ("527 S COAST HY 101", "527 N COAST HIGHWAY 101, ENCINITAS, CA, 92024", "92024"),
                ("2591 UNIVERSITY AVE", "2591 UNIVERSITY AVE, LA MESA, CA, 91942", "92103"),
                ("609 BROADWAY B", "609 BROADWAY, CHULA VISTA, CA, 91910", "91910"),
                ("1 A ST", "garbled", "92101")):
            with self.subTest(street=street):
                self.assertFalse(self.same(street, matched, zipcode))

    def test_another_zip_in_the_same_city_is_the_same_address_but_not_in_another_city(self):
        # The Census's zip areas are not the post office's: Black Radish's permit says 92103.
        self.assertTrue(self.same("2591 UNIVERSITY AVE", "2591 UNIVERSITY AVE, SAN DIEGO, CA, 92104", "92103"))
        self.assertTrue(self.same("3784 MISSION AVE", "3784 MISSION AVE, OCEANSIDE, CA, 92058", "92054", "OCEANSIDE"))
        self.assertFalse(self.same("3784 MISSION AVE", "3784 MISSION AVE, SAN DIEGO, CA, 92116", "92054", "OCEANSIDE"))
        # The same zip under another city's name is the mailing city's (La Jolla is 92037 in San Diego).
        self.assertTrue(self.same("7524 LA JOLLA BLVD", "7524 LA JOLLA BLVD, LA JOLLA, CA, 92037", "92037"))
        # Another zip does not excuse another street type.
        self.assertFalse(self.same("960 EASTLAKE PKWY", "960 EASTLAKE DR, CHULA VISTA, CA, 91914", "91913",
                                   "CHULA VISTA"))

    def test_a_name_that_is_a_type_word_is_still_a_name(self):
        self.assertEqual(locations.street_parts("3794 PLAZA DR"), ("3794", ("PLAZA",), ("DR",), ()))
        self.assertTrue(self.same("3794 PLAZA DR", "3794 PLAZA DR, OCEANSIDE, CA, 92056", "92054", "OCEANSIDE"))
        self.assertFalse(self.same("3794 PLAZA DR", "3794 PLAZA WAY, OCEANSIDE, CA, 92056", "92054", "OCEANSIDE"))

    def test_with_no_zip_the_city_decides(self):
        self.assertTrue(self.same("2469 E BROADWAY", "2469 BROADWAY, SAN DIEGO, CA, 92102", ""))
        self.assertFalse(self.same("2469 E BROADWAY", "2469 BROADWAY, CHULA VISTA, CA, 91910", ""))

    def test_a_dropped_direction_is_refused_where_the_census_knows_the_directed_street(self):
        # The Census has an S Coast Hwy 101 in Encinitas, so a "937 S" it
        # answered without the S was put on another stretch of the road.
        cache = {"527 S COAST HWY 101|ENCINITAS|CA|92024": [33.04, -117.29, True, ""],
                 "616 W MARKET ST|SAN DIEGO|CA|92101": [32.71, -117.16, False, "616 MARKET ST, SAN DIEGO, CA, 92101"],
                 "181 W MARKET|SAN DIEGO|CA|92101": [32.71, -117.17, False, "181 W MARKET ST, SAN DIEGO, CA, 92101"]}
        directed = locations.directed_streets(cache)
        self.assertEqual(directed, {(("COAST", "101"), "92024"), (("MARKET",), "92101")})
        jojos = ("937 S COAST HWY 101", "ENCINITAS", "CA", "92024")
        self.assertIsNone(locations.accepted(jojos, [33.07, -117.30, False, "937 COAST HWY 101, ENCINITAS, CA, 92024"],
                                             directed))
        self.assertIsNone(locations.accepted(("616 W MARKET ST", "SAN DIEGO", "CA", "92101"),
                                             cache["616 W MARKET ST|SAN DIEGO|CA|92101"], directed))
        # A direction the county left out and the Census added is still the address.
        self.assertEqual(locations.accepted(("181 MARKET ST", "SAN DIEGO", "CA", "92101"),
                                            [32.71, -117.17, False, "181 W MARKET ST, SAN DIEGO, CA, 92101"], directed),
                         (32.71, -117.17))
        # With no directed Broadway in 92102, the county's E is only a spelling.
        self.assertEqual(locations.accepted(("2469 E BROADWAY", "SAN DIEGO", "CA", "92102"),
                                            [32.7, -117.1, False, "2469 BROADWAY, SAN DIEGO, CA, 92102"], directed),
                         (32.7, -117.1))

    def test_an_answer_in_another_direction_than_the_unit_split_off_is_refused(self):
        # "635 HOTEL CIR S" on a street the loader does not know to be
        # directed goes out as 635 HOTEL CIR with unit S; the Census's guess
        # of Hotel Circle North is the other side of the freeway.
        address = ("635 HOTEL CIR", "SAN DIEGO", "CA", "92108")
        north = [32.7613, -117.1686, False, "635 HOTEL CIR N, SAN DIEGO, CA, 92108"]
        self.assertIsNone(locations.accepted(address, north, unit="S"))
        self.assertIsNone(locations.accepted(address, north, unit="S 100"))
        self.assertEqual(locations.accepted(address, north, unit="N"), (32.7613, -117.1686))
        # A suite that is no direction says nothing, and neither does no suite.
        self.assertEqual(locations.accepted(address, north, unit="12"), (32.7613, -117.1686))
        self.assertEqual(locations.accepted(address, north), (32.7613, -117.1686))
        # The unit reaches it from the loader's row.
        with tempfile.TemporaryDirectory() as d:
            rows = [sd_row("1", "SOUTH SIDE", "635 HOTEL CIR S", zipcode="92108", geocode_street="635 HOTEL CIR"),
                    sd_row("2", "NORTH SIDE", "635 HOTEL CIR N", zipcode="92108", geocode_street="635 HOTEL CIR")]
            rows[0]["geocode_unit"], rows[1]["geocode_unit"] = "S", "N"
            out = locations.geocode(rows, "CA", cache_path=os.path.join(d, "census.json"), pause=0,
                                    ask=lambda chunk: {0: tuple(north)})
        self.assertEqual([r["lat"] for r in out], [None, 32.7613])

    def test_an_exact_match_always_pins_and_an_old_cache_entry_never_does(self):
        self.assertEqual(locations.accepted(("1 A ST", "X", "CA", "1"), [1.0, 2.0, True, ""]), (1.0, 2.0))
        self.assertIsNone(locations.accepted(("1 A ST", "X", "CA", "1"), [1.0, 2.0]))

    def test_an_entry_cached_in_the_old_shape_is_asked_again(self):
        with tempfile.TemporaryDirectory() as d:
            cache = os.path.join(d, "census.json")
            with open(cache, "w", encoding="utf-8") as f:
                json.dump({"388 E MAIN ST|EL CAJON|CA|92020": [32.79499, -116.95758]}, f)
            asked = []

            def ask(chunk):
                asked.append(list(chunk))
                return {0: (32.79499, -116.95758, True, "388 E MAIN ST, EL CAJON, CA, 92020")}
            out = locations.geocode([sd_row("1", "MAL AL SHAM", "388 E MAIN ST", "El Cajon", "92020")], "CA",
                                    cache_path=cache, ask=ask, pause=0)
        self.assertEqual(len(asked), 1)
        self.assertEqual((out[0]["lat"], out[0]["lng"]), (32.79499, -116.95758))


def pin(street, lat=43.65, lng=-79.38, area="Toronto"):
    return [lat, lng, street, area]


class MergedSpellings(unittest.TestCase):
    """A place's licences are filed under many spellings; the pins follow the merges."""

    def test_a_merged_spellings_pins_join_its_targets_and_the_spelling_keeps_its_own(self):
        groups = {"mssm yorkville": [pin("154 CUMBERLAND ST", 43.67, -79.392)],
                  "phils bbq": [pin("9816 MISSION GORGE RD", 32.8, -117.1)],
                  "phils bbq of point loma": [pin("3750 SPORTS ARENA BLVD", 32.75, -117.2)]}
        out = locations.carry(groups, {"mssm yorkville": "mssm", "phils bbq of point loma": "phils bbq",
                                       "never licensed": "phils bbq"})
        # The target had no licence of its own: it gets one, and the old key still has it too.
        self.assertEqual(out["mssm"], groups["mssm yorkville"])
        self.assertEqual(out["mssm yorkville"], groups["mssm yorkville"])
        self.assertEqual([r[2] for r in out["phils bbq"]], ["9816 MISSION GORGE RD", "3750 SPORTS ARENA BLVD"])
        self.assertEqual(len(groups["phils bbq"]), 1, "the rows read are not changed")

    def test_an_address_the_target_already_has_is_not_listed_twice(self):
        out = locations.carry({"glo noodle house": [pin("4450 W 38TH AVE", 39.7, -105.0)],
                               "glo": [pin("4450 w 38th Ave", 39.70002, -105.0), pin("1 ELSEWHERE", 39.7, -105.0),
                                       pin("2 OTHER ST", 39.8, -105.0)]}, {"glo": "glo noodle house"})
        self.assertEqual([r[2] for r in out["glo noodle house"]], ["4450 W 38TH AVE", "2 OTHER ST"])

    def test_a_key_pinned_to_itself_carries_nothing(self):
        groups = {"toms": [pin("1 A ST")]}
        self.assertEqual(locations.carry(groups, {"toms": "toms"}), groups)

    def test_the_merges_are_read_from_the_migrations_by_city(self):
        merges = locations.written_merges("FoodSanDiego")
        self.assertEqual(merges["phils bbq of point loma"], "phils bbq")
        self.assertNotIn("mssm yorkville", merges)
        self.assertEqual(locations.written_merges("FoodToronto")["mssm yorkville"], "mssm")
        self.assertTrue(locations.written_merges("austinfood"))

    def test_an_exclusion_is_not_read_as_a_merge(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "city_merges_x.sql"), "w", encoding="utf-8") as f:
                f.write("insert into alias_overrides values\n  ('a', 'joe''s', 'joes', 'review: Joe''s, again'),\n"
                        "  ('b', 'x', 'y', 'n');\ninsert into excluded_entities values\n  ('a', 'market', 'n');\n")
            self.assertEqual(locations.written_merges("a", d), {"joe's": "joes"})

    def test_the_file_serves_the_board_before_and_after_the_merge_is_run(self):
        rows = [{"id": "1", "dba": "MSSM Yorkville", "boro": "Toronto", "street": "154 CUMBERLAND ST",
                 "lat": 43.67, "lng": -79.392},
                {"id": "2", "dba": "Nobody Said", "boro": "Toronto", "street": "1 A ST", "lat": 43.6, "lng": -79.4},
                {"id": "3", "dba": "Unmerged", "boro": "Toronto", "street": "2 A ST", "lat": 43.6, "lng": -79.4}]
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "t.json")
            with mock.patch.dict(locations.FETCHERS, {"FoodToronto": lambda: rows}), \
                    mock.patch.dict(geo.FILES, {"FoodToronto": out}), \
                    mock.patch.dict(locations.MIN_NAMES, {"FoodToronto": 1}), \
                    mock.patch.object(locations, "MIN_ON_BOARD", 1), \
                    mock.patch.object(locations, "written_merges",
                                      return_value={"mssm yorkville": "mssm", "unmerged": "other"}), \
                    mock.patch.object(locations, "board_merges", return_value={"unmerged": "unmerged"}), \
                    mock.patch.object(locations, "board_keys", return_value={"mssm yorkville", "unmerged"}):
                locations.write("FoodToronto", every=False)
            with open(out, encoding="utf-8") as f:
                # The database's own decision about "unmerged" wins over the file's.
                self.assertEqual(set(json.load(f)), {"mssm yorkville", "mssm", "unmerged"})


class Reviewed(unittest.TestCase):
    """pin_review.py: corrections looked up in the source, never made up."""

    def test_another_businesss_licence_is_neither_pinned_nor_carried(self):
        groups = {"black box": [pin("314 E 13TH AVE")], "flora": [pin("3500 CHESTNUT Pl"), pin("1 KEPT ST")]}
        review = [("denverfood", "black box", None, "a music venue"),
                  ("denverfood", "flora", ("3500 CHESTNUT PL",), "another business")]
        cleaned = locations.without_wrong_places("denverfood", groups, review)
        self.assertEqual(cleaned, {"flora": [pin("1 KEPT ST")]})
        self.assertEqual(locations.carry(cleaned, {"black box": "black box bakery"}), cleaned)
        self.assertEqual(locations.without_wrong_places("chicagofood", groups, review), groups)

    def test_a_spelling_that_lost_another_businesss_pin_shows_the_place_it_means(self):
        # "sunnys" is a hospital counter's licence and Sunnys Chinese to commenters.
        groups = {"sunnys": [pin("2075 BAYVIEW AVE")], "sunnys chinese": [pin("60 KENSINGTON AVE")]}
        out = locations.place("FoodToronto", groups, {"sunnys": "sunnys chinese"})
        self.assertEqual(out["sunnys"], groups["sunnys chinese"])
        self.assertEqual(out["sunnys chinese"], groups["sunnys chinese"])
        self.assertNotIn("sunnys", locations.place("FoodToronto", groups, {}))
        # A key left with only carried pins, and merged into nothing itself, keeps those.
        out = locations.place("denverfood", {"flora": [pin("3500 CHESTNUT PL")], "flora cafe": [pin("380 W 12TH")]},
                              {"flora cafe": "flora"})
        self.assertEqual(out["flora"], [pin("380 W 12TH")])

    def test_the_reviewed_branch_is_first_and_a_missing_one_changes_nothing(self):
        groups = {"taco stand": [pin("645 B ST"), pin("621 PEARL ST")]}
        out = locations.reviewed_first("FoodSanDiego", groups, [("FoodSanDiego", "taco stand", "621 PEARL ST", "")])
        self.assertEqual([r[2] for r in out["taco stand"]], ["621 PEARL ST", "645 B ST"])
        with mock.patch("builtins.print") as said:
            self.assertEqual(locations.reviewed_first(
                "FoodSanDiego", groups, [("FoodSanDiego", "taco stand", "9 GONE ST", "")]), groups)
        self.assertIn("9 GONE ST", said.call_args[0][0])

    def test_the_cap_comes_after_the_review(self):
        groups = {"chain": [pin(f"{i} A ST", 43.5 + i / 1000) for i in range(1, 30)]}
        with mock.patch.object(locations, "reviewed_first",
                               lambda s, g: {k: v[::-1] for k, v in g.items()}):
            out = locations.place("FoodToronto", groups, {})
        self.assertEqual((out["chain"][0][2], len(out["chain"])), ("29 A ST", locations.MAX_LOCATIONS))

    def test_every_review_row_is_a_city_and_a_key_and_says_why(self):
        for sub, key, address, reason in (locations.pin_review.FIRST + locations.pin_review.NOT_THE_PLACE):
            with self.subTest(key=key):
                self.assertIn(sub, geo.FILES)
                self.assertEqual(key, locations.extract.normalize_entity(key))
                self.assertTrue(reason)
                for a in [address] if isinstance(address, str) else address or ():
                    self.assertEqual(a, a.upper())

    def test_the_committed_files_pin_what_the_review_says(self):
        for sub, key, address, _reason in locations.pin_review.FIRST:
            with self.subTest(key=key):
                self.assertEqual(geo._LOCATIONS[sub][key][0][2].upper(), address)
        for sub, key, addresses, _reason in locations.pin_review.NOT_THE_PLACE:
            with self.subTest(key=key):
                have = geo._LOCATIONS[sub].get(key, [])
                if addresses is None:       # nothing, or the pins of the place it is merged into
                    target = locations.written_merges(sub).get(key)
                    self.assertEqual(have, geo._LOCATIONS[sub].get(target, []))
                else:
                    self.assertFalse({r[2].upper() for r in have} & set(addresses))


class TorontoPoints(unittest.TestCase):
    """The city's list puts some addresses on the wrong side of Yonge Street."""

    WEST, EAST = (43.64277, -79.42621), (43.6626, -79.3352)
    POINTS = {"1117 QUEEN ST W": [WEST], "1117 QUEEN ST E": [EAST], "500 FRONT ST W": [(43.6425, -79.399)],
              "1 BYNG AVE": [(43.69144, -79.27921), (43.77654, -79.41441)], "25 THE WEST MALL": [(43.6115, -79.557)]}

    def test_a_point_on_the_other_side_of_yonge_is_moved_to_the_registers(self):
        self.assertEqual(locations.right_point("1117 QUEEN ST W", self.EAST, self.POINTS), self.WEST)

    def test_a_point_at_its_address_or_within_a_big_site_is_left(self):
        near = (43.6429, -79.4263)
        self.assertEqual(locations.right_point("1117 QUEEN ST W", near, self.POINTS), near)
        mall = (43.6135, -79.5585)
        self.assertEqual(locations.right_point("25 THE WEST MALL", mall, self.POINTS), mall)

    def test_a_wrong_point_the_register_cannot_settle_is_dropped(self):
        # No such address on the register, and the point is the west side's.
        self.assertIsNone(locations.right_point("500 FRONT ST E", (43.6425, -79.399), self.POINTS))
        # Two streets of the name, in two of the old municipalities.
        self.assertIsNone(locations.right_point("1 BYNG AVE", (43.72, -79.35), self.POINTS))

    def test_a_street_of_the_name_elsewhere_does_not_take_the_pin(self):
        # The register has 79 Portland St in Etobicoke only, and downtown's 75 and 85.
        downtown, etobicoke = (43.64376, -79.39974), (43.61976, -79.49589)
        points = {"79 PORTLAND ST": [etobicoke], "75 PORTLAND ST": [(43.6436, -79.3996)], "85 PORTLAND ST": [(43.644, -79.4)]}
        self.assertEqual(locations.right_point("79 PORTLAND ST", downtown, points), downtown)
        # Far from every near number, the point is somewhere else after all.
        self.assertEqual(locations.right_point("79 PORTLAND ST", (43.70, -79.30), points), etobicoke)

    def test_an_address_the_register_does_not_have_keeps_the_lists_point(self):
        self.assertEqual(locations.right_point("9 NEW ST", self.EAST, self.POINTS), self.EAST)

    def test_the_rows_are_checked_by_the_street_without_its_unit(self):
        rows = [{"dba": "A", "street": "1117 Queen St W, Unit-2", "lat": self.EAST[0], "lng": str(self.EAST[1])},
                {"dba": "B", "street": "500 Front St E", "lat": 43.6425, "lng": -79.399},
                {"dba": "C", "street": "1117 Queen St W", "lat": None, "lng": None},
                {"dba": "D", "street": None, "lat": 43.7, "lng": -79.4}]
        out = locations.check_points(rows, self.POINTS, lambda s: (s.split(",")[0].upper(), None))
        self.assertEqual([(r["lat"], r["lng"]) for r in out],
                         [self.WEST, (None, None), (None, None), (43.7, -79.4)])

    def test_a_register_cut_short_refuses_the_file(self):
        text = ('ADDRESS_FULL,geometry\n1117 Queen St W,"{""coordinates"": [[-79.42621, 43.64277]], '
                '""type"": ""MultiPoint""}"\nBroken,\n')
        with self.assertRaises(locations.NotGeocoded):
            locations.address_points(text)
        with mock.patch.object(locations, "MIN_ADDRESS_POINTS", 1):
            self.assertEqual(dict(locations.address_points(text)), {"1117 QUEEN ST W": [self.WEST]})

    def test_a_register_that_cannot_be_read_refuses_the_file(self):
        import sys
        import types

        def down(url):
            raise http.client.IncompleteRead(b"")
        loader = types.SimpleNamespace(toronto=lambda: [], _get=down, toronto_street_unit=None)
        with mock.patch.dict(sys.modules, {"city_restaurants": loader}):
            with self.assertRaises(locations.NotGeocoded):
                locations.FETCHERS["FoodToronto"]()


if __name__ == "__main__":
    unittest.main()
