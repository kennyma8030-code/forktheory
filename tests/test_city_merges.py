"""migrations/city_merges_toronto_denver_sandiego.sql on a throwaway database:
it runs, runs again, comes out by its own written undo, and stops only when a
city's list has gone wrong, not when a few places have closed."""

import os
import re
import sys
import unittest

import psycopg2

from fakes import ROOT
from pgtest import PgCase

sys.path.insert(0, os.path.join(ROOT, "migrations"))
import run_together

PATH = os.path.join(ROOT, "migrations", "city_merges_toronto_denver_sandiego.sql")
CITIES = ("FoodToronto", "denverfood", "FoodSanDiego")
LICENSED = "review 2026-12: licensed name of the same place"


def read():
    with open(PATH, encoding="utf-8") as f:
        return f.read()


def aliases(sql):
    """[(subreddit, key, target, note)] of the file's alias rows."""
    return re.findall(r"^  \('(\w+)', '([^']*)', '([^']*)', '((?:[^']|'')*)'\)", sql, re.M)


def exclusions(sql):
    return re.findall(r"^  \('(\w+)', '([^']*)', '((?:[^']|'')*)'\)", sql, re.M)


class Written(unittest.TestCase):
    """What can be read off the file without a database."""

    @classmethod
    def setUpClass(cls):
        cls.sql = read()
        cls.to = {(s, k): t for s, k, t, _n in aliases(cls.sql)}
        cls.out = {(s, k): n for s, k, n in exclusions(cls.sql)}

    def test_no_key_is_decided_twice(self):
        # Two rows of one key in one insert stop it: "cannot affect row a second time".
        self.assertEqual(len(self.to), len(aliases(self.sql)))
        self.assertEqual(len(self.out), len(exclusions(self.sql)))

    def test_a_name_several_places_share_is_hidden_not_given_to_one(self):
        for key in [("denverfood", "odells"), ("denverfood", "toms"), ("FoodToronto", "library"),
                    ("FoodToronto", "california"), ("FoodSanDiego", "phatties"), ("FoodSanDiego", "dukes")]:
            with self.subTest(key=key):
                self.assertEqual(self.to[key], key[1])
                self.assertTrue(self.out[key].startswith("ambiguous:"))

    def test_a_word_everyone_means_one_place_by_is_not_hidden(self):
        for sub, key, target in [("FoodSanDiego", "market", "market restaurant bar"),
                                 ("FoodSanDiego", "spot", "spot la jolla"), ("FoodSanDiego", "pub", None),
                                 ("FoodSanDiego", "shop", None), ("FoodToronto", "fresh", None)]:
            with self.subTest(key=key):
                self.assertNotIn((sub, key), self.out)
                self.assertEqual(self.to.get((sub, key)), target)

    def test_different_places_stay_apart(self):
        for sub, key in [("denverfood", "suzette"), ("denverfood", "black box bakery"), ("FoodSanDiego", "deckman"),
                         ("FoodSanDiego", "la posta de acapulco"), ("FoodSanDiego", "waterfront grill"),
                         ("FoodSanDiego", "bullys east")]:
            with self.subTest(key=key):
                self.assertNotIn((sub, key), self.to)

    def test_a_short_or_near_name_of_another_place_keeps_its_own_row(self):
        # Taken out on 2026-12-31: each had been given to a place whose name only looks like it.
        for sub, keys in {"FoodToronto": ("tia flor", "tobys good eats", "fox john"),
                          "denverfood": ("coda", "la familia", "odyssey", "yiannis", "del friscos"),
                          "FoodSanDiego": ("charleys", "prohibition", "rolandos", "pit stop")}.items():
            for key in keys:
                with self.subTest(sub=sub, key=key):
                    self.assertNotIn((sub, key), self.to)
        # And these are typed for two places, so they are on no board.
        for sub, key in (("FoodToronto", "empire"), ("FoodToronto", "empire shawarma"), ("FoodToronto", "lambo"),
                         ("denverfood", "katsu"), ("FoodSanDiego", "rockies")):
            with self.subTest(sub=sub, key=key):
                self.assertEqual(self.to[sub, key], key)
                self.assertTrue(self.out[sub, key].startswith("ambiguous:"))
        # Their other spellings went with them.
        self.assertEqual(self.to["FoodToronto", "fox johns"], "fox john")
        self.assertEqual(self.to["denverfood", "yannis gyros"], "yiannis")
        self.assertEqual(self.to["denverfood", "del frisco"], "del friscos")


