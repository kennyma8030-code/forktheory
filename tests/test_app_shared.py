"""One answer for everybody who asks the same thing (app/shared.py): asked
of the route once, sent while the next is made, never anyone's own, and never
a way past the gate. No database."""

import asyncio
import gzip
import json
import os
import re
import unittest

from fakes import ROOT
from app import main, ratelimit, auth
from app.shared import RETRY, STALE, Keep, Shared
from app.wire import Wire

BIG = json.dumps([{"entity_key": f"place {n}"} for n in range(300)]).encode()


class Routes:
    """What the middleware wraps: answers with `status` and `body`, counts,
    and can be held up until told to go on."""

    def __init__(self):
        self.asked = []
        self.status, self.body, self.headers, self.gate, self.fails = 200, BIG, [], None, None

    async def __call__(self, scope, receive, send):
        self.asked.append(scope)
        body = self.body
        if self.gate:
            await self.gate.wait()
        if self.fails:
            raise self.fails
        await send({"type": "http.response.start", "status": self.status,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()), *self.headers]})
        await send({"type": "http.response.body", "body": body})


async def ask(app, path="/api/names", query=b"", method="GET", **headers):
    out = {"headers": {}, "body": b""}
    sent = [(k.replace("_", "-").encode(), v.encode()) for k, v in headers.items()]

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        if message["type"] == "http.response.start":
            out["status"] = message["status"]
            out["headers"] = {k.decode().lower(): v.decode() for k, v in message["headers"]}
        else:
            out["body"] += message.get("body", b"")

    await app({"type": "http", "method": method, "path": path, "query_string": query, "headers": sent}, receive, send)
    if out["headers"].get("content-encoding") == "gzip":
        assert int(out["headers"]["content-length"]) == len(out["body"])
        out["body"] = gzip.decompress(out["body"])
    return out


async def settle():
    for _ in range(200):
        await asyncio.sleep(0.001)
        if len(asyncio.all_tasks()) == 1:
            return


class SharedCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = 1000.0
        self.routes = Routes()
        self.keep = Keep({"/api/names": (60.0, STALE), "/api/ledger": (60.0, STALE)}, clock=lambda: self.now)
        self.app = Shared(self.routes, self.keep)

    async def test_readers_who_arrive_together_cost_one_question(self):
        self.routes.gate = asyncio.Event()
        asking = [asyncio.create_task(ask(self.app, accept_encoding="gzip")) for _ in range(20)]
        await asyncio.sleep(0.01)
        self.routes.gate.set()
        answers = await asyncio.gather(*asking)
        self.assertEqual(len(self.routes.asked), 1)
        self.assertTrue(all(a["body"] == BIG and a["status"] == 200 for a in answers))

    async def test_a_kept_answer_is_sent_packed_or_plain_as_asked(self):
        packed = await ask(self.app, accept_encoding="gzip, br")
        plain = await ask(self.app)
        self.assertEqual(packed["headers"]["content-encoding"], "gzip")
        self.assertNotIn("content-encoding", plain["headers"])
        self.assertEqual(plain["headers"]["content-length"], str(len(BIG)))
        self.assertEqual(packed["body"], plain["body"])
        self.assertEqual(packed["headers"]["etag"], plain["headers"]["etag"])
        self.assertIn("Accept-Encoding", plain["headers"]["vary"])
        self.assertEqual(len(self.routes.asked), 1)

    async def test_another_question_is_another_answer(self):
        await ask(self.app, query=b"subreddit=a")
        await ask(self.app, query=b"subreddit=b")
        self.assertEqual(len(self.routes.asked), 2)

    async def test_an_old_answer_is_sent_while_the_next_is_made(self):
        await ask(self.app)
        self.routes.body = b'"new"'
        self.now += 61
        self.assertEqual((await ask(self.app))["body"], BIG)
        await settle()
        self.assertEqual((await ask(self.app))["body"], b'"new"')
        self.assertEqual(len(self.routes.asked), 2)

    async def test_an_answer_says_how_old_it_is(self):
        self.assertEqual((await ask(self.app))["headers"]["age"], "0")
        self.now += 3600
        self.assertEqual((await ask(self.app))["headers"]["age"], "3600")
        await settle()
        self.assertEqual((await ask(self.app))["headers"]["age"], "0")

    async def test_one_far_too_old_is_not_sent(self):
        await ask(self.app)
        self.routes.body = b'"new"'
        self.now += 61 + STALE
        self.assertEqual((await ask(self.app))["body"], b'"new"')

    async def test_what_is_open_now_is_never_sent_late(self):
        await ask(self.app, "/api/ledger", b"window=365&open_now=true")
        self.routes.body = b'"new"'
        self.now += 61
        self.assertEqual((await ask(self.app, "/api/ledger", b"window=365&open_now=true"))["body"], b'"new"')

    async def test_a_failure_leaves_the_old_answer_and_is_not_repeated_at_once(self):
        await ask(self.app)
        self.now += 61
        for broken in ({"status": 503}, {"fails": RuntimeError("database")}):
            self.routes.status, self.routes.fails = broken.get("status", 200), broken.get("fails")
            before = len(self.routes.asked)
            for _ in range(5):
                self.assertEqual((await ask(self.app))["body"], BIG)
                await settle()
            self.assertEqual(len(self.routes.asked), before + 1)
            self.now += RETRY + 1
        self.routes.status, self.routes.fails, self.routes.body = 200, None, b'"new"'
        await ask(self.app)
        await settle()
        self.assertEqual((await ask(self.app))["body"], b'"new"')

    async def test_a_failure_with_nothing_kept_is_told_and_not_kept(self):
        self.routes.status = 503
        self.assertEqual((await ask(self.app))["status"], 503)
        self.routes.status, self.routes.fails = 200, RuntimeError("database")
        with self.assertRaises(RuntimeError):
            await ask(self.app)
        self.routes.fails = None
        self.assertEqual((await ask(self.app))["status"], 200)
        self.assertEqual(len(self.routes.asked), 3)

    async def test_one_who_hangs_up_takes_nobody_elses_answer_along(self):
        self.routes.gate = asyncio.Event()
        first, second = (asyncio.create_task(ask(self.app)) for _ in range(2))
        await asyncio.sleep(0.01)
        first.cancel()
        await asyncio.sleep(0.01)
        self.routes.gate.set()
        self.assertEqual((await second)["body"], BIG)
        self.assertEqual(len(self.routes.asked), 1)

    async def test_the_route_is_not_told_who_is_asking(self):
        await ask(self.app, cookie="fs_session=me", authorization="Bearer me", if_none_match='"x"', accept="application/json")
        self.assertEqual(self.routes.asked[0]["headers"], [(b"accept", b"application/json")])

    async def test_a_readers_own_answer_is_not_kept(self):
        self.routes.headers = [(b"cache-control", b"no-store")]
        await ask(self.app)
        await ask(self.app)
        self.assertEqual(len(self.routes.asked), 2)

    async def test_other_paths_and_writes_go_straight_through(self):
        for path, method in (("/api/me", "GET"), ("/api/names", "POST"), ("/", "GET")):
            await ask(self.app, path, method=method, cookie="c")
            await ask(self.app, path, method=method, cookie="c")
        self.assertEqual(len(self.routes.asked), 6)
        self.assertIn((b"cookie", b"c"), self.routes.asked[0]["headers"])

    def test_nothing_that_holds_a_comment_is_kept(self):
        # A comment found deleted has to lose its link at once.
        for path in ("/api/restaurants/katzs", "/api/restaurants/katzs/mentions", "/api/restaurants/katzs/voices",
                     "/api/feed", "/api/search/query", "/api/search/comments"):
            self.assertIsNone(Keep().times(path), path)

    async def test_it_keeps_no_more_than_it_may(self):
        self.keep.limit = 4000
        for n in range(20):
            self.routes.body = os.urandom(600).hex().encode()
            await ask(self.app, query=b"n=%d" % n)
        self.assertLessEqual(self.keep._size, 4000)
        self.assertEqual(self.keep._size, sum(a.size() for a in self.keep._by.values()))
        self.assertGreater(len(self.keep._by), 1)

    async def test_a_browser_that_has_it_is_told_so(self):
        app = Wire(self.app)
        first = await ask(app, accept_encoding="gzip")
        again = await ask(app, accept_encoding="gzip", if_none_match=first["headers"]["etag"])
        self.assertEqual((again["status"], again["body"]), (304, b""))
        # The very name Wire gives the same bytes from a route that is not shared.
        other = await ask(Wire(self.routes), "/api/other", accept_encoding="gzip")
        self.assertEqual(other["headers"]["etag"], first["headers"]["etag"])

    async def test_a_worker_makes_the_first_screen_ready(self):
        await self.keep.warm(None, [("/api/ledger", {"window": 365, "limit": 50}), ("/api/names", {"v": 3})])
        await ask(self.app, "/api/ledger", b"window=365&limit=50")
        await ask(self.app, "/api/names", b"v=3")
        self.assertEqual(len(self.routes.asked), 2)


class WiringCase(unittest.TestCase):
    def test_kept_answers_are_behind_the_gate_and_the_limit(self):
        order = [m.cls for m in main.app.user_middleware]
        self.assertEqual(order[-3:], [auth.SignInGate, ratelimit.ReadLimit, Shared])

    def test_the_first_screen_is_what_the_page_asks_for(self):
        """The page's own test (frontend/tests/keep.test.ts) says which
        addresses it opens with; these have to be the same letter for letter."""
        with open(os.path.join(ROOT, "frontend", "tests", "keep.test.ts"), encoding="utf-8") as f:
            page = f.read()
        from urllib.parse import urlencode
        for path, params in main.FIRST_SCREEN[:2]:
            self.assertIn(f'"{path}?{urlencode(params)}"', page)
        with open(os.path.join(ROOT, "frontend", "src", "lib", "paths.ts"), encoding="utf-8") as f:
            paths = f.read()
        for path, params in main.FIRST_SCREEN[2:6]:
            self.assertTrue(re.search(re.escape(f'"{path}' + (f"?{urlencode(params)}" if params else "") + '"'), paths), path)


if __name__ == "__main__":
    unittest.main()
