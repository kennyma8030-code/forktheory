"""Ask's streamed answers and its scan tool, with the model faked.

Streaming: the loop tells a watcher what happens as it happens and the
route sends that as server-sent events; nothing about the answer itself may
differ from the plain request. Scan: a small model reads a place's comments
for one question, and what it says is checked before it is passed on.
"""

import contextlib
import datetime as dt
import json
import re
import time
import unittest
from unittest import mock

import fake_anthropic as fake
from fakes import ROOT  # noqa: F401  (puts the repo root on sys.path)
from test_ask_loop import (KEY, QUESTION, SUB, EndpointCase, LoopCase, comment, fake_tool, registry)

from app import ratelimit
from app.ask import loop, place, scan, session, tools
from app.routers import ask as ask_routes


def events_of(response):
    """The JSON objects of a text/event-stream body, in order."""
    return [json.loads(line[6:]) for line in response.text.split("\n") if line.startswith("data: ")]


# --------------------------------------------------------------- streaming
class LoopEvents(LoopCase):
    def run_script(self, **kw):
        self.store.comments = {"t1_a": comment("t1_a")}
        reg = registry(fake_tool("search", lambda c, a: {"comments": [{"id": "t1_a"}]}))
        script = fake.Script(fake.turn("Let me look.", fake.tool_use("search", {"queries": ["pastrami"]})),
                             fake.turn("Katz's is the one [c:t1_a]."))
        seen = []
        with fake.FakeAnthropic(answer=script) as api, mock.patch.object(loop, "BASE_URL", api.base_url):
            self.api = api
            res = loop.ask(SUB, QUESTION, settings=loop.Settings(key=KEY), registry=reg, store=self.store,
                           ledger=self.ledger, **(dict(on_event=seen.append) if kw.get("watch") else {}))
        return res, seen

    def test_a_watcher_sees_each_round_and_the_answers_words(self):
        res, seen = self.run_script(watch=True)
        self.assertEqual(res.answer, "Katz's is the one [c:t1_a].")
        self.assertEqual([e["type"] for e in seen if e["type"] != "text"],
                         ["round", "tools", "steps", "round"])
        self.assertEqual([e["n"] for e in seen if e["type"] == "round"], [1, 2])
        # Each round's text, as it came: the first round's was a preamble.
        rounds, text = [], None
        for e in seen:
            if e["type"] == "round":
                text = []
                rounds.append(text)
            elif e["type"] == "text":
                text.append(e["text"])
        self.assertEqual(["".join(r) for r in rounds], ["Let me look.", "Katz's is the one [c:t1_a]."])
        self.assertGreater(len(rounds[1]), 1)       # in pieces, not whole
        tools_event = next(e for e in seen if e["type"] == "tools")
        self.assertEqual(tools_event["calls"], [{"tool": "search", "args": {"queries": ["pastrami"]}}])
        steps = next(e for e in seen if e["type"] == "steps")["steps"]
        self.assertEqual(set(steps[0]), {"tool", "args", "ms", "summary", "error"})
        self.assertTrue(all(r.get("stream") for r in self.api.requests))

    def test_the_answer_is_the_same_watched_or_not(self):
        watched, _ = self.run_script(watch=True)
        plain, seen = self.run_script()
        self.assertEqual(seen, [])
        self.assertFalse(any(r.get("stream") for r in self.api.requests))
        for field in ("answer", "outcome", "citations", "rounds", "usd"):
            self.assertEqual(getattr(watched, field), getattr(plain, field), field)
        self.assertEqual([s["tool"] for s in watched.steps], [s["tool"] for s in plain.steps])

    def test_a_watcher_that_fails_does_not_fail_the_question(self):
        def broken(event):
            raise RuntimeError("the reader's connection is gone")
        script = fake.Script(fake.turn("Nothing in the data says."))
        with fake.FakeAnthropic(answer=script) as api, mock.patch.object(loop, "BASE_URL", api.base_url), \
                self.assertLogs("uvicorn.error", "ERROR"):
            res = loop.ask(SUB, QUESTION, settings=loop.Settings(key=KEY), registry=registry(),
                           store=self.store, ledger=self.ledger, on_event=broken)
        self.assertEqual(res.answer, "Nothing in the data says.")

    def test_a_stream_past_its_time_is_a_timeout(self):
        script = fake.Script(fake.turn("An answer that takes far too long to arrive."))
        with fake.FakeAnthropic(answer=script) as api, mock.patch.object(loop, "BASE_URL", api.base_url), \
                mock.patch.object(loop, "CALL_TIMEOUT", 0.2), self.assertLogs("uvicorn.error", "WARNING"):
            api.event_delay = 0.15
            with self.assertRaises(loop.Failed):
                loop.ask(SUB, QUESTION, settings=loop.Settings(key=KEY), registry=registry(),
                         store=self.store, ledger=self.ledger, on_event=lambda e: None)


