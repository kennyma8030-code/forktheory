"""migrations/name_merges_*.sql, the two that take a merge back and the one that
carries the summaries, on a throwaway database: each runs, runs again, is undone by the undo written in it,
and stops instead of leaving a name pointing at one that has itself been merged
away."""

import os
import re
import unittest

import psycopg2

from fakes import ROOT
from pgtest import PgCase

FIRST = "name_merges_nyc_la_chicago_austin.sql"
SECOND = "name_merges_toronto_denver_sandiego.sql"
SHARED = "shared_name_moes.sql"
CHICAGO = "shared_names_chicago.sql"
SUMMARIES = "carry_summaries_after_merges.sql"
ROW = re.compile(r"^  \('(\w+)', '((?:[^']|'')*)', '((?:[^']|'')*)', '((?:[^']|'')*)'\)", re.M)
UNDO_ROW = re.compile(r"^--     \('(\w+)', '((?:[^']|'')*)', '((?:[^']|'')*)', '((?:[^']|'')*)'\)", re.M)


def read(name):
    with open(os.path.join(ROOT, "migrations", name), encoding="utf-8") as f:
        return f.read()


class Written(unittest.TestCase):
    """What can be read off the files without a database."""

    def test_no_name_is_decided_twice_or_merged_into_one_that_moves(self):
        for name in (FIRST, SECOND):
            with self.subTest(file=name):
                rows = ROW.findall(read(name))
                moved = {(s, k) for s, k, _t, _n in rows}
                self.assertEqual(len(moved), len(rows))
                self.assertEqual([r for r in rows if (r[0], r[2]) in moved], [])

    def test_names_the_readers_kept_apart_are_not_merged(self):
        moved = {(s, k) for name in (FIRST, SECOND) for s, k, _t, _n in ROW.findall(read(name))}
        for key in [("FoodNYC", "bartusi"), ("FoodNYC", "milanos"), ("FoodNYC", "normas"), ("FoodNYC", "luigi"),
                    ("FoodNYC", "luigis"), ("FoodNYC", "santa fe"), ("FoodLosAngeles", "maestros"),
                    ("FoodLosAngeles", "casa blanca"), ("FoodToronto", "mimis"), ("FoodToronto", "future"),
                    ("chicagofood", "waynes"), ("denverfood", "kona")]:
            with self.subTest(key=key):
                self.assertNotIn(key, moved)

    def test_the_two_files_that_share_cities_agree_on_the_target(self):
        # friends house and cochinos: the earlier file split each place over two names.
        earlier = {(s, k): t for s, k, t, _n in ROW.findall(read("city_merges_toronto_denver_sandiego.sql"))}
        for sub, key, target, _n in ROW.findall(read(SECOND)):
            with self.subTest(key=key):
                self.assertEqual(earlier.get((sub, target), target), target)


