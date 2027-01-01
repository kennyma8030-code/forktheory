"""The neighborhoods of Toronto, Denver and San Diego: how a pin is found in a
published area (pin_neighborhoods.py), and what the committed file then says."""

import collections
import json
import unittest

import locations
import pin_neighborhoods as pn
import place_labels
from app import geo, hoods

CITIES = tuple(pn.SOURCES)


def square(south, west, size=1.0):
    n, e = south + size, west + size
    return [[west, south], [e, south], [e, n], [west, n], [west, south]]


def area(name, *rings, kind="Polygon"):
    return {"properties": {"name": name}, "geometry": {"type": kind, "coordinates": list(rings)}}


class Finding(unittest.TestCase):
    def test_a_point_is_in_the_area_around_it_and_not_in_its_hole(self):
        areas = pn.boundaries({"features": [
            area("Ring", square(0, 0, 3), square(1, 1)), area("Middle", square(1, 1)),
            area("Two parts", [square(10, 10)], [square(20, 20)], kind="MultiPolygon"),
            {"properties": {"name": "No shape"}, "geometry": None}]}, "name")
        for at, name in (((.5, .5), "Ring"), ((1.5, 1.5), "Middle"), ((10.5, 10.5), "Two parts"),
                         ((20.5, 20.5), "Two parts"), ((15, 15), None), ((5, 1), None)):
            with self.subTest(at=at):
                self.assertEqual(pn.area_at(areas, *at), name)

    def test_the_name_shown(self):
        for sub, published, town, name in (
                ("denverfood", "Five Points", "Denver", "RiNo / Five Points"), ("denverfood", "Baker", "Denver", "Baker"),
                ("FoodToronto", "North Riverdale", "Toronto", "Greektown / Riverdale"),
                ("FoodSanDiego", "NORTH PARK", "San Diego", "North Park"), ("FoodSanDiego", "TERALTA EAST", "San Diego", "City Heights"),
                ("FoodSanDiego", "POWAY (CITY)", "Poway", "Poway"), ("FoodSanDiego", "O'FARRELL", "San Diego", "O'Farrell"),
                # County land beside a town, and an area that is no neighborhood: the address's town.
                ("FoodSanDiego", "EL CAJON UNINCORPORATED", "Jamul", "Jamul"), ("FoodSanDiego", "NORTH CITY", "Del Mar", "Del Mar"),
                ("FoodSanDiego", "NORTH CITY", "", None), ("FoodSanDiego", "SAN DIEGO", "San Diego", None),
                ("FoodToronto", None, "Toronto", None)):
            with self.subTest(sub=sub, published=published):
                self.assertEqual(pn.shown(sub, published, town), name)

    def test_the_first_pin_decides_and_a_spelling_goes_where_its_place_is(self):
        areas = pn.boundaries({"features": [area("Baker", square(0, 0)), area("Hale", square(5, 5))]}, "name")
        pins = {"a": [[.5, .5, "", "Denver"], [5.5, 5.5, "", "Denver"]], "b": [[5.5, 5.5, "", "Denver"]],
                "nowhere": [[9, 9, "", "Denver"]]}
        merges = {"as": "a", "b": "a", "lost": "nowhere", "gone": "not pinned"}
        # "b" has a pin of its own until it is merged, and keeps the neighborhood of that.
        self.assertEqual(pn.labels("denverfood", areas, pins, merges), {"a": "Baker", "as": "Baker", "b": "Hale"})

    def test_a_branch_is_where_it_says_and_not_where_the_first_one_is(self):
        known = hoods.spellings("FoodSanDiego", ["North Park", "Ocean Beach", "Convoy / Kearny Mesa"])
        for key, note, same in (
                ("city taco", "spelling", True), ("city tacos san diego", "with descriptor", True), ("city tacos ocean beach", "short name", False),
                ("city tacos ob", "with descriptor", False), ("city tacos north park", "a location of City Tacos", True),
                ("city tacos on 30th", "review 2026-12: a location of City Tacos", False)):
            with self.subTest(key=key):
                self.assertEqual(pn.same_place(key, "city tacos", "North Park", note, known), same)
        # The place's own name is no address: Convoy Noodle House in North Park.
        self.assertTrue(pn.same_place("convoy noodles", "convoy noodle house", "North Park", "spelling", known))

    def test_a_cuisine_is_left_alone(self):
        rows = [("chicagofood", "x", "Pizza", "Loop"), ("denverfood", "a", "Thai", None), ("denverfood", "b", "Bar", "Old"),
                ("denverfood", "c", None, "Old"), ("FoodSanDiego", "a", "Thai", "La Mesa")]
        self.assertEqual(pn.relabel(rows, "denverfood", {"a": "Baker", "new": "Hale"}), [
            rows[0], ("denverfood", "a", "Thai", "Baker"), ("denverfood", "b", "Bar", None),
            ("denverfood", "new", None, "Hale"), rows[4]])


