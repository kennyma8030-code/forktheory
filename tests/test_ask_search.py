"""Ask mode's `search` tool (app/ask/search.py).

The first half fakes the database statements and the embedding call with a
small world of comments held in Python, so the arguments, the merging, the
filters, the grouping, the saved set, the deadline and the reply's size are
tested on every run. The second half runs the real statements and needs
TEST_DATABASE_URL (tests/pgtest.py); its vector tests need pgvector there.
"""

import json
import re
import threading
import time
import types
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from unittest import mock

import psycopg2

from fakes import ROOT  # noqa: F401  (puts the repo root on sys.path)
import apptest
import pgtest
from apptest import AppCase

import embedding
import subreddits
from app import queries
from app import search as site_search
from app.ask import search as S
from app.ask import tools
from app.db import PoolTimeout
from app.search import Term, Vocabulary

NOW = datetime.now(timezone.utc)
# The real check, before any test's world replaces it.
REAL_INDEX_READY = S.keyword_index_ready
REAL_EMBED_TEXTS = S.embed_texts


# --- a fake session and a fake world -----------------------------------------

class ResultSet:
    def __init__(self, name, columns, rows, about):
        self.name, self.columns, self.rows, self.about = name, columns, rows, about


class FakeCtx:
    """The contract's ctx: sub, deadline, sets, save_set. Truncates at
    5,000 rows as the loop does, so a tool that forgot to would be caught."""

    def __init__(self, sub=subreddits.HOME, seconds=30.0):
        self.sub = sub
        self.deadline = time.monotonic() + seconds
        self.sets = {}

    def save_set(self, columns, rows, about):
        name = f"s{len(self.sets) + 1}"
        self.sets[name] = ResultSet(name, list(columns), list(rows)[:5000], about)
        return name


def place(key, stance="pos", experience="firsthand", overall=1, value=None, price=None):
    return {"entity_key": key, "stance": stance, "experience": experience, "overall_level": overall,
            "value_level": value, "price_level": price}


def comment(cid, places=(), person=None, up=1, days=10, thread="t3_a", body=None, deleted_later=False):
    return {"comment_id": cid, "thread_id": thread, "person": person or f"u_{cid}", "upvotes": up,
            "created_utc": NOW - timedelta(days=days), "places": list(places),
            "deleted_later": deleted_later,
            "body": body if body is not None else f"text of {cid}"}


def vocab():
    cuisines = {"italian": Term("cuisine", "Italian", 2, frozenset({"lilia", "via carota"}))}
    areas = {"brooklyn": Term("area", "Brooklyn", 2, frozenset({"lilia", "lucali"}))}
    return Vocabulary(sub=subreddits.HOME, version=1,
                      terms={"cuisine": cuisines, "area": areas, "tag": {}, "dish": {}},
                      names={"katzs": "katzs", "lilia": "lilia"}, labels={"katzs": "Katz's", "lilia": "Lilia"},
                      boroughs=["Brooklyn"])


class World:
    """Comments, and what each query text finds among them. Every statement
    the tool runs is replaced by a lookup here."""

    def __init__(self, comments, meaning=None, keyword=None, thread=None, indexed=True, scope=100):
        self.comments = {c["comment_id"]: c for c in comments}
        self.meaning, self.keyword, self.thread = meaning or {}, keyword or {}, thread or {}
        self.indexed, self.scope = indexed, scope
        self.v6 = True
        self.calls = []
        self.embedded = []                 # the text lists embed_texts was called with
        self.windows = []                  # and the seconds it was given for each
        self.expanded = []                 # (filters, v6) expand was called with
        self.delay = {}
        self.hoods, self.ratings, self.titles = {}, {}, {}
        self.active = self.max_active = 0
        self._lock = threading.Lock()

    def _enter(self, text):
        with self._lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        time.sleep(self.delay.get(text, 0.01))
        with self._lock:
            self.active -= 1

    def _meaning(self, conn, sub, vec, k, f, exact, v6=True):
        text = vec[len("vec:"):]
        self.calls.append(("meaning", text, f, exact))
        self._enter(text)
        return self.meaning.get(text, [])[:k]

    def _keyword(self, conn, sub, text, k, f, exact, v6=True):
        self.calls.append(("keyword", text, f, exact))
        self._enter(text)
        return self.keyword.get(text, [])[:k]

    def _thread(self, conn, sub, vec, n, k, f, v6=True):
        text = vec[len("vec:"):]
        self.calls.append(("thread", text, f, None))
        self._enter(text)
        found, threads = self.thread.get(text, ([], []))
        return found[:k], threads[:n]

    def _embed(self, texts, budget=None, seconds=None):
        self.embedded.append(list(texts))
        self.windows.append(seconds)
        return {t: f"vec:{t}" for t in texts}

    def _expand(self, conn, sub, ids, f, v6=True):
        self.expanded.append((f, v6))
        rows = []
        for cid in ids:
            c = self.comments.get(cid)
            if c is None:
                continue
            base = {k: c[k] for k in ("comment_id", "thread_id", "person", "upvotes", "created_utc",
                                      "deleted_later")}
            for p in c["places"] or [None]:
                rows.append(dict(base, **(p or {"entity_key": None, "stance": None, "experience": None,
                                               "overall_level": None, "value_level": None,
                                               "price_level": None})))
        return rows

    def _known(self, conn, sub, keys):
        everywhere = {p["entity_key"] for c in self.comments.values() for p in c["places"]}
        return {k for k in keys if k in everywhere}

    def patch(self, case):
        @contextmanager
        def connection(wait=None):
            yield object()

        @contextmanager
        def transaction(conn):
            yield conn

        patches = [
            mock.patch.multiple(
                S, pooled=connection, transaction=transaction, _bounded=lambda conn, s: None,
                meaning_candidates=self._meaning, keyword_candidates=self._keyword,
                thread_candidates=self._thread, expand=self._expand, known_places=self._known,
                keyword_query_shape=lambda conn, text: "" if text == "the" else "'x'",
                scope_size=lambda conn, sub, keys: self.scope,
                keyword_index_ready=lambda conn: self.indexed,
                bodies=lambda conn, ids: {i: self.comments[i]["body"] for i in ids if i in self.comments},
                thread_titles=lambda conn, ids: {i: self.titles.get(i, f"title of {i}") for i in ids},
                place_info=lambda conn, sub, keys: {k: {"name": k.title(), "borough": None} for k in keys},
                neighbourhoods=lambda conn, sub, keys: {k: self.hoods[k] for k in keys if k in self.hoods},
                ratings=lambda conn, sub, keys: {k: self.ratings[k] for k in keys if k in self.ratings},
                embed_texts=self._embed),
            mock.patch.object(queries, "v6_ready", side_effect=lambda conn, fv: self.v6),
            mock.patch.object(site_search, "vocabulary", return_value=vocab()),
        ]
        for p in patches:
            case.addCleanup(p.stop)
            p.start()
        return self


def world():
    """Six comments about four places and one about none, by five people."""
    return World(
        [comment("t1_a", [place("lilia", "pos", overall=2, price=1, value=1)], person="ann", up=12, days=5),
         comment("t1_b", [place("lilia", "endorse", overall=None), place("lucali", "neg", overall=-2)],
                 person="bob", up=3, days=40),
         comment("t1_c", [place("lilia", "neg", overall=-1)], person="cat", up=1, days=400),
         comment("t1_d", [place("via carota", "pos", experience="secondhand", value=-1)], person="dan",
                 up=30, days=2),
         comment("t1_e", [], person="eve", up=2, days=1, body="happy birthday to the whole sub"),
         comment("t1_f", [place("lilia", "pos")], person="ann", up=5, days=8, thread="t3_b"),
         comment("t1_g", [place("katzs", "none", experience="none", overall=None)], person="gus", days=3)],
        meaning={"celebration": [("t1_a", 0.81), ("t1_b", 0.74), ("t1_c", 0.70), ("t1_f", 0.69)],
                 "birthday": [("t1_b", 0.77), ("t1_d", 0.72), ("t1_a", 0.60)]},
        keyword={"birthday": [("t1_e", 0.31), ("t1_a", 0.12)],
                 "pastrami": [("t1_g", 0.2)]},
        thread={"where to celebrate": ([("t1_d", 0.66), ("t1_g", 0.66)],
                                       [("t3_a", 0.66, "Where to celebrate a birthday?")])})


class Case(unittest.TestCase):
    def setUp(self):
        S.forget()
        self.w = world().patch(self)

    def run_tool(self, args, ctx=None):
        self.ctx = ctx or FakeCtx()
        out = S.run(self.ctx, args)
        json.dumps(out)                       # serialisable, always
        return out

    def rows_of(self, out):
        cols = out["preview"]["columns"]
        return [dict(zip(cols, r)) for r in out["preview"]["rows"]]

    def saved(self, out):
        rs = self.ctx.sets[out["set"]["name"]]
        names = [c for c, _ in rs.columns]
        return [dict(zip(names, r)) for r in rs.rows]