class StreamEndpoint(EndpointCase):
    def test_streams_progress_then_the_checked_answer(self):
        script = fake.Script(fake.turn(fake.tool_use("search")), fake.turn("Katz's [c:t1_a] and [c:t1_nope]."))
        r = self.post(QUESTION, script, query="stream=true")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.headers["content-type"].startswith("text/event-stream"))
        self.assertNotIn("content-encoding", r.headers)
        self.assertEqual(r.headers["cache-control"], "no-store")
        events = events_of(r)
        self.assertEqual([e["type"] for e in events if e["type"] != "text"],
                         ["round", "tools", "steps", "round", "done"])
        said = "".join(e["text"] for e in events if e["type"] == "text")
        self.assertEqual(said, "Katz's [c:t1_a] and [c:t1_nope].")
        reply = events[-1]["reply"]
        # Only `done` has the citations checked: the one never shown is gone.
        self.assertEqual(reply["answer"], "Katz's [c:t1_a] and.")
        self.assertEqual(set(reply), {"answer", "outcome", "citations", "places", "steps", "usage", "notes"})
        self.assertIn("t1_a", reply["citations"])
        self.assertEqual(len(self.store.rows), 1)

    def test_the_trace_rides_in_done(self):
        r = self.post(QUESTION, query="stream=true&trace=true")
        self.assertIn("trace", events_of(r)[-1]["reply"])

    def test_a_failure_is_an_error_event(self):
        script = fake.Script(fake.error(400, "invalid_request_error"))
        with self.assertLogs("uvicorn.error", "WARNING"):
            r = self.post(QUESTION, script, query="stream=true")
        self.assertEqual(r.status_code, 200)
        last = events_of(r)[-1]
        self.assertEqual((last["type"], last["status"]), ("error", 502))
        self.assertIn("could not be reached", last["detail"])

    def test_the_gates_answer_before_any_stream(self):
        r = self.post([{"role": "user", "content": "   "}], query="stream=true")
        self.assertEqual(r.status_code, 422)
        with mock.patch.object(ask_routes, "RATE", ratelimit.Window([(0, 60)])):
            r = self.post(QUESTION, query="stream=true")
        self.assertEqual(r.status_code, 429)
        self.assertEqual(r.headers["retry-after"], "60")
        self.assertEqual(self.api.requests, [])

    def test_the_slot_comes_back(self):
        with mock.patch.object(ask_routes, "SLOTS", ask_routes.threading.BoundedSemaphore(1)):
            for _ in range(3):
                r = self.post(QUESTION, query="stream=true")
                self.assertEqual(events_of(r)[-1]["type"], "done", r.text)
                # The worker releases after its last event; give it a moment.
                deadline = time.monotonic() + 2
                while not ask_routes.SLOTS.acquire(blocking=False):
                    self.assertLess(time.monotonic(), deadline, "the slot was never released")
                    time.sleep(0.01)
                ask_routes.SLOTS.release()
        self.assertEqual(ask_routes.RUNNING._by, {})

    def test_a_refused_rate_does_not_keep_the_slot(self):
        with mock.patch.object(ask_routes, "SLOTS", ask_routes.threading.BoundedSemaphore(1)), \
                mock.patch.object(ask_routes, "RATE", ratelimit.Window([(0, 60)])):
            for query in ("stream=true", None):
                self.assertEqual(self.post(QUESTION, query=query).status_code, 429)
            self.assertTrue(ask_routes.SLOTS.acquire(blocking=False))
            ask_routes.SLOTS.release()


