"""Ask mode's `place` and `read` tools (app/ask/place.py, app/ask/read.py).

The pure checks run anywhere: argument checking, name resolution over a
made-up city, the size limits. The database ones need TEST_DATABASE_URL
(tests/pgtest.py) and seed test_app_rating's places alpha and beta, whose
rating is worked out there by hand, plus a small place "gamma" whose five
comments sit in one reply chain, so every comment filter, the parent walk
and a deleted comment have a known answer.
"""

import json
import re
import threading
import time
import unittest
from contextlib import contextmanager
from datetime import timedelta
from unittest import mock

from psycopg2.errors import UndefinedTable
from psycopg2.extras import Json

import apptest
import test_app_rating
from apptest import NOW, AppCase

import subreddits
from app import queries
from app.ask import common, place, read


class Ctx:
    """The loop's per-request session, as the contract describes it."""

    def __init__(self, sub=subreddits.HOME, seconds=30):
        self.sub = sub
        self.deadline = time.monotonic() + seconds
        self.sets = {}

    def save_set(self, columns, rows, about):
        name = f"s{len(self.sets) + 1}"
        self.sets[name] = mock.Mock(name=name, columns=columns, rows=rows[:5000], about=about)
        return name


# --- pure ---------------------------------------------------------------------

def names_rows():
    def row(key, official, mentions, aliases=(), cuisine=None):
        return {"entity_key": key, "official_name": official, "cuisine": cuisine,
                "borough": "Manhattan", "raw_mentions": mentions, "is_chain": False,
                "closed": False, "aliases": list(aliases)}
    return [
        row("katzs delicatessen", "KATZ'S DELICATESSEN", 2000, ["katzs", "katz"]),
        row("joes pizza", "JOE'S PIZZA", 1200),
        row("joes", None, 3),
        row("lucali", "LUCALI", 370),
        row("thai diner", "THAI DINER", 690),
        row("thai villa", "THAI VILLA", 200),
        # Two places whose official names fold to the same thing.
        row("sams", "SAM'S", 40),
        row("sams restaurant", "SAMS", 25),
    ]


class Names(unittest.TestCase):
    def setUp(self):
        place.forget_names()
        p = mock.patch.object(queries, "all_names", return_value=names_rows())
        p.start()
        self.addCleanup(p.stop)
        b = mock.patch.object(queries, "board_row", return_value=None)
        self.board_row = b.start()
        self.addCleanup(b.stop)
        self.addCleanup(place.forget_names)

    def resolve(self, ref):
        return place.resolve(mock.Mock(), "FoodNYC", ref)

    def test_a_key_or_any_spelling_resolves(self):
        for ref in ("katzs delicatessen", "Katz's", "KATZ'S DELICATESSEN", "katz", "Thai Diner",
                    "the lucali restaurant"):
            key, miss = self.resolve(ref)
            self.assertIsNone(miss, ref)
        self.assertEqual(self.resolve("Katz’s")[0], "katzs delicatessen")
        self.assertEqual(self.resolve("Thai Diner")[0], "thai diner")

    def test_a_name_shared_by_two_places_is_not_guessed(self):
        key, miss = self.resolve("Sam's")
        self.assertIsNone(key)
        self.assertEqual(miss["status"], "ambiguous")
        self.assertEqual([c["entity_key"] for c in miss["candidates"]][:2],
                         ["sams", "sams restaurant"])
        self.assertEqual(miss["candidates"][0]["name"], "Sam's")

    def test_a_little_known_exact_name_beside_a_famous_one_is_ambiguous(self):
        key, miss = self.resolve("Joe's")
        self.assertIsNone(key)
        self.assertEqual(miss["status"], "ambiguous")
        self.assertEqual([c["entity_key"] for c in miss["candidates"]], ["joes", "joes pizza"])

    def test_an_unknown_name_offers_close_ones_and_never_picks(self):
        key, miss = self.resolve("Thai")
        self.assertIsNone(key)
        self.assertEqual(miss["status"], "close_matches")
        self.assertEqual([c["entity_key"] for c in miss["candidates"]], ["thai diner", "thai villa"])
        key, miss = self.resolve("Lucalli")                   # a typo
        self.assertEqual((key, miss["status"]), (None, "close_matches"))
        self.assertEqual(miss["candidates"][0]["entity_key"], "lucali")
        key, miss = self.resolve("Zzyzx Grill")
        self.assertEqual((key, miss["status"], miss["candidates"]), (None, "unknown", []))

    def test_a_place_new_since_the_names_were_read_is_found_by_key(self):
        self.board_row.return_value = {"entity_key": "brand new"}
        self.assertEqual(self.resolve("brand new"), ("brand new", None))

    def test_an_exact_new_key_wins_over_near_names(self):
        """Review 8: "thai" has close matches in the cached names, but if it is
        a key on the board now it is that place, not a list of candidates."""
        self.board_row.side_effect = lambda conn, sub, key, fetch_one: (
            {"entity_key": key} if key == "thai" else None)
        self.assertEqual(self.resolve("thai"), ("thai", None))
        self.assertEqual(self.resolve("Thai")[1]["status"], "close_matches")