# --- arguments ---------------------------------------------------------------

class Arguments(Case):
    def bad(self, args, fragment, ctx=None):
        with self.assertRaises(ValueError) as e:
            S.run(ctx or FakeCtx(), args)
        self.assertIn(fragment, str(e.exception))

    def test_needs_a_query(self):
        self.bad({}, "at least one of queries")
        self.bad({"queries": ["  "]}, "at least one of queries")

    def test_refuses_what_it_does_not_know(self):
        self.bad({"queries": ["x"], "group": "restaurant"}, "Unknown parameter(s) group")
        self.bad([], "JSON object")
        self.bad({"queries": [1]}, "list of strings")
        self.bad({"queries": ["x" * 201]}, "at most 200")
        self.bad({"queries": [f"q{i}" for i in range(7)]}, "At most 6 queries")
        self.bad({"queries": ["x"], "per_query": 0}, "per_query must be between")
        self.bad({"queries": ["x"], "per_query": True}, "integer")
        self.bad({"queries": ["x"], "since": "last week"}, "date like")
        self.bad({"queries": ["x"], "months": 3, "since": "2025-01-01"}, "not both")
        self.bad({"queries": ["x"], "since": "2025-02-01", "until": "2025-01-01"}, "before until")
        self.bad({"queries": ["x"], "stances": ["happy"]}, "stances must be")
        self.bad({"queries": ["x"], "firsthand": "yes"}, "true or false")
        self.bad({"queries": ["x"], "group_by": "cuisine"}, "group_by must be one of")
        self.bad({"queries": ["x"], "sort": "people"}, "sort people needs a group_by")
        self.bad({"queries": ["x"], "sort": "rating", "group_by": "thread"}, "needs group_by restaurant")
        self.bad({"queries": ["x"], "fields": ["rating"]}, "fields rating needs group_by restaurant")
        self.bad({"queries": ["x"], "fields": "snippet"}, "fields must be a list")
        self.bad({"queries": ["x"], "max_chars": 50000}, "max_chars must be between")
        self.bad({"queries": ["x"], "within_set": "s9"}, "No saved set named 's9'")

    def test_within_set_needs_a_comment_id_column(self):
        ctx = FakeCtx()
        ctx.save_set([("entity_key", "text")], [("lilia",)], "places")
        self.bad({"queries": ["x"], "within_set": "s1"}, "no comment_id column", ctx)

    def test_unknown_places_say_what_to_use(self):
        self.bad({"queries": ["x"], "restaurants": ["nowhere grill"]}, "Use entity_key values")
        self.bad({"queries": ["x"], "cuisine": "itallian"}, "Close: Italian")
        self.bad({"queries": ["x"], "restaurants": []}, "list of 1 to 50")

    def test_a_single_string_is_one_query(self):
        out = self.run_tool({"queries": "celebration"})
        self.assertEqual([q["id"] for q in out["queries"]], ["m1"])
        self.assertEqual(out["matched"]["comments"], 4)

    def test_duplicate_wordings_run_once(self):
        out = self.run_tool({"queries": ["celebration", "  celebration "]})
        self.assertEqual(len(out["queries"]), 1)

    def test_the_tool_documents_every_parameter_it_takes(self):
        self.assertEqual(S.TOOL["name"], "search")
        props = S.TOOL["input_schema"]["properties"]
        for name, spec in props.items():
            self.assertTrue(spec.get("description"), name)
        self.assertLess(len(json.dumps(S.TOOL)), 12000)


# --- merging -----------------------------------------------------------------

class Merging(Case):
    def test_queries_merge_into_one_row_per_comment_and_place(self):
        out = self.run_tool({"queries": ["celebration", "birthday"], "keywords": ["birthday"]})
        rows = self.saved(out)
        # t1_b names two places: two rows. t1_e names none: one row, key null.
        self.assertEqual(sorted((r["comment_id"], r["entity_key"]) for r in rows if r["comment_id"] in
                                ("t1_b", "t1_e")),
                         [("t1_b", "lilia"), ("t1_b", "lucali"), ("t1_e", None)])
        a = [r for r in rows if r["comment_id"] == "t1_a"][0]
        # Best similarity across the meaning queries, the keyword rank apart.
        self.assertEqual((a["similarity"], a["keyword_rank"], a["matched"]), (0.81, 0.12, ["m1", "m2", "k1"]))
        e = [r for r in rows if r["comment_id"] == "t1_e"][0]
        self.assertEqual((e["similarity"], e["keyword_rank"], e["matched"]), (None, 0.31, ["k1"]))
        self.assertEqual(out["matched"], {"comments": 6, "people": 5, "places": 3})

    def test_per_query_counts_say_which_wordings_worked(self):
        out = self.run_tool({"queries": ["celebration", "nothing like it"], "keywords": ["birthday"],
                             "per_query": 3})
        q = {x["id"]: x for x in out["queries"]}
        self.assertEqual((q["m1"]["comments"], q["m1"]["status"], q["m1"].get("capped")), (3, "capped", True))
        self.assertEqual((q["m2"]["comments"], q["m2"]["status"]), (0, "ok"))
        self.assertEqual(q["k1"]["comments"], 2)

    def test_thread_queries_bring_the_places_named_in_the_threads(self):
        out = self.run_tool({"thread_queries": ["where to celebrate"]})
        t1 = out["queries"][0]
        self.assertEqual(t1["threads"], [["t3_a", 0.66, "Where to celebrate a birthday?"]])
        rows = self.saved(out)
        self.assertEqual({r["comment_id"] for r in rows}, {"t1_d", "t1_g"})
        self.assertEqual({r["thread_similarity"] for r in rows}, {0.66})


# --- filters -----------------------------------------------------------------

class Filtering(Case):
    def ids(self, out):
        return sorted({r["comment_id"] for r in self.saved(out)})

    def test_upvotes_and_dates(self):
        args = {"queries": ["celebration", "birthday"], "keywords": ["birthday"]}
        self.assertEqual(self.ids(self.run_tool(dict(args, min_upvotes=5))), ["t1_a", "t1_d", "t1_f"])
        self.assertEqual(self.ids(self.run_tool(dict(args, months=1))), ["t1_a", "t1_d", "t1_e", "t1_f"])
        until = (NOW - timedelta(days=30)).date().isoformat()
        self.assertEqual(self.ids(self.run_tool(dict(args, until=until))), ["t1_b", "t1_c"])
        # The filters reach the statements, so a query's cap counts only rows that can survive.
        f = self.w.calls[-1][2]
        self.assertIsNotNone(f.until)

    def test_place_filters_keep_rows_about_those_places(self):
        out = self.run_tool({"queries": ["celebration", "birthday"], "keywords": ["birthday"],
                             "restaurants": ["lilia", "Katz's"]})
        rows = self.saved(out)
        self.assertEqual({r["entity_key"] for r in rows}, {"lilia"})      # lucali's row and t1_e gone
        self.assertEqual(self.w.calls[0][2].keys, frozenset({"lilia", "katzs"}))
        self.assertIn("restaurants=['katzs', 'lilia']", out["filters"])

    def test_cuisine_and_area_intersect(self):
        out = self.run_tool({"queries": ["celebration", "birthday"], "cuisine": "italian", "area": "brooklyn"})
        self.assertEqual({r["entity_key"] for r in self.saved(out)}, {"lilia"})
        out = self.run_tool({"queries": ["birthday"], "cuisine": "Italian", "restaurants": ["katzs"]})
        self.assertEqual(out["matched"]["comments"], 0)
        self.assertIn("No place satisfies all the place filters", " ".join(out["notes"]))

    def test_stances_and_firsthand(self):
        args = {"queries": ["celebration", "birthday"]}
        out = self.run_tool(dict(args, stances=["neg"]))
        self.assertEqual(sorted((r["comment_id"], r["entity_key"]) for r in self.saved(out)),
                         [("t1_b", "lucali"), ("t1_c", "lilia")])
        out = self.run_tool(dict(args, stances=["pos", "endorse"], firsthand=True))
        self.assertEqual(sorted((r["comment_id"], r["entity_key"]) for r in self.saved(out)),
                         [("t1_a", "lilia"), ("t1_b", "lilia"), ("t1_f", "lilia")])

    def test_within_set(self):
        ctx = FakeCtx()
        ctx.save_set([("comment_id", "text"), ("n", "int4")], [("t1_a", 1), ("t1_d", 2)], "earlier")
        out = self.run_tool({"queries": ["birthday"], "within_set": "s1"}, ctx)
        self.assertEqual(self.ids(out), ["t1_a", "t1_d"])
        # A saved set is searched exactly, every comment in it compared.
        self.assertEqual(self.w.calls[0][3], True)
        self.assertEqual(self.w.calls[0][2].set_ids, ["t1_a", "t1_d"])
        self.assertEqual(out["set"]["name"], "s2")

    def test_a_short_place_list_is_searched_exactly_a_long_one_through_the_index(self):
        self.run_tool({"queries": ["birthday"], "restaurants": ["lilia"]})
        self.assertTrue(self.w.calls[-1][3])
        self.w.scope = S.EXACT_SCOPE + 1
        self.run_tool({"queries": ["birthday"], "restaurants": ["lilia"]})
        self.assertFalse(self.w.calls[-1][3])

    def test_a_narrow_filter_through_the_index_says_it_may_be_partial(self):
        out = self.run_tool({"queries": ["birthday"], "min_upvotes": 1})
        self.assertEqual(out["queries"][0]["status"], "partial")


