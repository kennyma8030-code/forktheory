"""similar.py: what a place is, which two are alike, and which are one place.

No database and no network: people's words go in by hand and the vectors are
made up. tests/test_app_similar.py stores and reads the answers for real.
Whether it still gives the answers that were judged is
eval/similar/combined/check_port.py's to say, since that needs the snapshot.
"""

import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import pytest

np = pytest.importorskip("numpy", reason="similar.py needs: pip install -r requirements-similar.txt")
pytest.importorskip("rapidfuzz", reason="similar.py needs: pip install -r requirements-similar.txt")

from fakes import ROOT, fake_vector  # noqa: E402,F401  (ROOT goes on sys.path)

import embedding as E  # noqa: E402
import similar  # noqa: E402
from similar_names import SamePlace  # noqa: E402

DAY = datetime(2026, 6, 1, tzinfo=timezone.utc)
_ids = iter(range(10**6))


def say(city, key, person, descriptors=(), dishes=(), *, day=0, negated=False, kind=None, status=None, timeframe=None,
        deleted=False, hint=None):
    cid = f"t1_{next(_ids)}"
    city.add(key, person, cid, DAY + timedelta(days=day), negated, kind, hint, status, timeframe, list(descriptors), list(dishes), deleted)
    return cid


class Made:
    """Vectors that are made up: the same text always gets the same one, and
    words listed as near get nearly the same one."""

    def __init__(self, near=()):
        self.near = {w: g[0] for g in near for w in g}

    def get(self, texts):
        out = np.array([fake_vector(self.near.get(t, t), 64) for t in texts], np.float32)
        out += np.array([fake_vector("own " + t, 64) for t in texts], np.float32) * 0.05
        return out / np.linalg.norm(out, axis=1, keepdims=True)


def town(**places):
    """A city of places, each said to be these things by twelve people."""
    city = similar.City({k.replace("_", " "): 12 for k in places})
    for k, words in places.items():
        for p in range(12):
            say(city, k.replace("_", " "), f"{k}{p}", words)
    return city


class Words(unittest.TestCase):
    def test_people_are_counted_and_not_mentions(self):
        city = similar.City({"katzs": 5})
        for _ in range(4):
            say(city, "katzs", "one fan", ["Best  Deli"])
        say(city, "katzs", "another", ["best deli"])
        self.assertEqual(len(city.said["katzs", "said", "best deli"]), 2)

    def test_what_is_denied_is_not_said(self):
        city = similar.City({"katzs": 5})
        say(city, "katzs", "a", ["deli"], negated=True)
        self.assertEqual(dict(city.said), {})

    def test_a_place_too_few_named_is_left_out_but_its_neighborhood_counts(self):
        city = similar.City({"katzs": 5})
        say(city, "nobody", "a", ["deli"], hint="LES")
        self.assertEqual((dict(city.said), city.hints["les"]), ({}, 1))

    def test_a_reason_points_at_the_newest_comment_still_up(self):
        city = similar.City({"katzs": 5})
        say(city, "katzs", "a", ["deli"], day=1)
        kept = say(city, "katzs", "b", ["deli"], day=2)
        say(city, "katzs", "c", ["deli"], day=3, deleted=True)
        self.assertEqual(city.comment["katzs", "deli"][1], kept)
        self.assertEqual(len(city.said["katzs", "said", "deli"]), 3)

    def test_state_and_everyday_words_are_not_compared(self):
        city = town(a=["closed", "udon", "good"], b=["closed", "good"], c=["pizza", "good"])
        bags = similar.bags(city)
        self.assertEqual([t for t, _ in bags["a"]], ["udon"])     # "good" is said of all three, so weighs nothing
        self.assertNotIn("b", bags)

    def test_the_kind_of_business_is_one_more_word(self):
        city = town(a=["udon"], b=["pizza"])
        say(city, "a", "x", kind="truck_or_cart")
        self.assertIn("food truck", [t for t, _ in similar.bags(city)["a"]])

    def test_a_profile_never_holds_the_name(self):
        text = similar.profiles(town(zarazaplace=["udon", "cozy"], b=["pizza"]))["zarazaplace"]
        self.assertTrue(text.startswith(similar.PREFIX))
        self.assertNotIn("zaraza", text.lower())

    def test_singular_and_plural_are_one(self):
        self.assertEqual(similar.words("carne asada tacos"), similar.words("carne asada taco"))
        self.assertEqual(similar.words("pastries"), similar.words("pastry"))


