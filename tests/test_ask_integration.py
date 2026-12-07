"""Ask's pieces together: the loop with the real tool modules.

Each tool was built and tested on its own, against a stand-in for the
others. These check the seams between them: that the registry loads the real
modules, that the per-call ctx the loop hands out is what the tools use,
that every id a real tool reply shows as an id can be cited and nothing in
its text can, and that a set one tool saves is one the sql tool can bind.
They run anywhere, over the tools' own fakes for the database.

EndToEnd at the end drives loop.ask through a whole scripted exchange with
the real tools on a throwaway database, the sql tool connected as its own
role, and is skipped without TEST_DATABASE_URL (tests/pgtest.py).
"""

import json
import os
import time
import unittest
from contextlib import contextmanager
from datetime import datetime, timezone
from unittest import mock

import fake_anthropic as fake
from fakes import ROOT  # noqa: F401  (puts the repo root on sys.path)
import apptest
import test_ask_search as TS
from apptest import AppCase

import subreddits
from app import queries
from app import search as site_search
from app.ask import loop, place, read, session, sql, tools
from app.ask import search as S

NOW = datetime(2026, 11, 20, tzinfo=timezone.utc)
KEY = "sk-ant-test"
QUESTION = [{"role": "user", "content": "Where should I go for a birthday?"}]


def seen(reply):
    """What the loop would let the model cite after this reply."""
    out = set()
    loop.harvest(json.loads(json.dumps(reply, default=str)), out)
    return out


def new_session(seconds=30.0):
    return session.Session(sub=subreddits.HOME, deadline=time.monotonic() + seconds)


# --- wiring ----------------------------------------------------------------------

class Wiring(unittest.TestCase):
    def test_the_real_tools_load_and_pass_the_registrys_checks(self):
        with mock.patch.dict(os.environ, {sql.DATABASE_URL_ENV: "postgresql://nyceats_ask@db.invalid/x"}):
            reg = tools.load()
        self.assertEqual(reg.names(), ["search", "place", "read", "sql", "scan"])
        self.assertEqual(reg.missing(), [])
        defs = reg.definitions()
        self.assertEqual([d["name"] for d in defs], ["search", "place", "read", "sql", "scan"])
        json.dumps(defs)                                  # what the API is sent

    def test_without_its_own_connection_sql_is_left_out_and_ask_still_runs(self):
        with mock.patch.dict(os.environ, {sql.DATABASE_URL_ENV: ""}):
            reg = tools.load()
            self.assertEqual(reg.names(), ["search", "place", "read", "scan"])
            self.assertEqual(reg.left_out, ["sql"])
            with mock.patch.object(tools, "_default", None):
                self.assertIs(type(tools.default()), tools.Registry)

    def test_status_is_on_with_a_key_and_the_real_tools(self):
        loop._status["at"] = float("-inf")
        self.addCleanup(loop._status.update, at=float("-inf"))
        with mock.patch.dict(os.environ, {"ASK_ANTHROPIC_API_KEY": KEY, sql.DATABASE_URL_ENV: ""}), \
                mock.patch.object(tools, "_default", None):
            self.assertTrue(loop.enabled())

    def test_a_sql_connection_fault_is_an_error_the_model_may_retry_not_a_crash(self):
        """The real sql module, pointed at a closed port: a refused connection
        is a passing fault (the model may try once more), and the question is
        still answered. Refused credentials would be ToolUnavailable
        (test_ask_sql)."""
        with mock.patch.dict(os.environ, {sql.DATABASE_URL_ENV: "postgresql://nyceats_ask@127.0.0.1:9/x"}):
            reg = tools.load()
            script = fake.Script(fake.turn(fake.tool_use("sql", {"sql": "select 1 as one"})),
                                 fake.turn("Nothing could be checked."))
            with fake.FakeAnthropic(answer=script) as api, mock.patch.object(loop, "BASE_URL", api.base_url):
                res = loop.ask(subreddits.HOME, QUESTION, settings=loop.Settings(key=KEY), registry=reg,
                               store=NoStore(), ledger=loop.Ledger(), write_log=False)
        [step] = res.steps
        self.assertTrue(step["error"])
        self.assertEqual(step["summary"], loop._passing("sql"))
        self.assertEqual(res.outcome, "answered")