class Arguments(unittest.TestCase):
    def test_comment_filters_are_checked(self):
        bad = [{"sort": "best"}, {"voice": "superlative", "aspect": "taste"},
               {"voice": "pos", "sentiment": "positive"}, {"aspect": "wait", "sentiment": "recommendation"},
               {"since": "June"}, {"limit": 51}, {"limit": "5"}, {"firsthand": "yes"},
               {"min_upvotes": 1.5}, {"colour": "red"}, {"contains": ""}]
        for b in bad:
            with self.assertRaises(ValueError, msg=b):
                place.CommentFilter(b)
        f = place.CommentFilter({"aspect": "food", "since": "2026-02", "until": "2026"})
        self.assertEqual(f.aspect, "taste")              # the old name for it
        self.assertEqual((str(f.since), str(f.until)), ("2026-02-01", "2027-01-01"))
        self.assertEqual(f.echo()["until"], "2026-12-31")
        self.assertEqual(str(place.arg_date({"d": "2026-12"}, "d", end=True)), "2027-01-01")
        self.assertEqual(str(place.arg_date({"d": "2026-02-28"}, "d", end=True)), "2026-03-01")

    def test_the_text_a_caller_types_is_bound_never_interpolated(self):
        f = place.CommentFilter({"contains": "x'; drop table comments; --", "sentiment": "negative",
                                 "voice": None, "aspect": "value"})
        sql, params = place.comment_source("FoodNYC", "k", f)
        self.assertNotIn("drop table", sql)
        self.assertEqual(params["contains"], "%x'; drop table comments; --%")

    def test_place_arguments(self):
        ctx = Ctx()
        for args in ({}, {"places": []}, {"places": [""]}, {"places": ["a"] * 9},
                     {"places": ["a"], "include": ["everything"]}, {"places": ["a"], "max_chars": 999999},
                     "not an object"):
            with self.assertRaises(ValueError, msg=args):
                place.run(ctx, args)

    def test_no_time_left_is_said_rather_than_attempted(self):
        late = Ctx(seconds=-1)
        with mock.patch.object(common, "pooled", side_effect=AssertionError("connected")):
            with self.assertRaises(ValueError):
                place.run(late, {"places": ["alpha"]})
            with self.assertRaises(ValueError):
                read.run(late, {"ids": ["t1_abc"]})

    def test_read_ids_that_are_not_ids_are_reported_clipped(self):
        long = "t1_" + "x" * 5000
        with mock.patch.object(read, "bounded", side_effect=AssertionError("connected")):
            got = read.run(Ctx(), {"ids": ["bogus", "T1_ABC", 7, long]})
        self.assertEqual(got["items"], [])
        self.assertEqual(got["missing"]["not_an_id"][:3], ["bogus", "T1_ABC", "7"])
        self.assertLessEqual(len(got["missing"]["not_an_id"][3]), read.MISSING_ECHO + 1)
        with self.assertRaises(ValueError):
            read.run(Ctx(), {"ids": [f"t1_{i}" for i in range(21)]})

    def test_a_null_option_means_the_default(self):
        """Review 2: a null sort crashed in mention_order."""
        f = place.CommentFilter({k: None for k in place.COMMENT_OPTIONS})
        self.assertEqual((f.sort, f.order, f.limit, f.offset, f.snippet_chars, f.include_deleted,
                          f.substance_only, f.extraction, f.aspect, f.voice),
                         ("recent", "desc", 10, 0, 300, True, False, False, None, None))
        self.assertEqual(f.echo(), {"sort": "recent"})
        self.assertIn("order by", "order by " + place._order(f))
        args = {"places": ["a"], "include": None, "comments": None, "max_chars": None}
        self.assertEqual(place._places_arg(args), ["a"])
        self.assertEqual(place.arg_int(args, "max_chars", 6000, 1000, 30000), 6000)

    def test_every_filter_set_is_echoed_even_when_falsy(self):
        """Review 1: firsthand false and min_upvotes 0 filter, so they are said."""
        f = place.CommentFilter({"firsthand": False, "min_upvotes": 0, "include_deleted": False,
                                 "substance_only": False})
        self.assertEqual(f.echo(), {"firsthand": False, "min_upvotes": 0, "include_deleted": False,
                                    "substance_only": False, "sort": "recent"})
        sql, params = place.comment_source("FoodNYC", "k", f)
        self.assertIn(f"not {place.FIRSTHAND}", sql)
        self.assertEqual(params["min_upvotes"], 0)

    def test_the_site_rounds_halves_up(self):
        self.assertEqual(place.site_percent(0.125), 13)      # Python's round() says 12
        self.assertEqual(place.site_percent(0.6708), 67)
        self.assertIsNone(place.site_percent(None))

    def test_tool_definitions_are_what_the_loop_registers(self):
        for mod, name in ((place, "place"), (read, "read")):
            self.assertEqual(mod.TOOL["name"], name)
            self.assertEqual(mod.TOOL["input_schema"]["type"], "object")
            json.dumps(mod.TOOL)
            self.assertTrue(callable(mod.run))


