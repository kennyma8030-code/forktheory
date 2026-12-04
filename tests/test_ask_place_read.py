"""Ask mode's `place` and `read` tools (app/ask/place.py, app/ask/read.py).

The pure checks run anywhere: argument checking, name resolution over a
made-up city, the size limits. The database ones need TEST_DATABASE_URL
(tests/pgtest.py) and seed test_app_rating's places alpha and beta, whose
rating is worked out there by hand, plus a small place "gamma" whose five
comments sit in one reply chain, so every comment filter, the parent walk
and a deleted comment have a known answer.
"""

import json
import time
import unittest
from datetime import timedelta
from unittest import mock

from psycopg2.extras import Json

import apptest
import test_app_rating
from apptest import NOW, AppCase

import subreddits
from app import queries
from app.ask import place, read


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
        with mock.patch.object(place, "connection", side_effect=AssertionError("connected")):
            with self.assertRaises(ValueError):
                place.run(late, {"places": ["alpha"]})
            with self.assertRaises(ValueError):
                read.run(late, {"ids": ["t1_abc"]})

    def test_read_ids_that_are_not_ids_are_reported_one_by_one(self):
        with mock.patch.object(read, "bounded", side_effect=AssertionError("connected")):
            got = read.run(Ctx(), {"ids": ["bogus", "T1_ABC", 7]})
        self.assertEqual(got["items"], [])
        self.assertEqual([m["id"] for m in got["missing"]], ["bogus", "T1_ABC", "7"])
        with self.assertRaises(ValueError):
            read.run(Ctx(), {"ids": [f"t1_{i}" for i in range(21)]})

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
        return [i["id"] for i in self.comments(limit=50, **filters)["items"]]

    # place: the profile

    def test_the_rating_is_the_restaurant_pages(self):
        site = self.client.get("/api/restaurants/alpha").json()["rating"]
        got = self.place(places=["Alpha"], include=["rating"])
        mine = got["places"][0]["rating"]
        for k in ("pos", "neg", "neutral", "endorse", "superlative", "recommenders", "rankable",
                  "busy", "badge"):
            self.assertEqual(mine[k], site[k], k)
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
        trend = p["trend"]["by_quarter"]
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
        self.assertEqual(sorted(m["id"] for m in got["missing"]),
                         ["no", "t1_nope", "t1_other", "t3_nope"])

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