# --- grouping and sorting ----------------------------------------------------

class Grouping(Case):
    ARGS = {"queries": ["celebration", "birthday"], "keywords": ["birthday"]}

    def test_plain_comments_by_closeness(self):
        out = self.run_tool(dict(self.ARGS))
        rows = self.rows_of(out)
        # Meaning similarity first, then keyword-only hits by rank.
        self.assertEqual([r["comment_id"] for r in rows], ["t1_a", "t1_b", "t1_d", "t1_c", "t1_f", "t1_e"])
        self.assertEqual(rows[1]["places"], [["lilia", "endorse"], ["lucali", "neg"]])
        self.assertEqual(rows[-1]["places"], [])
        self.assertEqual(out["preview"]["sort"], "closeness")

    def test_plain_sorts(self):
        ids = lambda out: [r["comment_id"] for r in self.rows_of(out)]  # noqa: E731
        self.assertEqual(ids(self.run_tool(dict(self.ARGS, sort="upvotes")))[:2], ["t1_d", "t1_a"])
        self.assertEqual(ids(self.run_tool(dict(self.ARGS, sort="recency")))[:2], ["t1_e", "t1_d"])
        self.assertEqual(ids(self.run_tool(dict(self.ARGS, sort="matches")))[0], "t1_a")

    def test_restaurants_count_people_not_comments_and_leave_knocks_out(self):
        out = self.run_tool(dict(self.ARGS, group_by="restaurant"))
        rows = {r["entity_key"]: r for r in self.rows_of(out)}
        # lilia: ann twice (a, f) and bob's endorse; cat's knock is not counted.
        self.assertEqual((rows["lilia"]["people"], rows["lilia"]["comments"], rows["lilia"]["knocks"]),
                         (2, 3, 1))
        self.assertEqual(rows["lilia"]["ids"], ["t1_a", "t1_b", "t1_f"])
        # lucali was only knocked: no row, and the note says why.
        self.assertNotIn("lucali", rows)
        self.assertIn("only knocked", " ".join(out["notes"]))
        self.assertEqual(self.rows_of(out)[0]["entity_key"], "lilia")
        self.assertIn("knocks", out["preview"]["counts"])

    def test_asking_for_stances_counts_exactly_those(self):
        out = self.run_tool(dict(self.ARGS, group_by="restaurant", stances=["neg"]))
        rows = {r["entity_key"]: r for r in self.rows_of(out)}
        self.assertEqual({k: r["people"] for k, r in rows.items()}, {"lilia": 1, "lucali": 1})
        self.assertNotIn("knocks", out["preview"]["columns"])

    def test_min_people_and_rating(self):
        self.w.ratings = {"via carota": {"overall": {"pct_pos": 0.9, "lb": 0.8, "pos": 9, "neg": 1,
                                                     "rankable": True, "badge": "hidden_gem"}},
                          "lilia": {"overall": {"pct_pos": 0.7, "lb": 0.6, "pos": 7, "neg": 3,
                                                "rankable": True, "badge": None}}}
        out = self.run_tool(dict(self.ARGS, group_by="restaurant", sort="rating", fields=["rating"]))
        rows = self.rows_of(out)
        self.assertEqual([r["entity_key"] for r in rows], ["via carota", "lilia"])
        self.assertEqual(rows[0]["rating"]["badge"], "Hidden gem")       # as the site words it
        out = self.run_tool(dict(self.ARGS, group_by="restaurant", min_people=2))
        self.assertEqual([r["entity_key"] for r in self.rows_of(out)], ["lilia"])
        self.assertIn("fewer than 2 counted people", " ".join(out["notes"]))

    def test_levels_are_means_with_counts(self):
        out = self.run_tool(dict(self.ARGS, group_by="restaurant", fields=["levels"]))
        rows = {r["entity_key"]: r for r in self.rows_of(out)}
        self.assertEqual((rows["lilia"]["price"], rows["via carota"]["value"]), ([1.0, 1], [-1.0, 1]))
        out = self.run_tool(dict(self.ARGS, fields=["levels"]))
        self.assertEqual(self.rows_of(out)[0]["levels"], [["lilia", 1, 1]])

    def test_neighbourhoods(self):
        self.w.hoods = {"lilia": "Williamsburg", "via carota": "West Village", "lucali": "Carroll Gardens"}
        out = self.run_tool(dict(self.ARGS, group_by="neighbourhood"))
        rows = {r["neighbourhood"]: r for r in self.rows_of(out)}
        self.assertEqual(set(rows), {"Williamsburg", "West Village"})
        self.assertEqual((rows["Williamsburg"]["people"], rows["Williamsburg"]["top_places"]), (2, ["lilia"]))

    def test_threads(self):
        out = self.run_tool(dict(self.ARGS, group_by="thread"))
        rows = {r["thread_id"]: r for r in self.rows_of(out)}
        self.assertEqual(rows["t3_a"]["title"], "title of t3_a")
        # A thread counts everyone in it, knocks too.
        self.assertEqual((rows["t3_a"]["people"], rows["t3_b"]["people"]), (5, 1))

    def test_offset_and_limit_page_the_preview(self):
        out = self.run_tool(dict(self.ARGS, limit=2, offset=1))
        self.assertEqual([r["comment_id"] for r in self.rows_of(out)], ["t1_b", "t1_d"])
        self.assertEqual(out["preview"]["total"], 6)

    def test_ids_only(self):
        out = self.run_tool(dict(self.ARGS, fields=[]))
        self.assertNotIn("snippet", out["preview"]["columns"])


# --- the saved set -----------------------------------------------------------

class SavedSet(Case):
    def test_columns_and_rows(self):
        out = self.run_tool({"queries": ["celebration"], "keywords": ["birthday"]})
        rs = self.ctx.sets[out["set"]["name"]]
        self.assertEqual(rs.columns[0], ("comment_id", "text"))
        self.assertEqual(out["set"]["columns"][0], "comment_id text")
        allowed = {"text", "int4", "int8", "float8", "bool", "timestamptz", "text[]"}
        self.assertTrue({t for _, t in rs.columns} <= allowed)
        self.assertEqual(out["set"]["rows"], len(rs.rows))
        self.assertIn("m1 celebration", rs.about)
        a = [r for r in self.saved(out) if r["comment_id"] == "t1_a"][0]
        self.assertEqual((a["person"], a["upvotes"], a["stance"], a["price_level"]), ("ann", 12, "pos", 1))
        self.assertIsInstance(a["created_utc"], datetime)

    def test_saved_even_when_nothing_matched(self):
        out = self.run_tool({"queries": ["nothing like it"]})
        self.assertEqual((out["set"]["name"], out["set"]["rows"]), ("s1", 0))
        self.assertIn("Nothing matched.", out["notes"])

    def test_truncation_keeps_whole_comments_and_says_so(self):
        n = 2600
        comments = [comment(f"t1_x{i}", [place("lilia"), place("lucali")]) for i in range(n)]
        w = World(comments, meaning={"lots": [(f"t1_x{i}", 1 - i / 10000) for i in range(n)]}).patch(self)
        with mock.patch.object(S, "PER_QUERY_MAX", n):
            out = self.run_tool({"queries": ["lots"], "per_query": n})
        self.assertIsNotNone(w)
        self.assertEqual((out["set"]["rows"], out["set"]["truncated"]), (5000, True))
        self.assertEqual(out["matched"]["comments"], n)            # counts are over everything
        kept = {r["comment_id"] for r in self.saved(out)}
        self.assertEqual(len(kept), 2500)                          # whole comments, the closest
        self.assertIn("t1_x0", kept)
        self.assertNotIn("t1_x2599", kept)
        self.assertIn("The set holds 5000 of the 5200 matched rows", " ".join(out["notes"]))
        self.assertEqual(out["queries"][0]["in_set"], 2500)


# --- cities, the index, failures and time ------------------------------------

