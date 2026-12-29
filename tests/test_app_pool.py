"""The app's connection pool against a throwaway Postgres: bursts wait, a
pool that stays busy answers 503, statements time out, dead connections are
replaced, and database errors reach the log rather than the client."""

import socket
import sys
import threading
import time
import unittest
from unittest import mock

import psycopg2
import psycopg2.errors
import psycopg2.extensions
from fastapi import FastAPI
from fastapi.testclient import TestClient

import db as pipeline_db
from apptest import AppCase, in_use
from app import db as appdb
from app import main
from app.routers import search as search_routes


class Pool(AppCase):
    def test_a_burst_waits_for_a_connection_instead_of_failing(self):
        # Eight requests on a pool of two: psycopg2's pool alone raises
        # PoolError for six of them. Through the semaphore all eight finish.
        errors, peak, live = [], [0], [0]
        lock = threading.Lock()

        def work():
            try:
                with appdb.connection() as conn:
                    with lock:
                        live[0] += 1
                        peak[0] = max(peak[0], live[0])
                    appdb.fetch_value(conn, "select pg_sleep(0.1)")
                    with lock:
                        live[0] -= 1
            except Exception as e:          # noqa: BLE001
                errors.append(e)

        with mock.patch.object(appdb, "POOL_MAX", 2), mock.patch.object(appdb, "POOL_TIMEOUT", 10):
            threads = [threading.Thread(target=work) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(errors, [])
        self.assertEqual(peak[0], 2)
        self.assertEqual(in_use(), 0)

    def test_a_pool_that_stays_busy_answers_503(self):
        with mock.patch.object(appdb, "POOL_MAX", 1), mock.patch.object(appdb, "POOL_TIMEOUT", 0.2):
            with appdb.connection():
                began = time.monotonic()
                with self.assertRaises(appdb.PoolTimeout):
                    with appdb.connection():
                        pass
                self.assertGreaterEqual(time.monotonic() - began, 0.15)
                r = self.client.get("/api/stats")
            self.assertEqual(r.status_code, 503)
            self.assertEqual(r.headers.get("retry-after"), "1")
            # The slot came back: the next request is served.
            self.assertEqual(self.client.get("/api/stats").status_code, 200)

    def test_statement_timeout_is_set_and_pgoptions_kept(self):
        # The local read-only run relies on PGOPTIONS; the timeout must not
        # replace it.
        with mock.patch.dict("os.environ", {"PGOPTIONS": "-c default_transaction_read_only=on"}):
            with appdb.connection() as conn:
                self.assertEqual(appdb.fetch_value(conn, "show statement_timeout"), "10s")
                self.assertEqual(appdb.fetch_value(conn, "show default_transaction_read_only"), "on")
        appdb.close_pool()
        with mock.patch.object(appdb, "STATEMENT_TIMEOUT_MS", 100):
            with appdb.connection() as conn:
                with self.assertRaises(psycopg2.errors.QueryCanceled):
                    appdb.fetch_value(conn, "select pg_sleep(2)")
            # The cancelled connection went back usable.
            with appdb.connection() as conn:
                self.assertEqual(appdb.fetch_value(conn, "select 1"), 1)

    def test_a_dead_pooled_connection_is_replaced_on_checkout(self):
        # What a database restart leaves behind: an idle pooled connection
        # whose server is gone. It must not fail the next request.
        with appdb.connection() as conn:
            pid = appdb.fetch_value(conn, "select pg_backend_pid()")
        self.q("select pg_terminate_backend(%s)", pid)
        time.sleep(0.2)
        with mock.patch.object(appdb, "PING_AFTER", 0):
            with appdb.connection() as conn:
                self.assertNotEqual(appdb.fetch_value(conn, "select pg_backend_pid()"), pid)
            self.assertEqual(self.client.get("/api/stats").status_code, 200)

    def test_any_failure_in_the_checkout_check_gives_the_slot_back(self):
        # Not a connection error at all: the check itself blows up. The
        # connection must still leave the pool, or each one leaks a slot.
        with mock.patch.object(appdb, "POOL_MAX", 2), mock.patch.object(appdb, "POOL_MIN", 2):
            with appdb.connection() as conn:
                pass
            conn.returned_at = None             # time.monotonic() - None raises TypeError
            for _ in range(3):
                with appdb.connection() as c1, appdb.connection() as c2:
                    self.assertEqual(appdb.fetch_value(c1, "select 1"), 1)
                    self.assertEqual(appdb.fetch_value(c2, "select 1"), 1)
            self.assertEqual(in_use(), 0)
            self.assertNotIn(conn, appdb._pool._pool)

    def test_connections_stay_warm_after_a_burst(self):
        # psycopg2 closes every returned connection beyond minconn. With the
        # minimum defaulting to the maximum, a second burst reuses the first
        # one's backends instead of opening new ones.
        self.assertEqual(appdb.POOL_MIN, appdb.POOL_MAX)

        def burst():
            pids, lock, go = set(), threading.Lock(), threading.Barrier(4)

            def work():
                with appdb.connection() as conn:
                    go.wait(5)
                    with lock:
                        pids.add(appdb.fetch_value(conn, "select pg_backend_pid()"))

            threads = [threading.Thread(target=work) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            return pids

        first = burst()
        self.assertEqual(len(first), 4)
        self.assertEqual(burst(), first)


class _Line:
    """A way to the test database that can fall silent, as a database that
    hangs does: what is sent arrives nowhere and nothing is closed."""

    def __init__(self):
        dsn = psycopg2.extensions.parse_dsn(pipeline_db.DATABASE_URL)
        self.to = (dsn.get("host", "127.0.0.1"), int(dsn.get("port", 5432)))
        self.silent = threading.Event()
        self.open = []
        self.door = socket.create_server(("127.0.0.1", 0))
        self.url = psycopg2.extensions.make_dsn(pipeline_db.DATABASE_URL, host="127.0.0.1", port=self.door.getsockname()[1])
        threading.Thread(target=self._take, daemon=True).start()

    def _take(self):
        while True:
            try:
                near = self.door.accept()[0]
            except OSError:
                return
            far = socket.create_connection(self.to)
            self.open += [near, far]
            for a, b in ((near, far), (far, near)):
                threading.Thread(target=self._pass, args=(a, b), daemon=True).start()

    def _pass(self, a, b):
        try:
            while data := a.recv(65536):
                if not self.silent.is_set():
                    b.sendall(data)
        except OSError:
            pass
        # Windows wakes whoever reads a socket shut under them only when the
        # other end closes as well; Linux, where the site runs, at once.
        if not self.silent.is_set() or sys.platform == "win32":
            for s in (a, b):
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def close(self):
        for s in (self.door, *self.open):
            s.close()


class Silent(AppCase):
    """A database that takes every call and answers none."""

    def setUp(self):
        self.line = _Line()
        self.addCleanup(self.line.close)
        appdb.close_pool()
        self.addCleanup(appdb.close_pool)
        for what in (mock.patch.object(pipeline_db, "DATABASE_URL", self.line.url), mock.patch.object(appdb, "POOL_MIN", 1),
                     mock.patch.object(appdb, "PATIENCE", 1.0), mock.patch.object(appdb, "PING_PATIENCE", 0.6),
                     mock.patch.object(appdb, "CONNECT_TIMEOUT", 2),
                     mock.patch.object(appdb.SILENCE, "AGAIN", 0.3)):
            what.start()
            self.addCleanup(what.stop)

    def took(self, fn):
        began = time.monotonic()
        fn()
        return time.monotonic() - began

    def test_a_statement_without_an_answer_is_given_up_and_the_slot_comes_back(self):
        with appdb.connection():
            pass
        self.line.silent.set()

        def ask():
            with self.assertRaises(appdb.PoolTimeout):
                with appdb.connection() as conn:
                    appdb.fetch_value(conn, "select 1")
        self.assertLess(self.took(ask), 4)
        self.assertEqual(in_use(), 0)
        # Who comes next is told at once, and need not find out alone.
        self.assertLess(self.took(ask), 0.5)      # half of PATIENCE
        self.line.silent.clear()
        time.sleep(0.5)
        for _ in range(appdb.POOL_MAX + 1):         # not one slot is missing
            with appdb.connection() as conn:
                self.assertEqual(appdb.fetch_value(conn, "select 1"), 1)

    def test_a_connection_that_cannot_be_made_costs_no_slot(self):
        with appdb.connection():
            pass
        with mock.patch.object(appdb, "_checkout", side_effect=psycopg2.OperationalError("refused")):
            for _ in range(appdb.POOL_MAX + 1):
                with self.assertRaises(psycopg2.OperationalError):
                    with appdb.connection():
                        pass
        with appdb.connection() as conn:
            self.assertEqual(appdb.fetch_value(conn, "select 1"), 1)

    def test_the_ping_and_a_new_connection_end_too(self):
        with appdb.connection():
            pass
        self.line.silent.set()

        def ask():
            with self.assertRaises((appdb.PoolTimeout, psycopg2.OperationalError)):
                with appdb.connection():
                    pass
        with mock.patch.object(appdb, "PING_AFTER", 0):
            self.assertLess(self.took(ask), 3)      # the one that was idle
        time.sleep(0.5)
        self.assertLess(self.took(ask), 5)          # and a new one

    def test_the_health_check_answers_within_two_seconds(self):
        self.assertEqual(self.client.get("/healthz").json()["database"], True)
        self.line.silent.set()
        for _ in range(2):
            health = []
            self.assertLess(self.took(lambda: health.append(self.client.get("/healthz").json())), 2)
            self.assertEqual((health[0]["status"], health[0]["database"]), ("degraded", False))
            self.assertIn("does not answer", health[0]["detail"])


class Room(AppCase):
    def test_one_too_many_for_the_database_is_told_at_once(self):
        with mock.patch.object(appdb, "_room", threading.BoundedSemaphore(1)):
            with appdb.connection():
                began = time.monotonic()
                self.assertEqual(self.client.get("/api/stats").status_code, 503)
                self.assertLess(time.monotonic() - began, 1)
            self.assertEqual(self.client.get("/api/stats").status_code, 200)
            # One place, however many of its connections a thread takes inside.
            with appdb.room(), appdb.connection(), appdb.connection():
                pass
            self.assertEqual(self.client.get("/api/stats").status_code, 200)

    def test_there_are_threads_for_those_who_need_no_database(self):
        self.assertGreaterEqual(main.THREADS - search_routes.AT_ONCE - appdb.ROOM, 20)


class Errors(unittest.TestCase):
    """The handlers themselves; no database needed."""

    def client_raising(self, exc):
        app = FastAPI()
        app.add_exception_handler(psycopg2.Error, main.database_error)

        @app.get("/boom")
        def boom():
            raise exc

        return TestClient(app, raise_server_exceptions=False)

    def test_database_text_is_logged_not_returned(self):
        secret = 'relation "secret_internal_table" violates something'
        exc = psycopg2.errors.InternalError_(secret)
        with self.assertLogs("uvicorn.error", level="ERROR") as logs:
            r = self.client_raising(exc).get("/boom")
        self.assertEqual(r.status_code, 500)
        self.assertNotIn("secret_internal_table", r.text)
        self.assertIsNone(r.json()["hint"])
        self.assertIn("secret_internal_table", "\n".join(logs.output))

    def test_missing_views_still_get_their_hint(self):
        with self.assertLogs("uvicorn.error", level="ERROR"):
            r = self.client_raising(psycopg2.errors.UndefinedTable(
                'relation "entity_leaderboard" does not exist')).get("/boom")
        self.assertEqual(r.status_code, 500)
        self.assertNotIn("entity_leaderboard", r.json()["detail"])
        self.assertIn("refresh.py", r.json()["hint"])

    def test_statement_timeout_is_503(self):
        with self.assertLogs("uvicorn.error", level="ERROR"):
            r = self.client_raising(psycopg2.errors.QueryCanceled("canceling statement")).get("/boom")
        self.assertEqual(r.status_code, 503)

    def test_a_lost_connection_is_503_and_worth_another_try(self):
        with self.assertLogs("uvicorn.error", level="ERROR"):
            r = self.client_raising(psycopg2.OperationalError("server closed the connection")).get("/boom")
        self.assertEqual((r.status_code, r.headers.get("retry-after")), (503, "5"))
