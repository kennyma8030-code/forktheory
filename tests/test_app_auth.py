"""The gate: closed to everyone without the site password when configured,
and not there at all when it is not, with Google sign-in behind it saying who
a reader is. No database and no network: these put the gate, the password
page and the sign-in routes around a bare app, and Google's token endpoint is
a patched `requests.post`."""

import asyncio
import base64
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient

from fakes import ROOT  # (puts the repo root on sys.path)
from app import auth, guesses, main, ratelimit, ready
from app.routers import admin
from app.routers import auth as auth_routes
from app.routers import password as password_routes
from app.wire import Wire

PASSWORD = "open sesame, please"

ENV = {
    "GOOGLE_CLIENT_ID": "client-id.apps.googleusercontent.com",
    "GOOGLE_CLIENT_SECRET": "client-secret",
    "SITE_PASSWORD": PASSWORD,
    "SESSION_SECRET": "s" * 32,
    "PUBLIC_URL": "https://eats.example/",
}
CONFIG = auth.load(ENV)


def b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def id_token(**changes):
    """An ID token as Google's token endpoint returns one, with a signature
    nothing checks (app/routers/auth.py says why)."""
    claims = {"iss": "https://accounts.google.com", "aud": CONFIG.client_id,
              "exp": time.time() + 3600, "email": "Owner@example.com", "email_verified": True}
    claims.update(changes)
    return ".".join([b64(b'{"alg":"RS256"}'), b64(json.dumps(claims).encode()), "sig"])


class Answer:
    """What requests.post returns, as far as the callback reads it."""

    def __init__(self, body, status=200):
        self.status_code, self.body, self.text = status, body, json.dumps(body)

    def json(self):
        return self.body


def gated_app():
    app = FastAPI()
    app.add_middleware(auth.SignInGate)
    app.include_router(password_routes.router)
    app.include_router(auth_routes.router)

    @app.get("/api/ping")
    def ping():
        return {"ok": True}

    @app.get("/api/names")
    def names():
        return JSONResponse([], headers={"Cache-Control": "public, max-age=300"})

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    @app.get("/{path:path}")
    def page(path: str):
        return {"page": path}

    return app


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


def fresh_guesses(case, clock=time.time):
    """The app's counter swapped for one on a file of this test's own."""
    folder = tempfile.TemporaryDirectory()
    case.addCleanup(folder.cleanup)
    counter = guesses.Guesses(os.path.join(folder.name, "guesses.json"), clock=clock)
    patch = mock.patch.object(password_routes, "GUESSES", counter)
    patch.start()
    case.addCleanup(patch.stop)
    return counter