class Degrading(Case):
    def test_a_city_without_embeddings_runs_keywords_only(self):
        out = self.run_tool({"queries": ["birthday"], "thread_queries": ["where to celebrate"],
                             "keywords": ["birthday"]}, FakeCtx(sub="FoodToronto"))
        q = {x["id"]: x for x in out["queries"]}
        self.assertEqual((q["m1"]["status"], q["t1"]["status"], q["k1"]["status"]),
                         ("unavailable", "unavailable", "ok"))
        self.assertIn("r/FoodNYC only", q["m1"]["why"])
        self.assertIn("only the keyword queries ran", " ".join(out["notes"]))
        self.assertEqual([c[0] for c in self.w.calls], ["keyword"])
        self.assertEqual(self.w.embedded, [])

    def test_without_the_index_keywords_run_only_in_a_scope(self):
        self.w.indexed = False
        out = self.run_tool({"keywords": ["birthday"]})
        self.assertEqual(out["queries"][0]["status"], "unavailable")
        self.assertIn("comments_body_fts_idx", out["queries"][0]["why"])
        self.assertIn("not available yet", " ".join(out["notes"]))
        self.assertEqual(self.w.calls, [])
        out = self.run_tool({"keywords": ["birthday"], "restaurants": ["lilia"]})
        self.assertEqual(out["queries"][0]["status"], "ok")
        self.assertTrue(self.w.calls[-1][3])                   # exact: the scope, not the index

    def test_stop_words_are_skipped_with_a_reason(self):
        out = self.run_tool({"keywords": ["the", "birthday"]})
        self.assertEqual((out["queries"][0]["status"], out["queries"][0]["why"]), ("skipped", "only stop words"))
        self.assertEqual(out["queries"][1]["status"], "ok")

    def test_a_spent_embedding_budget_fails_only_the_meaning_queries(self):
        """The question's own cap on a runaway, not the provider: the call
        goes on with what needs no embedding."""
        def embed(texts, budget=None, seconds=None):
            return {t: S.EmbedFailed("this question's embedding budget is used up") for t in texts}
        with mock.patch.object(S, "embed_texts", side_effect=embed):
            out = self.run_tool({"queries": ["birthday", "celebration"], "keywords": ["birthday"]})
        q = {x["id"]: x for x in out["queries"]}
        self.assertEqual((q["m1"]["status"], q["m2"]["status"], q["k1"]["status"]), ("failed", "failed", "ok"))
        self.assertIn("budget", q["m1"]["why"])
        self.assertEqual(out["matched"]["comments"], 2)


class ProviderDown(Case):
    """Meaning or thread queries whose embedding cannot be had end the call
    with SearchUnavailable, which ends the question (loop.SEARCH_DOWN)."""

    def down(self, why="the embedding provider failed 3 attempts: http 503", timed_out=False):
        def embed(texts, budget=None, seconds=None):
            self.w.embedded.append(list(texts))
            raise S.EmbedDown(why, timed_out=timed_out)
        return mock.patch.object(S, "embed_texts", side_effect=embed)

    def test_a_provider_failure_ends_the_call(self):
        with self.down(), mock.patch.object(S.log, "warning"):
            with self.assertRaises(tools.SearchUnavailable) as e:
                self.run_tool({"queries": ["celebration"], "thread_queries": ["where to celebrate"],
                               "keywords": ["birthday"]})
        self.assertIn("http 503", str(e.exception))
        self.assertEqual(self.ctx.sets, {})                   # nothing saved for a call that ended
        self.assertNotIn("meaning", [c[0] for c in self.w.calls])

    def test_it_does_not_wait_for_the_keyword_queries(self):
        """Not even when slow keyword queries hold every worker, so the
        meaning query has not started to find out."""
        self.w.delay = {"birthday": 3.0, "pastrami": 3.0}
        started = time.monotonic()
        with self.down(), mock.patch.object(S.log, "warning"), self.assertRaises(tools.SearchUnavailable):
            self.run_tool({"queries": ["celebration"], "keywords": ["birthday", "pastrami"]})
        self.assertLess(time.monotonic() - started, 1.5)

    def test_a_timeout_over_the_whole_window_ends_the_call(self):
        with self.down("the embedding provider did not answer within 10.0 s", timed_out=True),                 mock.patch.object(S.log, "warning"), self.assertRaises(tools.SearchUnavailable):
            self.run_tool({"queries": ["celebration"]})

    def test_a_timeout_in_a_window_the_call_cut_short_is_only_a_timeout(self):
        """With less than EMBED_SECONDS left in the call, running out of time
        is the call's, so the rest of the call goes on as on any timeout."""
        with self.down("the embedding provider did not answer within 3.0 s", timed_out=True):
            out = self.run_tool({"queries": ["celebration"], "keywords": ["birthday"]},
                                FakeCtx(seconds=S.FINISH_RESERVE + S.MIN_START + 3.0))
        q = {x["id"]: x for x in out["queries"]}
        self.assertEqual((q["m1"]["status"], q["k1"]["status"]), ("timeout", "ok"))
        self.assertIn(S.TIME_NOTE, out["notes"])

    def test_an_error_in_a_short_window_still_ends_the_call(self):
        with self.down(timed_out=False), mock.patch.object(S.log, "warning"),                 self.assertRaises(tools.SearchUnavailable):
            self.run_tool({"queries": ["celebration"]}, FakeCtx(seconds=S.FINISH_RESERVE + S.MIN_START + 3.0))

    def test_keyword_only_calls_never_embed_and_are_unaffected(self):
        with self.down():
            out = self.run_tool({"keywords": ["birthday", "pastrami"]})
        self.assertEqual([q["status"] for q in out["queries"]], ["ok", "ok"])
        self.assertEqual(self.w.embedded, [])

    def test_another_city_is_keyword_only_as_designed_whatever_the_provider(self):
        with self.down():
            out = self.run_tool({"queries": ["birthday"], "keywords": ["birthday"]}, FakeCtx(sub="FoodToronto"))
        q = {x["id"]: x for x in out["queries"]}
        self.assertEqual((q["m1"]["status"], q["k1"]["status"]), ("unavailable", "ok"))
        self.assertEqual(self.w.embedded, [])

    def test_the_embedding_gets_its_whole_window_in_a_call_of_the_default_length(self):
        """A round's calls have ASK_TOOL_SECONDS (20 by default); a search's
        embedding must get its full EMBED_SECONDS within that, with time
        left after it to run the vector scans and finish."""
        from app.ask import loop
        tool_seconds = loop.Settings().tool_seconds
        self.assertGreaterEqual(tool_seconds - S.FINISH_RESERVE - S.MIN_START - S.EMBED_SECONDS, 5.0)
        self.run_tool({"queries": ["celebration"]}, FakeCtx(seconds=tool_seconds))
        self.assertEqual(self.w.windows, [S.EMBED_SECONDS])
        self.run_tool({"queries": ["birthday"]}, FakeCtx(seconds=6.0))
        self.assertLess(self.w.windows[-1], 6.0 - S.FINISH_RESERVE - S.MIN_START + 0.01)

    def test_a_statement_timeout_marks_its_query(self):
        def slow(*a):
            raise psycopg2.errors.QueryCanceled("canceling statement due to statement timeout")
        with mock.patch.object(S, "keyword_candidates", side_effect=slow):
            out = self.run_tool({"keywords": ["birthday"], "queries": ["celebration"]})
        q = {x["id"]: x for x in out["queries"]}
        self.assertEqual((q["k1"]["status"], q["m1"]["status"]), ("timeout", "ok"))

    def test_no_vectors_here_is_unavailable_not_a_crash(self):
        with mock.patch.object(S, "meaning_candidates",
                               side_effect=psycopg2.errors.UndefinedTable("comment_embeddings")):
            out = self.run_tool({"queries": ["celebration"], "keywords": ["birthday"]})
        self.assertEqual(out["queries"][0]["status"], "unavailable")
        self.assertEqual(out["queries"][1]["status"], "ok")

    def test_a_statement_the_database_refuses_is_logged_and_fails_its_query(self):
        with mock.patch.object(S, "meaning_candidates", side_effect=psycopg2.errors.SyntaxError("x")),                 self.assertLogs("uvicorn.error", "ERROR"):
            out = self.run_tool({"queries": ["celebration"], "keywords": ["birthday"]})
        q = {x["id"]: x for x in out["queries"]}
        self.assertEqual((q["m1"]["status"], q["k1"]["status"]), ("failed", "ok"))

    def test_a_bug_in_python_is_not_swallowed(self):
        with mock.patch.object(S, "meaning_candidates", side_effect=KeyError("x")):
            with self.assertRaises(KeyError):
                self.run_tool({"queries": ["celebration"]})

    def test_out_of_time_before_starting(self):
        out = self.run_tool({"queries": ["celebration"], "keywords": ["birthday"]}, FakeCtx(seconds=0.5))
        self.assertEqual({q["status"] for q in out["queries"]}, {"skipped"})
        self.assertEqual((self.w.calls, self.w.embedded), ([], []))
        self.assertIn("did not finish in the time", " ".join(out["notes"]))
        self.assertEqual(out["set"]["rows"], 0)

    def test_a_slow_query_is_given_up_on_at_the_deadline(self):
        self.w.delay = {"celebration": 3.0}
        started = time.monotonic()
        out = self.run_tool({"queries": ["celebration", "birthday"]}, FakeCtx(seconds=S.FINISH_RESERVE + 1.0))
        self.assertLess(time.monotonic() - started, 2.5)
        q = {x["id"]: x for x in out["queries"]}
        self.assertEqual((q["m1"]["status"], q["m2"]["status"]), ("timeout", "ok"))
        self.assertEqual({r["comment_id"] for r in self.saved(out)}, {"t1_a", "t1_b", "t1_d"})

    def test_queries_run_concurrently_but_no_more_than_the_cap(self):
        self.w.delay = {t: 0.2 for t in ("a", "b", "c", "d", "e", "f")}
        started = time.monotonic()
        self.run_tool({"queries": ["a", "b", "c", "d", "e", "f"]})
        self.assertEqual(self.w.max_active, S.CONCURRENCY)
        self.assertLess(time.monotonic() - started, 6 * 0.2)