class Closed(unittest.TestCase):
    def fate(self, *said):
        return similar.is_closed([(DAY + timedelta(days=d), who, status, tense) for d, who, status, tense in said])

    def test_two_reports_and_silence_is_closed(self):
        self.assertTrue(self.fate((0, "a", None, None), (5, "b", "closed", None), (6, "c", "closed", "past")))

    def test_nobody_saying_so_is_open(self):
        self.assertFalse(self.fate((0, "a", None, None), (1, "b", "opened", None)))

    def test_one_rumour_among_many_diners_is_open(self):
        self.assertFalse(self.fate((0, "a", "closed", None), *((i, f"d{i}", None, None) for i in range(1, 9))))

    def test_one_persons_word_closes_a_place_few_know_and_not_one_many_do(self):
        def shut(diners, *more):
            return self.fate(*((i, f"d{i}", None, None) for i in range(diners)), (900, "z", "closed", "past"), *more)
        self.assertTrue(shut(similar.CLOSED_ALONE - 2))
        self.assertFalse(shut(similar.CLOSED_ALONE - 1))
        self.assertFalse(shut(similar.CLOSED_ALONE, (901, "z", "closed", "past")))      # the same person again
        self.assertTrue(shut(similar.CLOSED_ALONE, (901, "y", "closed", "past")))
        self.assertTrue(shut(similar.CLOSED_ALONE, (901, "y", None, "past")))           # missing it says it too
        self.assertFalse(shut(3, (901, "y", None, None)))       # one diner since is enough to undo it

    def test_reopened_is_open_and_shut_again_is_closed(self):
        back = [(0, "a", "closed", None), (1, "b", "closed", None), (9, "c", "opened", None), (10, "d", "opened", None)]
        self.assertFalse(self.fate(*back))
        self.assertTrue(self.fate(*back, *((20 + i, f"e{i}", "closed", None) for i in range(4))))


class Names(unittest.TestCase):
    KEYS = ["katzs", "katzs delicatessen", "juene et jolie", "jeune et jolie", "pho 777", "pho 888", "ace pizza",
            "ace eat serve", "taste of peru", "taste of persia", "via carota", "carota", "banh", "banh anh em", "2nd ave deli", "2nd avenue deli"]

    def setUp(self):
        self.same = SamePlace(self.KEYS, self.KEYS)

    def test_one_place_under_two_names(self):
        for a, b in (("katzs", "katzs delicatessen"), ("juene et jolie", "jeune et jolie"), ("carota", "via carota"),
                     ("2nd ave deli", "2nd avenue deli")):
            self.assertTrue(self.same(a, b) and self.same(b, a), (a, b))

    def test_two_places_with_much_in_common(self):
        for a, b in (("pho 777", "pho 888"), ("ace pizza", "ace eat serve"), ("taste of peru", "taste of persia")):
            self.assertFalse(self.same(a, b) or self.same(b, a), (a, b))


