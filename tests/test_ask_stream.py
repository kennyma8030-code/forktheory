"""Ask's streamed answers, with the model faked.

The loop tells a watcher what happens as it happens and the route sends that
as server-sent events; nothing about the answer itself may differ from the
plain request.
"""

import json
import time
import unittest
from unittest import mock

import fake_anthropic as fake
from fakes import ROOT  # noqa: F401  (puts the repo root on sys.path)
from test_ask_loop import (KEY, QUESTION, SUB, EndpointCase, LoopCase, comment, fake_tool, registry)

from app import ratelimit
from app.ask import first, look, loop
from app.routers import ask as ask_routes


def events_of(response):
    """The JSON objects of a text/event-stream body, in order."""
    return [json.loads(line[6:]) for line in response.text.split("\n") if line.startswith("data: ")]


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

    def test_the_first_look_is_told_of_before_the_first_round(self):
        """What was looked up before the model was asked shows as it runs,
        like any other lookup, and belongs to no round of the model's."""
        self.store.comments = {"t1_a": comment("t1_a")}
        reg = registry(*[fake_tool(n, lambda c, a: look.Reply("[t1_a] so good", ["t1_a"]))
                         for n in ("find", "place", "comments")])
        seen = []
        with fake.FakeAnthropic(answer=fake.Script(fake.turn("Katz's [c:t1_a]."))) as api, \
                mock.patch.object(loop, "BASE_URL", api.base_url), \
                mock.patch.object(first, "plan", return_value=[("find", {"query": "pastrami"}),
                                                               ("comments", {"about": ["pastrami"]})]):
            res = loop.ask(SUB, QUESTION, settings=loop.Settings(key=KEY), registry=reg, store=self.store,
                           ledger=self.ledger, on_event=seen.append)
        self.assertEqual([e["type"] for e in seen if e["type"] != "text"], ["tools", "steps", "round"])
        self.assertEqual([c["tool"] for c in seen[0]["calls"]], ["find", "comments"])
        self.assertEqual([(s["tool"], s["round"]) for s in res.steps], [("find", 0), ("comments", 0)])
        self.assertEqual(res.rounds, 1)
        # What it showed may be cited, and the question stands after it.
        self.assertEqual(res.answer, "Katz's [c:t1_a].")
        sent = api.requests[0]["messages"][0]["content"]
        text = sent if isinstance(sent, str) else "\n".join(b["text"] for b in sent)
        self.assertIn("[t1_a] so good", text)
        self.assertTrue(text.endswith(QUESTION[0]["content"]))

    def test_a_first_look_that_finds_nothing_or_breaks_leaves_the_question(self):
        def broken(ctx, args):
            raise KeyError("arrays")
        reg = registry(*[fake_tool(n, broken) for n in ("find", "place", "comments")])
        script = fake.Script(fake.turn("Nothing in the data says."))
        with fake.FakeAnthropic(answer=script) as api, mock.patch.object(loop, "BASE_URL", api.base_url), \
                mock.patch.object(first, "plan", return_value=[("find", {"query": "pastrami"})]), \
                self.assertLogs("uvicorn.error", "ERROR"):
            res = loop.ask(SUB, QUESTION, settings=loop.Settings(key=KEY), registry=reg, store=self.store,
                           ledger=self.ledger)
        self.assertEqual(res.answer, "Nothing in the data says.")
        self.assertEqual(api.requests[0]["messages"], QUESTION)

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