class TheFile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.known = collections.defaultdict(dict)
        for sub, key, _, hood in place_labels.read():
            if hood:
                cls.known[sub][key] = hood
        cls.pins = {}
        for sub in CITIES:
            with open(geo.FILES[sub], encoding="utf-8") as f:
                cls.pins[sub] = json.load(f)

    def test_every_pinned_place_has_one_and_no_other_does(self):
        # The merges change under review (issue #30), and the labels are
        # written from the corrected ones: a name whose merge was taken back
        # has none, so this asks only that what is there has a reason.
        for sub in CITIES:
            pinned, merges = self.pins[sub].keys(), locations.written_merges(sub)
            with self.subTest(city=sub):
                self.assertGreater(len(pinned & self.known[sub].keys()) / len(pinned), .99)
                copied = self.known[sub].keys() - pinned
                self.assertGreater(len(copied), 1000)
                self.assertEqual({k for k in copied if merges.get(k) not in pinned}, set())
                self.assertEqual({k for k in copied if self.known[sub][k] != self.known[sub][merges[k]]}, set())

    def test_no_branch_has_the_label_of_another(self):
        for sub in CITIES:
            known, pinned = self.known[sub], self.pins[sub]
            merges, notes, names = locations.written_merges(sub), locations.merge_notes(sub), hoods.spellings(sub, known.values())
            with self.subTest(city=sub):
                self.assertEqual([k for k in known.keys() - pinned.keys()
                                  if not pn.same_place(k, merges[k], known[k], notes[k], names)], [])
        for sub, key in (("FoodSanDiego", "city tacos ocean beach"), ("FoodSanDiego", "buona forchetta san marcos"),
                         ("FoodToronto", "adrak richmond hill")):
            with self.subTest(place=key):
                self.assertNotIn(key, self.known[sub])

    def test_a_name_that_says_an_airport_is_the_only_one_with_its_label(self):
        # A counter at the gates is the oldest licence of many a place in town
        # (pin_review.py). These were read one by one, and are out there.
        there = {k for k, rows in self.pins["denverfood"].items() if " PENA " in rows[0][2].upper()}
        self.assertEqual(there, {"blue sky bar", "city wok", "elways", "half moon empanadas"})
        self.assertEqual([k for sub, at in (("FoodToronto", "ISLAND AIRPORT"), ("FoodSanDiego", "3301 N HARBOR DR"))
                          for k, rows in self.pins[sub].items() if at in rows[0][2].upper()], [])

    def test_places_everybody_can_place(self):
        for sub, key, hood in (
                ("FoodToronto", "jumbo empanadas", "Kensington Market / Chinatown"),
                ("FoodToronto", "pizzeria badiali", "Ossington / Trinity Bellwoods"),
                ("denverfood", "star kitchen", "Athmar Park"), ("denverfood", "sushi den", "Platt Park"),
                ("denverfood", "little man ice cream", "LoHi / Highland"),
                ("FoodSanDiego", "phils bbq", "Midway / Liberty Station"), ("FoodSanDiego", "hodads", "Ocean Beach"),
                ("FoodSanDiego", "tacos el gordo", "Chula Vista"), ("FoodSanDiego", "filippis", "Little Italy")):
            with self.subTest(place=key):
                self.assertEqual(self.known[sub].get(key), hood)

    def test_names_are_written_to_be_read(self):
        for sub in CITIES:
            for name in set(self.known[sub].values()):
                with self.subTest(city=sub, name=name):
                    self.assertFalse(name.isupper() and len(name) > 3)
                    self.assertNotRegex(name, r"\(|·|Unincorporated|\S/|/\S|^\s|\s$")
                    self.assertLessEqual(len(name), 50)

    def test_the_filter_holds_them_all(self):
        # A neighborhood past the cap would be on the cards and not in the filter.
        for sub in CITIES:
            count = collections.Counter(self.known[sub].values())
            with self.subTest(city=sub):
                self.assertLessEqual(sum(n >= hoods.MIN_PLACES for n in count.values()), hoods.MAX_HOODS)


if __name__ == "__main__":
    unittest.main()