class Gated(unittest.TestCase):
    """The gate on. https, because the cookies are Secure and the client,
    like a browser, would not send them back over http."""

    def setUp(self):
        self._config = mock.patch.object(auth, "CONFIG", CONFIG)
        self._config.start()
        self.addCleanup(self._config.stop)
        fresh_guesses(self)
        self.client = TestClient(gated_app(), base_url="https://eats.example", follow_redirects=False)

    def let_in(self):
        """The cookie the password page hands out, without the trip."""
        self.client.cookies.set(auth.ACCESS_COOKIE, auth.sign_access(CONFIG), domain="eats.example")

    def start(self, next_path=None):
        """Begin a sign-in; the state Google would send back."""
        r = self.client.get("/auth/login", params={"next": next_path} if next_path else None)
        self.assertEqual(r.status_code, 302)
        return parse_qs(urlsplit(r.headers["location"]).query)["state"][0]

    def finish(self, state, token=None, **google):
        answer = Answer(google or {"id_token": token or id_token()})
        with mock.patch.object(auth_routes.requests, "post", return_value=answer) as post:
            r = self.client.get("/auth/callback", params={"code": "the-code", "state": state})
        return r, post

    def sign_in(self, next_path=None, token=None):
        return self.finish(self.start(next_path), token)[0]

    def signed_in(self):
        return auth.SESSION_COOKIE in self.client.cookies

    def pending(self):
        """The sign-ins this browser has under way, by cookie name."""
        return sorted(c.name for c in self.client.cookies.jar if c.name.startswith(auth.STATE_COOKIE))

    def refused(self, r, status):
        self.assertEqual(r.status_code, status)
        self.assertFalse(self.signed_in())

    # -- the gate itself

    def test_a_page_request_is_sent_to_the_password_page_and_remembers_where_it_was_going(self):
        r = self.client.get("/place/katz?subreddit=FoodNYC&x=a%20b")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.headers["location"],
                         "/password?next=%2Fplace%2Fkatz%3Fsubreddit%3DFoodNYC%26x%3Da%2520b")
        self.assertEqual(r.headers["cache-control"], "no-store")
        self.assertEqual(self.client.get("/").headers["location"], "/password?next=%2F")
        self.assertEqual(self.client.get("/docs").status_code, 302)

    def test_an_api_request_is_refused_as_json_rather_than_redirected(self):
        for path in ("/api/ping", "/api/nope", "/openapi.json"):
            r = self.client.get(path)
            self.assertEqual(r.status_code, 401, path)
            self.assertEqual(r.json(), {"error": "sign in", "login": "/password"})
            self.assertEqual(r.headers["cache-control"], "no-store")
        self.assertEqual(self.client.post("/api/ping").status_code, 401)

    def test_the_health_check_and_the_password_page_are_open_and_sign_in_is_not(self):
        self.assertEqual(self.client.get("/healthz").json(), {"status": "ok"})
        self.assertEqual(self.client.get("/password").status_code, 200)
        for path in ("/auth/login", "/auth/callback?code=c&state=s", "/auth/logout"):
            r = self.client.get(path)
            self.assertEqual(r.status_code, 302, path)
            self.assertTrue(r.headers["location"].startswith("/password?next=%2Fauth%2F"), path)
            self.assertNotIn("set-cookie", r.headers)
        # Only those, exactly: nothing that merely starts the same way, and
        # not the same path with a slash after it.
        for path in ("/healthz/x", "/healthz/", "/password/", "/password/x", "/Password", "/passwords", "/authx", "/auth", "/auth/", "/auth/x", "/auth/login/",
                     "/auth/login/x", "/auth/logout/", "/auth/callback/", "/auth/Login",
                     "/terms", "/terms.html/", "/Terms.html", "/privacy", "/privacy.html/", "/contact", "/contact.html/x", "/pages", "/pages.css/"):
            self.assertEqual(self.client.get(path).status_code, 302, path)

    def test_a_request_that_looks_like_another_site_is_not_remembered(self):
        # A client library will not send this path, so the gate is called as
        # the server would call it.
        sent = []

        async def send(message):
            sent.append(message)

        async def call(raw):
            scope = {"type": "http", "method": "GET", "path": raw.decode(), "raw_path": raw,
                     "query_string": b"", "headers": [(b"host", b"eats.example")]}
            await auth.SignInGate(None)(scope, None, send)

        for raw in (b"//evil.com/x", b"/\\evil.com"):
            sent.clear()
            asyncio.run(call(raw))
            self.assertEqual(sent[0]["status"], 302)
            self.assertIn((b"location", b"/password?next=%2F"), sent[0]["headers"])

    def test_the_admin_token_passes_without_the_password(self):
        with mock.patch.object(admin, "ADMIN_TOKEN", "s3cret"):
            good = self.client.get("/api/ping", headers={"X-Admin-Token": "s3cret"})
            self.assertEqual(good.json(), {"ok": True})
            # A guess that is not ASCII is wrong, not a crash.
            for bad in ("s3cre", "", "s3cret2", "s3cr\u00e9t"):
                r = self.client.get("/api/ping", headers={"X-Admin-Token": bad.encode()})
                self.assertEqual(r.status_code, 401, bad)
        # No token configured: none is right, the empty one included.
        with mock.patch.object(admin, "ADMIN_TOKEN", None):
            self.assertEqual(self.client.get("/api/ping", headers={"X-Admin-Token": ""}).status_code, 401)
        with mock.patch.object(admin, "ADMIN_TOKEN", ""):
            self.assertEqual(self.client.get("/api/ping", headers={"X-Admin-Token": ""}).status_code, 401)

    # -- signing in

    def test_login_sends_the_visitor_to_google_with_the_configured_redirect(self):
        self.let_in()
        r = self.client.get("/auth/login")
        url = urlsplit(r.headers["location"])
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        self.assertEqual(url.scheme + "://" + url.netloc + url.path, auth_routes.AUTHORIZE_URL)
        self.assertEqual(q["redirect_uri"], "https://eats.example/auth/callback")
        self.assertEqual((q["response_type"], q["scope"], q["client_id"]),
                         ("code", "openid email profile", CONFIG.client_id))
        self.assertGreaterEqual(len(q["state"]), 32)
        self.assertNotIn("prompt", q)
        cookie = r.headers["set-cookie"].lower()
        for attr in ("httponly", "secure", "samesite=lax", "max-age=600", "path=/"):
            self.assertIn(attr, cookie)
        self.assertNotEqual(self.start(), self.start())
        again = self.client.get("/auth/login?switch=1").headers["location"]
        self.assertEqual(parse_qs(urlsplit(again).query)["prompt"], ["select_account"])

    def test_a_good_sign_in_sets_the_session_and_lands_where_it_was_going(self):
        self.let_in()
        state = self.start("/place/katz?subreddit=FoodNYC")
        r, post = self.finish(state)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.headers["location"], "/place/katz?subreddit=FoodNYC")
        (url,), sent = post.call_args.args, post.call_args.kwargs
        self.assertEqual(url, auth_routes.TOKEN_URL)
        self.assertTrue(sent["timeout"])
        self.assertEqual(sent["data"], {
            "grant_type": "authorization_code", "code": "the-code", "client_id": CONFIG.client_id,
            "client_secret": "client-secret", "redirect_uri": "https://eats.example/auth/callback"})
        cookies = [c.lower() for c in r.headers.get_list("set-cookie")]
        session = next(c for c in cookies if c.startswith(auth.SESSION_COOKIE.lower()))
        for attr in ("httponly", "secure", "samesite=lax", "path=/", f"max-age={7 * 86400}"):
            self.assertIn(attr, session)
        # The state is spent, and the site is as open as it was.
        self.assertEqual(self.pending(), [])
        self.assertEqual(self.client.get("/api/ping").json(), {"ok": True})
        self.assertEqual(self.client.get("/anything").json(), {"page": "anything"})
        # The address was matched without case and is kept lowered.
        self.assertEqual(auth.read_session(CONFIG, self.client.cookies[auth.SESSION_COOKIE]),
                         "owner@example.com")

    def test_a_gated_answer_is_never_marked_for_shared_caches(self):
        self.let_in()
        self.sign_in()
        self.assertEqual(self.client.get("/api/names").headers["cache-control"], "private, max-age=300")
        self.assertEqual(self.client.get("/api/ping").headers["cache-control"], "private")

    def test_a_state_that_does_not_match_is_refused(self):
        self.let_in()
        self.start()
        with mock.patch.object(auth_routes.requests, "post") as post:
            for params in ({"code": "c", "state": "not-the-state"}, {"code": "c"}):
                self.start()
                r = self.client.get("/auth/callback", params=params)
                self.assertEqual(r.status_code, 400, params)
            # A callback in a browser that never started a sign-in.
            state = self.start()
            self.client.cookies.clear()
            self.let_in()
            self.assertEqual(self.client.get("/auth/callback",
                                             params={"code": "c", "state": state}).status_code, 400)
            post.assert_not_called()
        self.assertFalse(self.signed_in())

    def test_a_state_is_good_for_one_attempt(self):
        self.let_in()
        state = self.start()
        self.assertEqual(self.finish(state)[0].status_code, 302)
        self.assertEqual(self.finish(state)[0].status_code, 400)

    def test_tabs_signing_in_side_by_side_all_finish(self):
        self.let_in()
        first = self.start("/one")
        second = self.start("/two")
        third = self.start("/three")
        self.assertEqual(len(self.pending()), 3)
        # In any order, each landing where its own tab was going, and each
        # spending only its own state.
        self.assertEqual(self.finish(second)[0].headers["location"], "/two")
        self.assertEqual(self.pending(), sorted([auth.state_cookie(first), auth.state_cookie(third)]))
        self.assertEqual(self.finish(first)[0].headers["location"], "/one")
        self.assertEqual(self.finish(third)[0].headers["location"], "/three")
        self.assertEqual(self.pending(), [])

    def test_a_callback_for_no_attempt_leaves_the_others_alone(self):
        self.let_in()
        mine = self.start("/mine")
        with mock.patch.object(auth_routes.requests, "post") as post:
            for params in ({"code": "c", "state": "someone-elses"}, {"code": "c"},
                           {"error": "access_denied", "state": "someone-elses"}, {"error": "access_denied"}):
                r = self.client.get("/auth/callback", params=params)
                self.assertEqual(r.status_code, 400, params)
                self.assertNotIn("set-cookie", r.headers, params)
            post.assert_not_called()
        self.assertEqual(self.pending(), [auth.state_cookie(mine)])
        self.assertEqual(self.finish(mine)[0].headers["location"], "/mine")

    def test_abandoned_attempts_do_not_pile_up(self):
        self.let_in()
        states, now = [], time.time()
        for i in range(auth_routes.MAX_PENDING + 4):
            # A second apart, as far as the cookies say, so there is an oldest.
            with mock.patch.object(auth_routes.time, "time", return_value=now + i):
                states.append(self.start())
            self.assertLessEqual(len(self.pending()), auth_routes.MAX_PENDING)
        # The newest are the ones kept.
        self.assertEqual(self.pending(),
                         sorted(auth.state_cookie(s) for s in states[-auth_routes.MAX_PENDING:]))
        self.assertEqual(self.finish(states[-1])[0].status_code, 302)
        self.assertEqual(self.finish(states[0])[0].status_code, 400)
        # A cookie that says nothing of its age counts as the oldest.
        self.client.cookies.clear()
        self.let_in()
        for i in range(auth_routes.MAX_PENDING - 1):
            self.client.cookies.set(auth.STATE_COOKIE + f"junk{i}", "junk", domain="eats.example")
        kept = self.start()
        newest = self.start()
        self.assertEqual(len(self.pending()), auth_routes.MAX_PENDING)
        self.assertIn(auth.state_cookie(kept), self.pending())
        self.assertIn(auth.state_cookie(newest), self.pending())

    def test_state_cookies_stay_small_however_long_the_next(self):
        self.let_in()
        long_next = "/" + "a" * 1900
        now = time.time()
        for i in range(auth_routes.MAX_PENDING + 2):
            with mock.patch.object(auth_routes.time, "time", return_value=now + i):
                self.start(long_next)
        self.assertEqual(len(self.pending()), auth_routes.MAX_PENDING)
        header = "; ".join(f"{c.name}={c.value}" for c in self.client.cookies.jar)
        self.assertLess(len(header), 4096 // 2, len(header))
        # A path that fits is still kept; one that does not lands on the front page.
        kept = "/?subreddit=FoodNYC&place=" + "b" * 100
        self.client.cookies.clear()
        self.let_in()
        self.assertEqual(self.finish(self.start(kept))[0].headers["location"], kept)
        self.client.cookies.clear()
        self.let_in()
        self.assertEqual(self.finish(self.start(long_next))[0].headers["location"], "/")

    # -- the wrong hostname

    def test_another_hostname_is_sent_to_the_public_one_before_anything_else(self):
        other = {"Host": "eats-production.up.railway.app"}
        for path, there in (("/", "/"), ("/place/katz?x=a%20b", "/place/katz?x=a%20b"),
                            ("/password?next=%2Fplace", "/password?next=%2Fplace"),
                            ("/auth/login?next=%2Fplace", "/auth/login?next=%2Fplace"),
                            ("/auth/callback?code=c&state=s", "/auth/callback?code=c&state=s")):
            r = self.client.get(path, headers=other)
            self.assertEqual((r.status_code, r.headers["location"]),
                             (302, "https://eats.example" + there), path)
            # No cookie is left on a host that Google will never return to.
            self.assertNotIn("set-cookie", r.headers)
        r = self.client.get("/api/ping", headers=other)
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.json(), {"error": "sign in", "login": "https://eats.example/password"})
        # Access does not excuse it either: the browser would not have
        # sent this cookie to another host, so this is not a browser.
        self.let_in()
        self.assertEqual(self.client.get("/x", headers=other).status_code, 302)

    def test_the_redirect_never_goes_where_the_request_says(self):
        for host in ("evil.example", "eats.example.evil.example", "evil.example:443", "eats.example@evil.example"):
            r = self.client.get("/x", headers={"Host": host})
            self.assertEqual(r.headers["location"], "https://eats.example/x", host)
        # A request target that is not a path cannot turn PUBLIC_URL into
        # the userinfo of another host.
        sent = []

        async def send(message):
            sent.append(message)

        for raw in (b"@evil.example/x", b".evil.example", b"*", b"//evil.example"):
            sent.clear()
            scope = {"type": "http", "method": "GET", "path": raw.decode(), "raw_path": raw,
                     "query_string": b"", "headers": [(b"host", b"other.example")]}
            asyncio.run(auth.SignInGate(None)(scope, None, send))
            location = dict(sent[0]["headers"])[b"location"].decode()
            self.assertEqual(urlsplit(location).netloc, "eats.example", raw)
            self.assertEqual(urlsplit(location).username, None, raw)

    def test_the_public_hostname_is_recognised_however_it_is_spelled(self):
        for headers in ({"Host": "EATS.example"}, {"Host": "eats.example:443"},
                        # A proxy that rewrote Host says where the visitor was.
                        {"Host": "10.0.0.7:8080", "X-Forwarded-Host": "eats.example"}):
            r = self.client.get("/x", headers=headers)
            self.assertEqual(r.headers["location"], "/password?next=%2Fx", headers)

    def test_the_health_check_and_the_admin_token_work_on_any_host(self):
        other = {"Host": "10.0.0.7:8080"}
        self.assertEqual(self.client.get("/healthz", headers=other).json(), {"status": "ok"})
        with mock.patch.object(admin, "ADMIN_TOKEN", "s3cret"):
            r = self.client.get("/api/ping", headers={**other, "X-Admin-Token": "s3cret"})
            self.assertEqual(r.json(), {"ok": True})

    def test_a_token_that_is_not_ours_is_refused(self):
        self.let_in()
        for changes in ({"aud": "someone-elses-client"}, {"aud": [CONFIG.client_id, "other"]},
                        {"iss": "https://accounts.evil.example"}, {"exp": time.time() - 1},
                        {"exp": "tomorrow"}):
            r = self.sign_in(token=id_token(**changes))
            self.refused(r, 502)

    def test_an_address_google_has_not_verified_is_refused(self):
        self.let_in()
        for changes in ({"email_verified": False}, {"email_verified": "false"}, {"email_verified": None}):
            self.refused(self.sign_in(token=id_token(**changes)), 403)

    def test_any_verified_address_may_sign_in_and_a_token_with_none_may_not(self):
        self.let_in()
        self.assertEqual(self.sign_in(token=id_token(email="Stranger@example.com")).status_code, 302)
        self.assertEqual(auth.read_session(CONFIG, self.client.cookies[auth.SESSION_COOKIE]),
                         "stranger@example.com")
        self.client.cookies.clear()
        self.let_in()
        for email in (None, 7, ""):
            r = self.sign_in(token=id_token(email=email))
            self.refused(r, 403)
            self.assertNotIn("location", r.headers)
            self.assertIn('href="/auth/login?switch=1"', r.text)
            self.assertIn('href="/"', r.text)
            self.assertEqual(self.pending(), [])

    def test_google_failing_is_a_plain_page(self):
        self.let_in()
        state = self.start()
        self.refused(self.finish(state, error="invalid_grant")[0], 502)
        with mock.patch.object(auth_routes.requests, "post", return_value=Answer({"error": "x"}, 400)):
            r = self.client.get("/auth/callback", params={"code": "c", "state": self.start()})
        self.refused(r, 502)
        with mock.patch.object(auth_routes.requests, "post",
                               side_effect=auth_routes.requests.ConnectionError("down")):
            r = self.client.get("/auth/callback", params={"code": "c", "state": self.start()})
        self.refused(r, 502)
        self.refused(self.sign_in(token="not.a-token"), 502)

    def test_declining_at_google_is_a_plain_page(self):
        self.let_in()
        state = self.start()
        with mock.patch.object(auth_routes.requests, "post") as post:
            r = self.client.get("/auth/callback",
                                params={"error": "<script>access_denied</script>", "state": state})
            post.assert_not_called()
        self.refused(r, 400)
        self.assertNotIn("script", r.text)
        self.assertIn('href="/auth/login"', r.text)
        self.assertIn('href="/"', r.text)

    def test_a_hostile_next_falls_back_to_the_front_page(self):
        for target in ("//evil.com", "https://evil.com", "/\\evil.com", "/\t/evil.com",
                       "evil.com", "javascript:alert(1)", "/ok\r\nSet-Cookie: x=y", ""):
            self.client.cookies.clear()
            self.let_in()
            r = self.sign_in(next_path=target)
            self.assertEqual((r.status_code, r.headers["location"]), (302, "/"), repr(target))

    def test_a_next_planted_in_the_state_cookie_is_checked_again(self):
        self.let_in()
        state = self.start()
        planted = b64(json.dumps({"state": state, "next": "//evil.com"}).encode())
        self.client.cookies.set(auth.state_cookie(state), planted)
        self.assertEqual(self.finish(state)[0].headers["location"], "/")

    # -- the two cookies

    def test_a_tampered_session_cookie_says_nobody(self):
        good = auth.sign_session(CONFIG, "owner@example.com")
        payload, signature = good.split(".")
        forged = b64(json.dumps({"email": "stranger@example.com", "exp": time.time() + 9e9}).encode())
        other = auth.sign_session(auth.load({**ENV, "SESSION_SECRET": "t" * 32}), "owner@example.com")
        for value in (forged + "." + signature, payload + "." + signature[:-2], payload, payload + ".",
                      forged, "", ".", "a.b.c", good + "x", other, "\u00e9.\u00e9"):
            self.assertIsNone(auth.read_session(CONFIG, value), value)
        self.assertEqual(auth.read_session(CONFIG, good), "owner@example.com")

    def test_a_sign_in_carries_googles_picture_and_only_googles(self):
        self.let_in()
        ours = "https://lh3.googleusercontent.com/a/abc=s96-c"
        for given, kept in ((ours, ours), (None, None), (7, None),
                            ("http://lh3.googleusercontent.com/a", None),
                            ("https://evil.example/a.png", None),
                            ("https://googleusercontent.com.evil.example/a", None),
                            ("https://evil.example/?.googleusercontent.com", None),
                            ("https://[.googleusercontent.com", None),
                            (ours + "a" * 2000, None)):
            self.assertEqual(self.sign_in(token=id_token(picture=given)).status_code, 302)
            cookies = {auth.SESSION_COOKIE: self.client.cookies[auth.SESSION_COOKIE]}
            self.assertEqual(auth.picture(cookies), kept, given)
            self.assertEqual(auth.signed_in(cookies), "owner@example.com")
        self.assertIsNone(auth.picture({}))

    def test_a_session_runs_out(self):
        week = 7 * 86400
        old = auth.sign_session(CONFIG, "owner@example.com", now=time.time() - week - 5)
        fresh = auth.sign_session(CONFIG, "owner@example.com", now=time.time() - week + 60)
        self.assertIsNone(auth.read_session(CONFIG, old))
        self.assertEqual(auth.read_session(CONFIG, fresh), "owner@example.com")

    def test_a_google_session_alone_opens_nothing(self):
        self.client.cookies.set(auth.SESSION_COOKIE, auth.sign_session(CONFIG, "owner@example.com"))
        self.assertEqual(self.client.get("/api/ping").status_code, 401)
        self.assertEqual(self.client.get("/").status_code, 302)
        self.assertEqual(self.client.get("/auth/login").status_code, 302)
        # Nor does it pass for the access cookie under that one's name.
        self.client.cookies.set(auth.ACCESS_COOKIE, self.client.cookies[auth.SESSION_COOKIE])
        self.assertEqual(self.client.get("/api/ping").status_code, 401)

    def test_a_tampered_access_cookie_is_refused(self):
        good = auth.sign_access(CONFIG)
        until, signature = good.split(".")
        other = auth.sign_access(auth.load({**ENV, "SESSION_SECRET": "t" * 32}))
        for value in (str(int(until) + 1) + "." + signature, until + "." + signature[:-2], until,
                      until + ".", "", ".", "a.b.c", good + "x", other, "-1." + signature,
                      "\u00b2." + signature, "9" * 5000 + "." + signature, until + ".\u00e9"):
            self.assertFalse(auth.has_access(CONFIG, value), value[:40])
            if value.isascii() and len(value) < 4000:
                self.client.cookies.clear()
                self.client.cookies.set(auth.ACCESS_COOKIE, value)
                self.assertEqual(self.client.get("/api/ping").status_code, 401, value)
        self.client.cookies.clear()
        self.client.cookies.set(auth.ACCESS_COOKIE, good)
        self.assertEqual(self.client.get("/api/ping").status_code, 200)

    def test_a_new_password_or_secret_ends_every_access(self):
        self.let_in()
        self.assertEqual(self.client.get("/api/ping").status_code, 200)
        for change in ({"SITE_PASSWORD": "another password"}, {"SESSION_SECRET": "t" * 32}):
            with mock.patch.object(auth, "CONFIG", auth.load({**ENV, **change})):
                self.assertEqual(self.client.get("/api/ping").status_code, 401, change)
                self.assertEqual(self.client.get("/").status_code, 302, change)

    def test_access_runs_out(self):
        week = 7 * 86400
        self.client.cookies.set(auth.ACCESS_COOKIE, auth.sign_access(CONFIG, now=time.time() - week - 5))
        self.assertEqual(self.client.get("/api/ping").status_code, 401)
        self.client.cookies.set(auth.ACCESS_COOKIE, auth.sign_access(CONFIG, now=time.time() - week + 60))
        self.assertEqual(self.client.get("/api/ping").status_code, 200)

    def test_signing_out_of_google_keeps_the_site_open(self):
        self.let_in()
        self.sign_in()
        r = self.client.get("/auth/logout")
        self.assertEqual((r.status_code, r.headers["location"]), (302, "/"))
        self.assertFalse(self.signed_in())
        self.assertEqual(self.client.get("/api/ping").status_code, 200)


