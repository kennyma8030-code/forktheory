"""The comments behind a score: legacy rows of the wrong shape, and the
permalink rule, on every endpoint that returns mentions."""

from apptest import AppCase
import subreddits


class Evidence(AppCase):
    def test_mentions_of_the_wrong_shape_do_not_500(self):
        r = self.client.get("/api/restaurants/cellos/mentions?limit=50")
        self.assertEqual(r.status_code, 200, r.text)
        by_comment = {m["comment_id"]: m for m in r.json()["items"]}
        self.assertEqual(set(by_comment), {"t1_c1", "t1_c2", "t1_c3"})
        legacy = by_comment["t1_c1"]
        self.assertIsNone(legacy["descriptors"])
        self.assertIsNone(legacy["dishes"])
        self.assertEqual(legacy["aspects"]["food"], -0.9)
        self.assertIsNone(legacy["aspects"]["value"])        # "cheap" is not a score
        self.assertEqual(by_comment["t1_c2"]["descriptors"], ["slice"])

    def test_a_row_an_older_prompt_wrote_has_no_extraction_to_show(self):
        r = self.client.get("/api/restaurants/cellos/mentions?extraction=true&sort=overall")
        self.assertEqual(r.status_code, 200, r.text)
        items = r.json()["items"]
        self.assertEqual(len(items), 3)
        self.assertTrue(all(m["extraction"] is None for m in items))

    def test_deleted_comments_never_link(self):
        items = self.client.get("/api/restaurants/cellos/mentions").json()["items"]
        links = {m["comment_id"]: m["permalink"] for m in items}
        self.assertIsNone(links["t1_c2"])
        self.assertEqual(links["t1_c1"], f"/r/{subreddits.HOME}/comments/a/1/")

    def test_standout_negatives_survive_legacy_rows_and_hide_deleted_links(self):
        r = self.client.get("/api/restaurants/cellos/standout-negatives")
        self.assertEqual(r.status_code, 200, r.text)
        by_comment = {m["comment_id"]: m for m in r.json()}
        self.assertEqual(set(by_comment), {"t1_c1", "t1_c2"})
        self.assertIsNone(by_comment["t1_c1"]["descriptors"])
        self.assertIsNone(by_comment["t1_c2"]["permalink"])

    def answers(self, *sql):
        """{comment: what it answers} for Cellos, with `sql` true meanwhile."""
        self.addCleanup(self.q, "update comments set parent_comment_id = null")
        self.addCleanup(self.q, "update threads set selftext = null, author = null, was_deleted_later = false")
        for one in sql:
            self.q(one)
        items = self.client.get("/api/restaurants/cellos/mentions?limit=50").json()["items"]
        return {m["comment_id"]: m["reply_to"] for m in items}

    def test_a_comment_brings_what_it_answers(self):
        said = self.answers("update comments set parent_comment_id = 't1_c1' where id = 't1_c3'",
                            "update threads set selftext = repeat('a', 1501), author = 'asker' where id = 't3_a'")
        post, parent = said["t1_c1"], said["t1_c3"]
        self.assertEqual((post["kind"], post["gone"], post["author"], post["title"]), ("post", False, "asker", "Best slice?"))
        self.assertEqual(post["body"], "a" * 1500 + "\u2026")
        self.assertEqual((parent["kind"], parent["gone"], parent["author"], parent["body"]), ("comment", False, "u1", "comment 1"))

    def test_nothing_is_given_of_an_answered_thing_once_it_is_deleted(self):
        gone = {"author": None, "created_utc": None, "title": None, "body": None, "gone": True}
        said = self.answers("update comments set parent_comment_id = 't1_c2' where id = 't1_c3'",
                            "update threads set was_deleted_later = true where id = 't3_a'")
        self.assertEqual(said["t1_c3"], {"kind": "comment", **gone})
        self.assertEqual(said["t1_c1"], {"kind": "post", **gone})

    def test_a_parent_never_stored_is_not_called_deleted(self):
        self.assertIsNone(self.answers("update comments set parent_comment_id = 't1_zz' where id = 't1_c3'")["t1_c3"])

    def test_the_model_tolerates_what_the_sql_would_null(self):
        from app.models import Mention
        m = Mention(mention_id=1, comment_id="t1_x", restaurant_raw="x", typed_key="x",
                    descriptors="solid counter slice joint", dishes={"a": 1},
                    aspects={"food": "good", "wait": True, "value": 0.2})
        self.assertIsNone(m.descriptors)
        self.assertIsNone(m.dishes)
        self.assertEqual(m.aspects, {"food": None, "wait": None, "value": 0.2})