class ReplySize(Case):
    def test_the_reply_fits_and_says_what_it_cut(self):
        n = 120
        long = "word " * 200
        comments = [comment(f"t1_y{i}", [place(f"p{i}")], body=long) for i in range(n)]
        World(comments, meaning={"many": [(f"t1_y{i}", 0.9 - i / 1000) for i in range(n)]}).patch(self)
        out = self.run_tool({"queries": ["many"], "limit": 100, "snippet_chars": 600})
        size = len(json.dumps(out, ensure_ascii=False))
        self.assertLessEqual(size, S.DEFAULT_MAX_CHARS)
        self.assertLess(len(out["preview"]["rows"]), 100)
        self.assertIn("Preview cut to", " ".join(out["notes"]))
        bigger = self.run_tool({"queries": ["many"], "limit": 100, "snippet_chars": 600, "max_chars": 30000})
        self.assertGreater(len(bigger["preview"]["rows"]), len(out["preview"]["rows"]))
        self.assertLessEqual(len(json.dumps(bigger, ensure_ascii=False)), 30000)

    def test_the_default_call_is_compact(self):
        out = self.run_tool({"queries": ["celebration", "birthday"], "keywords": ["birthday"],
                             "group_by": "restaurant"})
        self.assertLess(len(json.dumps(out)), S.DEFAULT_MAX_CHARS)


class Snippets(unittest.TestCase):
    def test_centred_on_a_keyword(self):
        body = "a " * 100 + "the birthday cake was great " + "b " * 100
        s = S.snippet(body, ["birthday"], 60)
        self.assertIn("birthday", s)
        self.assertTrue(s.startswith("…") and s.endswith("…"))
        self.assertEqual(S.snippet("short", ["x"], 60), "short")
        self.assertTrue(S.snippet("x " * 100, [], 40).startswith("x x"))

    def test_keyword_words_leave_out_operators_and_exclusions(self):
        plan = S.parse_args(FakeCtx(), {"keywords": ['"cash only" or cheap -pricey']})
        self.assertEqual(plan.words, ["cash", "only", "cheap"])


# --- what review asked for ---------------------------------------------------

class FairTruncation(Case):
    def test_a_cut_takes_each_query_in_turn_and_says_how_many_of_each_made_it(self):
        # 3,000 meaning hits of two rows each, all closer than anything a
        # keyword finds, and 500 keyword-only hits of one row. Cut by
        # closeness the keyword hits would all be lost.
        comments = ([comment(f"t1_m{i}", [place("lilia"), place("lucali")]) for i in range(3000)]
                    + [comment(f"t1_k{i}") for i in range(500)])
        World(comments, meaning={"m": [(f"t1_m{i}", 0.9 - i / 1e5) for i in range(3000)]},
              keyword={"k": [(f"t1_k{i}", 1 - i / 1e4) for i in range(500)]}).patch(self)
        with mock.patch.object(S, "PER_QUERY_MAX", 3000):
            out = self.run_tool({"queries": ["m"], "keywords": ["k"], "per_query": 3000})
        q = {x["id"]: x for x in out["queries"]}
        self.assertTrue(out["set"]["truncated"])
        self.assertEqual((q["m1"]["comments"], q["k1"]["comments"]), (3000, 500))
        # Alternating: every keyword hit (one row each) and 2,250 meaning hits (two rows each).
        self.assertEqual((q["m1"]["in_set"], q["k1"]["in_set"]), (2250, 500))
        self.assertEqual(out["set"]["rows"], 5000)
        kept = {r["comment_id"] for r in self.saved(out)}
        self.assertIn("t1_m2249", kept)
        self.assertNotIn("t1_m2250", kept)

    def test_in_set_appears_only_when_the_set_was_cut(self):
        out = self.run_tool({"queries": ["celebration"]})
        self.assertNotIn("in_set", out["queries"][0])


class Preflight(Case):
    def test_a_busy_database_before_the_queries_is_a_retry_message(self):
        for name, error in (("known_places", PoolTimeout("no connection")),
                            ("scope_size", psycopg2.errors.QueryCanceled("statement timeout")),
                            ("keyword_index_ready", psycopg2.OperationalError("server closed"))):
            with self.subTest(name), mock.patch.object(S, name, side_effect=error):
                with self.assertRaises(ValueError) as e:
                    S.run(FakeCtx(), {"keywords": ["birthday"], "restaurants": ["lilia"]})
                self.assertIn("try again", str(e.exception))

    def test_the_preflight_statements_are_bounded_by_the_deadline(self):
        seen = []
        with mock.patch.object(S, "_bounded", side_effect=lambda conn, s: seen.append(s)):
            S.run(FakeCtx(seconds=5), {"keywords": ["birthday"], "restaurants": ["lilia"]})
        # The first statement of the call is capped at what the call has left.
        self.assertLess(seen[0], 5 - S.FINISH_RESERVE + 0.01)

    def test_a_vocabulary_still_building_fails_the_call_at_the_deadline(self):
        def slow(sub):
            time.sleep(3)
            return vocab()
        started = time.monotonic()
        with mock.patch.object(site_search, "vocabulary", side_effect=slow):
            with self.assertRaises(ValueError) as e:
                S.run(FakeCtx(seconds=S.FINISH_RESERVE + 0.5), {"queries": ["x"], "cuisine": "Italian"})
        self.assertLess(time.monotonic() - started, 2)
        self.assertIn("still being built", str(e.exception))


class VectorErrors(Case):
    def test_a_missing_table_on_a_keyword_query_is_a_logged_failure_not_no_embeddings(self):
        err = psycopg2.errors.UndefinedTable('relation "mention_weights" does not exist')
        with mock.patch.object(S, "keyword_candidates", side_effect=err), \
                self.assertLogs("uvicorn.error", "ERROR"):
            out = self.run_tool({"keywords": ["birthday"]})
        self.assertEqual(out["queries"][0]["status"], "failed")
        self.assertNotIn("embeddings", out["queries"][0]["why"])

    def test_only_an_error_naming_the_vectors_is_no_embeddings(self):
        for message, status in (('relation "comment_embeddings" does not exist', "unavailable"),
                                ('relation "mention_weights" does not exist', "failed")):
            with self.subTest(message), \
                    mock.patch.object(S, "meaning_candidates",
                                      side_effect=psycopg2.errors.UndefinedTable(message)), \
                    self.assertLogs("uvicorn.error"):
                out = self.run_tool({"queries": ["celebration"]})
            self.assertEqual(out["queries"][0]["status"], status)