class ThePasswordPage(unittest.TestCase):
    def setUp(self):
        config = mock.patch.object(auth, "CONFIG", CONFIG)
        config.start()
        self.addCleanup(config.stop)
        self.clock = Clock()
        self.counter = fresh_guesses(self, self.clock)
        self.app = gated_app()
        self.client = self.browser()

    def browser(self, address=None):
        return TestClient(self.app, base_url="https://eats.example", follow_redirects=False,
                          headers={"X-Real-IP": address} if address else None)

    def post(self, password, next_path="/", client=None, **headers):
        return (client or self.client).post("/password", data={"password": password, "next": next_path},
                                            headers=headers)

    def wrong(self, n=1, **kwargs):
        return [self.post("not it at all", **kwargs).status_code for _ in range(n)]

    def test_the_right_password_opens_the_site_and_goes_where_it_was_going(self):
        r = self.post(PASSWORD, "/place/katz?subreddit=FoodNYC", Origin="https://eats.example")
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/place/katz?subreddit=FoodNYC"))
        self.assertEqual(r.headers["cache-control"], "no-store")
        cookie = r.headers["set-cookie"]
        self.assertTrue(cookie.startswith("__Host-nyceats_access="))
        for attr in ("httponly", "secure", "samesite=lax", "path=/", f"max-age={7 * 86400}"):
            self.assertIn(attr, cookie.lower())
        self.assertNotIn("domain", cookie.lower())
        self.assertNotIn("sesame", cookie)
        self.assertEqual(self.client.get("/api/ping").json(), {"ok": True})
        self.assertEqual(self.client.get("/api/names").headers["cache-control"], "private, max-age=300")
        # No Google sign-in came of it, and the page is not shown again.
        self.assertNotIn(auth.SESSION_COOKIE, self.client.cookies)
        r = self.client.get("/password?next=%2Fx")
        self.assertEqual((r.status_code, r.headers["location"]), (302, "/x"))

    def test_the_page_escapes_next_and_never_leaves_the_site(self):
        r = self.client.get("/password", params={"next": '/a"><script>x</script>'})
        self.assertNotIn("<script>x", r.text)
        self.assertIn("&quot;&gt;&lt;script&gt;", r.text)
        self.assertIn("3 guesses left", r.text)
        self.assertEqual(r.headers["cache-control"], "no-store")
        for target in ("//evil.com", "https://evil.com", "/\\evil.com", "/password", "/password?next=%2F"):
            self.client.cookies.clear()
            self.assertEqual(self.post(PASSWORD, target).headers["location"], "/", target)

    def test_three_guesses_then_a_wait_that_doubles(self):
        self.assertEqual(self.wrong(), [401])
        self.assertIn("2 guesses left", self.client.get("/password").text)
        self.assertIn("1 guess left", self.post("nope").text)
        for wait in (30, 60, 120, 240, 480, 960, 1920, 3600, 3600):
            r = self.post("nope") if wait == 30 else [self.post("nope") for _ in range(3)][-1]
            self.assertEqual((r.status_code, r.headers["retry-after"]), (429, str(wait)))
            self.assertIn("Try again in", r.text)
            # The right one is refused too, up to the last second.
            self.clock.now += wait - 1
            r = self.post(PASSWORD)
            self.assertEqual((r.status_code, r.headers["retry-after"]), (429, "1"), wait)
            self.assertNotIn("set-cookie", r.headers)
            self.assertIn("Try again in 1 second.", self.client.get("/password").text)
            self.clock.now += 1
            self.assertIn("3 guesses left", self.client.get("/password").text)
        self.assertEqual(self.post(PASSWORD).status_code, 303)

    def test_refused_guesses_neither_count_nor_lengthen_the_wait(self):
        self.assertEqual(self.wrong(3), [401, 401, 429])
        self.assertEqual(self.wrong(20), [429] * 20)
        self.clock.now += 30
        self.assertEqual(self.wrong(3), [401, 401, 429])
        self.assertEqual(self.post("x").headers["retry-after"], "60")

    def test_getting_it_right_clears_the_count(self):
        self.wrong(3)
        self.clock.now += 30
        self.wrong(2)
        self.assertEqual(self.post(PASSWORD).status_code, 303)
        self.client.cookies.clear()
        self.assertEqual(self.wrong(3), [401, 401, 429])
        self.assertEqual(self.post("x").headers["retry-after"], "30")

    def test_a_day_without_a_wrong_guess_forgets_a_caller(self):
        self.wrong(3)
        self.clock.now += guesses.FORGET_AFTER - 1
        self.wrong(3)
        self.assertEqual(self.post("x").headers["retry-after"], "60")
        self.clock.now += guesses.FORGET_AFTER + 60
        self.wrong(3)
        self.assertEqual(self.post("x").headers["retry-after"], "30")

    def test_callers_are_counted_apart_and_an_ipv6_block_as_one(self):
        self.wrong(3, client=self.browser("203.0.113.1"))
        self.assertEqual(self.wrong(client=self.browser("203.0.113.2")), [401])
        self.wrong(3, client=self.browser("2001:db8:1:2::1"))
        self.assertEqual(self.wrong(client=self.browser("2001:db8:1:2:ffff::9")), [429])
        self.assertEqual(self.wrong(client=self.browser("2001:db8:1:3::1")), [401])
        # A forwarded-for the client wrote changes nothing while the edge
        # names the address.
        client = self.browser("203.0.113.1")
        self.assertEqual(self.wrong(client=client, **{"X-Forwarded-For": "198.51.100.7"}), [429])
        # No address is written down.
        with open(self.counter.path) as f:
            self.assertNotIn("203.0.113", f.read())

    def test_new_addresses_cannot_get_past_the_ceiling_or_grow_the_file(self):
        def guess(i):
            return self.counter.attempt(f"caller-{i}", False)

        with self.assertLogs("uvicorn.error", "WARNING"):
            for i in range(guesses.EVERYONE):
                guess(i)
        size = os.path.getsize(self.counter.path)
        for i in range(500):
            self.assertTrue(guess(10_000 + i).wait)
        self.assertEqual(os.path.getsize(self.counter.path), size)
        r = self.post(PASSWORD)
        self.assertEqual((r.status_code, r.headers["retry-after"]), (429, "3600"))
        self.assertIn("across the site", r.text)
        # Someone already in is not touched.
        self.client.cookies.set(auth.ACCESS_COOKIE, auth.sign_access(CONFIG))
        self.assertEqual(self.client.get("/api/ping").status_code, 200)
        self.client.cookies.clear()
        self.clock.now += guesses.EVERYONE_SECONDS
        self.assertEqual(self.post(PASSWORD).status_code, 303)

    def test_parallel_guesses_get_no_more_than_three(self):
        # A counter of its own on the same file stands in for the other worker.
        other = guesses.Guesses(self.counter.path, clock=self.clock)
        counters = [self.counter] if guesses.fcntl is None else [self.counter, other]
        start, seen = threading.Barrier(24), []

        def guess(i):
            start.wait()
            seen.append(counters[i % len(counters)].attempt("one", False))

        threads = [threading.Thread(target=guess, args=(i,)) for i in range(24)]
        with self.assertLogs("uvicorn.error", "WARNING"):
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(sorted(o.left for o in seen if not o.wait), [1, 2])
        self.assertEqual(sum(1 for o in seen if o.wait), 22)
        with open(self.counter.path) as f:
            self.assertEqual(len(json.load(f)["all"]), 3)

    def test_an_unreadable_file_starts_over_and_one_that_cannot_be_opened_lets_nobody_in(self):
        with open(self.counter.path, "w") as f:
            f.write('{"all": [1')
        with self.assertLogs("uvicorn.error", "ERROR"):
            self.assertEqual(self.wrong(), [401])
        self.counter.path = os.path.dirname(self.counter.path)
        with self.assertRaises(OSError):
            self.counter.attempt("x", True)

    def test_a_password_that_is_not_ascii(self):
        self.assertEqual(self.wrong(), [401])
        self.assertEqual(self.post("p\u00e4ssw\u00f6rd \U0001f35c").status_code, 401)
        config = auth.load({**ENV, "SITE_PASSWORD": "caf\u00e9 cr\u00e8me"})
        self.clock.now += 100
        with mock.patch.object(auth, "CONFIG", config):
            r = self.browser("203.0.113.5").post("/password", content=b"password=\xff\xfe%80")
            self.assertEqual(r.status_code, 401)
            # The same letters typed as letter and accent, with a pasted space.
            self.assertEqual(self.post(" cafe\u0301 cre\u0300me ").status_code, 303)
            self.assertEqual(self.client.get("/api/ping").status_code, 200)

    def test_a_form_from_another_site_is_refused_and_not_counted(self):
        for headers in ({"Origin": "https://evil.example"}, {"Origin": "null"},
                        {"Origin": "https://["}, {"Origin": "https://eats.example]"},
                        {"Origin": "http://eats.example"}, {"Sec-Fetch-Site": "cross-site"},
                        {"Sec-Fetch-Site": "same-site"}):
            r = self.post(PASSWORD, **headers)
            self.assertEqual(r.status_code, 403, headers)
            self.assertNotIn("set-cookie", r.headers)
        self.assertIn("3 guesses left", self.client.get("/password").text)
        r = self.post(PASSWORD, Origin="https://EATS.example:443", **{"Sec-Fetch-Site": "same-origin"})
        self.assertEqual(r.status_code, 303)

    def test_a_long_or_empty_body_is_not_a_guess(self):
        self.assertEqual(self.post("x" * password_routes.MAX_BODY).status_code, 413)
        # Without a length to go by, it is counted as it arrives.
        chunks = (b"password=" if i == 0 else b"x" * 4096 for i in range(20))
        self.assertEqual(self.client.post("/password", content=chunks).status_code, 413)
        self.assertEqual(self.post("   ").status_code, 400)
        self.assertEqual(self.client.post("/password").status_code, 400)
        self.assertIn("3 guesses left", self.client.get("/password").text)

    def test_the_read_limit_setting_does_not_turn_the_guess_limit_off(self):
        for mode in ratelimit.MODES:
            with mock.patch.object(ratelimit, "MODE", mode):
                self.clock.now += guesses.FORGET_AFTER + 1
                self.assertEqual(self.wrong(4), [401, 401, 429, 429], mode)