class Answers(unittest.TestCase):
    def ask(self, city, near=()):
        return similar.answers(city, city.places, Made(near))

    def test_the_place_said_to_be_the_same_thing_comes_first(self):
        found = self.ask(town(kichi=["udon", "casual"], sanuki=["udon", "casual"], roma=["pizza", "casual", "slice"]))
        self.assertEqual(found["kichi"][0][0], "sanuki")
        self.assertEqual([r["here"] for r in found["kichi"][0][2]], ["udon"])

    def test_close_words_match_and_both_are_given(self):
        found = self.ask(town(kichi=["delicatessen"], sanuki=["jewish deli"], roma=["pizza"], luigi=["pizza"]),
                         near=[("delicatessen", "jewish deli")])
        match, _, why = found["kichi"][0]
        self.assertEqual((match, why[0]["here"], why[0]["there"]), ("sanuki", "delicatessen", "jewish deli"))

    def test_never_itself_nor_itself_under_another_name(self):
        found = self.ask(town(katzs=["pastrami"], katzs_delicatessen=["pastrami"], langers=["pastrami"], roma=["pizza"]))
        self.assertEqual([m for m, _, _ in found["katzs"]], ["langers"])
        # And someone else's list has it once.
        self.assertEqual(len([m for m, _, _ in found["langers"] if m.startswith("katzs")]), 1)

    def test_a_closed_place_is_not_suggested_but_may_ask(self):
        city = town(kichi=["udon"], sanuki=["udon"], marugame=["udon"], roma=["pizza"])
        for p in range(6):
            say(city, "sanuki", f"late{p}", day=30, status="closed")
        found = self.ask(city)
        self.assertEqual([m for m, _, _ in found["kichi"]], ["marugame"])
        self.assertIn("sanuki", found)

    def test_a_place_is_suggested_under_the_name_most_people_use(self):
        # The misspelling is described more like the seed, so it comes first.
        city = town(kichi=["udon", "casual"], marugame_udon=["udon", "casual", "chain"], marugami_udon=["udon", "casual"], roma=["pizza"])
        city.people["marugame udon"] = 400
        self.assertEqual([m for m, _, _ in self.ask(city)["kichi"]], ["marugame udon"])

    def test_a_closed_twin_does_not_hide_the_place(self):
        city = town(kichi=["udon", "casual"], marugame_udon=["udon", "casual", "chain"], marugami_udon=["udon", "casual"], roma=["pizza"])
        for p in range(6):
            say(city, "marugami udon", f"late{p}", day=30, status="closed")
        self.assertEqual([m for m, _, _ in self.ask(city)["kichi"]], ["marugame udon"])

    def test_a_closed_place_does_not_come_back_under_a_misspelling(self):
        city = town(kichi=["udon", "casual"], marugame_udon=["udon", "casual"], marugami_udon=["udon", "casual"], sanuki=["udon"], roma=["pizza"])
        city.people["marugame udon"] = 300
        for p in range(6):
            say(city, "marugame udon", f"late{p}", day=30, status="closed")
        self.assertEqual([m for m, _, _ in self.ask(city)["kichi"]], ["sanuki"])

    def test_a_closed_place_of_a_like_name_takes_nobody_with_it(self):
        same = similar.SamePlace(["frontier", "frontera grill", "bennys", "dennys", "yaffa cafe", "yafa cafe"], [])
        people = {"frontier": 300, "frontera grill": 120, "bennys": 90, "dennys": 50, "yaffa cafe": 80, "yafa cafe": 20}
        self.assertEqual(similar.echoes(list(people), {"frontier", "bennys", "yaffa cafe"}, people, same), {"yafa cafe"})

    def test_the_name_most_use_replaces_every_twin_it_has(self):
        people = {"levin deli": 12, "leven": 183, "leven deli": 286, "ikes": 20}
        # "levin deli" and "leven" are not taken for one, but each is for "leven deli".
        same = lambda a, b: "leven deli" in (a, b) and not {"ikes", "heidis"} & {a, b}  # noqa: E731
        found = [("levin deli", 0.9), ("ikes", 0.8), ("leven", 0.7), ("leven deli", 0.6)]
        self.assertEqual(similar.choose("heidis", found, people, same, 10), [("leven deli", 0.9), ("ikes", 0.8)])

    def test_each_side_keeps_the_form_its_own_comment_has(self):
        found = self.ask(town(kichi=["tacos"], sanuki=["taco"], roma=["pizza"]), near=[("tacos", "taco")])
        why = found["kichi"][0][2][0]
        self.assertEqual((why["here"], why["there"]), ("tacos", "taco"))

    def test_a_place_few_named_asks_but_is_not_suggested(self):
        city = town(kichi=["udon"], sanuki=["udon"], roma=["pizza"])
        city.people["kichi"] = similar.MATCH_PEOPLE - 1
        found = self.ask(city)
        self.assertEqual([m for m, _, _ in found["kichi"]], ["sanuki"])
        self.assertNotIn("kichi", [m for m, _, _ in found.get("sanuki", [])])

    def test_no_match_without_a_comment_behind_both_words(self):
        city = town(kichi=["udon"], sanuki=["udon"], roma=["pizza"])
        del city.comment["sanuki", "udon"]
        self.assertNotIn("kichi", self.ask(city))

    def test_a_place_known_for_one_thing_gives_way(self):
        # Both have what the cafe has; one of them is said to be nothing else.
        city = town(cafe=["cookies", "brunch"], other=["cookies", "brunch"], shop=["cookies"], roma=["pizza"], bar=["beer"])
        self.assertEqual([m for m, _, _ in self.ask(city)["cafe"]], ["other", "shop"])
        one = city.one_thing()
        self.assertEqual((one["shop"], one["cafe"]), (1.0, 0.5))

    def test_the_same_answers_twice(self):
        make = lambda: town(kichi=["udon"], sanuki=["udon"], marugame=["udon"], roma=["pizza"])  # noqa: E731
        order = lambda f: {k: [m for m, _, _ in v] for k, v in f.items()}  # noqa: E731
        self.assertEqual(order(self.ask(make())), order(self.ask(make())))