class Statements(unittest.TestCase):
    """The SQL each path sends, captured rather than run."""

    def capture(self, fn, *args):
        sent = []

        def fetch_all(conn, sql, params=()):
            sent.append(sql)
            return []

        class Cur:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def execute(self, sql, params=None):
                sent.append(sql)

        conn = mock.Mock()
        conn.cursor.return_value = Cur()
        with mock.patch.object(S, "fetch_all", side_effect=fetch_all), \
                mock.patch.object(S, "fetch_value", side_effect=lambda conn, sql, *a, **k: sent.append(sql)):
            fn(conn, *args)
        return "\n".join(sent)

    def test_every_path_leaves_out_comments_whose_text_is_gone(self):
        f = S.Filters()
        for name, sql in (
                ("meaning", self.capture(S.meaning_candidates, "FoodNYC", "[0]", 5, f, False)),
                ("meaning exact", self.capture(S.meaning_candidates, "FoodNYC", "[0]", 5,
                                               S.Filters(set_ids=["t1_a"]), True)),
                ("keyword", self.capture(S.keyword_candidates, "FoodNYC", "x", 5, f, False)),
                ("expand", self.capture(S.expand, "FoodNYC", ["t1_a"], f))):
            with self.subTest(name):
                self.assertIn(f"c.body not in {S.GONE}", sql)
                # Postgres refuses a bare constant in ORDER BY (it read one as a
                # column position); unfiltered, expand must not sort on one.
                self.assertNotIn("(true) desc", sql)
        # The thread path stops after its first statement when no thread is near.
        threads = mock.Mock(side_effect=[[{"thread_id": "t3_a", "title": "x", "sim": 0.5}], []])
        sent = []
        with mock.patch.object(S, "fetch_all", side_effect=lambda c, sql, p=(): sent.append(sql) or threads()):
            conn = mock.MagicMock()
            S.thread_candidates(conn, "FoodNYC", "[0]", 1, 5, f)
        self.assertIn(f"c.body not in {S.GONE}", sent[-1])

    def test_expand_chooses_the_mention_that_passes_the_filters(self):
        sql = self.capture(S.expand, "FoodNYC", ["t1_a"], S.Filters(firsthand=True, stances=("neg",)))
        order = sql.split("order by w.entity_key,")[1]
        # The same conditions the candidate lookup admits a comment by, first.
        passes = " and ".join(S._mention_passes(S.Filters(firsthand=True, stances=("neg",)), {}, True))
        self.assertTrue(order.strip().startswith(f"({passes}) desc"))
        lookup = S._place_lookup(S.Filters(firsthand=True, stances=("neg",)), {}, True)[0]
        self.assertIn(passes, lookup)

    def test_without_the_v6_columns_no_statement_reads_them(self):
        f = S.Filters()
        sql = self.capture(S.expand, "FoodNYC", ["t1_a"], f, False)
        for column in ("m.opinion", "m.avoid", "m.experience", "m.overall_level", "m.price_level"):
            self.assertNotIn(column, sql)
        self.assertIn("w.is_negated", S.stance_sql(False))

    def test_the_knock_is_the_site_search_knock(self):
        self.assertIn(queries.SEARCH_KNOCK, S.stance_sql(True))


class NoExtraction(Case):
    def setUp(self):
        super().setUp()
        self.w.v6 = False

    def test_filters_that_need_it_are_refused(self):
        for args in ({"stances": ["neg"]}, {"firsthand": True}):
            with self.subTest(args), self.assertRaises(ValueError) as e:
                S.run(FakeCtx(), dict(args, queries=["celebration"]))
            self.assertIn("v6 extraction", str(e.exception))

    def test_the_rest_runs_and_says_what_is_unknown(self):
        out = self.run_tool({"queries": ["celebration"], "fields": ["snippet", "levels"]})
        self.assertIn("no v6 extraction", " ".join(out["notes"]))
        self.assertNotIn("levels", out["preview"]["columns"])
        self.assertEqual(self.w.expanded[-1][1], False)


class Fitting(Case):
    def test_a_fixed_part_too_large_is_shortened_and_if_need_be_said(self):
        long = [("x" * 190) + str(i) for i in range(6)]
        out = self.run_tool({"queries": long, "keywords": long, "thread_queries": long[:3],
                             "max_chars": 1000}, FakeCtx(sub="FoodToronto"))
        size = len(json.dumps(out, ensure_ascii=False, default=str))
        self.assertNotIn("q", out["queries"][0])          # the texts went; their labels stayed
        self.assertEqual(out["queries"][0]["id"], "m1")
        self.assertTrue(size <= 1000 or "over max_chars" in out["notes"][-1], size)

    def test_shortening_stops_as_soon_as_it_fits(self):
        out = self.run_tool({"queries": ["celebration"], "max_chars": 4000})
        self.assertEqual(out["queries"][0]["q"], "celebration")


class IndexCheck(Case):
    def test_a_keyword_timeout_rechecks_the_index_at_once(self):
        ready = mock.Mock(side_effect=[True, False])
        with mock.patch.object(S, "keyword_index_ready", ready), \
                mock.patch.object(S, "keyword_candidates",
                                  side_effect=psycopg2.errors.QueryCanceled("statement timeout")):
            out = self.run_tool({"keywords": ["birthday"]})
        self.assertEqual(ready.call_count, 2)
        self.assertEqual(out["queries"][0]["status"], "unavailable")
        self.assertIn("not there", out["queries"][0]["why"])

    def test_the_answer_is_kept_briefly_and_dropped_on_demand(self):
        self.assertLessEqual(S.INDEX_TTL, 60)
        asked = []
        S.forget()
        with mock.patch.object(S, "fetch_value", side_effect=lambda *a, **k: asked.append(1) or True):
            self.assertTrue(REAL_INDEX_READY(object()))
            self.assertTrue(REAL_INDEX_READY(object()))
            self.assertEqual(len(asked), 1)
            S._INDEX.discard(S.KEYWORD_INDEX)
            REAL_INDEX_READY(object())
            self.assertEqual(len(asked), 2)