class BehindTheSignInRoutes(unittest.TestCase):
    """The page is a StaticFiles mount at /, which resolves dot segments, so
    a path that only looks like a sign-in route can name any file in the
    build. Asked for here as a browser cannot be made to ask: spelled out,
    percent-encoded, and without a cookie."""

    SPELLINGS = [
        "/auth/../index.html", "/auth/../secret.js", "/auth/../assets/app.js", "/auth/..",  "/auth/../",
        "/auth/login/../../index.html", "/auth/login/..", "/auth/./../index.html", "/auth//../index.html",
        "/auth/%2e%2e/index.html", "/auth/%2E%2E/assets/app.js", "/auth/..%2Findex.html",
        "/auth/%2e%2e%2findex.html", "/auth/login%2f..%2f..%2findex.html", "/auth/..\\index.html",
        "/auth/%5c..%5cindex.html", "/healthz/../index.html", "/healthz/%2e%2e/index.html",
        "/healthz%2f..%2findex.html", "/auth/login;/../../index.html", "/auth/login%00/../../index.html",
        "/auth/%252e%252e/index.html",
        "/password/../index.html", "/password/%2e%2e/assets/app.js", "/password%2f..%2findex.html",
        "/terms.html/../index.html", "/privacy.html/../index.html", "/contact.html/%2e%2e/assets/app.js", "/pages.css%2f..%2fsecret.js",
        # The API's side of the same question: an odd spelling under /api
        # or of the schema is refused one way or the other, never served.
        "/api/../index.html", "/api/%2e%2e/index.html", "/%61pi/ping", "/api%2fping", "/API/ping",
        "/openapi.json/../index.html", "/openapi%2ejson", "/./openapi.json", "/docs/../index.html",
    ]

    def setUp(self):
        self._config = mock.patch.object(auth, "CONFIG", CONFIG)
        self._config.start()
        self.addCleanup(self._config.stop)
        fresh_guesses(self)
        self._dist = tempfile.TemporaryDirectory()
        self.addCleanup(self._dist.cleanup)
        os.mkdir(os.path.join(self._dist.name, "assets"))
        for name in ("index.html", "secret.js", os.path.join("assets", "app.js")):
            with open(os.path.join(self._dist.name, name), "w") as f:
                f.write("THE BUILD")
        app = FastAPI()
        app.add_middleware(auth.SignInGate)
        app.include_router(password_routes.router)
        app.include_router(auth_routes.router)

        @app.get("/api/ping")
        def ping():
            return {"build": "THE BUILD"}

        app.mount("/", StaticFiles(directory=self._dist.name, html=True), name="frontend")
        self.app = app

    def ask(self, raw: bytes, query: bytes = b"", access: str = ""):
        """One request as the server would hand it over: `path` decoded the
        way uvicorn decodes it, `raw_path` as it was sent."""
        from urllib.parse import unquote
        sent = []

        asked = []

        async def receive():
            # The request once, then silence: a response that watches for a
            # disconnect while it sends must be left waiting, not answered.
            if asked:
                await asyncio.sleep(3600)
            asked.append(True)
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            sent.append(message)

        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET",
                 "scheme": "https", "path": unquote(raw.decode("latin-1")), "raw_path": raw,
                 "query_string": query, "root_path": "", "server": ("eats.example", 443),
                 "client": ("203.0.113.9", 4242), "headers": [(b"host", b"eats.example")]}
        if access:
            scope["headers"].append((b"cookie", f"{auth.ACCESS_COOKIE}={access}".encode()))
        asyncio.run(self.app(scope, receive, send))
        body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
        return sent[0]["status"], body

    def test_the_terms_privacy_and_contact_pages_open_without_the_password(self):
        # The five files are really in frontend/public, so that opening their
        # names opens those pages and not a name nothing answers to.
        public = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend", "public")
        for name in ("terms.html", "privacy.html", "contact.html", "pages.css", "pages.woff2"):
            self.assertTrue(os.path.isfile(os.path.join(public, name)), name)
            with open(os.path.join(self._dist.name, name), "w") as f:
                f.write("A PAGE FOR ANYONE")
            self.assertEqual(self.ask(f"/{name}".encode()), (200, b"A PAGE FOR ANYONE"), name)

    def test_the_build_is_there_to_be_found(self):
        # Otherwise every refusal below would prove nothing: with access,
        # the dot-segment spellings really do name the build's files.
        access = auth.sign_access(CONFIG)
        for spelling in ("/index.html", "/auth/../index.html", "/auth/%2e%2e/assets/app.js",
                         "/auth/login/../../secret.js", "/healthz/../index.html"):
            self.assertEqual(self.ask(spelling.encode(), access=access), (200, b"THE BUILD"), spelling)

    def test_no_spelling_of_a_path_reaches_the_build_without_access(self):
        for spelling in self.SPELLINGS:
            status, body = self.ask(spelling.encode("latin-1"))
            self.assertIn(status, (302, 401), spelling)
            self.assertNotIn(b"THE BUILD", body, spelling)

    def test_nor_does_one_sent_through_a_client(self):
        # httpx tidies dot segments away before sending, so this covers the
        # encoded forms it leaves alone; the test above covers the rest.
        client = TestClient(self.app, base_url="https://eats.example", follow_redirects=False)
        for spelling in self.SPELLINGS:
            r = client.get(spelling)
            self.assertIn(r.status_code, (302, 401), spelling)
            self.assertNotIn("THE BUILD", r.text, spelling)

    def test_the_real_password_and_sign_in_routes_still_answer(self):
        access = auth.sign_access(CONFIG)
        self.assertEqual(self.ask(b"/password")[0], 200)
        self.assertEqual(self.ask(b"/auth/login", access=access)[0], 302)
        self.assertEqual(self.ask(b"/auth/logout", access=access)[0], 302)
        self.assertEqual(self.ask(b"/auth/callback", b"error=access_denied", access=access)[0], 400)