class Migration(PgCase):
    def setUp(self):
        super().setUp()
        self.sql = read()
        self.listed = {(s, t) for s, _k, t, n in aliases(self.sql) if n == LICENSED}
        self.load(self.listed | {("FoodToronto", "vie strada clandestino")})

    def load(self, names):
        with self.conn.cursor() as cur:
            cur.executemany("""insert into city_restaurants (subreddit, name_key, name, source)
                               values (%s, %s, %s, 'test')""", [(s, k, k) for s, k in sorted(names)])
        self.conn.commit()

    def run_file(self):
        """As psql runs it: the file has its own begin and commit."""
        self.conn.rollback()
        self.conn.autocommit = True
        try:
            del self.conn.notices[:]
            with self.conn.cursor() as cur:
                cur.execute(self.sql)
        except psycopg2.Error:
            with self.conn.cursor() as cur:
                cur.execute("rollback")
            raise
        finally:
            self.conn.autocommit = False
        return "".join(self.conn.notices)

    def rows(self):
        with self.conn.cursor() as cur:
            cur.execute("""select (select count(*) from alias_overrides where subreddit = any(%s)),
                                  (select count(*) from excluded_entities where subreddit = any(%s))""",
                        (list(CITIES), list(CITIES)))
            return cur.fetchone()

    def close(self, sub, n):
        """Take n of a city's licensed targets off its list."""
        names = sorted(t for s, t in self.listed if s == sub)[:n]
        with self.conn.cursor() as cur:
            cur.execute("delete from city_restaurants where subreddit = %s and name_key = any(%s)", (sub, names))
        self.conn.commit()
        return names

    def test_it_runs_runs_again_and_its_undo_takes_it_all_out(self):
        self.assertNotIn("licensed-name targets", self.run_file())
        first = self.rows()
        self.assertEqual(first, (len(aliases(self.sql)), len(exclusions(self.sql))))
        self.run_file()
        self.assertEqual(self.rows(), first)
        undo = "\n".join(re.findall(r"^--   ( *(?:delete|where|and).*)$", self.sql, re.M))
        self.assertEqual(undo.count("delete from"), 2)
        with self.conn.cursor() as cur:
            cur.execute(undo)
        self.assertEqual(self.rows(), (0, 0))

    def test_the_december_files_run_together_and_a_second_run_moves_no_decision(self):
        files = ["city_merges_toronto_denver_sandiego.sql", "name_merges_toronto_denver_sandiego.sql",
                 "shared_name_moes.sql", "shared_names_chicago.sql", "carry_summaries_after_merges.sql"]
        paths = [os.path.join(ROOT, "migrations", f) for f in files]

        def decided():
            with self.conn.cursor() as cur:
                cur.execute("""select subreddit, entity_key, resolved_key, note, created_at from alias_overrides
                               where note like 'review 2026-12:%'""")
                return set(cur.fetchall())

        run_together.run(self.conn, paths, log=lambda *a, **k: None)
        first = decided()
        self.assertGreater(len(first), 8000)
        # The summaries tell a row emptied after the merge from one before by when it was decided.
        run_together.run(self.conn, paths, log=lambda *a, **k: None)
        self.assertEqual(decided(), first)

    def test_a_few_closed_places_are_named_and_do_not_stop_it(self):
        gone = self.close("denverfood", 6) + self.close("FoodToronto", 1)
        said = self.run_file()
        self.assertIn("WARNING:  denverfood: 6 of ", said)
        for name in gone:
            self.assertIn(name, said)
        self.assertGreater(self.rows()[0], 0)

    def test_a_list_whose_keys_changed_stops_it_and_nothing_is_written(self):
        self.close("FoodSanDiego", len([1 for s, _t in self.listed if s == "FoodSanDiego"]) // 15)
        with self.assertRaisesRegex(psycopg2.errors.RaiseException, "FoodSanDiego: .*too many to be closings"):
            self.run_file()
        self.assertEqual(self.rows(), (0, 0))

    def test_the_opening_guards_still_refuse(self):
        self.load({("FoodToronto", "patria")})
        with self.assertRaisesRegex(psycopg2.errors.RaiseException, "stale CLANDESTINO / PATRIA"):
            self.run_file()
        with self.conn.cursor() as cur:
            cur.execute("delete from city_restaurants where subreddit = 'denverfood'")
        self.conn.commit()
        with self.assertRaisesRegex(psycopg2.errors.RaiseException, "no rows for denverfood"):
            self.run_file()


if __name__ == "__main__":
    unittest.main()