class NoStore:
    """The loop's database side when nothing is cited."""

    def spent_since(self, start):
        return 0.0

    def write(self, row):
        return False

    def resolve(self, sub, comment_ids, keys):
        return {}, {}, {}


# --- the per-call ctx --------------------------------------------------------------

class CallCtx(unittest.TestCase):
    def test_a_call_carries_what_the_tools_read(self):
        sess = new_session()
        call = sess.call(123.0)
        self.assertEqual((call.sub, call.deadline), (subreddits.HOME, 123.0))
        self.assertEqual(call.sets, sess.sets)

    def test_save_set_names_caps_and_shares_its_sets(self):
        sess = new_session()
        name = sess.call(1.0).save_set([("comment_id", "text")], [("t1_a",)] * 5001, "five thousand and one")
        self.assertEqual(name, "s1")
        rs = sess.call(2.0).sets["s1"]                     # the next call sees it
        self.assertEqual((len(rs.rows), rs.truncated, rs.total_rows), (5000, True, 5001))
        self.assertEqual(sess.call(3.0).save_set([("x", "int4")], [(1,)], "one"), "s2")

    def test_a_call_the_loop_gave_up_on_cannot_save(self):
        sess = new_session()
        late = sess.call(1.0)
        sess.abandon(late)
        with self.assertRaises(session.Abandoned):
            late.save_set([("comment_id", "text")], [("t1_a",)], "late")
        self.assertEqual(sess.sets, {})


# --- real reply shapes, and what can be cited from them ----------------------------

class SearchShapes(TS.Case):
    """The search tool over test_ask_search's world, through a real session."""

    def setUp(self):
        super().setUp()
        # A comment whose text is nothing but another comment's id.
        self.w.comments["t1_e"]["body"] = "t1_planted"
        self.w.hoods = {"lilia": "Williamsburg", "via carota": "West Village", "lucali": "Carroll Gardens"}
        self.titles_planted = self.w.titles["t3_a"] = "t1_intitle"
        self.sess = new_session()

    def call(self, args):
        out = S.run(self.sess.call(self.sess.deadline), args)
        json.dumps(out)
        return out

    def test_comments_ungrouped(self):
        out = self.call({"queries": ["celebration"], "keywords": ["birthday"],
                         "thread_queries": ["where to celebrate"]})
        ids = seen(out)
        rows = self.rows_of(out)
        self.assertIn("t1_e", [r["comment_id"] for r in rows])
        for r in rows:
            self.assertIn(r["comment_id"], ids)
            for key, _stance in r["places"]:
                self.assertIn(key, ids)
        self.assertIn("t3_a", ids)                         # the thread a thread query opened
        self.assertNotIn("t1_planted", ids)               # only ever a snippet's text

    def test_grouped_by_restaurant(self):
        out = self.call({"queries": ["celebration", "birthday"], "keywords": ["birthday"],
                         "group_by": "restaurant", "ids_per_group": 10})
        ids = seen(out)
        rows = self.rows_of(out)
        self.assertTrue(rows)
        for r in rows:
            self.assertIn(r["entity_key"], ids)
            self.assertTrue(set(r["ids"]) <= ids)

    def test_grouped_by_neighbourhood_names_citeable_places(self):
        out = self.call({"queries": ["celebration", "birthday"], "group_by": "neighbourhood"})
        rows = self.rows_of(out)
        self.assertTrue(rows)
        for r in rows:
            self.assertTrue(set(r["top_places"]) <= seen(out), r)

    def test_grouped_by_thread_cites_the_thread_not_its_title(self):
        out = self.call({"queries": ["celebration"], "group_by": "thread"})
        ids = seen(out)
        self.assertIn("t3_a", [r["thread_id"] for r in self.rows_of(out)])
        self.assertIn("t3_a", ids)
        self.assertNotIn("t1_intitle", ids)

    def test_the_saved_set_is_one_sql_can_bind(self):
        out = self.call({"queries": ["celebration"], "keywords": ["birthday"]})
        name = out["set"]["name"]
        rs = self.sess.call(1.0).sets[name]               # what the sql call's ctx sees
        self.assertEqual(rs.columns, S.COLUMNS)
        self.assertEqual(sql.referenced_sets(self.sess.sets, [("ident", name)]), [rs])
        text, params = sql.set_ctes([rs])
        self.assertEqual(len(params), len(S.COLUMNS))
        self.assertEqual(len(params[0]), len(rs.rows))
        for column, _ in S.COLUMNS:
            self.assertIn(column, text)