class Ungated(unittest.TestCase):
    def test_with_nothing_set_the_site_is_as_it_was(self):
        self.assertIsNone(auth.load({}))
        self.assertIsNone(auth.load({name: "  " for name in auth.REQUIRED + auth.MODES}))
        with mock.patch.object(auth, "CONFIG", None):
            client = TestClient(gated_app(), follow_redirects=False)
            self.assertEqual(client.get("/api/ping").json(), {"ok": True})
            self.assertEqual(client.get("/some/page").json(), {"page": "some/page"})
            # Untouched, the Cache-Control included.
            self.assertEqual(client.get("/api/names").headers["cache-control"], "public, max-age=300")
            self.assertNotIn("cache-control", client.get("/api/ping").headers)
            for path in ("/auth/login", "/auth/callback?code=c&state=s", "/auth/logout", "/password"):
                self.assertEqual(client.get(path).status_code, 404, path)
            self.assertEqual(client.post("/password", data={"password": "x"}).status_code, 404)

    def test_a_public_site_has_no_password_page_and_turns_nobody_away(self):
        env = {k: v for k, v in ENV.items() if k != "SITE_PASSWORD"}
        config = auth.load({**env, "ALLOWED_EMAILS": "*"})
        self.assertTrue(config.open)
        self.assertFalse(auth.password_matches(config, "*"))
        self.assertFalse(auth.has_access(config, "1.x"))
        with mock.patch.object(auth, "CONFIG", config):
            client = TestClient(gated_app(), base_url="https://eats.example", follow_redirects=False)
            self.assertEqual(client.get("/api/ping").json(), {"ok": True})
            self.assertEqual(client.get("/api/names").headers["cache-control"], "public, max-age=300")
            self.assertEqual(client.get("/auth/login").status_code, 302)
            self.assertEqual(client.get("/password").status_code, 404)