# --------------------------------------------------------------- scan
def row(n, body, person=None, score=1):
    return {"id": f"t1_c{n}", "score": score, "created_utc": dt.datetime(2026, 10, 1, tzinfo=dt.timezone.utc),
            "body_chars": len(body), "body": body, "person": person or f"u{n}", "total": 0}


class Quotes(unittest.TestCase):
    BODY = ("Great spot.  I’d reserve a table for yourself at Via Carota as the bar area can get "
            "tight if you order more than one thing. Bar Pisellino next door is good for a drink before.")

    def test_the_comments_own_words_are_kept(self):
        self.assertEqual(scan._checked_quote("i'd reserve a table for yourself at via carota", self.BODY),
                         "i'd reserve a table for yourself at via carota")

    def test_a_near_quote_becomes_the_comments_words(self):
        got = scan._checked_quote("reserve a table for yourself at via carota since the bar gets tight",
                                  self.BODY)
        self.assertIn("reserve a table for yourself at Via Carota as the bar area", got)

    def test_the_readers_own_wording_is_refused(self):
        self.assertIsNone(scan._checked_quote("The bar is cramped and bad for solo diners", self.BODY))
        self.assertIsNone(scan._checked_quote("", self.BODY))
        self.assertIsNone(scan._checked_quote("tight", self.BODY))       # too short to be evidence


class Picking(unittest.TestCase):
    def test_both_sides_are_shown(self):
        found = [(row(i, "x", score=100 - i), 0, "yes", "q") for i in range(40)]
        found += [(row(50, "x", score=1), 0, "no", "q"), (row(51, "x", score=0), 0, "no", "q")]
        picked = scan._pick(found, 6)
        self.assertEqual([says for _, _, says, _ in picked], ["yes"] * 4 + ["no"] * 2)
        self.assertEqual(picked[0][0]["id"], "t1_c0")                   # the most upvoted yes first
        self.assertEqual(len(scan._pick(found[:2], 6)), 2)