class Migration(PgCase):
    def run_sql(self, sql):
        """As psql runs it: the file has its own begin and commit."""
        self.conn.rollback()
        self.conn.autocommit = True
        try:
            with self.conn.cursor() as cur:
                cur.execute(sql)
        except psycopg2.Error:
            with self.conn.cursor() as cur:
                cur.execute("rollback")
            raise
        finally:
            self.conn.autocommit = False

    def put(self, rows):
        with self.conn.cursor() as cur:
            cur.executemany("""insert into alias_overrides (subreddit, entity_key, resolved_key, note)
                               values (%s, %s, %s, %s)""", rows)
        self.conn.commit()

    def rows(self):
        with self.conn.cursor() as cur:
            cur.execute("select subreddit, entity_key, resolved_key, note from alias_overrides")
            return set(cur.fetchall())

    def hidden(self, sub="FoodNYC"):
        with self.conn.cursor() as cur:
            cur.execute("select entity_key from excluded_entities where subreddit = %s", (sub,))
            return {r[0] for r in cur.fetchall()}

    def before(self, name):
        """The decisions the file overwrites, as its undo says they were, and for the
        second file the mark of the earlier one it needs."""
        rows = [tuple(x.replace("''", "'") for x in r) for r in UNDO_ROW.findall(read(name))]
        if name == SECOND:
            rows += [(s, "some name", "some place", "review 2026-12: spelling")
                     for s in ("FoodToronto", "denverfood", "FoodSanDiego")]
        return rows

    def test_each_runs_runs_again_and_its_undo_puts_back_what_was_there(self):
        for name in (FIRST, SECOND):
            with self.subTest(file=name):
                sql = read(name)
                self.put(self.before(name))
                was = self.rows()
                self.run_sql(sql)
                after = self.rows()
                want = {tuple(x.replace("''", "'") for x in r) for r in ROW.findall(sql)}
                self.assertLessEqual(want, after)
                self.run_sql(sql)
                self.assertEqual(self.rows(), after)
                self.run_sql("\n".join(re.findall(r"^--   ( *(?:delete|where|insert|\().*)$", sql, re.M)))
                self.assertEqual(self.rows(), was)

    def test_an_older_merge_into_a_name_that_moves_stops_the_file(self):
        self.put([("FoodNYC", "an older spelling", "lioni", "review 2026-11: spelling")])
        with self.assertRaisesRegex(psycopg2.Error, "an older spelling -> lioni -> lionis"):
            self.run_sql(read(FIRST))
        self.assertEqual(len(self.rows()), 1)

    def test_a_hidden_name_is_not_merged_into(self):
        with self.conn.cursor() as cur:
            cur.execute("insert into excluded_entities (subreddit, entity_key, note) values ('FoodNYC', 'lionis', 'x')")
        self.conn.commit()
        with self.assertRaisesRegex(psycopg2.Error, "merged into a hidden name"):
            self.run_sql(read(FIRST))

    def test_the_second_file_waits_for_the_earlier_one(self):
        with self.assertRaisesRegex(psycopg2.Error, "before this file"):
            self.run_sql(read(SECOND))

    def test_a_name_that_turned_out_shared_is_hidden_and_can_be_put_back(self):
        sql = read(SHARED)
        self.put([("FoodNYC", "moes", "moes doughs", "review 2026-10: was fuzzy -> moes cafe"),
                  ("FoodNYC", "moes dough", "moes doughs", "review 2026-12b: plural or spacing")])
        was = self.rows()
        self.run_sql(sql)
        self.run_sql(sql)
        self.assertEqual({r[1]: r[2] for r in self.rows()}, {"moes": "moes", "moes dough": "moes doughs"})
        self.assertEqual(self.hidden(), {"moes"})
        undo = "\n".join(re.findall(r"^--   ( *(?:delete|update|set|where).*)$", sql, re.M))
        self.run_sql(undo)
        self.assertEqual((self.rows(), self.hidden()), (was, set()))

    def test_a_spelling_merged_into_the_shared_name_stops_it(self):
        self.put([("FoodNYC", "moe", "moes", "review 2026-10: spelling")])
        with self.assertRaisesRegex(psycopg2.Error, 'merged into "moes", which this hides: moe'):
            self.run_sql(read(SHARED))
        self.assertEqual((len(self.rows()), self.hidden()), (1, set()))

    def test_the_three_chicago_names_go_back_to_their_own_places(self):
        sql = read(CHICAGO)
        undo = "\n".join(re.findall(r"^--   ( *(?:delete|update|set|from|where|\().*)$", sql, re.M))
        was = set(re.findall(r"\('([^']*)', '([^']*)', '([^']*)'\)", undo))
        self.assertEqual({r[0] for r in was}, {"georges", "4 seasons", "cleos southern cuisine",
                                                "cleos bronzeville flagship", "cleos lakeview", "cleos the loop"})
        self.put([("chicagofood", *r) for r in was])
        before = self.rows()
        self.run_sql(sql)
        self.run_sql(sql)
        kitchen = "cleos southern cuisine"
        self.assertEqual({r[1]: r[2] for r in self.rows()},
                         {"georges": "georges", "4 seasons": "4 seasons", kitchen: kitchen,
                          "cleos bronzeville flagship": kitchen, "cleos lakeview": kitchen, "cleos the loop": kitchen})
        self.assertEqual(self.hidden("chicagofood"), {"georges", "4 seasons"})
        self.run_sql(undo)
        self.assertEqual((self.rows(), self.hidden("chicagofood")), (before, set()))

    def test_a_kept_name_without_a_summary_gets_its_busiest_spellings(self):
        self.put([("FoodToronto", "aa", "aa bar", "review 2026-12: short name"),
                  ("FoodToronto", "aa b", "aa bar", "review 2026-12b: spelling"),
                  ("FoodToronto", "bb", "bb bar", "review 2026-12: short name"),
                  ("FoodToronto", "cc", "cc bar", "review 2026-12: short name"),
                  ("FoodToronto", "dd", "dd bar", "review 2026-12: short name"),
                  ("FoodToronto", "ee", "ee", "review 2026-12: ambiguous, pinned to itself")])
        with self.conn.cursor() as cur:
            cur.execute("insert into excluded_entities (subreddit, entity_key, note) values ('FoodToronto', 'cc bar', 'x')")
            cur.executemany("""insert into place_summaries (subreddit, resolved_key, summary, summary_v1, mention_count,
                                                            seen_comment_ids, cost_usd)
                               values (%s, %s, %s, %s, %s, %s, 0.001)""",
                            [("FoodToronto", "aa", "long a", "short a", 9, ["1", "2"]),
                             ("FoodToronto", "aa b", "long ab", None, 30, ["3"]),
                             ("FoodToronto", "bb", "long b", None, 9, ["4"]),
                             ("FoodToronto", "bb bar", "its own", None, 2, ["5"]),
                             ("FoodToronto", "cc", "of a hidden place", None, 9, ["6"]),
                             ("FoodToronto", "dd", None, None, 9, None),        # failed, nothing written yet
                             ("FoodToronto", "ee", "its own", None, 9, ["7"]),
                             ("denverfood", "aa", "another city's", None, 99, ["8"])])
        self.conn.commit()

        def stored():
            with self.conn.cursor() as cur:
                cur.execute("""select subreddit, resolved_key, summary, summary_v1, mention_count, seen_comment_ids,
                                      cost_usd is null, usage from place_summaries""")
                return {r[:2]: r[2:] for r in cur.fetchall()}

        was = stored()
        sql = read(SUMMARIES)
        self.run_sql(sql)
        now = stored()
        self.assertEqual({k: v for k, v in now.items() if k not in was},
                         {("FoodToronto", "aa bar"): ("long ab", None, 30, ["3"], True, {"copied_from": "aa b"})})
        self.assertEqual({k: now[k] for k in was}, was)
        self.run_sql(sql)
        self.assertEqual(stored(), now)
        self.run_sql("\n".join(re.findall(r"^--   (delete.*)$", sql, re.M)))
        self.assertEqual(stored(), was)


if __name__ == "__main__":
    unittest.main()