class Configuration(unittest.TestCase):
    def test_a_half_configured_gate_does_not_start(self):
        for name in auth.REQUIRED + ("SITE_PASSWORD",):
            for value in (None, "", "   "):
                env = dict(ENV)
                if value is None:
                    del env[name]
                else:
                    env[name] = value
                with self.assertRaises(auth.ConfigError, msg=name) as raised:
                    auth.load(env)
                self.assertIn(name, str(raised.exception))
            with self.assertRaises(auth.ConfigError, msg=name):
                auth.load({name: ENV[name]})
        for env in ({"SESSION_DAYS": "7"}, {"ALLOWED_EMAILS": "*"}):
            with self.assertRaises(auth.ConfigError, msg=env):
                auth.load(env)

    def test_a_list_left_over_or_a_password_on_a_public_site_stops_the_boot(self):
        without = {k: v for k, v in ENV.items() if k != "SITE_PASSWORD"}
        for listed in ("owner@example.com", "a@example.com, b@example.com", "owner@example.com, *",
                       "**", " , "):
            for env in (without, ENV):
                with self.assertRaises(auth.ConfigError, msg=listed) as raised:
                    auth.load({**env, "ALLOWED_EMAILS": listed})
                self.assertIn("ALLOWED_EMAILS", str(raised.exception))
        with self.assertRaises(auth.ConfigError) as raised:
            auth.load({**ENV, "ALLOWED_EMAILS": "*"})
        self.assertIn("SITE_PASSWORD", str(raised.exception))
        # A list alone, with nothing else set, is still half a gate.
        with self.assertRaises(auth.ConfigError):
            auth.load({"ALLOWED_EMAILS": "owner@example.com"})

    def test_values_that_would_weaken_the_gate_are_refused(self):
        for change in ({"SESSION_SECRET": "s" * 31}, {"SITE_PASSWORD": "seven77"},
                       {"SITE_PASSWORD": "  seven77  "}, {"SITE_PASSWORD": "x" * 201},
                       {"PUBLIC_URL": "http://eats.example"}, {"PUBLIC_URL": "eats.example"},
                       {"PUBLIC_URL": "https://eats.example/app"},
                       # Spellings urlsplit raises on, rather than parses.
                       {"PUBLIC_URL": "https://[eats.example"}, {"PUBLIC_URL": "https://eats.example:port"},
                       {"PUBLIC_URL": "https://eats.example:99999"}, {"PUBLIC_URL": "https://eats.example:0"}, {"PUBLIC_URL": "https://"},
                       {"PUBLIC_URL": "https://user@eats.example"},
                       {"SESSION_DAYS": "0"}, {"SESSION_DAYS": "-1"}, {"SESSION_DAYS": "a week"},
                       {"SESSION_DAYS": "nan"}, {"SESSION_DAYS": "inf"}):
            with self.assertRaises(auth.ConfigError, msg=change) as raised:
                auth.load({**ENV, **change})
            self.assertIn(next(iter(change)), str(raised.exception))

    def test_what_a_good_configuration_reads_as(self):
        self.assertEqual((CONFIG.password, CONFIG.open), (PASSWORD, False))
        self.assertEqual(auth.load({**ENV, "SITE_PASSWORD": " eight888\n"}).password, "eight888")
        self.assertEqual(CONFIG.redirect_uri, "https://eats.example/auth/callback")
        self.assertEqual(CONFIG.session_seconds, 7 * 86400)
        self.assertEqual(auth.load({**ENV, "SESSION_DAYS": "0.5"}).session_seconds, 43200)
        self.assertEqual(auth.load({**ENV, "PUBLIC_URL": "http://localhost:8000"}).redirect_uri,
                         "http://localhost:8000/auth/callback")

    def boot(self, extra):
        env = {k: v for k, v in os.environ.items()
               if k not in auth.REQUIRED + auth.MODES and k != "SESSION_DAYS"}
        env.update(extra)
        return subprocess.run([sys.executable, "-c", "import app.main"], cwd=ROOT, env=env,
                              capture_output=True, text=True, timeout=120)

    def test_the_app_itself_refuses_to_boot_half_configured(self):
        # The same thing uvicorn does first. One variable is enough to say
        # the site was meant to be closed.
        r = self.boot({"SITE_PASSWORD": PASSWORD})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("half configured", r.stderr)
        self.assertIn("SESSION_SECRET", r.stderr)
        self.assertEqual(self.boot({}).returncode, 0)
        self.assertEqual(self.boot(ENV).returncode, 0)