ROW = {"official_name": "KATZ'S DELICATESSEN", "cuisine": "Deli", "boroughs": ["Manhattan"],
       "raw_mentions": 3, "distinct_authors": 2, "firsthand_mentions": 1, "first_seen": NOW,
       "last_seen": NOW, "is_chain": False, "closed": False, "momentum_fired": False,
       "location_count": 1}


class SearchDownThroughTheLoop(TS.Case):
    """The real search module in the real loop: every way the embedding
    provider can fail ends the question the same way, and a call that needs
    no embedding, or a city that has none, does not notice."""

    def ask(self, args, embed, sub=subreddits.HOME):
        script = fake.Script(fake.turn(fake.tool_use("search", args)), fake.turn("Lilia [c:t1_a]."))
        with mock.patch.object(S, "embed_texts", side_effect=embed), mock.patch.object(S.log, "warning"), \
                mock.patch.object(loop.log, "warning"), fake.FakeAnthropic(answer=script) as api, \
                mock.patch.object(loop, "BASE_URL", api.base_url):
            res = loop.ask(sub, QUESTION, settings=loop.Settings(key=KEY), registry=tools.Registry([S]),
                           store=NoStore(), ledger=loop.Ledger(), write_log=False)
        return res, api.requests

    @staticmethod
    def failing(why, timed_out=False):
        def embed(texts, budget=None, seconds=None):
            raise S.EmbedDown(why, timed_out=timed_out)
        return embed

    def test_a_timeout_an_error_and_a_refusal_each_end_the_question(self):
        for why, timed_out in (("the embedding provider did not answer within 10.0 s", True),
                               ("the embedding provider failed 3 attempts: http 503: busy", False),
                               ("the embedding provider refused the key or account: http 401", False)):
            with self.subTest(why):
                res, requests = self.ask({"queries": ["celebration"], "keywords": ["birthday"]},
                                         self.failing(why, timed_out))
                self.assertEqual((res.outcome, res.answer), ("search_unavailable", loop.SEARCH_DOWN))
                self.assertEqual(len(requests), 1)
                [step] = res.steps
                self.assertEqual((step["status"], step["message"]), ("search_unavailable", why))

    def test_a_keyword_only_call_is_unaffected_by_a_failing_provider(self):
        res, requests = self.ask({"keywords": ["birthday"]}, self.failing("http 503"))
        self.assertEqual(res.outcome, "answered")
        self.assertEqual(len(requests), 2)
        self.assertEqual(res.steps[0]["status"], "ok")

    def test_another_city_is_keyword_only_whatever_the_provider(self):
        res, requests = self.ask({"queries": ["celebration"], "keywords": ["birthday"]},
                                 self.failing("http 503"), sub="FoodToronto")
        self.assertEqual(res.outcome, "answered")
        statuses = [q["status"] for q in res.steps[0]["result"]["queries"]]
        self.assertEqual(statuses, ["unavailable", "ok"])


