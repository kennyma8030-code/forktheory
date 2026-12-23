"""place_labels.json is loaded whole and replaces the table, so a bad file
empties or mislabels a city's cuisine filter without an error."""

import collections
import unittest

import place_labels
import subreddits


class TheFile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = place_labels.read()

    def test_every_city_but_new_york_has_cuisines(self):
        # New York's cuisine is the city's own record (restaurants.py).
        with_cuisine = collections.Counter(s for s, _, cuisine, _ in self.rows if cuisine)
        self.assertEqual(set(with_cuisine), set(subreddits.SUBREDDITS) - {subreddits.HOME})
        self.assertGreater(min(with_cuisine.values()), 1000)

    def test_a_place_is_labeled_once_and_with_something(self):
        self.assertEqual(len({(s, k) for s, k, _, _ in self.rows}), len(self.rows))
        self.assertEqual([r for r in self.rows if not r[1] or r[1] != r[1].strip()], [])

    def test_one_list_of_cuisines_for_every_city(self):
        # A cuisine only the later cities use would be a misspelling of one of the list's.
        later = {"FoodToronto", "denverfood", "FoodSanDiego"}
        known = {c for s, _, c, _ in self.rows if c and s not in later}
        self.assertEqual({c for s, _, c, _ in self.rows if c and s in later} - known, set())

    def test_names_that_say_what_they_serve_have_that_cuisine(self):
        # A run of labels that slipped a line shows up here first.
        says = {"pizza": {"Pizza", "Italian"}, "sushi": {"Japanese"}, "thai": {"Thai"}, "burger": {"Hamburgers"},
                "donuts": {"Donuts"}, "taqueria": {"Mexican"}}
        seen, right = collections.Counter(), collections.Counter()
        for s, key, cuisine, _ in self.rows:
            for word, cuisines in says.items():
                if cuisine and word in key.split():
                    seen[s] += 1
                    right[s] += cuisine in cuisines
        for s in seen:
            with self.subTest(city=s):
                self.assertGreater(right[s] / seen[s], 0.85)


if __name__ == "__main__":
    unittest.main()
