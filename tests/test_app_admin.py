"""The admin refresh: the site asks for it and the poller does it."""

import http.client
import io
import threading
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

import uvicorn
from fastapi import BackgroundTasks

from apptest import AppCase
import pgtest
import poller
import refresh
from app import locks, main
from app.routers import admin


class AdminRefresh(AppCase):
    def setUp(self):
        self._tok = mock.patch.object(admin, "ADMIN_TOKEN", "s3cret")
        self._tok.start()
        self.q("truncate refresh_request")
        self.poller = pgtest.connect()

    def tearDown(self):
        self._tok.stop()
        self.poller.close()
        super().tearDown()

    def post(self):
        r = self.client.post("/api/admin/refresh", headers={"X-Admin-Token": "s3cret"})
        self.assertEqual((r.status_code, set(r.json())), (202, {"job", "started", "detail"}))
        return r.json()

    def test_the_site_asks_and_the_poller_does_it_once(self):
        self.assertFalse(poller.asked(self.poller))
        with mock.patch.object(refresh, "refresh_views") as rv:
            r = self.post()
        rv.assert_not_called()
        self.assertTrue(r["started"])
        self.assertIn("within a minute", r["detail"])
        self.assertTrue(poller.asked(self.poller))
        self.assertFalse(poller.asked(self.poller))
        # And one asked for after that is another.
        self.post()
        self.assertTrue(poller.asked(self.poller))

    def test_the_poller_looks_for_it_while_it_sleeps(self):
        self.post()
        slept = []
        with mock.patch.object(poller, "refresh_once") as once, mock.patch.object(poller, "LOOK_UP", 0.05), \
                redirect_stdout(io.StringIO()):
            began = time.time()
            conn = poller.nap(self.poller, began + 0.3)
            slept.append(time.time() - began)
        self.assertIs(conn, self.poller)
        once.assert_called_once_with(self.poller)
        self.assertGreaterEqual(slept[0], 0.29)

    def test_one_that_runs_already_is_followed_by_another(self):
        self.assertFalse(locks.held(self.poller))
        other = pgtest.connect()
        try:
            self.assertTrue(locks.try_lock(other))
            self.assertTrue(locks.held(self.poller))
            r = self.post()
        finally:
            locks.unlock(other)
            other.close()
        self.assertFalse(r["started"])
        self.assertIn("already running", r["detail"])
        self.assertTrue(poller.asked(self.poller))

    def test_one_that_nobody_takes_up_is_not_called_started(self):
        self.post()
        self.q("update refresh_request set asked_at = asked_at - interval '20 minutes'")
        r = self.post()
        self.assertFalse(r["started"])
        self.assertIn("20 minutes ago", r["detail"])
        self.assertTrue(poller.asked(self.poller))

    def test_a_poller_from_before_it_breaks_nothing(self):
        self.q("alter table refresh_request rename to refresh_request_away")
        self.addCleanup(self.q, "alter table refresh_request_away rename to refresh_request")
        r = self.post()
        self.assertFalse(r["started"])
        self.assertIn("next pass", r["detail"])


class AfterTheAnswer(unittest.TestCase):
    def test_a_background_task_of_the_app_holds_no_answer_up(self):
        """Through every middleware there is, on a real socket: one that keeps
        an answer until its route is done keeps it until the task is."""
        go = threading.Event()

        def slow(tasks: BackgroundTasks):
            tasks.add_task(go.wait, 20)
            return {"ok": True}

        routes = main.app.router.routes
        main.app.add_api_route("/api/made-up-for-a-test", slow, methods=["GET", "POST"])
        routes.insert(0, routes.pop())
        self.addCleanup(routes.pop, 0)
        server = uvicorn.Server(uvicorn.Config(main.app, port=0, log_level="warning", lifespan="off"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        while not server.started:
            time.sleep(0.02)
        try:
            port = server.servers[0].sockets[0].getsockname()[1]
            for method in ("GET", "POST"):
                asked = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                asked.request(method, "/api/made-up-for-a-test")
                self.assertEqual(asked.getresponse().read(), b'{"ok":true}')
                asked.close()
        finally:
            go.set()
            server.should_exit = True
            thread.join(10)