class TheRealApp(unittest.TestCase):
    """app.main wires the same gate in front of everything it serves."""

    def test_the_gate_is_inside_cors_and_wire(self):
        order = [m.cls for m in main.app.user_middleware]
        self.assertEqual(order, [CORSMiddleware, Wire, auth.SignInGate, ratelimit.ReadLimit, ready.Ready])

    def test_an_answer_kept_ready_is_gated_like_any_other(self):
        self.addCleanup(ready.ANSWERS.forget)
        ready.ANSWERS.make(("/api/names", b"v=3"), lambda: ready.Answer(b"[]", "public, max-age=300"))
        with mock.patch.object(auth, "CONFIG", CONFIG):
            client = TestClient(main.app, base_url="https://eats.example", follow_redirects=False)
            self.assertEqual(client.get("/api/names?v=3").status_code, 401)
            client.cookies.set(auth.ACCESS_COOKIE, auth.sign_access(CONFIG))
            r = client.get("/api/names?v=3")
            self.assertEqual((r.status_code, r.json(), r.headers["cache-control"]), (200, [], "private, max-age=300"))

    def test_the_docs_the_schema_and_the_admin_routes_are_gated(self):
        fresh_guesses(self)
        with mock.patch.object(auth, "CONFIG", CONFIG):
            client = TestClient(main.app, base_url="https://eats.example", follow_redirects=False)
            for path in ("/", "/docs", "/redoc", "/index.html"):
                self.assertEqual(client.get(path).status_code, 302, path)
            for path in ("/openapi.json", "/api/ledger", "/api/admin/aliases"):
                self.assertEqual(client.get(path).status_code, 401, path)
            self.assertEqual(client.post("/api/admin/refresh").status_code, 401)
            self.assertEqual(client.get("/auth/login").headers["location"], "/password?next=%2Fauth%2Flogin")
            self.assertEqual(client.get("/password").status_code, 200)
            # A wrong admin token is stopped at the gate, before any route.
            with mock.patch.object(admin, "ADMIN_TOKEN", "s3cret"):
                r = client.get("/api/admin/aliases", headers={"X-Admin-Token": "wrong"})
                self.assertEqual(r.json(), {"error": "sign in", "login": "/password"})

    def test_cors_answers_the_preflight_and_marks_the_refusal(self):
        with mock.patch.object(auth, "CONFIG", CONFIG):
            client = TestClient(main.app, base_url="https://eats.example", follow_redirects=False)
            pre = client.options("/api/ledger", headers={
                "Origin": "https://elsewhere.example", "Access-Control-Request-Method": "GET"})
            self.assertEqual(pre.status_code, 200)
            r = client.get("/api/ledger", headers={"Origin": "https://elsewhere.example"})
            self.assertEqual(r.status_code, 401)
            self.assertEqual(r.headers["access-control-allow-origin"], "*")

    def test_the_admin_check_is_unchanged_behind_the_gate(self):
        with mock.patch.object(admin, "ADMIN_TOKEN", "s3cret"):
            admin.require_token("s3cret")
            for bad in (None, "", "s3cre", "s3cret ", "s3crét"):
                with self.assertRaises(admin.HTTPException) as raised:
                    admin.require_token(bad)
                self.assertEqual(raised.exception.status_code, 401)
        with mock.patch.object(admin, "ADMIN_TOKEN", None):
            with self.assertRaises(admin.HTTPException) as raised:
                admin.require_token(None)
            self.assertEqual(raised.exception.status_code, 503)


if __name__ == "__main__":
    unittest.main()
