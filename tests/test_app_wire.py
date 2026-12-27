"""The trip an answer makes to the browser (app/wire.py): named, packed once,
not sent twice, and sent only once the route has let go of everything. And the
built page's files (app/pages.py). No database."""

import asyncio
import gzip
import json
import os
import tempfile
import unittest
from unittest import mock

from fastapi import BackgroundTasks, Depends, FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.testclient import TestClient
from starlette.responses import Response

from fakes import ROOT  # noqa: F401  (puts the repo root on sys.path)
from app import pages, ready, wire

LONG = [{"entity_key": f"place {n}", "mentions": n} for n in range(200)]
GZIP = {"Accept-Encoding": "gzip"}
PLAIN = {"Accept-Encoding": "identity"}


class WireCase(unittest.TestCase):
    def setUp(self):
        self.events = events = []
        self.slow = False
        app = FastAPI()

        def lent():
            events.append("lent")
            yield
            events.append("back")

        @app.get("/api/long")
        def long(_=Depends(lent)):
            return JSONResponse(LONG)

        @app.get("/api/short")
        def short():
            return {"ok": True}

        @app.get("/api/kept")
        def kept():
            return JSONResponse(LONG, headers={"Cache-Control": "public, max-age=300"})

        done = ready.Answer(json.dumps(LONG).encode())

        @app.get("/api/finished")
        def finished(request: Request):
            return done.response(request.headers)

        @app.get("/api/named")
        def named():
            return JSONResponse(LONG, headers={"ETag": '"mine"'})

        @app.get("/api/mine")
        def mine():
            return JSONResponse(LONG, headers={"Cache-Control": "no-store"})

        @app.get("/api/broken")
        def broken():
            return JSONResponse(LONG, status_code=503)

        @app.post("/api/long")
        def post():
            return JSONResponse(LONG)

        @app.get("/api/words")
        def words():
            return StreamingResponse(iter(["data: a\n\n", "data: b\n\n"]), media_type="text/event-stream")

        @app.get("/api/nothing")
        def nothing():
            return Response(status_code=204)

        async def after():
            for _ in range(500):
                if "sent" in events:
                    break
                await asyncio.sleep(0.01)
            events.append("after")

        @app.get("/api/later")
        def later(tasks: BackgroundTasks):
            tasks.add_task(after)
            return {"ok": True}

        async def fails():
            await asyncio.sleep(0.01)
            raise ZeroDivisionError

        @app.get("/api/fails-later")
        def fails_later(tasks: BackgroundTasks):
            tasks.add_task(fails)
            return {"ok": True}

        @app.get("/page")
        def page():
            return JSONResponse(LONG)

        inner = app

        async def outer(scope, receive, send):
            async def told(message):
                if message["type"] == "http.response.body":
                    for _ in range(500 if self.slow else 0):
                        if "back" in events:
                            break
                        await asyncio.sleep(0.01)
                    events.append("sent")
                await send(message)
            await wire.Wire(inner)(scope, receive, told)
        self.client = TestClient(outer)

    def test_a_long_answer_is_packed_and_still_the_answer(self):
        r = self.client.get("/api/long", headers=GZIP)
        self.assertEqual(r.headers["content-encoding"], "gzip")
        self.assertEqual(r.json(), LONG)
        self.assertLess(int(r.headers["content-length"]), len(r.content) / 4)
        self.assertIn("Accept-Encoding", r.headers["vary"])

    def test_a_client_that_takes_no_gzip_gets_none(self):
        for header in (PLAIN, {"Accept-Encoding": "gzip;q=0, br"}):
            r = self.client.get("/api/long", headers=header)
            self.assertNotIn("content-encoding", r.headers)
            self.assertEqual(r.json(), LONG)
            self.assertIn("Accept-Encoding", r.headers["vary"])

    def test_a_short_answer_is_left_plain(self):
        r = self.client.get("/api/short", headers=GZIP)
        self.assertNotIn("content-encoding", r.headers)
        self.assertEqual(r.json(), {"ok": True})

    def test_what_comes_finished_is_left_as_it_is(self):
        with mock.patch.object(wire, "pack", side_effect=AssertionError("packed twice")), \
                mock.patch.object(wire, "etag_of", side_effect=AssertionError("named twice")):
            r = self.client.get("/api/finished", headers=GZIP)
            self.assertEqual((r.json(), r.headers["content-encoding"]), (LONG, "gzip"))
            again = self.client.get("/api/finished", headers={**GZIP, "If-None-Match": r.headers["etag"]})
        self.assertEqual((again.status_code, again.content), (304, b""))
        self.assertNotIn("content-encoding", again.headers)
        self.assertEqual(self.client.get("/api/finished", headers=PLAIN).json(), LONG)

    def test_what_is_sent_in_two_forms_says_so(self):
        # A cache on the way would otherwise hand the packed one to a client
        # that cannot read it. What was kept says it itself (app/ready.py).
        done = ready.Answer(json.dumps(LONG).encode())
        for headers in ({"accept-encoding": "gzip"}, {}):
            self.assertEqual(done.response(headers).headers["vary"], "Accept-Encoding")
        self.assertNotIn("vary", ready.Answer(b"{}").response({}).headers)

    def test_a_browser_that_has_it_is_told_so(self):
        for headers in (GZIP, PLAIN):
            first = self.client.get("/api/long", headers=headers)
            again = self.client.get("/api/long", headers={**headers, "If-None-Match": first.headers["etag"]})
            self.assertEqual(again.status_code, 304)
            self.assertEqual(again.content, b"")
            self.assertNotIn("content-length", again.headers)
            self.assertEqual(again.headers["etag"], first.headers["etag"])
            self.assertEqual(again.headers["cache-control"], "no-cache")
        other = self.client.get("/api/long", headers={"If-None-Match": '"something else"'})
        self.assertEqual(other.status_code, 200)

    def test_an_absurd_address_is_turned_away(self):
        self.assertEqual(self.client.get("/api/long?q=" + "x" * 9000).status_code, 414)
        self.assertEqual(self.client.get("/" + "x" * 9000).status_code, 414)
        self.assertNotEqual(self.client.get("/api/long?q=" + "x" * 2000).status_code, 414)

    def test_the_routes_own_words_on_keeping_stand(self):
        self.assertEqual(self.client.get("/api/kept").headers["cache-control"], "public, max-age=300")
        r = self.client.get("/api/named")
        self.assertEqual(r.headers["etag"], '"mine"')
        self.assertEqual(self.client.get("/api/named", headers={"If-None-Match": 'W/"mine"'}).status_code, 304)

    def test_only_a_read_that_worked_is_named(self):
        for r in (self.client.get("/api/mine"), self.client.get("/api/broken"), self.client.post("/api/long"),
                  self.client.get("/page"), self.client.get("/api/nothing")):
            self.assertNotIn("etag", r.headers, r.request.url)
            self.assertNotIn("no-cache", r.headers.get("cache-control", ""))
        # All the same packed, where they are long.
        self.assertEqual(self.client.get("/api/mine", headers=GZIP).headers["content-encoding"], "gzip")
        self.assertEqual(self.client.get("/api/mine", headers={"If-None-Match": "*"}).status_code, 200)

    def test_the_route_lets_go_while_the_answer_is_still_on_its_way(self):
        # A slow phone: nothing of the answer gets through until the route has
        # given its connection back.
        self.slow = True
        self.assertEqual(self.client.get("/api/long").json(), LONG)
        self.assertEqual(self.events, ["lent", "back", "sent"])

    def test_what_is_done_after_an_answer_does_not_hold_it_up(self):
        self.assertEqual(self.client.get("/api/later").json(), {"ok": True})
        self.assertEqual(self.events, ["sent", "after"])

    def test_what_fails_after_an_answer_does_not_take_it_back(self):
        with self.assertRaises(ZeroDivisionError):
            self.client.get("/api/fails-later")
        self.assertEqual(self.events, ["sent"])

    def test_a_stream_is_passed_on_as_it_comes(self):
        r = self.client.get("/api/words", headers=GZIP)
        self.assertEqual(r.text, "data: a\n\ndata: b\n\n")
        self.assertNotIn("content-encoding", r.headers)
        self.assertNotIn("etag", r.headers)
        self.assertGreater(self.events.count("sent"), 2)


class PagesCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.join(tmp.name, "dist")
        os.makedirs(os.path.join(self.root, "assets"))
        with open(os.path.join(tmp.name, "secret.txt"), "w") as f:
            f.write("not for anyone")
        self.write("index.html", b"<div id=root></div>")
        self.write("assets/index-abc.js", b"let a = 1;\n" * 500)
        self.write("assets/index-abc.js.br", b"packed by the build")
        self.write("assets/index-abc.js.gz", gzip.compress(b"let a = 1;\n" * 500))
        self.write("assets/old-abc.css", b"a { color: red }\n" * 500)
        self.write("assets/face-abc.woff2", os.urandom(3000))
        self.write("terms.html", b"terms")
        app = FastAPI()
        self.pages = pages.Pages(self.root)
        app.mount("/", self.pages)
        self.client = TestClient(app)

    def write(self, name, data):
        with open(os.path.join(self.root, name), "wb") as f:
            f.write(data)

    def test_a_hashed_file_is_kept_for_good_and_the_page_for_a_day(self):
        self.assertIn("immutable", self.client.get("/assets/index-abc.js", headers=PLAIN).headers["cache-control"])
        for path in ("/", "/index.html"):
            r = self.client.get(path)
            self.assertEqual((r.text, r.headers["cache-control"]), ("<div id=root></div>", "max-age=86400"))
            self.assertEqual(r.headers["content-type"], "text/html; charset=utf-8")
        self.assertEqual(self.client.get("/terms.html").headers["cache-control"], "public, max-age=3600")

    def test_the_builds_own_copies_are_sent(self):
        # Raw, because the client would try to unpack the pretend brotli.
        with self.client.stream("GET", "/assets/index-abc.js", headers={"Accept-Encoding": "gzip, br"}) as r:
            self.assertEqual(b"".join(r.iter_raw()), b"packed by the build")
            self.assertEqual(r.headers["content-encoding"], "br")
        r = self.client.get("/assets/index-abc.js", headers=GZIP)
        self.assertEqual((r.headers["content-encoding"], r.content), ("gzip", b"let a = 1;\n" * 500))
        self.assertEqual(self.client.get("/assets/index-abc.js", headers=PLAIN).content, b"let a = 1;\n" * 500)
        self.assertEqual(self.client.get("/assets/index-abc.js.br").status_code, 404)

    def test_a_file_the_build_left_plain_is_packed_unless_it_is_dense(self):
        self.assertEqual(self.client.get("/assets/old-abc.css", headers=GZIP).headers["content-encoding"], "gzip")
        r = self.client.get("/assets/face-abc.woff2", headers=GZIP)
        self.assertNotIn("content-encoding", r.headers)
        self.assertEqual(r.headers["content-type"], "font/woff2")

    def test_asked_again_it_says_nothing_changed(self):
        tag = self.client.get("/").headers["etag"]
        r = self.client.get("/", headers={"If-None-Match": tag})
        self.assertEqual((r.status_code, r.content), (304, b""))

    def test_head_and_the_methods_there_are_not(self):
        r = self.client.head("/assets/index-abc.js", headers=GZIP)
        self.assertEqual((r.status_code, r.content), (200, b""))
        self.assertGreater(int(r.headers["content-length"]), 0)

    def test_nothing_outside_is_reachable(self):
        # Asked of the lookup itself, because a client tidies such a path
        # before it sends it, and a server hands it over percent-decoded.
        for path in ("/../secret.txt", "/assets/../../secret.txt", "/assets/../index.html", "/assets", "/assets/",
                     "//index.html", "/index.html/", "/C:/Windows/win.ini", "", "/\\..\\secret.txt"):
            self.assertIsNone(self.pages.find(path), path)
        self.assertEqual(self.client.get("/%2e%2e/secret.txt").status_code, 404)
        self.assertEqual(self.client.post("/").status_code, 405)


if __name__ == "__main__":
    unittest.main()
