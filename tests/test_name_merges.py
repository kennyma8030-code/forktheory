"""migrations/name_merges_*.sql, the two that take a merge back and the one that
carries the summaries, on a throwaway database: each runs, runs again, is undone by the undo written in it,
and stops instead of leaving a name pointing at one that has itself been merged
away."""

import os
import re
import sys
import unittest

import psycopg2

from fakes import ROOT
from pgtest import PgCase

sys.path.insert(0, os.path.join(ROOT, "migrations"))
import run_together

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

    def test_the_shared_names_of_january_are_hidden_and_can_be_put_back(self):
        undo = re.compile(r"^--   ( *(?:delete|update|set|from|where).*)$", re.M)
        for name, n, late, was in (
                ("shared_names_2027_01.sql", 32, ("FoodLosAngeles", "inabaa", "inaba", "x"), [
                    ("FoodNYC", "kings", "kings", "review 2026-10: fuzzy -> kings wok was wrong"),
                    ("denverfood", "renegade", "renegade burrito", "review 2026-12: short name"),
                    ("FoodLosAngeles", "inaba japanese", "inaba", "review 2026-11: same place")]),
                ("shared_name_mimi.sql", 2, ("FoodToronto", "mimii", "mimi", "x"), [
                    ("FoodToronto", "mimi chinese", "mimi", "review 2026-12: with descriptor"),
                    ("FoodToronto", "mimis chinese", "mimi", "review 2026-12: spelling")])):
            with self.subTest(file=name):
                sql = read(name)
                self.put(was)
                before = self.rows()
                self.run_sql(sql)
                self.run_sql(sql)
                to = {(r[0], r[1]): r[2] for r in self.rows()}
                want = set(re.findall(r"^  \('(\w+)', '([^']+)', 'ambiguous", sql, re.M))
                hidden = {(s, k) for s in {s for s, _ in want} for k in self.hidden(s)}
                self.assertEqual((hidden, len(hidden)), (want, n))
                # Nothing else goes off the board with a hidden name.
                self.assertEqual([k for k, t in to.items() if (k[0], t) in hidden and k[1] != t], [])
                for sub, key, kept in (("denverfood", "renegade", "renegade"), ("FoodLosAngeles", "casa blanca", "casablanca"),
                                       ("FoodToronto", "mimis chinese", "mimi chinese")):
                    self.assertEqual(to.get((sub, key)) == kept, f"'{key}', '{kept}'" in sql)
                self.run_sql("\n".join(undo.findall(sql)))
                self.assertEqual((self.rows(), {k for s in {s for s, _ in want} for k in self.hidden(s)}), (before, set()))
                self.put([late])
                with self.assertRaisesRegex(psycopg2.Error, "merged into a name this hides: " + late[1]):
                    self.run_sql(sql)

    def summaries(self, rows):
        """Rows of place_summaries: (name, summary, mentions, comments seen), r/FoodToronto's."""
        with self.conn.cursor() as cur:
            cur.executemany("""insert into place_summaries (subreddit, resolved_key, summary, mention_count,
                                                            seen_comment_ids, cost_usd, written_at)
                               values ('FoodToronto', %s, %s, %s, %s, 0.00066123, now())""", rows)
        self.conn.commit()

    def stored(self, *columns):
        with self.conn.cursor() as cur:
            cur.execute(f"select resolved_key, {', '.join(columns) or 'to_jsonb(p)'} from place_summaries p")
            return {r[0]: r[1:] for r in cur.fetchall()}

    def test_a_row_emptied_after_the_merge_stays_empty(self):
        self.put([("FoodToronto", "aa", "aa bar", "review 2026-12: short name")])
        self.summaries([("aa", "of aa", 9, ["1"])])
        self.run_sql(read(SUMMARIES))
        # As summarize.record_empty writes it: the comments behind the text are gone.
        with self.conn.cursor() as cur:
            cur.execute("""update place_summaries set summary = null, summary_v1 = null, usage = null, written_at = now()
                           where resolved_key = 'aa bar'""")
        self.conn.commit()
        was = self.stored()
        self.run_sql(read(SUMMARIES))
        self.assertEqual(self.stored(), was)

    def paths(self, *names):
        return [os.path.join(ROOT, "migrations", n) for n in names]

    def test_run_together_keeps_all_of_the_files_or_none(self):
        self.put([("FoodNYC", "moes", "moes doughs", "review 2026-10: was fuzzy -> moes cafe")])
        was = self.rows()
        said = []
        # The second file refuses, because the one it needs has not run.
        with self.assertRaisesRegex(psycopg2.Error, "before this file"):
            run_together.run(self.conn, self.paths(SHARED, SECOND), log=lambda *a, **k: said.append(a[0]))
        self.assertEqual(said, ["ran, not committed: " + SHARED])
        self.assertEqual((self.rows(), self.hidden()), (was, set()))
        run_together.run(self.conn, self.paths(SHARED, CHICAGO, SUMMARIES), log=lambda *a, **k: said.append(a[0]))
        self.conn.rollback()                # what is still there was committed
        self.assertEqual(said[-1], "committed")
        self.assertEqual((self.hidden(), self.hidden("chicagofood")), ({"moes"}, {"georges", "4 seasons"}))

    def test_run_together_refuses_a_file_it_cannot_take_apart(self):
        with self.assertRaisesRegex(ValueError, "0 lines say 'begin;'"):
            run_together.run(self.conn, [os.path.join(ROOT, "schema.sql")])

    def undo_summaries(self):
        self.run_sql("\n".join(re.findall(r"^--   ( *(?:delete|update|set|input_chars|\(select|r\.|from|where).*)$",
                                          read(SUMMARIES), re.M)))

    def test_a_kept_name_without_a_summary_gets_its_busiest_spellings(self):
        self.put([("FoodToronto", "aa", "aa bar", "review 2026-12: short name"),
                  ("FoodToronto", "aa b", "aa bar", "review 2026-12b: spelling"),
                  ("FoodToronto", "aa downtown", "aa bar", "review 2026-12: a location of AA"),
                  ("FoodToronto", "bb", "bb bar", "review 2026-12: short name"),
                  ("FoodToronto", "cc", "cc bar", "review 2026-12: short name"),
                  ("FoodToronto", "dd", "dd bar", "review 2026-12: short name"),
                  ("FoodToronto", "ee", "ee", "review 2026-12: ambiguous, pinned to itself"),
                  ("FoodToronto", "ff uptown", "ff", "review 2026-12: a location of FF"),
                  ("denverfood", "gg", "gg bar", "review 2026-12: short name")])
        with self.conn.cursor() as cur:
            cur.execute("insert into excluded_entities (subreddit, entity_key, note) values ('FoodToronto', 'cc bar', 'x')")
        self.summaries([("aa", "of aa", 9, ["1", "2"]), ("aa b", "of aa b", 30, ["3"]),
                        ("aa downtown", "of one branch", 90, ["4"]),
                        ("bb", "of bb", 9, ["5"]), ("bb bar", "its own", 2, ["6"]),
                        ("cc", "of a hidden place", 9, ["7"]), ("dd", None, 9, ["8"]), ("ee", "its own", 9, ["9"]),
                        ("ff uptown", "of one branch", 9, ["10"]), ("gg", "another city's", 9, ["11"])])
        was = self.stored()
        self.run_sql(read(SUMMARIES))
        now = self.stored()
        self.assertEqual({k: v for k, v in now.items() if k in was}, was)
        self.assertEqual(now.keys() - was.keys(), {"aa bar"})
        self.assertEqual(self.stored("summary", "mention_count", "seen_comment_ids", "cost_usd", "usage")["aa bar"],
                         ("of aa b", 30, ["3"], None, {"copied_from": "aa b"}))
        self.run_sql(read(SUMMARIES))
        self.assertEqual(self.stored(), now)
        self.undo_summaries()
        self.assertEqual(self.stored(), was)

    def test_a_row_without_a_summary_is_filled_and_put_back_by_the_undo(self):
        self.summaries([("empty", "of empty", 9, ["1"]), ("failed", "of failed", 9, ["2"]), ("again", "of again", 9, ["3"]),
                        ("empty bar", None, 3, ["4", "5"]), ("again bar", None, 3, ["6"])])
        with self.conn.cursor() as cur:
            cur.execute("""insert into place_summaries (subreddit, resolved_key, attempts, error, failed_at, usage)
                           values ('FoodToronto', 'failed bar', 2, 'api: 400', now(), '{"in": 7}')""")
        self.conn.commit()
        # Merged after those rows were written.
        self.put([("FoodToronto", k, k + " bar", "review 2026-12: short name") for k in ("empty", "failed", "again")])
        was = self.stored()
        self.run_sql(read(SUMMARIES))
        self.run_sql(read(SUMMARIES))
        now = self.stored("summary", "seen_comment_ids", "attempts", "error", "failed_at is null", "written_at is null")
        self.assertEqual(now["empty bar"], ("of empty", ["1"], 0, None, True, False))
        self.assertEqual(now["failed bar"], ("of failed", ["2"], 0, None, True, False))
        # One the summarizer has written again since is no longer a copy.
        with self.conn.cursor() as cur:
            cur.execute("""update place_summaries set summary = 'new', usage = '{"in": 9}' where resolved_key = 'again bar'""")
        self.conn.commit()
        self.undo_summaries()
        after = self.stored()
        self.assertEqual(after.pop("again bar")[0]["summary"], "new")
        was.pop("again bar")
        self.assertEqual(after, was)


if __name__ == "__main__":
    unittest.main()