class ScanCase(unittest.TestCase):
    """scan.run with the database and the reader faked. The reader's answer
    is made from the request, by `finder`: {comment number: (says, quote)}
    for the first question, or {(comment number, question number): ...}."""

    def setUp(self):
        self.rows = {}
        self.queries = []
        self.finder = lambda name, numbered: {}
        self.sess = session.Session(sub=SUB, model_key=KEY)
        self.patches = [
            mock.patch.object(scan, "bounded", lambda ctx: contextlib.nullcontext(object())),
            mock.patch.object(scan, "_vector", lambda ctx, q: (None, "the question could not be embedded")),
            mock.patch.object(scan, "fetch_all", self.fetch),
            mock.patch.object(place, "resolve", self.resolve),
            mock.patch.object(place, "names", lambda conn, sub: mock.Mock(places={})),
            mock.patch.object(scan.queries, "v6_ready", lambda conn, fetch: True),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def resolve(self, conn, sub, ref):
        if ref in self.rows:
            return ref, None
        return None, {"asked": ref, "status": "unknown", "candidates": []}

    def fetch(self, conn, sql, params):
        self.queries.append((sql, dict(params)))
        rows = self.rows[params["key"]]
        if "set_ids" in params:
            rows = [r for r in rows if r["id"] in params["set_ids"]]
        return [dict(r, total=len(rows)) for r in rows[:params["k"]]]

    def answer(self, body):
        text = body["messages"][0]["content"]
        name = text.split("\n", 1)[0].removeprefix("Restaurant: ")
        numbered = {int(m[1]): m[2] for m in re.finditer(r"^\[(\d+)\] \([^)]*\) (.*)$", text, re.M)}
        self.asked = re.findall(r"^(\d)\. (.*)$", text, re.M)
        found = self.finder(name, numbered)
        if isinstance(found, tuple):
            return found
        keyed = {(k if isinstance(k, tuple) else (k, 1)): v for k, v in found.items()}
        return 200, fake.message(json.dumps({"findings": [{"n": n, "q": qn, "says": s, "quote": q}
                                                          for (n, qn), (s, q) in keyed.items()]}))

    def scan(self, args, seconds=10):
        with fake.FakeAnthropic(answer=self.answer) as api, mock.patch.object(loop, "BASE_URL", api.base_url):
            self.api = api
            return scan.run(self.sess.call(time.monotonic() + seconds), args)


class Scans(ScanCase):
    def test_people_are_counted_and_quotes_checked(self):
        self.rows["via carota"] = [
            row(1, "If you're going solo there are almost always seats at the bar.", "ann", 123),
            row(2, "Solo diner here, sat at the bar, walked right in.", "ann", 5),
            row(3, "I'd reserve a table for yourself, the bar area gets tight.", "bo", 6),
            row(4, "The cacio e pepe is great.", "cy", 50),
            row(5, "Went alone last week and loved the counter seats.", "di", 2),
        ]
        self.finder = lambda name, numbered: {
            1: ("yes", "going solo there are almost always seats at the bar"),
            2: ("yes", "Solo diner here, sat at the bar"),
            3: ("mixed", "I'd reserve a table for yourself, the bar area gets tight."),
            5: ("yes", "It is wonderful for solo diners"),                  # not the comment's words
            9: ("yes", "no such comment"),
        }
        out = self.scan({"places": ["via carota"], "questions": ["Is it good for eating alone at the bar?"]})
        p = out["places"][0]
        self.assertEqual((p["entity_key"], p["name"], p["comments"], p["read"]), ("via carota", "Via Carota", 5, 5))
        (a,) = p["answers"]
        self.assertEqual(a["question"], "Is it good for eating alone at the bar?")
        self.assertEqual(a["people"], {"yes": 1, "no": 0, "mixed": 1, "info": 0})   # ann twice is one person
        self.assertEqual([(e["id"], e["says"]) for e in a["evidence"]],
                         [("t1_c1", "yes"), ("t1_c2", "yes"), ("t1_c3", "mixed")])
        self.assertNotIn("sample", p)
        self.assertEqual(out["scan"]["batches"], 1)
        self.assertGreater(self.sess.spent("scan"), 0)
        # What the reader was sent: the place, the question and numbered comments, nothing else.
        sent = self.api.requests[0]
        self.assertEqual(sent["model"], "claude-haiku-5-5")
        self.assertEqual(sent["output_config"]["format"]["type"], "json_schema")
        self.assertIn("[4] (2026-10-01, 50 upvotes) The cacio e pepe is great.", sent["messages"][0]["content"])
        # Its ids can be cited: the loop finds them where it looks for ids.
        ids = loop._Ordered()
        loop.harvest(out, ids)
        self.assertEqual(set(ids), {"via carota", "t1_c1", "t1_c2", "t1_c3"})

    def test_a_sample_says_so_and_batches_run_together(self):
        self.rows["katzs"] = [row(i, f"comment {i} about the line") for i in range(1, 251)]
        self.finder = lambda name, numbered: {n: ("info", text) for n, text in numbered.items() if n % 50 == 0}
        out = self.scan({"places": ["katzs"], "questions": ["How long is the line?"], "per_place": 60,
                         "evidence_per_question": 2})
        p = out["places"][0]
        self.assertEqual((p["comments"], p["read"], p["sample"]), (250, 60, True))
        self.assertEqual(out["scan"]["batches"], 3)
        self.assertEqual(len(self.api.requests), 3)
        self.assertEqual(p["answers"][0]["people"]["info"], 1)
        self.assertIn("most upvoted were read", " ".join(out["notes"]))

    def test_several_questions_are_read_in_one_pass(self):
        self.rows["a"] = [
            row(1, "We brought ten people for a birthday and they gave us the back room.", "ann"),
            row(2, "It is very loud, we had to shout across the table.", "bo"),
            row(3, "Loud but the big round table worked for our group of eight.", "cy"),
        ]
        self.finder = lambda name, numbered: {
            (1, 1): ("yes", "We brought ten people for a birthday and they gave us the back room."),
            (3, 1): ("yes", "the big round table worked for our group of eight"),
            (2, 2): ("no", "It is very loud, we had to shout across the table."),
            (3, 2): ("no", "Loud but the big round table worked"),
            (3, 3): ("yes", "there is no third question"),
            (3, 0): ("yes", "nor a question nought"),
        }
        out = self.scan({"places": ["a"], "questions": ["Is it good for a group of eight or more?",
                                                         "Is it quiet enough to talk?"]})
        self.assertEqual(len(self.api.requests), 1)             # one reading for both
        self.assertEqual(self.asked, [("1", "Is it good for a group of eight or more?"),
                                      ("2", "Is it quiet enough to talk?")])
        group, quiet = out["places"][0]["answers"]
        self.assertEqual((group["people"]["yes"], group["people"]["no"]), (2, 0))
        self.assertEqual((quiet["people"]["yes"], quiet["people"]["no"]), (0, 2))
        self.assertEqual([e["id"] for e in quiet["evidence"]], ["t1_c2", "t1_c3"])

    def test_a_lone_question_is_taken_too(self):
        self.rows["a"] = [row(1, "fine for one at the bar")]
        self.finder = lambda name, numbered: {1: ("yes", "fine for one at the bar")}
        out = self.scan({"places": ["a"], "question": "Can one person eat at the bar?"})
        self.assertEqual(out["places"][0]["answers"][0]["people"]["yes"], 1)

    def test_a_batch_turned_away_for_the_rate_is_tried_again(self):
        self.rows["a"] = [row(1, "fine for one at the bar")]
        calls = []

        def finder(name, numbered):
            calls.append(1)
            return fake.error(429, "rate_limit_error") if len(calls) == 1 else {1: ("yes", "fine for one at the bar")}
        self.finder = finder
        with mock.patch.object(scan, "RETRY_WAIT", 0.05):
            out = self.scan({"places": ["a"], "questions": ["Can one person eat at the bar?"]})
        self.assertEqual(len(calls), 2)
        self.assertEqual(out["scan"]["failed"], 0)
        self.assertEqual(out["places"][0]["answers"][0]["people"]["yes"], 1)

    def test_reader_calls_wait_their_turn(self):
        self.rows["a"] = [row(i, f"comment {i}") for i in range(1, 101)]
        running, most = [0], [0]
        lock = scan.threading.Lock()

        def finder(name, numbered):
            with lock:
                running[0] += 1
                most[0] = max(most[0], running[0])
            time.sleep(0.05)
            with lock:
                running[0] -= 1
            return {}
        self.finder = finder
        with mock.patch.object(scan, "SLOTS", scan.threading.BoundedSemaphore(2)):
            out = self.scan({"places": ["a"], "questions": ["Is it good for groups?"], "per_place": 100})
        self.assertEqual(out["scan"]["batches"], 5)
        self.assertLessEqual(most[0], 2)

    def test_stances_and_firsthand_narrow_what_is_read(self):
        self.rows["a"] = [row(1, "fine for one at the bar")]
        out = self.scan({"places": ["a"], "questions": ["Can one person eat at the bar?"],
                         "stances": ["pos", "neg", "pos"], "firsthand": True, "since": "2026-01"})
        sql, params = self.queries[0]
        self.assertEqual(params["stances"], ["pos", "neg"])
        self.assertIn("= any(%(stances)s)", sql)
        self.assertIn("m.experience = 'firsthand'", sql)
        self.assertIn("c.created_utc >= %(since)s", sql)
        self.assertEqual(out["filters"], {"stances": ["pos", "neg"], "firsthand": True, "since": "2026-01-01"})

    def test_unnarrowed_reads_every_mention(self):
        self.rows["a"] = [row(1, "fine for one at the bar")]
        out = self.scan({"places": ["a"], "questions": ["Can one person eat at the bar?"],
                         "stances": list(scan.STANCES)})                 # every stance is no filter
        sql, params = self.queries[0]
        self.assertNotIn("stances", params)
        self.assertNotIn("from mentions m", sql)
        self.assertNotIn("set_ids", sql)
        self.assertNotIn("filters", out)

    def test_a_saved_set_is_what_gets_read(self):
        self.rows["a"] = [row(i, f"comment {i} on gluten") for i in range(1, 6)]
        self.sess.save_set([("comment_id", "text"), ("entity_key", "text")], [("t1_c2", "a"), ("t1_c4", "a"), ("t1_c2", "b"),
                                                          (None, "a")], "a search for gluten")
        self.sess.save_set([("entity_key", "text"), ("people", "int4")], [("a", 3)], "a count by place")
        self.finder = lambda name, numbered: {n: ("yes", text) for n, text in numbered.items()}
        call_args = {"places": ["a"], "questions": ["Is there gluten-free food?"], "within_set": "s1"}
        out = self.scan(call_args)
        p = out["places"][0]
        self.assertEqual(self.queries[0][1]["set_ids"], ["t1_c2", "t1_c4"])
        self.assertEqual((p["comments"], p["read"]), (2, 2))
        self.assertEqual({e["id"] for e in p["answers"][0]["evidence"]}, {"t1_c2", "t1_c4"})
        self.assertEqual(out["filters"], {"within_set": "s1"})
        for bad, why in (("s2", "no comment_id column"), ("s9", "no saved set named"), (7, "set name")):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, why):
                self.scan(dict(call_args, within_set=bad))

    def test_filters_that_leave_nothing_say_so(self):
        self.rows["a"] = []
        out = self.scan({"places": ["a"], "questions": ["Is there gluten-free food?"], "stances": ["neg"]})
        self.assertIn("pass the filters", out["places"][0]["note"])
        for bad in ([], ["good"], "pos"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.scan({"places": ["a"], "questions": ["Is there gluten-free food?"], "stances": bad})

    def test_nobody_spoke_to_it_is_unverified_not_no(self):
        self.rows["margon"] = [row(1, "Great cuban sandwich near Times Square.")]
        self.rows["empty"] = []
        out = self.scan({"places": ["margon", "empty", "no such place"], "questions": ["Is it near Penn Station?"]})
        margon, empty = out["places"]
        self.assertEqual(margon["answers"][0]["evidence"], [])
        self.assertIn("unverified, not a no", margon["answers"][0]["note"])
        self.assertIn("No comments mention", empty["note"])
        self.assertEqual(out["unknown"][0]["asked"], "no such place")
        self.assertEqual(len(self.api.requests), 1)                  # nothing to read for the empty place

    def test_a_failed_batch_is_reported_and_the_rest_stands(self):
        self.rows["a"] = [row(i, f"the bar is fine for one, visit {i}") for i in range(1, 41)]

        def finder(name, numbered):
            if 21 in numbered:
                return fake.error(529, "overloaded_error")
            return {1: ("yes", "the bar is fine for one")}
        self.finder = finder
        with self.assertLogs("uvicorn.error", "WARNING"):
            out = self.scan({"places": ["a"], "questions": ["Can one person eat at the bar?"]})
        p = out["places"][0]
        self.assertEqual((p["read"], p["not_read"]), (20, 20))
        self.assertEqual(p["not_read_because"], ["the reader did not answer in time"])
        self.assertEqual(out["scan"]["failed"], 1)

    def test_every_batch_failing_is_an_error_the_model_can_act_on(self):
        self.rows["a"] = [row(1, "fine")]
        self.finder = lambda name, numbered: fake.error(529, "overloaded_error")
        with self.assertLogs("uvicorn.error", "WARNING"), self.assertRaises(ValueError):
            self.scan({"places": ["a"], "questions": ["Is it good for groups?"]})

    def test_an_unusable_answer_is_a_failed_batch(self):
        self.rows["a"] = [row(1, "fine"), ]
        self.rows["b"] = [row(2, "the bar is fine for one")]
        self.finder = lambda name, numbered: ((200, fake.message("not json")) if name == "A"
                                              else {1: ("yes", "the bar is fine for one")})
        out = self.scan({"places": ["a", "b"], "questions": ["Can one person eat at the bar?"]})
        a, b = out["places"]
        self.assertEqual(a["not_read_because"], ["the reader's answer was unusable (invalid_json)"])
        self.assertEqual(b["answers"][0]["people"]["yes"], 1)

    def test_the_spending_cap_holds(self):
        self.rows["a"] = [row(i, "x" * 1000) for i in range(1, 101)]
        with mock.patch.object(scan, "SCAN_USD", 0.004):
            out = self.scan({"places": ["a"], "questions": ["Is it good for groups?"], "per_place": 100})
        p = out["places"][0]
        self.assertLess(p["read"], 100)
        self.assertEqual(p["read"] + p["not_read"], 100)
        self.assertIn("used what it may spend", " ".join(out["notes"]))
        self.assertLessEqual(self.sess.spent("scan"), 0.004)

    def test_bad_arguments(self):
        self.rows["a"] = []
        for args in ({"questions": ["Is it good for groups?"]},
                     {"places": [], "questions": ["Is it good for groups?"]},
                     {"places": ["a"]},
                     {"places": ["a"], "questions": ["hm"]},
                     {"places": ["a"], "questions": []},
                     {"places": ["a"], "questions": [f"Is it good for groups of {i}?" for i in range(5)]},
                     {"places": [str(i) for i in range(7)], "questions": ["Is it good for groups?"]},
                     {"places": ["a"], "questions": ["Is it good for groups?"], "since": "last year"}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.scan(args)

    def test_no_key_means_unavailable(self):
        self.sess = session.Session(sub=SUB)
        self.rows["a"] = [row(1, "fine")]
        with self.assertRaises(tools.ToolUnavailable):
            self.scan({"places": ["a"], "questions": ["Is it good for groups?"]})

    def test_a_refused_key_takes_the_tool_out(self):
        self.rows["a"] = [row(1, "fine")]
        self.finder = lambda name, numbered: fake.error(401, "authentication_error")
        with self.assertLogs("uvicorn.error", "WARNING"), self.assertRaises(tools.ToolUnavailable):
            self.scan({"places": ["a"], "questions": ["Is it good for groups?"]})


class ScanInTheLoop(LoopCase):
    def test_the_real_tool_list_ends_with_scan(self):
        self.assertEqual(tools.MODULES[-1], "scan")
        self.assertNotIn("scan", tools.REQUIRED)
        reg = tools.Registry([scan])
        self.assertEqual(reg.definitions()[0]["name"], "scan")

    def test_the_session_carries_the_key_to_tools(self):
        got = {}

        def peek(ctx, args):
            got["key"] = ctx.model_key
            return {}
        self.ask(fake.Script(fake.turn(fake.tool_use("peek")), fake.turn("ok")), registry(fake_tool("peek", peek)))
        self.assertEqual(got["key"], KEY)


if __name__ == "__main__":
    unittest.main()