class PlaceShapes(unittest.TestCase):
    """place.run over a stand-in database, its real code shaping the reply."""

    def setUp(self):
        @contextmanager
        def fake_bounded(ctx):
            yield mock.Mock()

        def resolve(conn, sub, ref):
            if ref == "katzs":
                return ref, None
            return None, {"asked": ref, "status": "ambiguous", "candidates": [
                {"entity_key": "joes pizza", "name": "JOE'S PIZZA", "cuisine": "Pizza",
                 "borough": "Manhattan", "mentions": 1200}]}

        items = [
            {"mention_id": 1, "comment_id": "t1_p1", "author": "ann", "score": 4, "created_utc": NOW,
             "was_deleted_later": False, "body": "t1_planted", "body_chars": 10, "thread_id": "t3_p",
             "thread_title": "t1_intitle", "said": "positive"},
            {"mention_id": 2, "comment_id": "t1_p2", "author": "bob", "score": 1, "created_utc": NOW,
             "was_deleted_later": True, "body": "Still the pastrami.", "body_chars": 19,
             "thread_id": "t3_p", "thread_title": "t1_intitle", "said": "recommendation"}]
        negatives = [{"comment_id": "t1_n1", "author": "cat", "score": 9, "created_utc": NOW,
                      "body": "Overpriced now.", "was_deleted_later": False}]
        for target, attr, value in (
                (place, "bounded", fake_bounded),
                (place, "resolve", resolve),
                (queries, "board_row", lambda *a, **k: dict(ROW)),
                (queries, "v6_ready", lambda *a: True),
                (queries, "rating_ready", lambda *a: True),
                (queries, "standout_negatives", lambda *a: negatives),
                (place, "fetch_one", lambda *a: {"mentions": 2, "comments": 2, "people": 2}),
                (place, "fetch_all", lambda *a: [dict(i) for i in items]),
                (place, "comment_set_rows", lambda *a: [
                    ("t1_p1", 1, "katzs", "t3_p", "ann", 4, NOW, "positive", 1)])):
            p = mock.patch.object(target, attr, value)
            p.start()
            self.addCleanup(p.stop)

    def test_profile_comments_candidates_and_set(self):
        sess = new_session()
        out = place.run(sess.call(sess.deadline), {
            "places": ["katzs", "joe"], "include": ["negatives"],
            "comments": {"limit": 5, "save_as_set": True}})
        ids = seen(out)
        self.assertTrue({"katzs", "joes pizza", "t1_p1", "t1_p2", "t1_n1", "t3_p"} <= ids, ids)
        self.assertFalse({"t1_planted", "t1_intitle"} & ids)
        rs = sess.sets[out["set"]["name"]]
        self.assertEqual(rs.columns, place.SET_COLUMNS)
        sql.set_ctes([rs])                                 # binds as a relation