class Embedding(Case):
    def test_distinct_texts_are_embedded_once_for_the_whole_call(self):
        self.run_tool({"queries": ["celebration", "birthday"], "thread_queries": ["celebration"],
                       "keywords": ["birthday"]})
        self.assertEqual(self.w.embedded, [["celebration", "birthday"]])

    def test_one_request_for_the_texts_not_kept(self):
        import fakes
        S.forget()
        with mock.patch.object(embedding, "api_key", return_value="sk-test"), \
                fakes.FakeOpenRouter() as api:
            first = REAL_EMBED_TEXTS(["a b", "c d"])
            again = REAL_EMBED_TEXTS(["a b", "e f"])
        self.assertEqual([r["payload"]["input"] for r in api.requests],
                         [[embedding.format_query("a b"), embedding.format_query("c d")],
                          [embedding.format_query("e f")]])
        self.assertEqual(first["a b"], again["a b"])
        self.assertTrue(first["a b"].startswith("["))

    def test_a_request_that_keeps_failing_raises_after_its_attempts(self):
        S.forget()
        with mock.patch.object(embedding, "embed_batch", side_effect=embedding.EmbedError("down")) as batch, \
                mock.patch.object(S.time, "sleep", lambda s: None):
            with self.assertRaises(S.EmbedDown) as e:
                REAL_EMBED_TEXTS(["a", "b"])
        self.assertEqual(batch.call_count, S.EMBED_ATTEMPTS)
        self.assertFalse(e.exception.timed_out)

    def on_a_clock(self, handler, seconds=S.EMBED_SECONDS):
        """The real embed_texts against the fake provider, on a clock that
        moves only when the handler or a pause moves it: (vectors or the
        EmbedDown raised, requests made, pauses)."""
        import fakes
        clock = types.SimpleNamespace(t=1000.0)
        paused = []

        def sleep(s):
            paused.append(s)
            clock.t += s
        fake_time = types.SimpleNamespace(monotonic=lambda: clock.t, sleep=sleep)
        S.forget()
        with mock.patch.object(S, "time", fake_time), \
                mock.patch.object(embedding, "api_key", return_value="sk-test"), \
                fakes.FakeOpenRouter(lambda p: handler(p, clock)) as api:
            try:
                out = REAL_EMBED_TEXTS(["date night"], seconds=seconds)
            except S.EmbedDown as e:
                out = e
        return out, api.requests, paused

    def test_a_slow_provider_inside_the_window_answers(self):
        """7.5 s: past the 3 s an attempt used to get, inside the window."""
        import fakes

        def slow(p, clock):
            clock.t += 7.5
            return fakes.FakeResponse(200, fakes.ok_body(p))
        out, requests, _ = self.on_a_clock(slow)
        self.assertTrue(out["date night"].startswith("["))
        self.assertEqual([r["timeout"] for r in requests], [S.EMBED_SECONDS])

    def test_a_quick_failure_is_retried_with_what_the_window_has_left(self):
        import fakes
        answers = iter([fakes.FakeResponse(503, text="busy"), None])

        def flaky(p, clock):
            clock.t += 0.2
            return next(answers) or fakes.FakeResponse(200, fakes.ok_body(p))
        out, requests, paused = self.on_a_clock(flaky)
        self.assertTrue(out["date night"].startswith("["))
        self.assertEqual(paused, [S.EMBED_PAUSE])
        self.assertEqual([round(r["timeout"], 3) for r in requests],
                         [S.EMBED_SECONDS, round(S.EMBED_SECONDS - 0.2 - S.EMBED_PAUSE, 3)])

    def test_a_timeout_takes_the_window_and_is_not_retried(self):
        import requests as http

        def hang(p, clock):
            clock.t += S.EMBED_SECONDS
            return http.ReadTimeout("read timed out")
        out, requests, _ = self.on_a_clock(hang)
        self.assertIsInstance(out, S.EmbedDown)
        self.assertTrue(out.timed_out)
        self.assertEqual(len(requests), 1)

    def test_errors_every_time_stop_after_the_attempts(self):
        import fakes

        def busy(p, clock):
            clock.t += 0.1
            return fakes.FakeResponse(503, text="busy")
        out, requests, _ = self.on_a_clock(busy)
        self.assertIsInstance(out, S.EmbedDown)
        self.assertFalse(out.timed_out)
        self.assertEqual(len(requests), S.EMBED_ATTEMPTS)
        self.assertIn("503", out.why)

    def test_errors_that_use_up_a_short_window_are_still_errors(self):
        """Two quick 503s and no time for a third: the provider failed, it
        was not merely slow, so even a cut-short window ends the call."""
        import fakes

        def busy(p, clock):
            clock.t += 0.3
            return fakes.FakeResponse(503, text="busy")
        out, requests, _ = self.on_a_clock(busy, seconds=3.5)
        self.assertEqual(len(requests), 2)
        self.assertFalse(out.timed_out)

    def test_no_attempt_starts_with_too_little_time(self):
        import requests as http

        def drop(p, clock):
            clock.t += 8.0
            return http.ConnectionError("reset")
        out, requests, _ = self.on_a_clock(drop)
        self.assertEqual(len(requests), 1)                     # 2 s left, less the pause: under the minimum
        self.assertIsInstance(out, S.EmbedDown)

    def test_a_refusal_is_not_retried_or_remembered(self):
        import fakes
        refuse = lambda p, clock: fakes.FakeResponse(401, text='{"error":{"message":"User not found.","code":401}}')
        out, requests, _ = self.on_a_clock(refuse)
        self.assertIsInstance(out, S.EmbedDown)
        self.assertIn("refused", out.why)
        self.assertEqual(len(requests), 1)
        # A fixed key works on the next call: nothing about the refusal is kept.
        out, requests, _ = self.on_a_clock(lambda p, clock: fakes.FakeResponse(200, fakes.ok_body(p)))
        self.assertTrue(out["date night"].startswith("["))

    def through_openrouter(self, handler, args, ctx=None):
        """A whole call with the real embed_texts and embed_batch against the
        fake provider, in real time; (reply or the SearchUnavailable raised,
        requests made, seconds taken)."""
        import fakes
        S.forget()
        with mock.patch.object(S, "embed_texts", REAL_EMBED_TEXTS), \
                mock.patch.object(embedding, "api_key", return_value="sk-test"), \
                fakes.FakeOpenRouter(handler) as api, mock.patch.object(S.log, "warning"):
            start = time.monotonic()
            try:
                out = self.run_tool(args, ctx)
            except tools.SearchUnavailable as e:
                out = e
            took = time.monotonic() - start
        return out, api.requests, took

    def test_a_refusal_ends_the_call_at_once(self):
        import fakes
        refuse = lambda p: fakes.FakeResponse(401, text='{"error":{"message":"User not found.","code":401}}')
        out, requests, took = self.through_openrouter(refuse, {
            "queries": ["celebration", "birthday"], "thread_queries": ["where to celebrate"],
            "keywords": ["birthday"]})
        self.assertIsInstance(out, tools.SearchUnavailable)
        self.assertIn("refused", str(out))
        self.assertEqual(len(requests), 1)
        self.assertLess(took, 1.0)

    def test_server_errors_end_the_call_after_their_retries(self):
        import fakes
        with mock.patch.object(S, "EMBED_PAUSE", 0.01):
            out, requests, _ = self.through_openrouter(lambda p: fakes.FakeResponse(503, text="busy"),
                                                       {"queries": ["celebration"], "keywords": ["birthday"]})
        self.assertIsInstance(out, tools.SearchUnavailable)
        self.assertEqual(len(requests), S.EMBED_ATTEMPTS)
        self.assertTrue(all(r["timeout"] <= S.EMBED_SECONDS for r in requests))

    def test_a_provider_slower_than_the_old_share_still_answers(self):
        """The first attempt has the whole window: here 1 s, and a provider
        that takes 0.6 s, which the old even split of the window (about
        0.25 s an attempt) would have cut off."""
        import fakes

        def slow(p):
            threading.Event().wait(0.6)
            return fakes.FakeResponse(200, fakes.ok_body(p))
        with mock.patch.object(S, "EMBED_SECONDS", 1.0):
            out, requests, _ = self.through_openrouter(slow, {"queries": ["celebration"]})
        self.assertEqual(out["queries"][0]["status"], "ok")
        self.assertEqual(len(requests), 1)
        self.assertAlmostEqual(requests[0]["timeout"], 1.0, delta=0.05)

    def test_a_provider_that_overruns_the_window_ends_the_call(self):
        import requests as http

        def hang(p):
            threading.Event().wait(0.6)
            return http.ReadTimeout("read timed out")
        with mock.patch.object(S, "EMBED_SECONDS", 0.5):
            out, requests, took = self.through_openrouter(hang, {"queries": ["celebration"],
                                                                 "keywords": ["birthday"]})
        self.assertIsInstance(out, tools.SearchUnavailable)
        self.assertIn("did not answer within", str(out))
        self.assertEqual(len(requests), 1)
        self.assertLess(took, 2.0)


class DeletedLater(Case):
    def test_a_comment_deleted_later_counts_and_is_marked(self):
        w = world()
        w.comments["t1_a"]["deleted_later"] = True
        w.patch(self)
        out = self.run_tool({"queries": ["celebration"]})
        a = [r for r in self.saved(out) if r["comment_id"] == "t1_a"][0]
        self.assertTrue(a["deleted_later"])
        first = self.rows_of(out)[0]
        self.assertEqual(first["comment_id"], "t1_a")
        self.assertTrue(first["snippet"].startswith(S.DELETED_MARK))
        self.assertEqual(out["matched"]["comments"], 4)


class PoolUse(Case):
    def test_four_calls_at_once_stay_within_asks_share_of_the_pool(self):
        from app.ask import common
        held, peak, lock = [0], [0], threading.Lock()

        @contextmanager
        def connection(timeout=None):
            with lock:
                held[0] += 1
                peak[0] = max(peak[0], held[0])
            try:
                time.sleep(0.02)
                yield object()
            finally:
                with lock:
                    held[0] -= 1

        self.w.delay = {t: 0.1 for t in ("a", "b", "c", "d")}
        # The real common.pooled, so its semaphore is what is tested, over a
        # pool that only counts.
        with mock.patch.object(S, "pooled", common.pooled), \
                mock.patch.object(common.appdb, "connection", connection):
            ts = [threading.Thread(target=S.run, args=(FakeCtx(), {"queries": ["a", "b", "c", "d"]}))
                  for _ in range(4)]
            for t in ts:
                t.start()
            for t in ts:
                t.join()
        self.assertLessEqual(peak[0], common.DB_SLOTS)
        self.assertLess(common.DB_SLOTS, common.appdb.POOL_MAX)


# --- with a database ---------------------------------------------------------

_base_seed = apptest.seed      # taken before setUpClass patches apptest.seed with seed()


def seed(conn):
    """apptest's comments, plus comments written for keyword search: one
    praising cellos for a birthday, one warning off katzs, one naming no
    place, a deleted one and the bot's."""
    _base_seed(conn)
    with conn.cursor() as cur:
        cur.execute("""insert into threads (id, subreddit, title, created_utc)
                       values ('t3_b', %s, 'Where to celebrate a birthday?', now())""", (subreddits.HOME,))
        for cid, author, body in (
                ("t1_k1", "kim", "Best birthday dinner I had was at Cellos, the slice is great"),
                ("t1_k2", "lee", "Skip Katz's for a birthday, it is overrated"),
                ("t1_k3", "max", "Happy birthday to everyone celebrating today"),
                ("t1_k4", "ned", "[deleted]"),
                ("t1_k5", "AutoModerator", "Birthday threads go in the weekly post")):
            cur.execute("""insert into comments (id, thread_id, parent_id, author, body, permalink,
                                                 created_utc, score, score_settled)
                           values (%s, 't3_b', 't3_b', %s, %s, %s, now() - interval '1 day', 4, true)""",
                        (cid, author, body, f"/r/{subreddits.HOME}/comments/b/{cid}/"))
        cur.execute("""insert into mentions (comment_id, restaurant_raw, entity_key, opinion, overall_level,
                                             experience, price_level, model_version, prompt_hash)
                       values ('t1_k1', 'Cellos', 'cellos', 'stated', 2, 'firsthand', 1, 'm', 'p')""")
        cur.execute("""insert into mentions (comment_id, restaurant_raw, entity_key, avoid, opinion,
                                             model_version, prompt_hash)
                       values ('t1_k2', 'Katz''s', 'katzs', true, 'stated', 'm', 'p')""")
        # Two readings of one comment's mention of cellos, secondhand first.
        cur.execute("""insert into comments (id, thread_id, parent_id, author, body, permalink,
                                             created_utc, score, score_settled)
                       values ('t1_k6', 't3_b', 't3_b', 'ola', 'Cellos again, went myself', %s,
                               now() - interval '1 day', 2, true)""", (f"/r/{subreddits.HOME}/comments/b/k6/",))
        for hash_, experience in (("p", "secondhand"), ("q", "firsthand")):
            cur.execute("""insert into mentions (comment_id, restaurant_raw, entity_key, experience,
                                                 model_version, prompt_hash)
                           values ('t1_k6', 'Cellos', 'cellos', %s, 'm', %s)""", (experience, hash_))
    conn.commit()


