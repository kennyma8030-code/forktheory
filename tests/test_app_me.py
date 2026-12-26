"""A signed-in person's own places (app/routers/me.py, app/mine.py): kept
only for someone signed in, shown only to them, following a place through a
merge, and gone when they ask. Against the throwaway database, with the
session cookie signed here and no trip to Google."""

import unittest
from datetime import date, timedelta
from unittest import mock

from fastapi.testclient import TestClient

from apptest import AppCase, build_views
from app import auth, main, mine
from app import db as appdb
from app.routers import admin

ENV = {
    "GOOGLE_CLIENT_ID": "client-id.apps.googleusercontent.com",
    "GOOGLE_CLIENT_SECRET": "client-secret",
    "SESSION_SECRET": "s" * 32,
    "PUBLIC_URL": "https://eats.example",
}
CLOSED = auth.load({**ENV, "SITE_PASSWORD": "open sesame"})
OPEN = auth.load({**ENV, "ALLOWED_EMAILS": "*"})

BEEN = {"status": "been", "visited_on": "2026-11-02",
        "ratings": {"overall": 2, "taste": 2, "value": -1, "wait": 0}}


class MeCase(AppCase):
    config = CLOSED

    def setUp(self):
        self._config = mock.patch.object(auth, "CONFIG", self.config)
        self._config.start()
        self.q("delete from users")
        # https, because the session cookie is Secure and the client would
        # not send it over anything else.
        self.client = TestClient(main.app, base_url="https://eats.example", follow_redirects=False)
        if self.config and not self.config.open:
            self.client.cookies.set(auth.ACCESS_COOKIE, auth.sign_access(self.config),
                                    domain="eats.example")

    def tearDown(self):
        self._config.stop()
        super().tearDown()

    def sign_in(self, email="owner@example.com", client=None):
        """Signed in with Google, in a browser that has already given the
        password where there is one."""
        cookies = (client or self.client).cookies
        cookies.set(auth.SESSION_COOKIE, auth.sign_session(self.config, email), domain="eats.example")
        if not self.config.open:
            cookies.set(auth.ACCESS_COOKIE, auth.sign_access(self.config), domain="eats.example")

    def keys(self, **params):
        return [p["entity_key"] for p in self.client.get("/api/me/places", params=params).json()]


