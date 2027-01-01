"""Collections (app/routers/collections.py, app/collection_store.py): made and
changed only by their owner, read by anyone with the link, which never says
whose they are, and gone with the account."""

import unittest
from unittest import mock

from fastapi.testclient import TestClient

from apptest import build_views
from app import collection_store, main
from app import db as appdb
from test_app_me import BEEN, OPEN, MeCase

ID = "a" * 22
OTHER = "b" * 22
CRAWL = {"name": "Crawl", "about": "One thing at each.",
         "places": [{"entity_key": "katzs", "note": "Pastrami."}, {"entity_key": "cellos", "note": ""}]}


class CollectionCase(MeCase):
    config = OPEN

    def setUp(self):
        super().setUp()
        self.sign_in()
        self.friend = TestClient(main.app, base_url="https://eats.example")
        self.sign_in("friend@example.com", self.friend)
        self.stranger = TestClient(main.app, base_url="https://eats.example")

    def put(self, body=CRAWL, which=ID, client=None, **kwargs):
        return (client or self.client).put(f"/api/me/collections/{which}", json=body, **kwargs)

    def mine(self, client=None):
        return [c["id"] for c in (client or self.client).get("/api/me/collections").json()]


class Making(CollectionCase):
    def test_one_comes_back_in_its_order_with_what_the_board_knows(self):
        r = self.put()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.headers["cache-control"], "no-store")
        got = r.json()
        self.assertEqual((got["id"], got["name"], got["about"], got["subreddit"], got["own"], got["saved"]),
                         (ID, "Crawl", "One thing at each.", "FoodNYC", True, False))
        self.assertEqual([(p["entity_key"], p["note"], p["on_board"]) for p in got["places"]],
                         [("katzs", "Pastrami.", True), ("cellos", "", True)])
        self.assertEqual(self.client.get("/api/me/collections").json(), [got])

    def test_saving_again_replaces_it_whole_and_twice_makes_one(self):
        self.put()
        self.put()
        got = self.put({"name": "Slices", "places": [{"entity_key": "cellos"}]}).json()
        self.assertEqual((got["name"], got["about"], [p["entity_key"] for p in got["places"]]), ("Slices", "", ["cellos"]))
        self.assertEqual(self.q("select (select count(*) from collections), (select count(*) from collection_places)"), [(1, 1)])

    def test_words_are_one_plain_line_and_have_a_length(self):
        got = self.put({"name": " Two\n lines\x00 ", "about": "a\tb", "places": [{"entity_key": "katzs", "note": " x\n\ny "}]}).json()
        self.assertEqual((got["name"], got["about"], got["places"][0]["note"]), ("Two lines", "a b", "x y"))
        for body in ({"name": "x" * 61}, {"about": "x" * 201}, {"places": [{"entity_key": "katzs", "note": "x" * 201}]},
                     {"places": [{"entity_key": "katzs"}] * 201}, {"owner": "me"}):
            with self.subTest(body=str(body)[:40]):
                self.assertEqual(self.put(body).status_code, 422)
        self.assertEqual(self.put(which="short").status_code, 422)

    def test_a_place_twice_or_from_nowhere_is_in_it_once_or_not_at_all(self):
        got = self.put({"places": [{"entity_key": "katzs", "note": "first"}, {"entity_key": "nowhere"}, {"entity_key": "katzs", "note": "again"}]}).json()
        self.assertEqual([(p["entity_key"], p["note"]) for p in got["places"]], [("katzs", "first")])

    def test_one_that_left_the_board_stays_by_its_name(self):
        self.put()
        self.q("update collection_places set entity_key = 'gone away', name = 'Gone Away' where entity_key = 'cellos'")
        got = self.client.get(f"/api/collections/{ID}").json()["places"]
        self.assertEqual([(p["entity_key"], p["name"], p["on_board"]) for p in got][1], ("gone away", "Gone Away", False))
        # And through a change to the rest of it.
        again = self.put({"name": "New name", "places": [{"entity_key": p["entity_key"]} for p in got]}).json()
        self.assertEqual([p["name"] for p in again["places"]][1], "Gone Away")

    def test_an_account_has_only_so_many(self):
        with mock.patch.object(collection_store, "MAX_COLLECTIONS", 1):
            self.assertEqual(self.put().status_code, 200)
            self.assertEqual(self.put(which=OTHER).status_code, 409)
            self.assertEqual(self.put({"name": "Still mine"}).status_code, 200)

    def test_a_deletion_taken_back_has_the_same_link(self):
        self.put()
        self.assertEqual(self.client.delete(f"/api/me/collections/{ID}").status_code, 204)
        self.assertEqual(self.stranger.get(f"/api/collections/{ID}").status_code, 404)
        self.assertEqual(self.client.delete(f"/api/me/collections/{ID}").status_code, 204)
        self.put()
        self.assertEqual(self.stranger.get(f"/api/collections/{ID}").json()["name"], "Crawl")