class ReadShapes(unittest.TestCase):
    """read.run over a stand-in database, its real code shaping the reply."""

    def setUp(self):
        @contextmanager
        def fake_bounded(ctx):
            yield mock.Mock()

        def fetch_all(conn, text, params):
            if text is read.COMMENTS_SQL:
                return [{"id": "t1_r1", "thread_id": "t3_r", "parent_id": "t1_r0", "depth": 1,
                         "author": "cat", "score": 3, "created_utc": NOW, "was_deleted_later": False,
                         "permalink": "/r/FoodNYC/comments/r/x/", "body_chars": 10, "body": "t1_planted",
                         "thread_title": "t1_intitle", "replies": 0}]
            if text is read.CHAIN_SQL:
                return [{"origin": "t1_r1", "up": 1, "id": "t1_r0", "parent_id": "t3_r", "author": "dan",
                         "score": 1, "created_utc": NOW, "was_deleted_later": False, "body_chars": 21,
                         "body": "Is Katz's still good?"}]
            if text is read.THREADS_SQL:
                return [{"id": "t3_r", "title": "t1_intitle", "author": "op", "score": 10,
                         "created_utc": NOW, "num_comments": 5, "was_deleted_later": False,
                         "permalink": "/r/FoodNYC/comments/r/", "body_chars": 9, "body": "Worth it?",
                         "stored_comments": 2, "top_level_comments": 1}]
            if text is read.THREAD_PLACES_SQL:
                return [{"entity_key": "katzs", "official_name": None, "comments": 2, "people": 2}]
            if "array_agg(distinct al.resolved_key)" in text:
                return [{"id": "t1_r0", "parent_id": "t3_r", "depth": 0, "author": "dan", "score": 1,
                         "created_utc": NOW, "was_deleted_later": False, "body_chars": 21,
                         "body": "Is Katz's still good?", "replies": 1, "places": ["katzs"]}]
            if "typed_key" in text:
                return [{"comment_id": "t1_r1", "mention_id": 9, "restaurant_raw": "Katz's",
                         "typed_key": "katz", "resolved_key": "katzs", "official_name": None,
                         "said": "positive", "opinion": "stated", "overall_level": 1}]
            raise AssertionError(text)

        for target, attr, value in ((read, "bounded", fake_bounded), (read, "fetch_all", fetch_all),
                                    (queries, "v6_ready", lambda *a: True)):
            p = mock.patch.object(target, attr, value)
            p.start()
            self.addCleanup(p.stop)

    def test_comments_threads_and_missing_ids(self):
        out = read.run(new_session().call(time.monotonic() + 30),
                       {"ids": ["t1_r1", "t3_r", "t1_gone"], "parents": True})
        ids = seen(out)
        self.assertTrue({"t1_r1", "t1_r0", "t3_r", "katzs"} <= ids, ids)
        self.assertFalse({"t1_planted", "t1_intitle"} & ids)
        self.assertEqual(out["missing"], {"not_found": ["t1_gone"]})


class SqlShapes(unittest.TestCase):
    def test_columns_named_as_ids_are_citeable_and_text_is_not(self):
        reply = sql.shape(
            ["comment_id", "entity_key", "person", "body", "n", "top_places"],
            ["text", "text", "text", "text", "int8", "text[]"],
            [("t1_s1", "katzs", "t1_s1", "t1_planted", 3, ["katzs", "lilia"]),
             ("t1_s2", None, "ann", "see t1_planted", 1, None)],
            50, 6000, 300)
        self.assertEqual(reply["columns"][0], ["comment_id", "text"])
        ids = seen(reply)
        self.assertTrue({"t1_s1", "t1_s2", "katzs", "lilia"} <= ids, ids)
        self.assertNotIn("t1_planted", ids)


# --- the whole exchange, on a database ---------------------------------------------