class Keeping(MeCase):
    def test_me_says_who_is_signed_in_and_is_never_stored(self):
        self.sign_in()
        r = self.client.get("/api/me")
        self.assertEqual(r.json(), {"sign_in": True, "email": "owner@example.com", "picture": None})
        self.assertEqual(r.headers["cache-control"], "no-store")
        # Signing in and looking is not keeping: no row for a reader.
        self.client.get("/api/me/places")
        self.assertEqual(self.q("select count(*) from users"), [(0,)])

    def test_me_hands_over_the_picture_the_session_carries(self):
        url = "https://lh3.googleusercontent.com/a/abc=s96-c"
        self.client.cookies.set(auth.SESSION_COOKIE,
                                auth.sign_session(self.config, "owner@example.com", picture=url),
                                domain="eats.example")
        self.assertEqual(self.client.get("/api/me").json(),
                         {"sign_in": True, "email": "owner@example.com", "picture": url})

    def test_a_kept_place_comes_back_with_what_the_board_knows(self):
        self.sign_in()
        r = self.client.put("/api/me/places/cellos", json=BEEN)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.headers["cache-control"], "no-store")
        got = r.json()
        self.assertEqual((got["entity_key"], got["name"], got["status"], got["visited_on"], got["on_board"]),
                         ("cellos", "Cellos", "been", "2026-11-02", True))
        self.assertEqual(got["ratings"], {"overall": 2, "taste": 2, "value": -1, "service": None,
                                          "atmosphere": None, "wait": 0})
        self.assertEqual(self.client.get("/api/me/places").json(), [got])
        self.assertEqual(self.q("select email from users"), [("owner@example.com",)])

    def test_keeping_again_replaces_and_want_to_go_drops_the_visit(self):
        self.sign_in()
        self.client.put("/api/me/places/cellos", json=BEEN)
        r = self.client.put("/api/me/places/cellos", json={"status": "want", **{k: BEEN[k] for k in ("visited_on", "ratings")}})
        self.assertEqual(r.status_code, 200, r.text)
        got = r.json()
        self.assertEqual((got["status"], got["visited_on"]), ("want", None))
        self.assertEqual(set(got["ratings"].values()), {None})
        self.assertEqual(self.q("select count(*) from user_places"), [(1,)])

    def test_the_date_added_outlasts_a_change_and_the_account_says_since_when(self):
        self.assertEqual(self.client.get("/api/me/account").status_code, 401)
        self.sign_in()
        self.assertEqual(self.client.get("/api/me/account").json(), {"since": None})
        added = self.client.put("/api/me/places/katzs", json={"status": "want"}).json()["created_at"]
        # Moving it from the wishlist to visited is the same place, added once.
        self.assertEqual(self.client.put("/api/me/places/katzs", json=BEEN).json()["created_at"], added)
        r = self.client.get("/api/me/account")
        self.assertIsNotNone(r.json()["since"])
        self.assertEqual(r.headers["cache-control"], "no-store")

    def test_a_note_is_kept_with_a_visit_and_dropped_with_it(self):
        self.sign_in()
        kept = self.client.put("/api/me/places/katzs", json={**BEEN, "note": "  Get the pastrami.  "}).json()
        self.assertEqual(kept["note"], "Get the pastrami.")
        self.assertEqual(self.client.get("/api/me/export").json()["places"][0]["note"], "Get the pastrami.")
        # Saved again without one, it has none: a save replaces what was kept.
        self.assertIsNone(self.client.put("/api/me/places/katzs", json={**BEEN, "note": "   "}).json()["note"])
        # A wish has nothing to say about a visit, and a note has a length.
        wish = self.client.put("/api/me/places/katzs", json={"status": "want", "note": "soon"}).json()
        self.assertIsNone(wish["note"])
        self.assertEqual(self.client.put("/api/me/places/katzs", json={**BEEN, "note": "x" * 501}).status_code, 422)

    def test_without_the_note_column_only_a_note_is_refused(self):
        """schema.sql adds the column on the poller's boot, and a web app
        deployed before that must still list and keep places."""
        self.sign_in()
        self.client.put("/api/me/places/cellos", json={**BEEN, "note": "Kept before."})
        self.q("alter table user_places rename column note to note_off")
        mine.forget_note_ready()
        try:
            self.assertEqual([p["note"] for p in self.client.get("/api/me/places").json()], [None])
            self.assertEqual([p["note"] for p in self.client.get("/api/me/export").json()["places"]], [None])
            refused = self.client.put("/api/me/places/katzs", json={**BEEN, "note": "Get the pastrami."})
            self.assertEqual(refused.status_code, 503)
            self.assertIn("notes cannot be saved yet", refused.json()["detail"])
            self.assertEqual(self.keys(), ["cellos"])
            kept = self.client.put("/api/me/places/katzs", json=BEEN)
            self.assertEqual((kept.status_code, kept.json()["note"]), (200, None), kept.text)
            self.assertEqual(self.keys(), ["katzs", "cellos"])
        finally:
            self.q("alter table user_places rename column note_off to note")
            mine.forget_note_ready()

    def test_newest_change_first_and_one_city_at_a_time(self):
        self.sign_in()
        self.client.put("/api/me/places/cellos", json=BEEN)
        self.client.put("/api/me/places/katzs", json={"status": "want"})
        self.assertEqual(self.keys(), ["katzs", "cellos"])
        self.assertEqual(self.keys(subreddit="austinfood"), [])

    def test_only_a_place_on_the_board_and_only_a_sane_rating_and_day(self):
        self.sign_in()
        self.assertEqual(self.client.put("/api/me/places/nowhere", json=BEEN).status_code, 404)
        tomorrow = (date.today() + timedelta(days=2)).isoformat()
        for body in ({"status": "been", "ratings": {"overall": 3}},
                     {"status": "been", "ratings": {"food": 1}},
                     {"status": "loved"},
                     {"status": "been", "visited_on": tomorrow},
                     {"status": "been", "visited_on": "1900-01-01"}):
            with self.subTest(body=body):
                self.assertEqual(self.client.put("/api/me/places/cellos", json=body).status_code, 422)
        self.assertEqual(self.q("select count(*) from user_places"), [(0,)])

    def test_each_person_sees_only_their_own(self):
        self.sign_in()
        self.client.put("/api/me/places/cellos", json=BEEN)
        other = TestClient(main.app, base_url="https://eats.example")
        self.sign_in("friend@example.com", other)
        self.assertEqual(other.get("/api/me/places").json(), [])
        other.put("/api/me/places/katzs", json={"status": "want"})
        self.assertEqual(other.delete("/api/me/places/cellos").status_code, 204)
        self.assertEqual(self.keys(), ["cellos"])

    def test_unkeeping_the_last_place_forgets_the_person(self):
        self.sign_in()
        self.client.put("/api/me/places/cellos", json=BEEN)
        self.client.put("/api/me/places/katzs", json={"status": "want"})
        self.assertEqual(self.client.delete("/api/me/places/cellos").status_code, 204)
        self.assertEqual(self.keys(), ["katzs"])
        self.assertEqual(self.q("select count(*) from users"), [(1,)])
        self.assertEqual(self.client.delete("/api/me/places/katzs").status_code, 204)
        self.assertEqual(self.q("select count(*) from users"), [(0,)])
        # Not kept is not an error to ask for twice.
        self.assertEqual(self.client.delete("/api/me/places/katzs").status_code, 204)

    def test_deleting_the_account_takes_everything_and_signs_out(self):
        self.sign_in()
        self.client.put("/api/me/places/cellos", json=BEEN)
        exported = self.client.get("/api/me/export").json()
        self.assertEqual((exported["email"], [p["entity_key"] for p in exported["places"]]),
                         ("owner@example.com", ["cellos"]))
        r = self.client.delete("/api/me")
        self.assertEqual(r.status_code, 204)
        self.assertIn(auth.SESSION_COOKIE.lower() + '=""', r.headers["set-cookie"].lower())
        self.assertEqual(self.q("select (select count(*) from users), (select count(*) from user_places)"),
                         [(0, 0)])

    def test_a_change_from_another_sites_page_is_refused(self):
        self.sign_in()
        elsewhere = {"Origin": "https://evil.example"}
        self.assertEqual(self.client.put("/api/me/places/cellos", json=BEEN, headers=elsewhere).status_code, 403)
        self.assertEqual(self.client.delete("/api/me", headers=elsewhere).status_code, 403)
        ours = {"Origin": "https://eats.example"}
        self.assertEqual(self.client.put("/api/me/places/cellos", json=BEEN, headers=ours).status_code, 200)

    def test_a_read_only_database_says_so(self):
        """The local copy of the site runs read-only against production
        (CLAUDE.md): a save there is a plain refusal, not a database error."""
        self.sign_in()
        with mock.patch.object(appdb, "_options", lambda: "-c default_transaction_read_only=on"):
            appdb.close_pool()
            r = self.client.put("/api/me/places/cellos", json=BEEN)
            self.assertEqual(r.status_code, 503)
            self.assertIn("read-only", r.json()["detail"])
            self.assertEqual(self.client.delete("/api/me").status_code, 503)
            appdb.close_pool()
        self.assertEqual(self.q("select count(*) from users"), [(0,)])


