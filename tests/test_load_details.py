"""load_details.py: what it refuses, and what a load does to a real Postgres.

Every restaurant, number and link here is made up. The real files are other
websites' text and stay out of this public repo.
"""

import contextlib
import csv
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

from fakes import ROOT  # noqa: F401  (puts the repo root on sys.path)
from pgtest import URL, PgCase

import db
import load_details as L
import subreddits

HOME, LA = subreddits.HOME, "FoodLosAngeles"
NOW = datetime(2026, 12, 23, 20, tzinfo=timezone.utc)
DAY1, DAY2 = "2026-12-20T12:00:00+00:00", "2026-12-21T12:00:00+00:00"
WEEK = {d: ["11:00-15:00", "17:00-24:00"] for d in ("mon", "tue", "wed", "thu", "fri", "sat")} | {"sun": []}


def hours(**days):
    return json.dumps(WEEK | days)


def row(key="made up diner", field="phone", value="212-555-0123", at=DAY1, branch="", sub=HOME,
        source="https://diner.example/contact", confidence="high"):
    return dict(zip(L.COLUMNS, (sub, key, field, value, source, confidence, at, branch)))


class Files(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "made_up.csv")

    def file(self, *rows, columns=L.COLUMNS):
        with open(self.path, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, columns, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
        return self.path


class Checks(Files):
    def why(self, **kw):
        """What a row is refused for, or None."""
        rows, refused = L.read(self.file(row(**kw)), NOW)
        self.assertEqual(len(rows) + len(refused), 1)
        return refused[0] if refused else None

    def refuses(self, field, *values):
        for v in values:
            with self.subTest(field=field, value=v):
                self.assertIsNotNone(self.why(field=field, value=v))

    def takes(self, field, *values):
        for v in values:
            with self.subTest(field=field, value=v):
                self.assertIsNone(self.why(field=field, value=v))

    def test_links(self):
        self.takes("website", "https://diner.example/", "http://diner.example:8080/a?b=c", "https://x.example/rudy's/")
        self.refuses("website", "javascript:alert(1)", "ftp://diner.example/", "diner.example", "//diner.example",
                     "https://", "https:///menu", "https://known.example@other.example/", "https://a.example/ b",
                     'https://a.example/"onclick=', "https://a.example/<b>", "https:\\\\a.example", "https://[bad/")
        self.assertIn("source_url", self.why(source="javascript:alert(1)"))

    def test_phone_and_price(self):
        self.takes("price_tier", "$", "$$$$")
        self.refuses("price_tier", "$$$$$", "cheap", "$ ")
        self.refuses("phone", "2125550123", "(212) 555-0123", "212-555-0123 x4", "٢١٢-555-0123")

    def test_dishes(self):
        self.takes("dishes", '["Soup"]', '["Phở", "Crème brûlée"]')
        self.refuses("dishes", "Soup", '"Soup"', "[]", '["Soup", ""]', '["Soup", 4]', '{"a": "Soup"}', '["a\\u0000"]')

    def test_hours_past_midnight_and_to_24(self):
        self.takes("hours", hours(), hours(fri=["18:00-02:00"], sat=["00:00-24:00"], sun=["20:00-00:00"]))

    def test_bad_hours(self):
        six = {d: r for d, r in WEEK.items() if d != "sun"}
        self.refuses("hours", json.dumps(six), json.dumps(six | {"sunday": []}), json.dumps(WEEK | {"hol": []}),
                     json.dumps(list(WEEK)), "11-9", hours(mon="11:00-15:00"), hours(mon=["9:00-15:00"]),
                     hours(mon=["24:00-02:00"]), hours(mon=["11:00-24:30"]), hours(mon=["11:00-25:00"]),
                     hours(mon=["11:00-11:00"]), hours(mon=[None]), hours()[:-1] + ', "mon": []}')

    def test_the_rest_of_a_row(self):
        self.assertIsNone(self.why())
        for kw in (dict(sub="FoodAtlantis"), dict(field="closed"), dict(key=" "), dict(key=" diner"),
                   dict(confidence=""), dict(at="yesterday"), dict(at="2026-12-20T12:00:00"),
                   dict(at="2027-12-20T12:00:00+00:00"), dict(branch="1 Main\x1b[2J St")):
            with self.subTest(kw):
                self.assertIsNotNone(self.why(**kw))

    def test_a_blank_branch_is_none(self):
        for branch in ("", "  "):
            rows, _ = L.read(self.file(row(branch=branch)), NOW)
            self.assertEqual([r.branch_address for r in rows.values()], [None])

    def test_the_same_detail_twice_and_a_short_row(self):
        _, refused = L.read(self.file(row(), row(value="212-555-0199")), NOW)
        self.assertEqual(len(refused), 1)
        self.assertTrue(refused[0].startswith("line 3: the file already has"))
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(f"{HOME},short,phone\n")
        self.assertEqual(len(L.read(self.path, NOW)[1]), 2)

    def test_the_wrong_columns(self):
        with self.assertRaises(SystemExit):
            L.read(self.file(row(), columns=L.COLUMNS[:-1]), NOW)


class Loads(PgCase, Files):
    def setUp(self):
        PgCase.setUp(self)
        Files.setUp(self)
        # Only the columns the loader reads; scoring.sql makes the real one.
        self.do("create table entity_leaderboard (subreddit text, entity_key text)")
        self.do("insert into entity_leaderboard values (%s, 'made up diner'), (%s, 'made up diner')", HOME, LA)

    def do(self, sql, *args):
        with self.conn, self.conn.cursor() as cur:
            cur.execute(sql, args)

    def load(self, *rows, write=True):
        """(counts, what it printed)"""
        good, refused = L.read(self.file(*rows), NOW)
        self.assertEqual(refused, [])
        with contextlib.redirect_stdout(io.StringIO()) as out:
            counts = L.load(self.conn, good, write)
        return {k: n for k, n in counts.items() if n}, out.getvalue()

    def table(self):
        return self.q("select entity_key, field, value, branch_address from restaurant_details order by 1, 2")

    def test_twice_changes_nothing(self):
        rows = row(), row(field="hours", value=hours(fri=["18:00-02:00"])), row(sub=LA, branch="1 Made Up St")
        self.assertEqual(self.load(*rows)[0], {"new": 3})
        before = self.q("select d.*, xmin::text from restaurant_details d order by subreddit, field")
        self.assertEqual(self.load(*rows)[0], {"same": 3})
        self.assertEqual(self.q("select d.*, xmin::text from restaurant_details d order by subreddit, field"), before)

    def test_a_later_file_adds_and_updates_and_removes_nothing(self):
        self.load(row(), row(field="price_tier", value="$"))
        counts, _ = self.load(row(value="212-555-0199", at=DAY2), row(field="website", value="https://diner.example/"))
        self.assertEqual(counts, {"new": 1, "changed": 1})
        self.assertEqual([r[1:3] for r in self.table()], [("phone", "212-555-0199"), ("price_tier", "$"),
                                                          ("website", "https://diner.example/")])

    def test_an_earlier_check_never_replaces_a_later_one(self):
        self.load(row(value="212-555-0199", at=DAY2))
        self.assertEqual(self.load(row())[0], {"older": 1})
        self.assertEqual(self.table()[0][2], "212-555-0199")

    def test_a_correction_checked_at_the_same_moment_is_taken(self):
        self.load(row())
        self.assertEqual(self.load(row(value="212-555-0199"))[0], {"changed": 1})

    def test_a_move_to_another_branch(self):
        a, b = "1 Made Up St", "2 Made Up St"
        self.load(row(branch=a), row(field="hours", value=hours(), branch=a))
        counts, out = self.load(row(value="212-555-0199", at=DAY2, branch=b))
        self.assertEqual(counts, {"changed": 1})
        self.assertIn("move to another branch", out)
        self.assertIn("a phone for one branch and hours for another", out)
        self.assertEqual([(f, br) for _, f, _, br in self.table()], [("hours", a), ("phone", b)])
        _, out = self.load(row(field="hours", value=hours(), at=DAY2, branch=b))
        self.assertNotIn("hours for another", out)

    def test_names_people_moved_or_hid_are_skipped_and_said(self):
        self.do("""insert into alias_overrides (subreddit, entity_key, resolved_key) values
                   (%s, 'old spelling', 'made up diner'), (%s, 'a market', 'a market'),
                   (%s, 'the market', 'a market'), (%s, 'made up diner', 'made up diner')""", *[HOME] * 4)
        self.do("insert into excluded_entities (subreddit, entity_key) values (%s, 'a market')", HOME)
        counts, out = self.load(row(), row("old spelling"), row("a market"), row("the market"), row("new place"),
                                row("old spelling", sub=LA))
        self.assertEqual(counts, {"new": 3, "skipped": 3})
        self.assertIn(f"r/{HOME} 'old spelling' is now 'made up diner'", out)
        self.assertIn("2 restaurants skipped, kept off the board", out)
        self.assertIn("2 restaurants not on the board", out)     # stored all the same
        self.assertEqual([r[0] for r in self.table()], ["made up diner", "new place", "old spelling"])

    def test_a_value_is_only_ever_text(self):
        sql = "x'); drop table restaurant_details; --"
        self.load(row(key=sql, branch=sql), row(key=sql, field="dishes", value=json.dumps([sql, "50% off %s"])))
        self.assertEqual(len(self.table()), 2)

    def test_without_a_board(self):
        self.do("drop table entity_leaderboard")
        counts, out = self.load(row())
        self.assertEqual(counts, {"new": 1})
        self.assertIn("no board", out)

    def run_main(self, *args):
        """(exit code or message, what it printed), against the test database."""
        code = None
        with mock.patch.object(db, "DATABASE_URL", URL), contextlib.redirect_stdout(io.StringIO()) as out:
            try:
                L.main([self.path, *args])
            except SystemExit as e:
                code = e.code
        return code, out.getvalue()

    def test_a_dry_run_is_the_default_and_the_host_is_named(self):
        self.file(row())
        code, out = self.run_main()
        self.assertIsNone(code)
        self.assertIn("would write: 1 new", out)
        self.assertEqual(self.table(), [])
        _, out = self.run_main("--write")
        self.assertRegex(out, r"writing to \w+ on (127\.0\.0\.1|localhost|::1):\d+\n")
        self.assertNotIn("postgres@", out)
        self.assertEqual(len(self.table()), 1)

    def test_one_refused_row_stops_the_write(self):
        self.file(row(), row(field="website", value="javascript:alert(1)"))
        code, out = self.run_main("--write")
        self.assertIn("nothing written", code)
        self.assertIn("line 3", out)
        self.assertEqual(self.table(), [])
        self.assertEqual(self.run_main()[0], 1)

    def test_a_database_without_the_table(self):
        self.do("drop table restaurant_details")
        self.file(row())
        self.assertIn("would write: 1 new", self.run_main()[1])
        self.assertIn("schema.sql", self.run_main("--write")[0])


if __name__ == "__main__":
    unittest.main()