def big_place(key, n_comments=10, text=600):
    items = [{"id": f"t1_{key}{i}", "author": "a", "upvotes": 1, "date": "2026-01-01",
              "text": "word " * (text // 5)} for i in range(n_comments)]
    return {"basics": {"entity_key": key, "name": key},
            "rating": {"pos": 1, "neg": 1},
            "summary": {"text": "s" * 600},
            "descriptors": [["tag", 1]] * 15,
            "trend": {"by_quarter": {"rows": [[1] * 11] * 6}},
            "comments": {"total": 99, "offset": 0, "items": items}}


class Size(unittest.TestCase):
    def test_place_replies_fit_and_say_what_went(self):
        reply = {"places": [big_place(k) for k in ("one", "two", "three")]}
        place.fit(reply, 6000)
        self.assertLessEqual(place.size(reply), 6000)
        notes = " ".join(reply["omitted"])
        self.assertIn("max_chars", notes)
        # The first place asked about keeps the most.
        first, last = reply["places"][0], reply["places"][-1]
        self.assertGreaterEqual(len(first.get("comments", {}).get("items", [])),
                                len(last.get("comments", {}).get("items", [])))
        kept = first["comments"]
        self.assertEqual(kept["next_offset"], len(kept["items"]))
        small = {"places": [big_place("one", 1, 100)]}
        place.fit(small, 6000)
        self.assertNotIn("omitted", small)

    def test_a_place_that_cannot_fit_is_left_out_by_name(self):
        reply = {"places": [big_place(f"p{i}", 1, 100) for i in range(8)]}
        for p in reply["places"]:
            p["rating"]["padding"] = "x" * 1500
        place.fit(reply, 6000)
        self.assertLessEqual(place.size(reply), 6000)
        self.assertTrue(any("left out entirely" in n and "p7" in n for n in reply["omitted"]))

    def test_read_replies_fit(self):
        items = [{"id": f"t1_{i}", "type": "comment", "text": "word " * 400, "chars": 2000,
                  "parents": [{"id": f"t1_p{i}{j}", "text": "p " * 150} for j in range(5)]}
                 for i in range(6)]
        reply = {"items": items}
        read.fit(reply, 3000)
        self.assertLessEqual(place.size(reply), 3000)
        self.assertTrue(any("more_from" in it for it in reply["items"])
                        or any("not shown" in n for n in reply["omitted"]))

    def test_unresolved_names_are_cut_to_fit(self):
        """Review 4: eight ambiguous names of eight candidates each."""
        cand = {"entity_key": "k" * 30, "name": "N" * 30, "cuisine": "C" * 10,
                "borough": "B", "mentions": 1}
        reply = {"places": [], "not_resolved": [
            {"asked": f"name {i}", "status": "ambiguous", "candidates": [dict(cand)] * 8}
            for i in range(8)]}
        place.fit(reply, 2000)
        self.assertLessEqual(place.size(reply), 2000)
        self.assertTrue(any("candidates cut" in n for n in reply["omitted"]))
        self.assertTrue(all(m["more_candidates"] > 0 for m in reply["not_resolved"]))

    def test_a_long_missing_list_is_cut_to_fit(self):
        reply = {"items": [], "missing": {"not_an_id": ["x" * 41] * 20,
                                          "not_found": [f"t1_{i:012d}" for i in range(20)]}}
        read.fit(reply, 1000)
        self.assertLessEqual(place.size(reply), 1000)
        self.assertTrue(any("missing.not_an_id" in n for n in reply["omitted"]))


class FakeCursor:
    def __init__(self, log):
        self.log = log

    def execute(self, sql, params=None):
        self.log.append(sql)

    def close(self):
        pass


class Deadline(unittest.TestCase):
    """Review 3: the deadline holds for every statement and for the wait."""

    def statements(self, ctx, *sql):
        log = []
        conn = mock.Mock()
        conn.cursor.side_effect = lambda *a, **k: FakeCursor(log)
        bc = common._Bounded(conn, ctx)
        for s in sql:
            with bc.cursor() as cur:
                cur.execute(s)
        return [int(re.match(r"set statement_timeout = (\d+); ", s)[1]) for s in log]

    def test_each_statement_gets_the_time_left_then(self):
        ctx = Ctx(seconds=5)
        first = self.statements(ctx, "select 1")[0]
        ctx.deadline -= 3                                      # three seconds pass
        second = self.statements(ctx, "select 2")[0]
        self.assertTrue(4000 < first <= 5000, first)
        self.assertTrue(1000 < second <= 2000, second)
        ctx.deadline -= 1.9
        with self.assertRaises(common.OutOfTime):
            self.statements(ctx, "select 3")

    def test_no_statement_outlasts_the_pools_own_timeout(self):
        self.assertEqual(self.statements(Ctx(seconds=600), "select 1"),
                         [common.appdb.STATEMENT_TIMEOUT_MS])

    def test_the_wait_for_a_connection_is_bounded_by_the_deadline(self):
        waits = []

        @contextmanager
        def no_connection(wait):
            waits.append(wait)
            raise common.appdb.PoolTimeout()
            yield                                              # pragma: no cover

        with mock.patch.object(common, "pooled", no_connection):
            with self.assertRaises(ValueError) as cm:
                with common.bounded(Ctx(seconds=1.5)):
                    pass
        self.assertLess(waits[0], 1.5)
        self.assertIn("busy", str(cm.exception))

    def test_a_full_pool_gives_up_at_the_wait_given(self):
        taken = threading.BoundedSemaphore(1)
        taken.acquire()
        with mock.patch.object(common.appdb, "open_pool"), \
                mock.patch.object(common.appdb, "_slots", taken):
            start = time.monotonic()
            with self.assertRaises(common.appdb.PoolTimeout):
                with common.pooled(0.1):
                    pass
        self.assertLess(time.monotonic() - start, 1.0)


ROW = {"official_name": None, "cuisine": None, "boroughs": [], "raw_mentions": 3,
       "distinct_authors": 2, "firsthand_mentions": 1, "first_seen": None, "last_seen": None,
       "is_chain": False, "closed": False, "momentum_fired": False, "location_count": 1}


class Degrades(unittest.TestCase):
    """place.run over a stand-in connection: what it does when the database
    lacks something or a step runs out of time."""

    def setUp(self):
        self.conn = mock.Mock()

        @contextmanager
        def fake_bounded(ctx):
            yield self.conn

        self.v6 = True
        for target, attr, value in (
                (place, "bounded", fake_bounded),
                (place, "resolve", lambda conn, sub, ref: (ref, None)),
                (queries, "board_row", lambda *a, **k: dict(ROW)),
                (queries, "v6_ready", lambda *a: self.v6),
                (queries, "rating_ready", lambda *a: True),
                (place, "fetch_all", mock.Mock(side_effect=AssertionError("queried")))):
            p = mock.patch.object(target, attr, value)
            p.start()
            self.addCleanup(p.stop)

    def test_v6_sections_on_an_old_database_are_left_out_with_a_note(self):
        """Review 5."""
        self.v6 = False
        got = place.run(Ctx(), {"places": ["a"], "include": ["price", "trend"]})
        self.assertEqual(list(got["places"][0]), ["basics"])
        self.assertIn("a: section price (this database has no v6 extraction)", got["omitted"])
        self.assertIn("a: section trend (this database has no v6 extraction)", got["omitted"])

    def test_dishes_on_an_old_database_are_the_pages_list_without_opinions(self):
        self.v6 = False
        with mock.patch.object(queries, "top_dishes", return_value=[{"name": "noodles", "n": 3}]):
            got = place.run(Ctx(), {"places": ["a"], "include": ["dishes"]})
        self.assertEqual(got["places"][0]["dishes"]["most_mentioned"], [["noodles", 3, None, None]])

    def test_a_view_gone_mid_call_is_a_note_not_a_failure(self):
        with mock.patch.object(place, "place_comments", side_effect=UndefinedTable()):
            got = place.run(Ctx(), {"places": ["a"], "include": [], "comments": {"voice": "neg"}})
        self.assertIn("a: comments (not available on this database)", got["omitted"])
        self.conn.rollback.assert_called()

    def test_voice_without_the_rating_views_is_refused_with_a_reason(self):
        with mock.patch.object(queries, "rating_ready", return_value=False):
            with self.assertRaises(ValueError) as cm:
                place.run(Ctx(), {"places": ["a"], "include": [], "comments": {"voice": "neg"}})
        self.assertIn("rating is not built", str(cm.exception))

    def test_a_saved_set_names_the_places_it_holds_and_lacks(self):
        """Review 6, and the columns named as the search tool's sets."""
        def comments(conn, sub, key, f):
            if key == "b":
                raise common.OutOfTime()
            return {"total": 1}
        row = ("t1_x", 1, "a", "t3_x", "u", 4, NOW, "positive", 1)
        ctx = Ctx()
        with mock.patch.object(place, "place_comments", comments), \
                mock.patch.object(place, "comment_set_rows", return_value=[row]):
            got = place.run(ctx, {"places": ["a", "b"], "include": [],
                                  "comments": {"save_as_set": True, "firsthand": False}})
        s = got["set"]
        self.assertEqual((s["places"], s["places_missing"], s["rows"]), (["a"], ["b"], 1))
        about = ctx.sets[s["name"]].about
        self.assertIn("(not b)", about)
        self.assertIn('"firsthand": false', about)
        self.assertEqual([c for c, _ in place.SET_COLUMNS][:6],
                         ["comment_id", "mention_id", "entity_key", "thread_id", "person", "upvotes"])
        with mock.patch.object(place, "place_comments", side_effect=common.OutOfTime()):
            got = place.run(Ctx(), {"places": ["b"], "include": [],
                                    "comments": {"save_as_set": True}})
        self.assertEqual(got["set"], {"saved": False, "reason": "no place's comments could be read",
                                      "places_missing": ["b"]})


class Shapes(unittest.TestCase):
    def test_a_categorys_percent_is_rounded_from_the_unrounded_share(self):
        """Review 7: 0.124951 shows as 0.125 but the site prints 12, not 13."""
        cat = dict(category="taste", pos=10, neg=70, neutral=0, pct_pos=0.124951, lb=0.1,
                   rankable=True)
        r = place._rating({"overall": None, "categories": [cat], "window_days": 365})
        row = dict(zip(place.CATEGORY_COLUMNS, r["categories"]["taste"]))
        self.assertEqual((row["pct_pos"], row["percent_shown"]), (0.125, 12))
        self.assertIsNone(r["percent_shown"])

    def test_trend_names_its_grain(self):
        """Review 9: quarters, as the description says, or years past twelve."""
        def rows(n_quarters):
            out = []
            for i in range(n_quarters):
                y, q = 2023 + i // 4, i % 4 + 1
                out.append(dict(year=y, quarter=q, mentions=2, people=2, positive=1, negative=1,
                                neutral=0, recommendation=0, about_the_past=0, said_declined=0,
                                said_improved=0))
            for y in sorted({r["year"] for r in out}):
                out.append(dict(out[0], year=y, quarter=None))
            return out
        for n, grain, first in ((3, "quarter", "2023-Q1"), (13, "year", "2023")):
            with mock.patch.object(queries, "v6_ready", return_value=True), \
                    mock.patch.object(place, "fetch_all", return_value=rows(n)), \
                    mock.patch.object(queries, "momentum_windows", return_value=[]):
                t = place._trend(mock.Mock(), "FoodNYC", "k")
            self.assertEqual((t["grain"], t["rows"][0][0]), (grain, first))
            self.assertEqual(t["columns"][0], "period")
        self.assertIn("by quarter", place.TOOL["description"])
        self.assertNotIn("per year", place.TOOL["description"])


# --- database -------------------------------------------------------------------

def seed(conn):
    """test_app_rating's alpha and beta, then gamma's thread:

      q1  top-level, g1, 50 upvotes, 10 days ago: stated +2, taste +2, firsthand,
          a note, noodles praised
      q2  reply to q1, g2, 3 upvotes, 5 days ago: a bare recommendation
      q3  reply to q2, g3, 10 upvotes, 2 days ago: stated -1, value -2,
          firsthand, "overpriced", trend declined, noodles knocked
      q4  reply to t1_gone, which is not stored, g4, 400 days ago: stated +1,
          secondhand
      q5  top-level, g5, deleted from Reddit since, 600 characters: stated +1,
          firsthand
    """
    test_app_rating.seed(conn)
    rows = [
        # id, parent, author, score, days ago, body, opinion, overall, taste, value,
        # experience, notes, dish opinions, dishes, trend, deleted
        ("t1_q1", None, "g1", 50, 10, "The noodles at Gamma are great", "stated", 2, 2, None,
         "firsthand", [{"text": "great noodles", "about": "noodles"}],
         [{"dish": "noodles", "level": 2, "avoid": False}], ["noodles"], None, False),
        ("t1_q2", "t1_q1", "g2", 3, 5, "Gamma", "endorse", 1, None, None, "none", [], [], [],
         None, False),
        ("t1_q3", "t1_q2", "g3", 10, 2, "Gamma is overpriced now", "stated", -1, None, -2,
         "firsthand", [], [{"dish": "noodles", "level": -1, "avoid": False}], ["noodles"],
         "declined", False),
        ("t1_q4", "t1_gone", "g4", 1, 400, "my friend liked gamma", "stated", 1, None, None,
         "secondhand", [], [], [], None, False),
        ("t1_q5", None, "g5", 7, 20, "gamma " * 100, "stated", 1, None, None, "firsthand", [], [],
         ["noodles"], None, True),
    ]
    with conn.cursor() as cur:
        cur.execute("""insert into threads (id, subreddit, title, selftext, created_utc)
                       values ('t3_q', %s, 'Gamma thread', 'Is Gamma any good?', %s)""",
                    (subreddits.HOME, NOW - timedelta(days=500)))
        cur.execute("""insert into threads (id, subreddit, title, created_utc)
                       values ('t3_other', 'chicagofood', 'Elsewhere', %s)""", (NOW,))
        cur.execute("""insert into comments (id, thread_id, parent_id, author, body, permalink,
                                             created_utc, subreddit)
                       values ('t1_other', 't3_other', 't3_other', 'x', 'not here', '/r/x/', %s,
                               'chicagofood')""", (NOW,))
        for (cid, parent, author, score, ago, body, opinion, overall, taste, value, experience,
             notes, dish_ops, dishes, trend, deleted) in rows:
            cur.execute("""insert into comments (id, thread_id, parent_id, parent_comment_id, depth,
                                                 author, body, permalink, created_utc, score,
                                                 score_settled, was_deleted_later)
                           values (%s, 't3_q', %s, %s, %s, %s, %s, %s, %s, %s, true, %s)""",
                        (cid, parent or "t3_q", parent, 0 if parent is None else 1, author, body,
                         f"/r/{subreddits.HOME}/comments/q/{cid}/", NOW - timedelta(days=ago),
                         score, deleted))
            cur.execute("""insert into extraction_state (item_id, version, kind, prompt_hash,
                                                         extracted_at)
                           values (%s, 'v6', 'comment', 'p6', now())""", (cid,))
            cur.execute("""insert into mentions (comment_id, restaurant_raw, entity_key, model_version,
                                                 prompt_hash, schema_version, kind, opinion,
                                                 overall_level, taste_level, value_level, experience,
                                                 notes, dish_opinions, dishes, trend, avoid)
                           values (%s, 'Gamma', 'gamma', 'm', 'p6', 6, 'restaurant', %s, %s, %s, %s,
                                   %s, %s, %s, %s, %s, false)""",
                        (cid, opinion, overall, taste, value, experience, Json(notes),
                         Json(dish_ops), Json(dishes), trend))
    conn.commit()


class Tools(AppCase):
    @classmethod
    def setUpClass(cls):
        with mock.patch.object(apptest, "seed", seed):
            super().setUpClass()

    def setUp(self):
        place.forget_names()
        queries.forget_rating_ready()
        queries.forget_v6_ready()

    def place(self, **args):
        self.ctx = Ctx()
        return place.run(self.ctx, args)

    def comments(self, key="gamma", **filters):
        got = self.place(places=[key], include=[], comments=filters)
        return got["places"][0]["comments"]

    def ids(self, **filters):
        # A list with nothing in it has no "items" at all, only its zero total.
        return [i["id"] for i in self.comments(limit=50, **filters).get("items", [])]

    # place: the profile

    def test_the_rating_is_the_restaurant_pages(self):
        site = self.client.get("/api/restaurants/alpha").json()["rating"]
        got = self.place(places=["Alpha"], include=["rating"])
        mine = got["places"][0]["rating"]
        for k in ("pos", "neg", "neutral", "endorse", "superlative", "recommenders", "rankable",
                  "busy"):
            self.assertEqual(mine[k], site[k], k)
        # The badge as the page words it, never its id.
        self.assertEqual(mine["badge"], common.badge_wording(site["badge"]))
        self.assertAlmostEqual(mine["pct_pos"], site["pct_pos"], places=4)
        self.assertAlmostEqual(mine["lb"], site["lb"], places=4)
        self.assertEqual(mine["percent_shown"], round(15 / 21 * 100))
        columns = got["legend"]["rating_category_columns"]
        self.assertEqual(got["legend"]["rating_window_days"], site["window_days"])
        for name, row in mine["categories"].items():
            cat = dict(zip(columns, row))
            for k in ("pos", "neg", "neutral", "rankable"):
                self.assertEqual(cat[k], site["categories"][name][k], (name, k))
        wait = dict(zip(columns, mine["categories"]["wait"]))
        self.assertIsNone(wait["percent_shown"])               # not rankable: the site shows N/A

    def test_names_resolve_and_unknown_ones_come_back_as_candidates(self):
        got = self.place(places=["alpha x", "Gamma", "Zzyzx Grill", "alph"], include=["rating"])
        self.assertEqual([p["basics"]["entity_key"] for p in got["places"]], ["alpha", "gamma"])
        self.assertEqual(got["places"][0]["basics"]["asked_as"], "alpha x")
        misses = {m["asked"]: m for m in got["not_resolved"]}
        self.assertEqual(misses["Zzyzx Grill"]["status"], "unknown")
        self.assertEqual(misses["alph"]["status"], "close_matches")
        self.assertIn("alpha", [c["entity_key"] for c in misses["alph"]["candidates"]])

    def test_a_single_place_gets_the_page(self):
        p = self.place(places=["gamma"])["places"][0]
        self.assertEqual(p["basics"]["mentions"], 5)
        self.assertIn("rating", p)
        dishes = dict((d[0].lower(), d[1:]) for d in p["dishes"]["most_mentioned"])
        self.assertEqual(dishes["noodles"], [3, 1, 1])        # mentions, praised, knocked
        trend = p["trend"]
        self.assertEqual(trend["grain"], "quarter")
        rows = [dict(zip(trend["columns"], r)) for r in trend["rows"]]
        self.assertEqual(sum(r["mentions"] for r in rows), 5)
        self.assertEqual(sum(r["said_declined"] for r in rows), 1)
        self.assertEqual([sum(r[k] for r in rows) for k in ("positive", "negative", "recommendation")],
                         [3, 1, 1])                            # q1 q4 q5 / q3 / q2
        # The page's own evidence for its warning flag, whatever it holds here.
        self.assertTrue(all(n["id"].startswith("t1_q") for n in p.get("negatives") or []))

    # place: comments

    def test_the_list_counts_what_the_site_counts(self):
        site = self.client.get("/api/restaurants/alpha/mentions?limit=1").json()["total"]
        c = self.comments("alpha", limit=0)
        self.assertEqual((c["total"], c["comments"], c["people"]), (site, 33, 29))
        self.assertNotIn("items", c)
        for voice, n in (("pos", 15), ("neg", 6), ("opinions", 21), ("superlative", 1)):
            self.assertEqual(self.comments("alpha", voice=voice, limit=0)["total"], n, voice)
        taste = self.client.get("/api/restaurants/alpha/voices?voice=opinions&category=taste").json()
        self.assertEqual(self.comments("alpha", voice="opinions", aspect="taste", limit=0)["total"],
                         taste["total"])
        # Each item's voice in words, never the column's pos/neg.
        items = self.comments("alpha", voice="opinions", limit=50)["items"]
        self.assertEqual({i["voice"] for i in items}, {"positive", "negative"})

    def test_labels_are_the_sites_words(self):
        """The badge wording is the frontend's BADGE_LABEL, and no label a
        reply carries is an identifier."""
        with open(f"{apptest.ROOT}/frontend/src/lib/rating.ts", encoding="utf-8") as f:
            block = re.search(r"BADGE_LABEL[^{]*\{([^}]*)\}", f.read()).group(1)
        self.assertEqual(dict(re.findall(r'(\w+):\s*"([^"]*)"', block)), common.BADGE_WORDING)
        for words in (*common.PRICE_NAMES.values(), *common.VOICE_WORDING.values(),
                      *common.BADGE_WORDING.values()):
            self.assertNotIn("_", words)

    def test_sentiment_reads_each_mention_as_the_rating_does(self):
        counts = {s: self.comments("alpha", sentiment=s, limit=0)["total"]
                  for s in ("positive", "negative", "neutral", "recommendation", "any")}
        self.assertEqual(counts, {"positive": 17, "negative": 8, "neutral": 1,
                                  "recommendation": 7, "any": 34})
        self.assertEqual(self.ids(sentiment="positive"), ["t1_q1", "t1_q5", "t1_q4"])   # recent first
        self.assertEqual(self.ids(sentiment="recommendation"), ["t1_q2"])

    def test_each_filter(self):
        self.assertEqual(sorted(self.ids(firsthand=True)), ["t1_q1", "t1_q3", "t1_q5"])
        self.assertEqual(sorted(self.ids(firsthand=False)), ["t1_q2", "t1_q4"])
        self.assertEqual(self.ids(aspect="value"), ["t1_q3"])
        self.assertEqual(self.ids(aspect="value", sentiment="positive"), [])
        self.assertEqual(self.ids(aspect="taste", sentiment="positive"), ["t1_q1"])
        self.assertEqual(sorted(self.ids(min_upvotes=10)), ["t1_q1", "t1_q3"])
        self.assertEqual(self.ids(contains="OVERPRICED"), ["t1_q3"])
        since = (NOW - timedelta(days=30)).date().isoformat()
        until = (NOW - timedelta(days=100)).date().isoformat()
        self.assertEqual(self.ids(since=since), ["t1_q3", "t1_q2", "t1_q1", "t1_q5"])
        self.assertEqual(self.ids(until=until), ["t1_q4"])
        self.assertEqual(sorted(self.ids(include_deleted=False)), ["t1_q1", "t1_q2", "t1_q3", "t1_q4"])

    def test_sorts_and_paging(self):
        self.assertEqual(self.ids(sort="upvotes")[:2], ["t1_q1", "t1_q3"])
        self.assertEqual(self.ids(sort="oldest")[0], "t1_q4")
        self.assertEqual(self.ids(sort="overall")[0], "t1_q1")             # +2 first
        self.assertEqual(self.ids(sort="value", order="asc")[0], "t1_q3")
        first = self.comments(limit=2)
        self.assertEqual((len(first["items"]), first["next_offset"]), (2, 2))
        last = self.comments(limit=2, offset=4)
        self.assertEqual(len(last["items"]), 1)
        self.assertNotIn("next_offset", last)

    def test_substance_leaves_out_the_bare_name_drop(self):
        self.assertEqual(sorted(self.ids(substance_only=True)), ["t1_q1", "t1_q3", "t1_q4", "t1_q5"])

    def test_snippets_readings_and_deleted_comments(self):
        items = {i["id"]: i for i in self.comments(limit=50, snippet_chars=40, extraction=True)["items"]}
        q5 = items["t1_q5"]
        self.assertTrue(q5["cut"] and q5["deleted_from_reddit"])
        self.assertEqual(q5["chars"], 600)
        self.assertLessEqual(len(q5["text"]), 41)
        self.assertNotIn("permalink", q5)
        q1 = items["t1_q1"]["reading"]
        self.assertEqual(q1["levels"], {"overall": 2, "taste": 2})
        self.assertEqual(q1["notes"], ["great noodles"])
        self.assertEqual(q1["dishes"], [{"dish": "noodles", "level": 2}])
        self.assertEqual(items["t1_q3"]["said"], "negative")
        self.assertNotIn("reading", self.comments(limit=1)["items"][0])

    def test_comments_can_be_saved_as_a_set(self):
        got = self.place(places=["gamma", "beta"], include=[],
                         comments={"save_as_set": True, "limit": 1})
        name = got["set"]["name"]
        rs = self.ctx.sets[name]
        self.assertEqual(rs.columns[0], ("comment_id", "text"))
        self.assertEqual(len(rs.rows), 8)                      # 5 of gamma, 3 of beta
        self.assertEqual(got["set"]["rows"], 8)
        self.assertEqual({r[2] for r in rs.rows}, {"gamma", "beta"})
        self.assertEqual(got["set"]["places"], ["gamma", "beta"])
        gamma = {r[0]: r for r in rs.rows if r[2] == "gamma"}
        self.assertEqual((gamma["t1_q1"][3], gamma["t1_q1"][4], gamma["t1_q1"][5]),
                         ("t3_q", "g1", 50))                   # thread_id, person, upvotes

    def test_said_reads_a_mention_as_the_rating_does(self):
        """Review 10: common.SAID restates scoring.sql's `said`; hold the two
        to the same answer on every mention the rating weighed."""
        rows = self.q(f"""select r.said, {common.SAID_SQL}
                          from rating_mentions r join mentions m on m.id = r.mention_id""")
        self.assertTrue(rows)
        names = {"pos": "positive", "neg": "negative", "neutral": "neutral",
                 "endorse": "recommendation", None: None}
        for said, mine in rows:
            self.assertEqual(mine, names[said])

    def test_without_v6_storage_the_filters_that_need_it_are_refused(self):
        queries.forget_v6_ready()
        with mock.patch.object(queries, "v6_ready", return_value=False):
            with self.assertRaises(ValueError):
                self.comments(sentiment="negative")
            with self.assertRaises(ValueError):
                self.comments(extraction=True)
            self.assertEqual(self.comments(limit=0)["total"], 5)

    def test_the_size_limit_holds_on_real_rows(self):
        got = self.place(places=["alpha", "beta", "gamma"],
                         include=list(place.SECTIONS), comments={"limit": 50, "snippet_chars": 2000},
                         max_chars=2500)
        self.assertLessEqual(place.size(got), 2500)
        self.assertIn("omitted", got)

    def test_another_citys_place_is_not_this_ones(self):
        got = place.run(Ctx(sub="chicagofood"), {"places": ["alpha"], "include": ["rating"]})
        self.assertEqual(got["places"], [])

    # read

    def read(self, **args):
        return read.run(Ctx(), args)

    def test_a_comment_in_full_with_its_places(self):
        got = self.read(ids=["t1_q3"])
        c = got["items"][0]
        self.assertEqual((c["type"], c["text"], c["author"], c["upvotes"]),
                         ("comment", "Gamma is overpriced now", "g3", 10))
        self.assertEqual(c["thread"], ["t3_q", "Gamma thread"])
        self.assertTrue(c["permalink"].endswith("/t1_q3/"))
        self.assertEqual([p["entity_key"] for p in c["places"]], ["gamma"])
        self.assertEqual(c["places"][0]["said"], "negative")
        self.assertEqual(c["places"][0]["reading"]["levels"], {"overall": -1, "value": -2})
        bare = self.read(ids=["t1_q3"], extraction=False)["items"][0]
        self.assertNotIn("reading", bare["places"][0])

    def test_parents_up_to_the_thread_and_replies(self):
        c = self.read(ids=["t1_q3"], parents=True)["items"][0]
        self.assertEqual([p["id"] for p in c["parents"]], ["t1_q1", "t1_q2"])   # top first
        self.assertNotIn("parents_missing_above", c)
        top = self.read(ids=["t1_q1"], parents=True, replies=5)["items"][0]
        self.assertEqual(top["parents"], [])
        self.assertEqual([r["id"] for r in top["replies_shown"]], ["t1_q2"])
        self.assertEqual(top["replies"], 1)

    def test_a_chain_that_stops_at_a_missing_parent_says_so(self):
        c = self.read(ids=["t1_q4"], parents=True)["items"][0]
        self.assertEqual((c["parents"], c["parents_missing_above"]), ([], "t1_gone"))

    def test_a_deleted_comment_has_no_link(self):
        c = self.read(ids=["t1_q5"])["items"][0]
        self.assertIsNone(c["permalink"])
        self.assertTrue(c["deleted_from_reddit"])
        thread = self.read(ids=["t3_q"], thread_comments="all", limit=10)["items"][0]
        listed = {i["id"]: i for i in thread["comments"]["items"]}
        self.assertTrue(listed["t1_q5"]["deleted_from_reddit"])
        self.assertNotIn("permalink", listed["t1_q5"])

    def test_missing_ids_do_not_fail_the_rest(self):
        got = self.read(ids=["t1_q1", "t1_nope", "t1_other", "t3_nope", "no"])
        self.assertEqual([i["id"] for i in got["items"]], ["t1_q1"])
        self.assertEqual(got["missing"], {"not_an_id": ["no"],
                                          "not_found": ["t1_nope", "t1_other", "t3_nope"]})

    def test_a_thread_and_its_comments(self):
        t = self.read(ids=["t3_q"])["items"][0]
        self.assertEqual((t["type"], t["title"], t["text"]), ("thread", "Gamma thread", "Is Gamma any good?"))
        self.assertEqual((t["stored_comments"], t["top_level_comments"]), (5, 2))
        self.assertEqual([c["id"] for c in t["comments"]["items"]], ["t1_q1", "t1_q5"])
        self.assertEqual(t["comments"]["items"][0]["places"], ["gamma"])
        named = dict(zip(t["places_named"]["columns"], t["places_named"]["rows"][0]))
        self.assertEqual((named["entity_key"], named["people"]), ("gamma", 5))
        every = self.read(ids=["t3_q"], thread_comments="all", thread_sort="oldest", limit=2)
        page = every["items"][0]["comments"]
        self.assertEqual((page["total"], [c["id"] for c in page["items"]], page["next_offset"]),
                         (5, ["t1_q4", "t1_q5"], 2))

    def test_long_text_is_cut_with_where_to_read_on(self):
        first = self.read(ids=["t1_q5"], max_chars_per_item=100)["items"][0]
        self.assertEqual((len(first["text"]), first["chars"], first["more_from"]), (100, 600, 100))
        rest = self.read(ids=["t1_q5"], max_chars_per_item=10000, start_char=100)["items"][0]
        self.assertEqual(len(rest["text"]), 500)
        self.assertNotIn("more_from", rest)
        self.assertEqual(first["text"] + rest["text"], "gamma " * 100)

    def test_the_read_size_limit(self):
        got = self.read(ids=[f"t1_r{n}" for n in range(20)], parents=True, replies=5,
                        max_chars=1000)
        self.assertLessEqual(place.size(got), 1000)
        self.assertIn("omitted", got)


if __name__ == "__main__":
    unittest.main()