class FollowingAMerge(MeCase):
    def tearDown(self):
        self.q("delete from alias_overrides")
        build_views(self.conn)
        super().tearDown()

    def test_a_kept_place_follows_its_place_through_a_merge(self):
        self.sign_in()
        self.client.put("/api/me/places/abc", json=BEEN)
        self.client.put("/api/me/places/cellos", json={"status": "want"})
        # "abc" is decided to be Cellos after both were kept.
        self.q("insert into alias_overrides (entity_key, resolved_key, note) values ('abc', 'cellos', 't')")
        build_views(self.conn)
        got = self.client.get("/api/me/places").json()
        # One place now, read as the newer of the two rows.
        self.assertEqual([(p["entity_key"], p["status"], p["on_board"]) for p in got], [("cellos", "want", True)])
        # The next save folds the two rows into one.
        self.client.put("/api/me/places/cellos", json=BEEN)
        self.assertEqual(self.q("select entity_key, status from user_places"), [("cellos", "been")])
        # And unkeeping it leaves nothing under the old spelling either.
        self.client.put("/api/me/places/katzs", json={"status": "want"})
        self.q("update user_places set entity_key = 'abc' where entity_key = 'cellos'")
        self.client.delete("/api/me/places/cellos")
        self.assertEqual(self.keys(), ["katzs"])

    def test_a_place_that_left_the_board_is_still_listed_by_its_kept_name(self):
        self.sign_in()
        self.client.put("/api/me/places/cellos", json=BEEN)
        self.q("update user_places set entity_key = 'gone away', name = 'Gone Away'")
        got = self.client.get("/api/me/places").json()
        self.assertEqual([(p["entity_key"], p["name"], p["on_board"], p["pct"]) for p in got],
                         [("gone away", "Gone Away", False, None)])


