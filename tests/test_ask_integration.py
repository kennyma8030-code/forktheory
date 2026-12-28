"""Ask's pieces together: the loop with the real tool modules.

Each tool is tested on its own (test_ask_tools.py, test_ask_sql.py). These
check the seams between them: that the registry loads the real modules, that
the per-call ctx the loop hands out is what the tools use, and that every id a
real reply shows as an id can be cited and nothing in its text can.

EndToEnd at the end drives loop.ask through a whole scripted exchange with
the real tools on a made-up city (askcity.py), the sql tool connected as its
own role, and is skipped without TEST_DATABASE_URL (tests/pgtest.py).
"""

import json
import os
import unittest
from unittest import mock
from urllib.parse import urlparse, urlunparse

import askcity
import fake_anthropic as fake
from fakes import ROOT  # noqa: F401  (puts the repo root on sys.path)

import subreddits
from app import reading
from app.ask import first, loop, sql, tools

KEY = "sk-ant-test"
QUESTION = [{"role": "user", "content": "Is Zorbello quiet enough to talk?"}]


def seen(reply):
    """What the loop would let the model cite after this reply."""
    out = set()
    loop.harvest(json.loads(json.dumps(reply, default=str)), out)
    return out


# --- wiring ----------------------------------------------------------------------

class Wiring(unittest.TestCase):
    def test_the_real_tools_load_and_pass_the_registrys_checks(self):
        with mock.patch.dict(os.environ, {sql.DATABASE_URL_ENV: "postgresql://nyceats_ask@db.invalid/x"}):
            reg = tools.load()
        self.assertEqual(reg.names(), ["find", "place", "comments", "sql"])
        self.assertEqual(reg.missing(), [])
        defs = reg.definitions()
        self.assertEqual([d["name"] for d in defs], ["find", "place", "comments", "sql"])
        json.dumps(defs)                                  # what the API is sent

    def test_without_its_own_connection_sql_is_left_out_and_ask_still_runs(self):
        with mock.patch.dict(os.environ, {sql.DATABASE_URL_ENV: ""}):
            reg = tools.load()
            self.assertEqual(reg.names(), ["find", "place", "comments"])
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
        still answered. The first look is left out: it needs a city's data. Refused credentials would be ToolUnavailable
        (test_ask_sql)."""
        with mock.patch.dict(os.environ, {sql.DATABASE_URL_ENV: "postgresql://nyceats_ask@127.0.0.1:9/x"}):
            reg = tools.load()
            script = fake.Script(fake.turn(fake.tool_use("sql", {"sql": "select 1 as one"})),
                                 fake.turn("Nothing could be checked."))
            with fake.FakeAnthropic(answer=script) as api, mock.patch.object(loop, "BASE_URL", api.base_url), \
                    mock.patch.object(first, "plan", return_value=[]):
                res = loop.ask(subreddits.HOME, QUESTION, settings=loop.Settings(key=KEY), registry=reg,
                               store=NoStore(), ledger=loop.Ledger(), write_log=False)
        [step] = [s for s in res.steps if s["tool"] == "sql"]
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


# --- real reply shapes, and what can be cited from them ----------------------------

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

class EndToEnd(askcity.AskCity):
    """loop.ask with the real tools: the first look, a round of two lookups,
    a query over what they cannot count, and an answer whose citations are
    checked."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with cls.conn.cursor() as cur:
            # The role was made by refresh.apply_sql (ask_views_schema.sql).
            cur.execute("alter role nyceats_ask password 'ask-test-only'")
            cur.execute("update comments set was_deleted_later = true where id = 't1_q2'")
        cls.conn.commit()
        u = urlparse(os.environ["TEST_DATABASE_URL"])
        cls.ask_url = urlunparse(u._replace(netloc=f"nyceats_ask:ask-test-only@{u.hostname}" + (f":{u.port}" if u.port else "")))

    def ask(self, script, messages=QUESTION):
        with mock.patch.dict(os.environ, {sql.DATABASE_URL_ENV: self.ask_url}):
            reg = tools.load()
            self.assertEqual(reg.names(), ["find", "place", "comments", "sql"])
            with fake.FakeAnthropic(answer=script) as api, mock.patch.object(loop, "BASE_URL", api.base_url):
                self.api = api
                return loop.ask(subreddits.HOME, messages, settings=loop.Settings(key=KEY), registry=reg, ledger=loop.Ledger())

    def test_a_question_answered_from_the_first_look(self):
        """One call of the model, which streams, since what was found stands
        above the question as text."""
        res = self.ask(fake.Script(fake.turn("Yes, [p:zorbello] is [c:t1_z1][c:t1_q2], though not on a Friday [c:t1_z3].")))
        self.assertEqual((res.rounds, res.outcome, res.notes), (1, "answered", []))
        self.assertEqual([(s["tool"], s["round"], s["status"]) for s in res.steps], [("place", 0, "ok"), ("comments", 0, "ok")])
        [message] = self.api.requests[0]["messages"]
        text = "\n".join(b["text"] for b in message["content"])
        self.assertTrue(text.startswith(first.NOTE))
        self.assertIn("[t1_z1]", text)
        self.assertTrue(text.endswith(QUESTION[0]["content"]))
        # The deleted comment stands without a link.
        self.assertEqual(set(res.citations), {"t1_z1", "t1_q2", "t1_z3"})
        self.assertIsNone(res.citations["t1_q2"]["permalink"])
        self.assertIsNotNone(res.citations["t1_z1"]["permalink"])
        self.assertEqual(set(res.places), {"zorbello"})

    def test_a_question_from_first_look_to_cited_answer(self):
        query = "select entity_key, count(distinct person) as people from mentions where overall_level < 0 group by 1 order by 2 desc"

        def then_sql(params):
            a, b = fake.tool_results(params)
            self.assertEqual((a["tool"], a["is_error"], b["tool"], b["is_error"]), ("find", False, "comments", False))
            self.assertIn("[p:quillfin]", a["content"])
            return fake.turn(fake.tool_use("sql", {"sql": query}))

        def then_answer(params):
            [res] = fake.tool_results(params)
            self.assertEqual(res["content"]["rows"], [["quillfin", 11], ["zorbello", 1]])
            return fake.turn("[p:quillfin] is knocked most [c:t1_q1]. [p:dunmarsh] is not in it, nor is [c:t1_w4]. Tip [c:t1_w1].")
        res = self.ask(fake.Script(
            fake.turn(fake.tool_use("find", {"cuisine": ["thai"], "check": ["quiet enough to talk"]}),
                      fake.tool_use("comments", {"words": ["tip"]})), then_sql, then_answer))
        self.assertEqual([s["message"] for s in res.steps if s["error"]], [])
        self.assertEqual([(s["tool"], s["round"]) for s in res.steps],
                         [("place", 0), ("comments", 0), ("find", 1), ("comments", 1), ("sql", 2)])
        self.assertEqual(set(res.citations), {"t1_q1", "t1_w1"})
        # Neither was shown by any lookup, though both are real.
        self.assertNotIn("t1_w4", res.answer)
        self.assertEqual(set(res.places), {"quillfin"})
        self.assertTrue(any("Removed" in n for n in res.notes), res.notes)
        json.dumps(res.public())

    def test_the_model_is_told_the_citys_own_date_and_time(self):
        self.ask(fake.Script(fake.turn("ok")))
        now = reading.local("America/New_York")
        self.assertIn(f"{now:%A} {now.date()}, {now:%H}:", self.api.requests[0]["system"][1]["text"])


if __name__ == "__main__":
    unittest.main()