class EndToEnd(AppCase):
    """loop.ask with the real tools on test_ask_search's seed: a search
    in several wordings grouped by restaurant, sql over the set it saved,
    place and read together, and an answer whose citations are checked.
    t1_c2 is deleted from Reddit; t1_c7 is named only inside t1_c5's text."""

    @classmethod
    def setUpClass(cls):
        import test_ask_sql
        from urllib.parse import urlparse, urlunparse
        with mock.patch.object(apptest, "seed", TS.seed):
            super().setUpClass()
        with cls.conn.cursor() as cur:
            # The role was made by refresh.apply_sql (ask_views_schema.sql).
            cur.execute(f"alter role nyceats_ask password '{test_ask_sql.TEST_PASSWORD}'")
            cur.execute("update comments set body = 'comment 5, though t1_c7 knows a better one' "
                        "where id = 't1_c5'")
        cls.conn.commit()
        u = urlparse(os.environ["TEST_DATABASE_URL"])
        netloc = f"nyceats_ask:{test_ask_sql.TEST_PASSWORD}@{u.hostname}" + (f":{u.port}" if u.port else "")
        cls.ask_url = urlunparse(u._replace(netloc=netloc))

    def setUp(self):
        for forget in (S.forget, site_search.forget, place.forget_names):
            forget()
            self.addCleanup(forget)
        self.q("create index if not exists comments_body_fts_idx on comments using gin "
               "(subreddit, to_tsvector('english', body))")
        self.addCleanup(self.q, "drop index if exists comments_body_fts_idx")

    def test_a_question_from_search_to_cited_answer(self):
        sessions = []

        def make_session(**kw):
            sessions.append(session.Session(**kw))
            return sessions[-1]

        def sql_turn(params):
            [res] = fake.tool_results(params)
            name = res["content"]["set"]["name"]
            return fake.turn(fake.tool_use("sql", {"sql": (
                f"select entity_key, count(distinct person) as people from {name} "
                "where entity_key is not null group by entity_key order by entity_key")}))

        answer = ("[p:cellos] is where people went for a birthday [c:t1_k1][c:t1_c2]. "
                  "[p:katzs] still has its fans [c:t1_c5], though one says [c:t1_c7] knows better.")
        script = fake.Script(
            fake.turn(fake.tool_use("search", {
                "queries": ["birthday dinner", "somewhere to celebrate"], "keywords": ["birthday", "comment"],
                "group_by": "restaurant", "ids_per_group": 10, "limit": 20})),
            sql_turn,
            fake.turn(fake.tool_use("place", {"places": ["katzs"], "include": [], "comments": {"limit": 10}}),
                      fake.tool_use("read", {"ids": ["t1_c5"]})),
            fake.turn(answer))
        # Meaning queries would embed, a paid call: here they are refused as past
        # the question's embedding budget, which fails only them (a provider
        # failure would end the question: test_ask_loop SearchDown).
        no_vectors = {t: S.EmbedFailed("no paid calls in tests") for t in ("birthday dinner",
                                                                           "somewhere to celebrate")}
        with mock.patch.dict(os.environ, {sql.DATABASE_URL_ENV: self.ask_url}), \
                mock.patch.object(S, "embed_texts", side_effect=lambda ts, budget=None, seconds=None: {t: no_vectors[t] for t in ts}):
            reg = tools.load()
            self.assertEqual(reg.names(), ["search", "place", "read", "sql", "scan"])
            with fake.FakeAnthropic(answer=script) as api, mock.patch.object(loop, "BASE_URL", api.base_url), \
                    mock.patch.object(loop, "Session", side_effect=make_session):
                res = loop.ask(subreddits.HOME, QUESTION, settings=loop.Settings(key=KEY), registry=reg,
                               ledger=loop.Ledger())

        steps = {s["tool"]: s for s in res.steps}
        self.assertEqual([s["tool"] for s in res.steps], ["search", "sql", "place", "read"])
        self.assertEqual([s["summary"] for s in res.steps if s["error"]], [])

        # The set search saved is the relation sql counted.
        [sess] = sessions
        rs = sess.sets[steps["search"]["result"]["set"]["name"]]
        key_at, person_at = S.COLUMN_NAMES.index("entity_key"), S.COLUMN_NAMES.index("person")
        people = {}
        for row in rs.rows:
            if row[key_at] is not None:
                people.setdefault(row[key_at], set()).add(row[person_at])
        self.assertEqual(steps["sql"]["result"]["rows"], [[k, len(v)] for k, v in sorted(people.items())])
        self.assertIn("cellos", people)

        # Citations: resolved, the deleted one without a link, the planted one gone.
        self.assertEqual(set(res.citations), {"t1_k1", "t1_c2", "t1_c5"})
        self.assertIsNone(res.citations["t1_c2"]["permalink"])
        self.assertIsNotNone(res.citations["t1_c5"]["permalink"])
        self.assertIn("t1_c7", steps["read"]["result"]["items"][0]["text"])
        self.assertNotIn("t1_c7", sess.seen)
        self.assertNotIn("[c:t1_c7]", res.answer)
        self.assertTrue(any("Removed 1 citation" in n for n in res.notes), res.notes)
        self.assertTrue({"cellos", "katzs"} <= set(res.places))
        json.dumps(res.public())


if __name__ == "__main__":
    unittest.main()