class SignedOut(MeCase):
    def test_nothing_is_kept_for_someone_not_signed_in(self):
        # Past the gate with the admin token, which is nobody's session.
        with mock.patch.object(admin, "ADMIN_TOKEN", "t" * 20):
            h = {"X-Admin-Token": "t" * 20}
            self.assertEqual(self.client.get("/api/me", headers=h).json(), {"sign_in": True, "email": None, "picture": None})
            self.assertEqual(self.client.get("/api/me/places", headers=h).json(), [])
            for call in (lambda: self.client.put("/api/me/places/cellos", json=BEEN, headers=h),
                         lambda: self.client.delete("/api/me/places/cellos", headers=h),
                         lambda: self.client.get("/api/me/export", headers=h),
                         lambda: self.client.delete("/api/me", headers=h)):
                r = call()
                self.assertEqual(r.status_code, 401)
                # Not the gate's refusal, which the page answers by leaving for Google.
                self.assertNotEqual(r.json().get("error"), "sign in")
        self.assertEqual(self.q("select count(*) from users"), [(0,)])

    def test_a_session_without_the_password_reaches_nothing(self):
        self.client.cookies.clear()
        self.client.cookies.set(auth.SESSION_COOKIE, auth.sign_session(self.config, "owner@example.com"))
        self.assertEqual(self.client.get("/api/me").status_code, 401)   # the gate's, before any route
        self.assertEqual(self.client.put("/api/me/places/cellos", json=BEEN).status_code, 401)

    def test_deleting_the_account_keeps_the_site_open(self):
        self.sign_in("stranger@example.com")
        self.assertEqual(self.client.put("/api/me/places/cellos", json=BEEN).status_code, 200)
        r = self.client.delete("/api/me")
        self.assertEqual(r.status_code, 204)
        self.assertNotIn(auth.ACCESS_COOKIE, r.headers["set-cookie"])
        self.assertEqual(self.client.get("/api/me").json(), {"sign_in": True, "email": None, "picture": None})


class NoSignIn(MeCase):
    config = None

    def test_without_sign_in_there_is_nobody_and_nothing_to_keep(self):
        self.assertEqual(self.client.get("/api/me").json(), {"sign_in": False, "email": None, "picture": None})
        self.assertEqual(self.client.get("/api/me/places").json(), [])
        self.assertEqual(self.client.put("/api/me/places/cellos", json=BEEN).status_code, 401)


class OpenSite(MeCase):
    config = OPEN

    def test_anyone_reads_without_signing_in(self):
        self.assertEqual(self.client.get("/api/ledger?category=top&window=7").status_code, 200)
        self.assertEqual(self.client.get("/api/me").json(), {"sign_in": True, "email": None, "picture": None})
        self.assertEqual(self.client.put("/api/me/places/cellos", json=BEEN).status_code, 401)

    def test_any_address_that_signs_in_can_keep_places(self):
        self.sign_in("stranger@example.com")
        self.assertEqual(self.client.get("/api/me").json()["email"], "stranger@example.com")
        self.assertEqual(self.client.put("/api/me/places/cellos", json=BEEN).status_code, 200)
        self.assertEqual(self.keys(), ["cellos"])

    def test_signing_out_goes_back_to_the_site(self):
        self.sign_in("stranger@example.com")
        r = self.client.get("/auth/logout")
        self.assertEqual((r.status_code, r.headers["location"]), (302, "/"))
        self.assertIn(auth.SESSION_COOKIE.lower() + '=""', r.headers["set-cookie"].lower())


if __name__ == "__main__":
    unittest.main()