class Sharing(CollectionCase):
    def test_anyone_with_the_link_reads_it_and_nothing_says_whose_it_is(self):
        self.put()
        r = self.stranger.get(f"/api/collections/{ID}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["own"], r.json()["saved"], len(r.json()["places"])), (False, False, 2))
        self.assertNotIn("owner", r.text)
        self.assertNotIn("example.com", r.text)
        self.assertEqual(self.stranger.get(f"/api/collections/{OTHER}").status_code, 404)
        self.assertEqual(self.stranger.get("/api/me/collections").json(), [])

    def test_only_the_owner_changes_or_deletes_it(self):
        self.put()
        self.assertEqual(self.put({"name": "Taken"}, client=self.friend).status_code, 404)
        self.assertEqual(self.friend.delete(f"/api/me/collections/{ID}").status_code, 204)
        self.assertEqual(self.put(client=self.stranger).status_code, 401)
        self.assertEqual(self.stranger.delete(f"/api/me/collections/{ID}").status_code, 401)
        self.assertEqual(self.stranger.put(f"/api/me/collections/{ID}/saved").status_code, 401)
        self.assertEqual(self.client.get(f"/api/collections/{ID}").json()["name"], "Crawl")
        # Being turned away leaves no account behind.
        self.assertEqual(self.q("select email from users"), [("owner@example.com",)])

    def test_saving_somebody_elses_and_letting_go(self):
        self.put()
        got = self.friend.put(f"/api/me/collections/{ID}/saved").json()
        self.assertEqual((got["own"], got["saved"]), (False, True))
        self.friend.put(f"/api/me/collections/{ID}/saved")
        self.assertEqual(self.mine(self.friend), [ID])
        # The owner's next change is what the friend sees.
        self.put({"name": "Renamed"})
        self.assertEqual(self.friend.get("/api/me/collections").json()[0]["name"], "Renamed")
        self.assertEqual(self.friend.delete(f"/api/me/collections/{ID}/saved").status_code, 204)
        self.assertEqual((self.mine(self.friend), self.mine()), ([], [ID]))
        # Somebody who keeps nothing any more is forgotten.
        self.assertEqual(self.q("select email from users"), [("owner@example.com",)])
        self.assertEqual(self.friend.put(f"/api/me/collections/{OTHER}/saved").status_code, 404)

    def test_saving_your_own_is_nothing(self):
        self.put()
        self.assertFalse(self.client.put(f"/api/me/collections/{ID}/saved").json()["saved"])
        self.assertEqual(self.mine(), [ID])

    def test_a_change_from_another_sites_page_is_refused(self):
        elsewhere = {"Origin": "https://evil.example"}
        self.assertEqual(self.put(headers=elsewhere).status_code, 403)
        for call, path in ((self.client.delete, ID), (self.client.put, f"{ID}/saved"), (self.client.delete, f"{ID}/saved")):
            self.assertEqual(call(f"/api/me/collections/{path}", headers=elsewhere).status_code, 403)


class WithTheAccount(CollectionCase):
    def test_letting_go_of_the_last_place_keeps_the_collections(self):
        self.put()
        self.client.put("/api/me/places/cellos", json=BEEN)
        self.client.delete("/api/me/places/cellos")
        self.assertEqual(self.mine(), [ID])
        self.client.put("/api/me/places/cellos", json=BEEN)
        self.client.delete(f"/api/me/collections/{ID}")
        self.assertEqual(self.keys(), ["cellos"])
        self.client.delete("/api/me/places/cellos")
        self.assertEqual(self.q("select count(*) from users"), [(0,)])

    def test_the_account_takes_them_with_it_and_hands_them_over_first(self):
        self.put()
        self.friend.put(f"/api/me/collections/{ID}/saved")
        out = self.client.get("/api/me/export").json()["collections"]
        self.assertEqual([(c["id"], [p["note"] for p in c["places"]]) for c in out], [(ID, ["Pastrami.", ""])])
        self.assertEqual(self.client.delete("/api/me").status_code, 204)
        self.assertEqual(self.stranger.get(f"/api/collections/{ID}").status_code, 404)
        self.assertEqual(self.mine(self.friend), [])
        self.assertEqual(self.q("""select (select count(*) from collections), (select count(*) from collection_places),
                                          (select count(*) from collection_saves)"""), [(0, 0, 0)])

    def test_a_merge_makes_two_places_one(self):
        self.put({"places": [{"entity_key": "abc", "note": "one"}, {"entity_key": "katzs"}, {"entity_key": "cellos", "note": "two"}]})
        self.q("insert into alias_overrides (entity_key, resolved_key, note) values ('abc', 'cellos', 't')")
        build_views(self.conn)
        try:
            got = self.client.get(f"/api/collections/{ID}").json()["places"]
            self.assertEqual([(p["entity_key"], p["note"]) for p in got], [("cellos", "one"), ("katzs", "")])
        finally:
            self.q("delete from alias_overrides")
            build_views(self.conn)

    def test_before_the_tables_are_made_the_rest_of_the_account_works(self):
        """schema.sql makes them on the poller's boot, which a deploy of the
        web app does not wait for."""
        self.client.put("/api/me/places/cellos", json=BEEN)
        self.client.put("/api/me/places/katzs", json=BEEN)
        for t in ("collection_saves", "collection_places", "collections"):
            self.q(f"alter table {t} rename to {t}_off")
        collection_store.forget_ready()
        try:
            self.assertEqual(self.client.get("/api/me/collections").json(), [])
            self.assertEqual(self.client.get(f"/api/collections/{ID}").status_code, 404)
            self.assertEqual(self.put().status_code, 503)
            self.assertEqual(self.client.get("/api/me/export").json()["collections"], [])
            self.assertEqual(self.client.delete("/api/me/places/katzs").status_code, 204)
            self.assertEqual(self.keys(), ["cellos"])
        finally:
            for t in ("collection_saves", "collection_places", "collections"):
                self.q(f"alter table {t}_off rename to {t}")
            collection_store.forget_ready()

    def test_a_read_only_database_says_so(self):
        with mock.patch.object(appdb, "_options", lambda: "-c default_transaction_read_only=on"):
            appdb.close_pool()
            r = self.put()
            self.assertEqual((r.status_code, "read-only" in r.json()["detail"]), (503, True))
            appdb.close_pool()


if __name__ == "__main__":
    unittest.main()
