"""The limits on what one caller may ask (app/ratelimit.py), on a clock the
tests move by hand. No database and no network: the middleware is put around
a bare app with the real app's paths."""

import threading
import types
import unittest
from unittest import mock

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient

from fakes import ROOT  # noqa: F401  (puts the repo root on sys.path)
from app import auth, main, ratelimit, ready
from app.ratelimit import Bucket, Reads, Window
from app.routers import admin


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class Windows(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()

    def test_so_many_and_then_the_time_until_the_next(self):
        w = Window([(2, 60)], clock=self.clock)
        self.assertEqual(w.take("a"), 0.0)
        self.clock.now += 10
        self.assertEqual(w.take("a"), 0.0)
        self.clock.now += 10
        self.assertAlmostEqual(w.take("a"), 40)      # the first is 20 s old
        self.assertEqual(w.take("b"), 0.0)
        self.clock.now += 40
        self.assertEqual(w.take("a"), 0.0)           # exactly when it said
        self.assertGreater(w.take("a"), 0)

    def test_every_pair_holds_and_a_refusal_uses_up_none(self):
        w = Window([(2, 60), (3, 3600)], clock=self.clock)
        for _ in range(3):
            self.assertEqual(w.take("a"), 0.0)
            self.clock.now += 60
        self.assertAlmostEqual(w.take("a"), 3600 - 180)   # the hour's wait, not the minute's
        self.assertEqual(len(w._by["a"]), 3)

    def test_a_limit_of_nothing(self):
        self.assertEqual(Window([(0, 60)], clock=self.clock).take("a"), 60)


class Buckets(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()

    def test_a_burst_and_then_the_steady_rate(self):
        b = Bucket(3, 2, clock=self.clock)
        self.assertEqual([b.take("a") for _ in range(3)], [0.0] * 3)
        self.assertAlmostEqual(b.take("a"), 0.5)
        self.assertEqual(b.take("b"), 0.0)
        self.clock.now += 0.5
        self.assertEqual(b.take("a"), 0.0)
        self.assertGreater(b.take("a"), 0)
        self.clock.now += 3600                       # never more than the burst
        self.assertEqual(sum(b.take("a") == 0 for _ in range(10)), 3)

    def test_a_bucket_that_could_never_refill_is_refused(self):
        for burst, rate in ((0, 1), (5, 0)):
            with self.assertRaises(ValueError):
                Bucket(burst, rate)

    def test_asking_while_refused_does_not_push_the_wait_back(self):
        b = Bucket(1, 1, clock=self.clock)
        b.take("a")
        for _ in range(4):
            self.clock.now += 0.25
            last = b.take("a")
        self.assertEqual(last, 0.0)


class Callers(unittest.TestCase):
    def test_a_crowd_of_addresses_does_not_lift_a_limit_in_use(self):
        """The table once emptied itself when full, so ten thousand made-up
        addresses gave everyone a fresh allowance."""
        w = Window([(1, 60)], max_callers=10)
        w.take("busy")
        for i in range(100):
            w.take(f"scan{i}")
            self.assertGreater(w.take("busy"), 0)
        self.assertEqual(len(w._by), 10)

    def address(self, **headers):
        return ratelimit.address(types.SimpleNamespace(
            headers={k.replace("_", "-"): v for k, v in headers.items()},
            client=types.SimpleNamespace(host="10.0.0.1")))

    def test_the_address_is_the_one_the_edge_saw(self):
        self.assertEqual(self.address(), "10.0.0.1")
        self.assertEqual(self.address(x_forwarded_for="9.9.9.9, 7.7.7.7"), "7.7.7.7")
        self.assertEqual(self.address(x_real_ip="8.8.8.8", x_forwarded_for="7.7.7.7"), "8.8.8.8")
        self.assertEqual(len(self.address(x_real_ip="x" * 5000)), 64)

    def test_one_ipv6_block_is_one_caller(self):
        a, b = self.address(x_real_ip="2001:db8:1:2::1"), self.address(x_real_ip="2001:db8:1:2:ffff::9")
        self.assertEqual(a, b)
        self.assertNotEqual(a, self.address(x_real_ip="2001:db8:1:3::1"))
        self.assertEqual(self.address(x_real_ip="::ffff:7.7.7.7"), "7.7.7.7")

    def test_the_wait_in_words(self):
        self.assertEqual(ratelimit.in_words(0.2), "in 1 second")
        self.assertEqual(ratelimit.in_words(40), "in 40 seconds")
        self.assertEqual(ratelimit.in_words(700), "in about 12 minutes")
        self.assertEqual(ratelimit.retry_after(0.2), {"Retry-After": "1"})
        self.assertEqual(ratelimit.retry_after(1.2), {"Retry-After": "2"})


class Kinds(unittest.TestCase):
    def test_what_is_limited_and_how(self):
        for method, path, query, kind in (
                ("GET", "/", b"", None),
                ("GET", "/assets/index.js", b"", None),
                ("GET", "/healthz", b"", None),
                ("POST", "/api/ask", b"stream=true", None),
                ("GET", "/api/ask/status", b"", "read"),
                ("GET", "/auth/login", b"", None),
                ("GET", "/auth/logout", b"", None),
                ("GET", "/auth/callback", b"code=x", "sign in"),
                ("GET", "/api/boards", b"", "heavy"),
                ("GET", "/api/ledger/pins", b"", "heavy"),
                ("GET", "/api/restaurants/katzs/mentions", b"limit=50", "read"),
                ("GET", "/api/restaurants/katzs/mentions", b"q=+", "read"),
                ("GET", "/api/restaurants/katzs/mentions", b"q=rye+bread", "heavy"),
                ("GET", "/api/restaurants/katzs/voices", b"voice=pos", "read"),
                ("GET", "/api/restaurants/katzs/voices", b"q=rye", "heavy"),
                ("GET", "/api/restaurants/katzs", b"workings=false", "read"),
                ("GET", "/api/restaurants/katzs", b"", "heavy"),
                ("GET", "/api/restaurants/katzs/similar", b"", "read"),
                ("GET", "/api/leaderboard", b"sort=food", "read"),
                ("GET", "/api/leaderboard", b"topic=pizza", "heavy"),
                ("GET", "/api/feed", b"", "read"),
                ("GET", "/api/feed", b"q=rye", "heavy"),
                ("GET", "/api/not-written-yet", b"", "read")):
            self.assertEqual(ratelimit.kind_of(method, path, query), kind, (path, query))

    def test_every_heavy_route_is_a_real_one(self):
        """A route renamed without its entry here would quietly turn cheap."""
        self.assertLessEqual(ratelimit.HEAVY, set(main.app.openapi()["paths"]))

    def test_the_mode(self):
        self.assertEqual(ratelimit.mode_from({}), "log")
        self.assertEqual(ratelimit.mode_from({"RATE_LIMIT": " On "}), "on")
        with self.assertRaises(RuntimeError):
            ratelimit.mode_from({"RATE_LIMIT": "yes"})


class Middleware(unittest.TestCase):
    def setUp(self):
        self.entered, self.leave = threading.Semaphore(0), threading.Event()
        self.addCleanup(self.leave.set)
        app = FastAPI()

        @app.get("/api/stats")
        def stats():
            return {}

        @app.get("/api/boards")
        def boards():
            return {}

        @app.get("/api/slow")
        def slow():
            self.entered.release()
            self.leave.wait(10)
            return {}

        @app.get("/api/broken")
        def broken():
            raise RuntimeError("no")

        @app.get("/auth/callback")
        def callback():
            return {}

        @app.get("/healthz")
        def healthz():
            return {}

        app.add_middleware(ratelimit.ReadLimit)
        app.add_middleware(auth.SignInGate)
        app.add_middleware(CORSMiddleware, allow_origins=["*"])
        self.client = TestClient(app, raise_server_exceptions=False)

    def limits(self, mode="on", **reads):
        self.clock = Clock()
        reads = Reads(**{"read": (3, 1), "heavy": (1, 1), "clock": self.clock, **reads})
        for name, value in (("MODE", mode), ("READS", reads), ("_said", Window([(1, 60)]))):
            p = mock.patch.object(ratelimit, name, value)
            p.start()
            self.addCleanup(p.stop)
        return reads

    def codes(self, path, n, **headers):
        return [self.client.get(path, headers=headers).status_code for _ in range(n)]

    def test_over_the_limit_is_429_until_the_wait_is_over(self):
        self.limits()
        with self.assertLogs("uvicorn.error", "WARNING") as logs:
            self.assertEqual(self.codes("/api/stats", 5), [200, 200, 200, 429, 429])
            r = self.client.get("/api/stats", headers={"Origin": "https://other.example"})
        self.assertEqual((r.status_code, r.headers["retry-after"]), (429, "1"))
        self.assertEqual(r.headers["cache-control"], "no-store")
        self.assertEqual(r.headers["access-control-allow-origin"], "*")
        self.assertEqual(r.json()["detail"], "Too many requests in a short time. Try again in 1 second.")
        self.assertEqual(len(logs.output), 1)                # once a minute, not once a request
        self.assertNotIn("testclient", logs.output[0])       # nor who it was
        # A heavy route has its own bucket, another caller has their own
        # allowance, and a health check is never counted.
        self.assertEqual(self.codes("/api/boards", 1), [200])
        self.assertEqual(self.codes("/api/stats", 1, **{"x-real-ip": "7.7.7.7"}), [200])
        self.assertEqual(self.codes("/healthz", 9), [200] * 9)
        self.clock.now += 1
        self.assertEqual(self.codes("/api/stats", 1), [200])

    def test_a_kept_answer_is_not_counted_as_a_ranking(self):
        self.limits()
        self.addCleanup(ready.ANSWERS.forget)
        with mock.patch.object(ready.ANSWERS, "clock", return_value=1e9), self.assertLogs("uvicorn.error", "WARNING"):
            ready.ANSWERS.make(("/api/boards", b"board=top"), lambda: ready.Answer(b"{}"))
            self.assertEqual(self.codes("/api/boards?board=top", 3), [200] * 3)
            self.assertEqual(self.codes("/api/boards?board=gems", 2), [200, 429])

    def test_log_mode_says_so_and_lets_everything_through(self):
        self.limits("log")
        with self.assertLogs("uvicorn.error", "WARNING") as logs:
            self.assertEqual(self.codes("/api/stats?q=secret", 6), [200] * 6)
        self.assertEqual(len(logs.output), 1)
        self.assertIn("would refuse", logs.output[0])
        self.assertNotIn("secret", logs.output[0])

    def test_off_is_off(self):
        reads = self.limits("off")
        self.assertEqual(self.codes("/api/stats", 6), [200] * 6)
        self.assertEqual(len(reads.buckets["read"]._by), 0)

    def slow_reads(self, n):
        """n reads that stay running until self.leave is set."""
        got = []
        threads = [threading.Thread(target=lambda: got.append(self.client.get("/api/slow").status_code))
                   for _ in range(n)]
        for t in threads:
            t.start()
        return threads, got

    def test_a_page_that_asks_for_more_than_its_share_at_once_gets_all_of_it(self):
        """One view of the site opens with nine reads; none may be refused."""
        reads = self.limits(read=(100, 1), at_once=2, patience=30)
        threads, got = self.slow_reads(9)
        for _ in range(2):
            self.assertTrue(self.entered.acquire(timeout=10))
        self.assertFalse(self.entered.acquire(timeout=0.3))      # the third is kept waiting
        # Another caller is not behind them, and nor is someone signing in.
        self.assertEqual(self.codes("/api/stats", 1, **{"x-real-ip": "7.7.7.7"}), [200])
        self.assertEqual(self.codes("/auth/callback", 1), [200])
        self.leave.set()
        for t in threads:
            t.join(20)
        self.assertEqual((got, reads._running), ([200] * 9, {}))

    def test_a_place_that_never_comes_free_is_429(self):
        reads = self.limits(read=(100, 1), at_once=2, patience=0.2)
        threads, got = self.slow_reads(2)
        for _ in threads:
            self.assertTrue(self.entered.acquire(timeout=10))
        with self.assertLogs("uvicorn.error", "WARNING") as logs:
            r = self.client.get("/api/stats")
        self.assertEqual((r.status_code, r.headers["retry-after"]), (429, "1"))
        self.assertIn("refused", logs.output[0])
        self.leave.set()
        for t in threads:
            t.join(10)
        self.assertEqual((got, self.codes("/api/stats", 1)), ([200, 200], [200]))
        self.assertEqual(reads._running, {})

    def test_log_mode_does_not_keep_a_read_waiting(self):
        reads = self.limits("log", read=(100, 1), at_once=1, patience=30)
        threads, got = self.slow_reads(1)
        self.assertTrue(self.entered.acquire(timeout=10))
        with self.assertLogs("uvicorn.error", "WARNING") as logs:
            self.assertEqual(self.codes("/api/stats", 1), [200])
        self.assertIn("would hold", logs.output[0])
        self.leave.set()
        threads[0].join(10)
        self.assertEqual((got, reads._running), ([200], {}))

    def test_too_many_sign_ins_get_a_page_and_not_json(self):
        self.limits(sign_in=(1, 0.1))
        with self.assertLogs("uvicorn.error", "WARNING"):
            self.client.get("/auth/callback")
            r = self.client.get("/auth/callback")
        self.assertEqual((r.status_code, r.headers["retry-after"]), (429, "10"))
        self.assertIn("text/html", r.headers["content-type"])
        self.assertIn('href="/auth/login"', r.text)
        self.assertEqual(self.codes("/api/stats", 1), [200])     # a bucket of its own

    def test_a_route_that_fails_gives_its_place_back(self):
        reads = self.limits(at_once=1)
        self.assertEqual(self.codes("/api/broken", 2), [500, 500])
        self.assertEqual(reads._running, {})

    def test_the_admin_token_is_not_limited(self):
        self.limits()
        with mock.patch.object(admin, "ADMIN_TOKEN", "t" * 20):
            self.assertEqual(self.codes("/api/stats", 6, **{"x-admin-token": "t" * 20}), [200] * 6)

    def test_signed_in_readers_do_not_share_an_address(self):
        self.limits()
        config = auth.load({"GOOGLE_CLIENT_ID": "id", "GOOGLE_CLIENT_SECRET": "secret",
                            "SITE_PASSWORD": "open sesame",
                            "SESSION_SECRET": "s" * 32, "PUBLIC_URL": "https://testserver"})

        def read(email, n):
            cookie = (f"{auth.ACCESS_COOKIE}={auth.sign_access(config)}; "
                      f"{auth.SESSION_COOKIE}={auth.sign_session(config, email)}")
            return self.codes("/api/stats", n, cookie=cookie)

        with mock.patch.object(auth, "CONFIG", config), self.assertLogs("uvicorn.error", "WARNING"):
            # Turned away at the gate, which counts against nobody.
            self.assertEqual(self.codes("/api/stats", 5), [401] * 5)
            self.assertEqual(read("a@example.com", 4), [200, 200, 200, 429])
            self.assertEqual(read("b@example.com", 1), [200])


class InTheRealApp(unittest.TestCase):
    def test_it_sits_just_inside_the_gate(self):
        order = [m.cls for m in main.app.user_middleware]      # outermost first
        # Outside the kept answers (app/ready.py): those count towards the limit too.
        self.assertEqual(order[-3:], [auth.SignInGate, ratelimit.ReadLimit, ready.Ready])


if __name__ == "__main__":
    unittest.main()