class Kept(unittest.TestCase):
    """The vectors on disk: bought once, and only up to the cap."""

    def test_a_text_is_bought_once(self):
        with tempfile.TemporaryDirectory() as d:
            asked = []

            def batch(texts, budget):
                asked.append(list(texts))
                return [(fake_vector(t, E.DIMS), None) for t in texts]

            with mock.patch.object(E, "embed_batch", batch):
                v = similar.Vectors(d, E.Budget(1.0)).get(["udon", "pizza", "udon"])
                again = similar.Vectors(d, E.Budget(1.0)).get(["pizza", "ramen"])
            self.assertEqual([sorted(a) for a in asked], [["pizza", "udon"], ["ramen"]])
            np.testing.assert_allclose(v[0], v[2])
            np.testing.assert_allclose(v[1], again[0])
            np.testing.assert_allclose(np.linalg.norm(v, axis=1), 1, atol=1e-5)

    def test_a_text_with_no_vector_ends_the_run_and_keeps_the_rest(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(E, "embed_batch", lambda texts, budget: [(None, "zero") if t == "bad" else (fake_vector(t, E.DIMS), None) for t in texts]):
                with self.assertRaises(SystemExit):
                    similar.Vectors(d, E.Budget(1.0)).get(["udon", "bad"])
                self.assertEqual(len(similar.Vectors(d, E.Budget(1.0)).at), 1)

    @staticmethod
    def sold(asked=None):
        def batch(texts, budget):
            if asked is not None:
                asked.extend(texts)
            return [(fake_vector(t, E.DIMS), None) for t in texts]
        return mock.patch.object(E, "embed_batch", batch)

    def right(self, got, texts):
        want = np.array([fake_vector(t, E.DIMS) for t in texts], np.float32)
        np.testing.assert_allclose(got, want / np.linalg.norm(want, axis=1, keepdims=True), atol=2e-3)

    def test_a_run_killed_while_it_wrote_shifts_nothing(self):
        texts = [f"word {i}" for i in range(6)]
        row, line = E.DIMS * 2, 65
        # What is left of (vectors, names), in bytes, and how many rows of it are good.
        for vec, keys, good in ((6 * row, 3 * line + 20, 3), (6 * row, 3 * line, 3), (6 * row, 4 * line - 1, 3), (4 * row + 7, 4 * line, 4),
                                (2 * row + 7, 6 * line, 2), (0, 2 * line, 0), (6 * row, 0, 0)):
            with self.subTest(vec=vec, keys=keys), tempfile.TemporaryDirectory() as d, self.sold():
                v = similar.Vectors(d, E.Budget(1.0))
                v.get(texts)
                for path, size in ((v.vec, vec), (v.keys, keys)):
                    with open(path, "r+b") as f:
                        f.truncate(size)
                self.assertEqual(len(similar.Vectors(d, E.Budget(1.0)).at), good)
                asked = []
                with self.sold(asked):
                    self.right(similar.Vectors(d, E.Budget(1.0)).get(["new", *texts]), ["new", *texts])
                self.assertEqual(len(asked), 1 + 6 - good)
                # And the files are whole again: a third run buys nothing.
                again = similar.Vectors(d, E.Budget(0.0))
                self.right(again.get([*texts, "new"]), [*texts, "new"])
                self.assertEqual((v.vec.stat().st_size, v.keys.stat().st_size), (7 * row, 7 * line))

    def test_a_name_run_into_the_next_ends_what_is_trusted(self):
        # What a killed run and the one after it left behind before this was checked.
        with tempfile.TemporaryDirectory() as d, self.sold():
            v = similar.Vectors(d, E.Budget(1.0))
            v.get(["a", "b", "c"])
            names = v.keys.read_bytes().split(b"\n")
            v.keys.write_bytes(names[0] + b"\r\n" + names[1][:9] + names[1] + b"\n" + names[2] + b"\n")
            v = similar.Vectors(d, E.Budget(1.0))
            self.assertEqual(len(v.at), 1)      # the first, with the line end Windows gave it
            self.right(v.get(["c", "b", "a"]), ["c", "b", "a"])

    def test_two_runs_at_once_keep_each_others(self):
        with tempfile.TemporaryDirectory() as d, self.sold():
            wants = [[f"{who} {i}" for i in range(80)] + ["both"] for who in "xyz"]
            runs = [similar.Vectors(d, E.Budget(1.0)) for _ in wants]
            got = {}
            work = [threading.Thread(target=lambda i=i: got.update({i: runs[i].get(wants[i])})) for i in range(3)]
            for t in work:
                t.start()
            for t in work:
                t.join()
            for i, w in enumerate(wants):
                self.right(got[i], w)
                self.right(similar.Vectors(d, E.Budget(0.0)).get(w), w)
            self.assertEqual(len(similar.Vectors(d, E.Budget(0.0)).at), 241)     # "both" was bought once

    def test_a_run_that_was_killed_holds_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            lock = Path(d) / "vectors.lock"
            other = subprocess.Popen([sys.executable, "-c", "import sys, time; sys.path.insert(0, sys.argv[1]); import similar\n"
                                      "with similar.alone(sys.argv[2]): print('held', flush=True); time.sleep(60)", ROOT, str(lock)],
                                     stdout=subprocess.PIPE, text=True)
            try:
                self.assertEqual(other.stdout.readline().strip(), "held")
                got = threading.Event()

                def wait():
                    with similar.alone(lock):
                        got.set()
                t = threading.Thread(target=wait)
                t.start()
                self.assertFalse(got.wait(0.6))
                other.kill()
                self.assertTrue(got.wait(10))
                t.join()
            finally:
                other.kill()
                other.communicate()

    def test_a_run_that_needs_nothing_new_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d, self.sold():
            v = similar.Vectors(d, E.Budget(1.0))
            v.get(["udon"])
            (v.folder / "vectors.lock").unlink()
            similar.Vectors(d, E.Budget(0.0)).get(["udon"])
            self.assertFalse((v.folder / "vectors.lock").exists())

    def test_nothing_is_bought_past_the_cap(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaises(E.BudgetExceeded):
            similar.Vectors(d, E.Budget(0.0)).get(["udon"])


if __name__ == "__main__":
    unittest.main()
