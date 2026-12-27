"""One place under two names (app/doubles.py), and what only looks like it."""

import unittest
from types import SimpleNamespace

from app import doubles


def found(places, areas, said, licensed=None, cuisine=None, chains=()):
    m = SimpleNamespace(people=places, gone=frozenset(), areas={a: frozenset(k) for a, k in areas.items()},
                        official=cuisine or {}, chains=frozenset(chains))
    # Many others, so that an area with two places is not half the city.
    m.people = {**places, **{f"other{i} place": 1 for i in range(60)}}
    return {(a, b): sure for a, b, _, sure, _ in doubles.pairs(m, licensed or {}, lambda keys: {k: set(said.get(k, ())) for k in keys})}


class Doubles(unittest.TestCase):
    def test_a_plural_a_space_a_slip_and_a_word_for_what_is_sold(self):
        pairs = (("ba noi", "banoi"), ("ponces", "ponce"), ("shamshiri grill", "shamshiri"), ("carmine lonardos", "carmine leonardos"))
        for a, b in pairs:
            got = found({a: 90, b: 9}, {"soho": (a, b)}, {a: ("x", "y", "z"), b: ("x", "y", "z")})
            self.assertEqual(got, {(a, b): True}, a)

    def test_neighbours_with_like_names_are_two_places(self):
        for a, b in (("hop kee", "hop lee"), ("jin ramen", "kin ramen"), ("milano market ues", "milano market uws"), ("sugarfish", "sugarfish 2"),
                     ("win son", "win son bakery"), ("joes", "joes beverly hills")):
            self.assertEqual(found({a: 90, b: 40}, {"soho": (a, b)}, {a: ("x", "y", "z"), b: ("x", "y", "z")}), {}, a)

    def test_what_speaks_against_it(self):
        two, near, said = {"ba noi": 90, "banoi": 9}, {"soho": ("ba noi", "banoi")}, {"ba noi": ("pho",), "banoi": ("pho",)}
        self.assertEqual(found(two, near, said), {("ba noi", "banoi"): True})
        for case in (dict(licensed={"ba noi": "BA NOI", "banoi": "BANOI INC"}), dict(cuisine={"ba noi": "Thai", "banoi": "Pizza"}), dict(chains=("banoi",)),
                     dict(areas={"soho": ("ba noi",), "harlem": ("banoi",)}), dict(said={"ba noi": ("pho",), "banoi": ("tacos",)})):
            self.assertEqual(found(**{"places": two, "areas": near, "said": said, **case}), {("ba noi", "banoi"): False}, case)

    def test_a_short_name_that_several_places_go_by(self):
        a = {"joes pizza": 50, "joes shanghai noodle": 40, "joes": 9}
        self.assertEqual(found(a, {"soho": tuple(a)}, {k: ("x",) for k in a}), {})