class SearchDb(AppCase):
    """The real statements on a throwaway database."""

    @classmethod
    def setUpClass(cls):
        with mock.patch.object(apptest, "seed", seed):
            super().setUpClass()

    def setUp(self):
        S.forget()
        self.addCleanup(S.forget)
        site_search.forget()
        self.addCleanup(site_search.forget)

    def build_keyword_index(self):
        """ask_search_schema.sql itself, statement by statement on an
        autocommit connection as psql runs it: CREATE INDEX CONCURRENTLY
        refuses a transaction, and one multi-statement query is one."""
        with open(f"{ROOT}/ask_search_schema.sql", encoding="utf-8") as f:
            text = re.sub(r"--[^\n]*", "", f.read())
        conn = pgtest.connect()
        conn.autocommit = True
        try:
            with conn.cursor() as cur:
                for statement in filter(str.strip, text.split(";")):
                    cur.execute(statement)
        finally:
            conn.close()
        self.addCleanup(self.q, "drop index if exists comments_body_fts_idx")
        self.assertEqual(self.q("select indisvalid from pg_index "
                                "where indexrelid = 'comments_body_fts_idx'::regclass"), [(True,)])

    def keyword(self, text, f=None, exact=False):
        from app.db import connection, transaction
        with connection() as conn, transaction(conn):
            return S.keyword_candidates(conn, subreddits.HOME, text, 50, f or S.Filters(), exact)

    def test_keyword_search_with_and_without_its_index(self):
        from app.db import connection
        with connection() as conn:
            self.assertFalse(S.keyword_index_ready(conn))
        # Scoped to a place it runs without the index.
        f = S.Filters(keys=frozenset({"cellos"}))
        self.assertEqual([c for c, _ in self.keyword("birthday", f, exact=True)], ["t1_k1"])
        self.build_keyword_index()
        S.forget()
        with connection() as conn:
            self.assertTrue(S.keyword_index_ready(conn))
        found = self.keyword("birthday")
        # Stemmed (birthday finds Birthday), never the deleted body or the bot.
        self.assertEqual(sorted(c for c, _ in found), ["t1_k1", "t1_k2", "t1_k3"])
        self.assertTrue(all(r > 0 for _, r in found))
        self.assertEqual([c for c, _ in self.keyword('"birthday dinner"')], ["t1_k1"])
        self.assertEqual(sorted(c for c, _ in self.keyword("birthday -katz")), ["t1_k1", "t1_k3"])
        # Place-level filters through the per-comment lookup.
        self.assertEqual([c for c, _ in self.keyword("birthday", S.Filters(stances=("neg",)))], ["t1_k2"])
        with connection() as conn:
            self.assertEqual(S.keyword_query_shape(conn, "the"), "")
            self.assertEqual(S.keyword_query_shape(conn, "-pizza"), "T")

    def test_expand_keys_rows_by_comment_and_place(self):
        from app.db import connection
        with connection() as conn:
            rows = S.expand(conn, subreddits.HOME, ["t1_k1", "t1_k2", "t1_k3", "t1_c1", "t1_k4"], S.Filters())
        got = {(r["comment_id"], r["entity_key"]): r for r in rows}
        self.assertEqual(set(got), {("t1_k1", "cellos"), ("t1_k2", "katzs"), ("t1_k3", None),
                                    ("t1_c1", "cellos")})
        self.assertEqual((got[("t1_k1", "cellos")]["stance"], got[("t1_k1", "cellos")]["price_level"]),
                         ("pos", 1))
        self.assertEqual(got[("t1_k2", "katzs")]["stance"], "neg")
        self.assertEqual(got[("t1_k3", None)]["person"], "max")

    def test_expand_takes_the_mention_that_passes_the_filters(self):
        from app.db import connection
        with connection() as conn:
            plain = S.expand(conn, subreddits.HOME, ["t1_k6"], S.Filters())
            firsthand = S.expand(conn, subreddits.HOME, ["t1_k6"], S.Filters(firsthand=True))
        self.assertEqual([r["experience"] for r in plain], ["secondhand"])
        self.assertEqual([r["experience"] for r in firsthand], ["firsthand"])

    def test_a_whole_call(self):
        self.build_keyword_index()
        ctx = FakeCtx()
        out = S.run(ctx, {"keywords": ["birthday"], "group_by": "restaurant"})
        rows = {r[0]: r for r in out["preview"]["rows"]}
        self.assertEqual(set(rows), {"cellos"})                 # katzs was only knocked
        self.assertEqual(out["matched"], {"comments": 3, "people": 3, "places": 2})
        self.assertEqual(ctx.sets["s1"].columns, S.COLUMNS)
        # The same call for a city with no comments: nothing, and no error.
        out = S.run(FakeCtx(sub="FoodToronto"), {"keywords": ["birthday"]})
        self.assertEqual(out["matched"]["comments"], 0)


def unit(i):
    v = [0.0] * embedding.DIMS
    v[i] = 1.0
    return v


def toward(i, j, cos):
    v = [0.0] * embedding.DIMS
    v[i], v[j] = cos, (1 - cos * cos) ** 0.5
    return v


class VectorsDb(SearchDb):
    """Meaning and thread search on real vectors. Needs pgvector."""

    @classmethod
    def setUpClass(cls):
        if not pgtest.URL:
            raise unittest.SkipTest(pgtest.SKIP_REASON)
        conn = pgtest.connect()
        try:
            if not pgtest.has_pgvector(conn):
                raise unittest.SkipTest("vector tests skipped: the test server has no pgvector")
        finally:
            conn.close()
        super().setUpClass()
        vectors = {"t1_c1": toward(0, 1, 0.90), "t1_c5": toward(0, 1, 0.95),
                   "t1_k1": toward(0, 1, 0.80), "t1_k2": toward(0, 1, 0.99), "t1_c6": unit(2)}
        with cls.conn.cursor() as cur:
            for cid, vec in vectors.items():
                cur.execute("""insert into comment_embeddings (comment_id, model, input_hash, embedding)
                               values (%s, %s, 'h', %s::halfvec)""",
                            (cid, embedding.MODEL_KEY, embedding.to_pgvector(vec)))
            for tid, vec in (("t3_b", unit(0)), ("t3_a", unit(3))):
                cur.execute("""insert into thread_embeddings (thread_id, model, input_hash, embedding)
                               values (%s, %s, 'h', %s::halfvec)""",
                            (tid, embedding.MODEL_KEY, embedding.to_pgvector(vec)))
        cls.conn.commit()

    def meaning(self, f, exact):
        from app.db import connection, transaction
        with connection() as conn, transaction(conn):
            return S.meaning_candidates(conn, subreddits.HOME, embedding.to_pgvector(unit(0)), 10, f, exact)

    def test_nearest_comments_as_comments(self):
        got = self.meaning(S.Filters(), False)
        self.assertEqual([c for c, _ in got], ["t1_k2", "t1_c5", "t1_c1", "t1_k1", "t1_c6"])
        self.assertAlmostEqual(got[0][1], 0.99, places=2)
        # Exact over a place's comments, and the knock filter through the lookup.
        self.assertEqual([c for c, _ in self.meaning(S.Filters(keys=frozenset({"cellos"})), True)],
                         ["t1_c1", "t1_k1"])
        self.assertEqual([c for c, _ in self.meaning(S.Filters(stances=("neg",)), False)], ["t1_k2"])

    def test_thread_queries_open_the_nearest_threads(self):
        from app.db import connection, transaction
        with connection() as conn, transaction(conn):
            found, threads = S.thread_candidates(conn, subreddits.HOME, embedding.to_pgvector(unit(0)),
                                                 1, 50, S.Filters())
        self.assertEqual(threads[0][:1], ("t3_b",))
        # Only the comments in it that name a place.
        self.assertEqual(sorted(c for c, _ in found), ["t1_k1", "t1_k2", "t1_k6"])

    def test_a_whole_call_by_meaning(self):
        with mock.patch.object(S, "embed_texts", side_effect=lambda ts, budget=None, seconds=None: {t: embedding.to_pgvector(unit(0)) for t in ts}):
            out = S.run(FakeCtx(), {"queries": ["birthday"], "group_by": "restaurant"})
        rows = {r[0]: r for r in out["preview"]["rows"]}
        self.assertEqual(set(rows), {"cellos", "katzs"})
        self.assertEqual(out["queries"][0]["comments"], 5)


if __name__ == "__main__":
    unittest.main()
