"""The rating (scoring.sql, section 8): latest stated opinions make % positive,
each person's latest word makes the volume, a bare endorse never changes the
rating, and every count clicks through to exactly the comments it counted.

The pure checks run anywhere. The database ones need TEST_DATABASE_URL
(tests/pgtest.py) and seed one place whose every count is worked out by hand
below, so a change to the voice rules shows up as a wrong number.
"""

import unittest
from datetime import timedelta
from typing import get_args
from unittest import mock

from fastapi import HTTPException
from psycopg2.errors import UndefinedColumn, UndefinedTable

import apptest
from apptest import NOW, AppCase

import refresh
import subreddits
from app import geo, queries
from app.models import (CATEGORY_VOICE_FILTERS, OVERALL_BOARDS, RATING_CATEGORIES,
                        RatingBoard, VoiceFilter)
from app.routers import restaurants
from app.routers.ledger import build_rating, rating_only

RATING_VIEWS = ("rating_mentions", "place_voices", "place_recommenders",
                "place_category_voices", "entity_rating", "entity_category_rating")


class Wiring(unittest.TestCase):
    def tearDown(self):
        queries.forget_rating_ready()

    def test_every_board_and_voice_is_whitelisted(self):
        self.assertEqual(set(get_args(RatingBoard)), set(OVERALL_BOARDS) | set(RATING_CATEGORIES))
        self.assertEqual(set(queries.RATING_BOARDS), set(OVERALL_BOARDS))
        self.assertEqual(set(get_args(VoiceFilter)), set(queries.VOICE_SOURCES))
        self.assertEqual(set(CATEGORY_VOICE_FILTERS), set(queries.CATEGORY_VOICE_SOURCES))

    def test_the_rating_is_built_and_checked_by_name(self):
        self.assertLess(refresh.SQL_FILES.index("scoring_mentions.sql"), refresh.SQL_FILES.index("scoring.sql"))
        self.assertLessEqual(set(RATING_VIEWS) - {"rating_mentions"}, set(refresh.TABLES))
        with open(refresh.os.path.join(refresh.HERE, "scoring.sql"), encoding="utf-8") as f:
            created = refresh.created_views(f.read())
        self.assertTrue(set(RATING_VIEWS) | {"rating_params"} <= set(created))
        self.assertEqual(set(queries.RATING_VIEWS), set(RATING_VIEWS) | {"rating_params"})

    def test_build_rating(self):
        self.assertIsNone(build_rating(None))
        cat = dict(category="wait", pos=1, neg=0, neutral=0, pct_pos=1.0, lb=0.4, rankable=False)
        only_cat = build_rating({"overall": None, "categories": [cat], "window_days": 365})
        self.assertEqual((only_cat.pos, only_cat.recommenders, only_cat.badge, only_cat.busy),
                         (0, 0, None, False))
        self.assertEqual(only_cat.categories["wait"].lb, 0.4)

    def test_missing_views_degrade(self):
        """Not built: no rating and no query. Gone under a query: rolled back,
        no rating, and the next call looks again."""
        conn = mock.Mock()
        never = mock.Mock(side_effect=AssertionError("queried"))
        with mock.patch.object(queries, "rating_ready", return_value=False):
            self.assertEqual(queries.ratings_for(conn, "FoodNYC", ["k"], never, never), {})

        gone = mock.Mock(side_effect=UndefinedTable())
        queries._rating_ready.update(at=queries.time.monotonic(), ready=True)
        self.assertEqual(queries.ratings_for(conn, "FoodNYC", ["k"], gone, gone), {})
        conn.rollback.assert_called()
        self.assertIsNone(queries._rating_ready["at"])

        queries._rating_ready.update(at=queries.time.monotonic(), ready=True)
        with mock.patch("app.routers.ledger.fetch_value"):
            with self.assertRaises(HTTPException) as cm:
                rating_only(conn, mock.Mock(side_effect=UndefinedTable()))
        self.assertEqual(cm.exception.status_code, 503)
        self.assertIsNone(queries._rating_ready["at"])

        # An older build's views, missing a column: the same.
        queries._rating_ready.update(at=queries.time.monotonic(), ready=True)
        stale = mock.Mock(side_effect=UndefinedColumn())
        self.assertEqual(queries.ratings_for(conn, "FoodNYC", ["k"], stale, stale), {})
        queries._rating_ready.update(at=queries.time.monotonic(), ready=True)
        with self.assertRaises(UndefinedColumn):
            queries.ratings_for(conn, "FoodNYC", ["k"], stale, stale, strict=True)
        with self.assertRaises(HTTPException) as cm:
            rating_only(conn, lambda: queries.ratings_for(conn, "FoodNYC", ["k"], stale, stale, strict=True))
        self.assertEqual(cm.exception.status_code, 503)


def seed(conn):
    """One thread, place "alpha" and place "beta", all v6 rows read live.

    alpha, person by person (rating = latest stated; volume = latest word):
      a1..a10   stated +1 (a1 at +2), taste +1        pos x10 (1 superlative); pos
      a2 again  later, stated, no overall, wait -1    not a voice at all; wait neg
      flip      stated -1, then later +1              pos; pos
      [deleted] two comments, stated +1               two people: pos x2; pos x2
      pe        stated +1, then later a bare endorse  pos; endorse, recommends
      dt        stated -1, then later a bare endorse  neg; endorse, does NOT recommend
      n1        stated -1, taste -1, comment deleted  neg; neg
      n2        avoid, opinion none, no level         neg (level -1); neg
      sk        avoid on an endorse at level +1       neg (level -1); neg -- never recommends
      z         stated 0                              neutral; neutral
      e1..e3    endorse (e1 with taste +1)            none; endorse x3, no taste
      dup       one comment naming it twice: "alpha x" stated +1 (resolves to
                alpha) and then "alpha" endorse        pos; pos -- the stated one wins the tie
      pd        stated -1, past, trend declined        neg ("better before, now mid"); neg
      pa        stated +1 and taste +1, past, no trend nothing
      sp        avoid, past, no trend                  neg -- an avoid is a neg whatever its time; neg
      old1      stated -1, 400 days ago                neg -- a voice counts however old; neg
      AutoModerator endorse, c1 stated +1 'closed': nothing
    rating: pos 15, neg 7, neutral 1, superlative 1
    volume: recommenders 14 latest pos + e1..e3 + pe = 18, endorse 4; 26 people
    beta: three stated +1, not rankable.
    """
    # (author, minutes ago, key, opinion, overall, avoid, taste, wait, status,
    #  timeframe, trend, comment)
    rows = []
    for i in range(1, 11):
        rows.append((f"a{i}", 100 + i, "alpha", "stated", 2 if i == 1 else 1, False, 1, None,
                     None, None, None, None))
    rows += [
        ("a2", 10, "alpha", "stated", None, False, None, -1, None, None, None, None),
        ("flip", 500, "alpha", "stated", -1, False, None, None, None, None, None, None),
        ("flip", 50, "alpha", "stated", 1, False, None, None, None, None, None, None),
        ("[deleted]", 60, "alpha", "stated", 1, False, None, None, None, None, None, None),
        ("[deleted]", 61, "alpha", "stated", 1, False, None, None, None, None, None, None),
        ("pe", 300, "alpha", "stated", 1, False, None, None, None, None, None, None),
        ("pe", 20, "alpha", "endorse", 1, False, None, None, None, None, None, None),
        ("dt", 310, "alpha", "stated", -1, False, None, None, None, None, None, None),
        ("dt", 21, "alpha", "endorse", 1, False, None, None, None, None, None, None),
        ("n1", 70, "alpha", "stated", -1, False, -1, None, None, None, None, None),
        ("n2", 71, "alpha", "none", None, True, None, None, None, None, None, None),
        ("sk", 73, "alpha", "endorse", 1, True, None, None, None, None, None, None),
        ("z", 72, "alpha", "stated", 0, False, None, None, None, None, None, None),
        ("e1", 80, "alpha", "endorse", 1, False, 1, None, None, None, None, None),
        ("e2", 81, "alpha", "endorse", 1, False, None, None, None, None, None, None),
        ("e3", 82, "alpha", "endorse", None, False, None, None, None, None, None, None),
        ("dup", 40, "alpha x", "stated", 1, False, None, None, None, None, None, "t1_dup"),
        ("dup", 40, "alpha", "endorse", 1, False, None, None, None, None, None, "t1_dup"),
        ("pd", 44, "alpha", "stated", -1, False, None, None, None, "past", "declined", None),
        ("pa", 45, "alpha", "stated", 1, False, 1, None, None, "past", None, None),
        ("sp", 46, "alpha", "stated", None, True, None, None, None, "past", None, None),
        ("AutoModerator", 90, "alpha", "endorse", 1, False, None, None, None, None, None, None),
        ("c1", 91, "alpha", "stated", 1, False, None, None, "closed", None, None, None),
        ("old1", 400 * 24 * 60, "alpha", "stated", -1, False, None, None, None, None, None, None),
        ("b1", 30, "beta", "stated", 1, False, None, None, None, None, None, None),
        ("b2", 31, "beta", "stated", 1, False, None, None, None, None, None, None),
        ("b3", 32, "beta", "stated", 1, False, None, None, None, None, None, None),
    ]
    with conn.cursor() as cur:
        cur.execute("""insert into threads (id, subreddit, title, created_utc)
                       values ('t3_r', %s, 'Where to eat?', %s)""",
                    (subreddits.HOME, NOW - timedelta(days=500)))
        made = set()
        for n, (author, ago, key, opinion, overall, avoid, taste, wait, status, timeframe,
                trend, cid) in enumerate(rows):
            cid = cid or f"t1_r{n}"
            if cid not in made:
                made.add(cid)
                cur.execute("""insert into comments (id, thread_id, parent_id, author, body,
                                                     permalink, created_utc, score, score_settled,
                                                     was_deleted_later)
                               values (%s, 't3_r', 't3_r', %s, 'x', %s, %s, 1, true, %s)""",
                            (cid, author, f"/r/{subreddits.HOME}/comments/r/{n}/",
                             NOW - timedelta(minutes=ago), author == "n1"))
                cur.execute("""insert into extraction_state (item_id, version, kind, prompt_hash,
                                                             extracted_at)
                               values (%s, 'v6', 'comment', 'p6', now())""", (cid,))
            cur.execute("""insert into mentions (comment_id, restaurant_raw, entity_key,
                                                 model_version, prompt_hash, schema_version, kind,
                                                 opinion, overall_level, avoid, taste_level,
                                                 wait_level, status, timeframe, trend)
                           values (%s, %s, %s, 'm', 'p6', 6, 'restaurant', %s, %s, %s, %s, %s,
                                   %s, %s, %s)""",
                        (cid, key, key, opinion, overall, avoid, taste, wait, status, timeframe,
                         trend))
        cur.execute("""insert into alias_overrides (entity_key, resolved_key, note)
                       values ('alpha x', 'alpha', 'test')""")
        cur.execute("update extraction_settings set read_version = 'v6'")
    conn.commit()


class Rating(AppCase):
    @classmethod
    def setUpClass(cls):
        with mock.patch.object(apptest, "seed", seed):
            super().setUpClass()

    def setUp(self):
        queries.forget_rating_ready()

    def test_said_reads_a_mention_as_the_rating_does(self):
        """queries.SAID restates scoring.sql's `said`, which cannot be
        imported: the two have to agree on every mention the rating weighed."""
        rows = self.q(f"""select r.said, {queries.SAID_SQL}
                          from rating_mentions r join mentions m on m.id = r.mention_id""")
        names = {"pos": "positive", "neg": "negative", "neutral": "neutral", "endorse": "recommendation", None: None}
        self.assertLessEqual({"pos", "neg", "neutral", "endorse"}, {said for said, _ in rows})
        for said, ours in rows:
            self.assertEqual(ours, names[said])

    def test_counts(self):
        r = self.client.get("/api/restaurants/alpha").json()["rating"]
        self.assertEqual((r["pos"], r["neg"], r["neutral"], r["superlative"],
                          r["endorse"], r["recommenders"]), (15, 7, 1, 1, 4, 18))
        self.assertAlmostEqual(r["pct_pos"], 15 / 22)
        self.assertAlmostEqual(r["neg_share"], 7 / 22)
        self.assertTrue(r["rankable"] and r["busy"])
        self.assertEqual(r["badge"], "consensus")      # the only rankable place
        self.assertLess(r["lb"], r["pct_pos"])
        taste, wait = r["categories"]["taste"], r["categories"]["wait"]
        self.assertEqual((taste["pos"], taste["neg"], taste["rankable"]), (10, 1, True))
        self.assertEqual((wait["pos"], wait["neg"], wait["rankable"]), (0, 1, False))
        beta = self.client.get("/api/restaurants/beta").json()["rating"]
        self.assertEqual((beta["pos"], beta["rankable"], beta["busy"], beta["badge"]),
                         (3, False, False, None))

    def test_a_window_leaves_out_what_is_older(self):
        """window_days is 0, for every voice there is; a number there still
        counts only voices that recent. Rolled back, so no other test sees it."""
        counted = "select count(*) from rating_mentions where entity_key = 'alpha' and person = 'old1'"
        conn = apptest.pgtest.connect()
        try:
            with conn.cursor() as cur:
                for days, n in ((0, 1), (365, 0), (401, 1)):
                    cur.execute(f"""create or replace view rating_params as
                                    select {days} as window_days, 1.28::float8 as z, 10 as min_rated, 8 as min_category_rated,
                                           0.10::float8 as busy_pct, 0.50::float8 as share_pct, 0.85::float8 as gem_pct""")
                    cur.execute(counted)
                    self.assertEqual(cur.fetchone()[0], n, days)
        finally:
            conn.rollback()
            conn.close()

    def test_boards(self):
        # Highest rated: every place with a stated opinion, by lb, so beta is
        # on it though not rankable, and its 3 for 3 (lb 0.65) is above
        # alpha's 15 of 22 (lb 0.55).
        top = self.client.get("/api/boards?board=top").json()
        self.assertEqual([i["entity_key"] for i in top["items"]], ["beta", "alpha"])
        self.assertEqual([i["rating"]["rankable"] for i in top["items"]], [False, True])
        self.assertEqual((top["total"], top["lines"]["busy_line"]), (2, 18))
        second = self.client.get("/api/boards?board=top&limit=1&offset=1").json()
        self.assertEqual(([i["entity_key"] for i in second["items"]], second["total"]),
                         (["alpha"], 2))
        # The landing page's three want a percentage each: rated places only,
        # though a thinner one is above them on the board.
        rated = self.client.get("/api/boards?board=top&rated=true").json()
        self.assertEqual(([i["entity_key"] for i in rated["items"]], rated["total"]),
                         (["alpha"], 1))
        past_end = self.client.get("/api/boards?board=top&offset=5").json()
        self.assertEqual((past_end["items"], past_end["total"]), ([], 2))
        # Read to its last place: an offset past ten thousand is still a page.
        self.assertEqual(self.client.get("/api/boards?board=top&offset=20000").status_code, 200)
        self.assertEqual(self.client.get("/api/boards?board=gems").json()["items"], [])
        taste = self.client.get("/api/boards?board=taste").json()
        self.assertEqual([i["entity_key"] for i in taste["items"]], ["alpha"])

    def test_a_need_keeps_the_places_rated_well_for_it(self):
        """The ledger's filter and its thresholds, on a board and its pins,
        with and without a map area, whose cached order must not be shared
        between needs."""
        scores = {r["entity_key"]: r["aspects"] for r in self.client.get("/api/boards").json()["items"]}
        self.assertEqual(set(scores), {"alpha", "beta"})
        everywhere = {subreddits.HOME: {k: [[40.7, -74.0, "", ""]] for k in scores}}
        box = "bbox=-75,40,-73,41"
        with mock.patch.object(geo, "_LOCATIONS", everywhere):
            for need, floor in queries.LEDGER_NEEDS.items():
                want = [k for k in ("beta", "alpha") if (scores[k][need] or -9) >= floor]
                for area in ("", box):
                    with self.subTest(need=need, area=area):
                        got = self.client.get(f"/api/boards?need={need}&need={need}&{area}").json()
                        self.assertEqual([i["entity_key"] for i in got["items"]], want)
                        self.assertEqual((got["total"], got["needs"]), (len(want), [need]))
                        pins = self.client.get(f"/api/boards/pins?need={need}&{area}").json()
                        self.assertEqual([p[1] for p in pins], want)
        self.assertEqual(self.client.get("/api/boards").json()["needs"], [])
        self.assertEqual(self.client.get("/api/boards?need=price").status_code, 422)

    def test_a_topic_and_a_search_narrow_one_list(self):
        """?q= on the voices is /mentions' search of the text, met with the
        voice and the category; the total is what is left."""
        self.q("""update comments set body = 'Crisp crust, 50%% char' where author in ('a3', 'n1');
                  update comments set body = 'crust fine' where author = 'a4'; select 1""")

        def authors(scope, q):
            r = self.client.get(f"/api/restaurants/alpha/voices?limit=200{scope}&q={q}").json()
            self.assertEqual(r["total"], len(r["items"]))
            return {m["author"] for m in r["items"]}
        self.assertEqual(authors("", "crust"), {"a3", "a4", "n1"})
        self.assertEqual(authors("&voice=pos", "crust"), {"a3", "a4"})
        self.assertEqual(authors("&voice=pos&category=taste", "crust%20crisp"), {"a3"})
        self.assertEqual(authors("&voice=opinions", "50%25"), {"a3", "n1"})
        self.assertEqual(authors("", "nobody%20wrote%20this"), set())

    def test_a_comment_says_whether_it_is_for_or_against(self):
        """`said` needs no extraction view: the rating's own reading of each
        mention, null where the database has no v6 columns to read it from."""
        voices = self.client.get("/api/restaurants/alpha/voices?limit=200&voice=all").json()["items"]
        word = {"pos": "positive", "neg": "negative", "neutral": "neutral", "endorse": "recommendation"}
        self.assertEqual({m["voice"] for m in voices}, set(word))
        for m in voices:
            self.assertEqual(m["said"], word[m["voice"]], m["author"])
            self.assertIsNone(m["extraction"])
        said = {m["said"] for m in self.client.get("/api/restaurants/alpha/mentions?limit=200").json()["items"]}
        self.assertLessEqual(set(word.values()), said)
        with mock.patch.object(queries, "v6_ready", return_value=False):
            for path in ("mentions", "voices"):
                r = self.client.get(f"/api/restaurants/alpha/{path}")
                self.assertEqual((r.status_code, {m["said"] for m in r.json()["items"]}), (200, {None}))

    def test_the_detail_without_its_workings_never_asks_for_them(self):
        """aspect_detail aggregates the whole city, so workings=false must
        skip the query and not only drop its rows. All else is the same."""
        full = self.client.get("/api/restaurants/alpha").json()
        self.assertTrue(full["spellings"])
        with mock.patch.object(queries, "aspect_detail", return_value=[]) as aspects, \
                mock.patch.object(queries, "momentum_windows", return_value=[]) as momentum, \
                mock.patch.object(queries, "spellings", return_value=[]) as spellings:
            self.client.get("/api/restaurants/alpha")
            for asked in (aspects, momentum, spellings):
                asked.assert_called_once()
                asked.reset_mock()
            r = self.client.get("/api/restaurants/alpha?workings=false")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {**full, "aspects": [], "momentum": [], "spellings": []})
        for asked in (aspects, momentum, spellings):
            asked.assert_not_called()

    def test_the_map_is_given_a_boards_places_in_the_boards_order(self):
        # alpha on the city's list with a cuisine, which its pin's icon is
        # picked by; beta on no list, so no cuisine.
        self.q("""insert into restaurants (name, name_key, cuisine, boroughs)
                  values ('Alpha', 'alpha', 'Pizza', '{Manhattan}') returning 1""")
        apptest.refresh_board(self.conn)
        self.addCleanup(apptest.refresh_board, self.conn)
        self.addCleanup(self.q, "delete from restaurants where name_key = 'alpha' returning 1")
        top = self.client.get("/api/boards?board=top").json()["items"]
        self.assertEqual([i["entity_key"] for i in top], ["beta", "alpha"])
        where = {"alpha": [[40.72, -73.99, "1 A ST", "Manhattan"]], "beta": [[40.68, -73.95, "", ""]]}
        with mock.patch.dict(geo._LOCATIONS, {subreddits.HOME: where}):
            # [position, key, name, lat, lng, percent, cuisine]: percent is the
            # rating's percent positive where it is rankable (beta's three
            # voices are too few), cuisine the place's label or null.
            self.assertEqual(self.client.get("/api/boards/pins?board=top").json(),
                             [[1, "beta", top[0]["name"], 40.68, -73.95, None, None],
                              [2, "alpha", top[1]["name"], 40.72, -73.99,
                               round(top[1]["rating"]["pct_pos"] * 100), "Pizza"]])
            self.assertFalse(top[0]["rating"]["rankable"])
            self.assertTrue(top[1]["rating"]["rankable"])
            # A board's own places only, and a filter that empties it empties the map.
            self.assertEqual([p[1] for p in self.client.get("/api/boards/pins?board=taste").json()],
                             ["alpha"])
            # What it is ranked by is what its pin says, as its row does: ten
            # liked the food and one did not, whatever they made of the place.
            food = self.client.get("/api/boards?board=taste").json()["items"][0]["rating"]["categories"]["taste"]
            self.assertTrue(food["rankable"])
            self.assertEqual(self.client.get("/api/boards/pins?board=taste").json()[0][5], round(food["pct_pos"] * 100))
            with mock.patch.object(queries, "pin_percents", return_value={}) as asked:
                self.client.get("/api/boards/pins?board=taste")
                self.client.get("/api/boards/pins?board=top")
            self.assertEqual([c.args[4] for c in asked.call_args_list], ["taste", None])
            self.assertEqual(self.client.get("/api/boards/pins?board=top&cuisine=Nothing").json(), [])
        # A place with no coordinates keeps its position and gets no pin.
        with mock.patch.dict(geo._LOCATIONS, {subreddits.HOME: {"alpha": where["alpha"]}}):
            self.assertEqual([p[:2] for p in self.client.get("/api/boards/pins?board=top").json()],
                             [[2, "alpha"]])

    def test_a_board_kept_to_the_maps_area(self):
        # beta is pinned outside the box, alpha inside; ?bbox= keeps alpha
        # alone and counts it alone, and a box around both keeps the board's
        # own order. Its rating is the one the whole board gives it.
        pins = {subreddits.HOME: {"alpha": [[40.7, -74.0, "", ""]], "beta": [[41.5, -73.0, "", ""]]}}
        whole = self.client.get("/api/boards?board=top").json()
        with mock.patch.object(geo, "_LOCATIONS", pins):
            area = self.client.get("/api/boards?board=top&bbox=-74.1,40.6,-73.9,40.8").json()
            both = self.client.get("/api/boards?board=top&bbox=-75,40,-72,42").json()
            past = self.client.get("/api/boards?board=top&bbox=-75,40,-72,42&offset=2").json()
            empty = self.client.get("/api/boards?board=top&bbox=-1,-1,1,1").json()
            # The map's pins for the area are its places, numbered within it:
            # alpha is second on the whole board and first in the area.
            area_pins = self.client.get("/api/boards/pins?board=top&bbox=-74.1,40.6,-73.9,40.8").json()
            city_pins = self.client.get("/api/boards/pins?board=top").json()
            none_pins = self.client.get("/api/boards/pins?board=top&bbox=-1,-1,1,1").json()
        alpha = area["items"][0]
        self.assertEqual(area_pins, [[1, "alpha", alpha["name"], 40.7, -74.0,
                                      round(alpha["rating"]["pct_pos"] * 100), None]])
        self.assertEqual([p[:2] for p in city_pins], [[1, "beta"], [2, "alpha"]])
        self.assertEqual(none_pins, [])
        self.assertEqual(self.client.get("/api/boards/pins?board=top").headers.get("cache-control"), "no-cache")
        self.assertEqual(self.client.get("/api/boards/pins?board=top&bbox=1,2,3").status_code, 422)
        self.assertEqual(([i["entity_key"] for i in area["items"]], area["total"]), (["alpha"], 1))
        self.assertEqual(area["bbox"], [-74.1, 40.6, -73.9, 40.8])
        self.assertEqual(area["items"][0]["rating"],
                         next(i for i in whole["items"] if i["entity_key"] == "alpha")["rating"])
        self.assertEqual(([i["entity_key"] for i in both["items"]], both["total"]), (["beta", "alpha"], 2))
        self.assertEqual((past["items"], past["total"]), ([], 2))
        self.assertEqual((empty["items"], empty["total"]), ([], 0))

    def test_comments_sort_by_what_the_extractor_read(self):
        def levels(qs, field="overall_level", path="mentions"):
            r = self.client.get(f"/api/restaurants/alpha/{path}?limit=200&extraction=true&{qs}")
            self.assertEqual(r.status_code, 200, r.text)
            return [m["extraction"][field] for m in r.json()["items"]]

        def said(got):
            return [x for x in got if x is not None]

        down = levels("sort=overall")
        # Highest first, and the comments that gave no overall verdict last.
        self.assertEqual(down[0], 2)
        self.assertEqual(said(down), sorted(said(down), reverse=True))
        self.assertEqual(down[len(said(down)):], [None] * (len(down) - len(said(down))))
        up = levels("sort=overall&order=asc")
        # Lowest first is not the list reversed: nothing said is still last.
        self.assertEqual(up[0], -1)
        self.assertEqual(said(up), sorted(said(up)))
        self.assertIsNone(up[-1])
        self.assertEqual(len(up), len(down))
        # Each level is its own sort, on a category's voices too.
        self.assertEqual(said(levels("sort=wait", "wait_level")), [-1])
        self.assertEqual(levels("sort=wait", "wait_level")[0], -1)
        taste = levels("sort=taste&order=asc&voice=opinions&category=taste", "taste_level", "voices")
        self.assertEqual(taste, sorted(taste))
        self.assertEqual((taste[0], len(taste)), (-1, 11))
        self.assertEqual(self.client.get(
            "/api/restaurants/alpha/mentions?sort=overall&order=sideways").status_code, 422)

    def test_a_comment_carries_its_extraction_only_when_asked(self):
        plain = self.client.get("/api/restaurants/alpha/mentions?limit=200").json()["items"]
        self.assertTrue(all(m["extraction"] is None for m in plain))
        got = self.client.get("/api/restaurants/alpha/mentions?limit=200&extraction=true").json()["items"]
        pd = next(m for m in got if m["author"] == "pd")["extraction"]
        self.assertEqual((pd["opinion"], pd["overall_level"], pd["timeframe"], pd["trend"], pd["kind"]),
                         ("stated", -1, "past", "declined", "restaurant"))
        # The whole schema, filled in or not, so the page can list every field.
        self.assertEqual(set(pd), {
            "kind", "named_in", "location", "experience", "opinion", "overall_level", "taste_level",
            "value_level", "service_level", "atmosphere_level", "wait_level", "avoid", "dish_opinions",
            "notes", "tags", "price_level", "timeframe", "trend", "status", "is_chain"})
        self.assertIsNone(pd["wait_level"])

    def test_a_database_without_v6_storage_refuses_the_extraction_instead_of_guessing(self):
        absent = lambda conn, sql, params=None, default=None: False       # noqa: E731
        queries.forget_v6_ready()
        try:
            with mock.patch.object(restaurants, "fetch_value", absent):
                for qs in ("sort=overall", "extraction=true"):
                    for path in ("mentions", "voices"):
                        r = self.client.get(f"/api/restaurants/alpha/{path}?{qs}")
                        self.assertEqual(r.status_code, 503, r.text)
        finally:
            queries.forget_v6_ready()
        self.assertEqual(self.client.get("/api/restaurants/alpha/mentions?sort=score").status_code, 200)

    def test_every_count_clicks_through(self):
        def total(qs):
            return self.client.get(f"/api/restaurants/alpha/voices?{qs}").json()["total"]
        self.assertEqual({v: total(f"voice={v}") for v in
                          ("pos", "neg", "neutral", "opinions", "superlative",
                           "endorse", "recommenders", "all")},
                         dict(pos=15, neg=7, neutral=1, opinions=22, superlative=1,
                              endorse=4, recommenders=18, all=26))
        self.assertEqual(total("voice=pos&category=taste"), 10)
        self.assertEqual(total("voice=opinions&category=taste"), 11)
        self.assertEqual(self.client.get(
            "/api/restaurants/alpha/voices?voice=endorse&category=taste").status_code, 422)
        neg = self.client.get("/api/restaurants/alpha/voices?voice=neg").json()["items"]
        # Every neg carries a negative level, avoids included.
        self.assertTrue(all(m["level"] is not None and m["level"] < 0 for m in neg))
        self.assertEqual({m["author"] for m in neg}, {"n1", "n2", "sk", "pd", "dt", "sp", "old1"})
        # n1's comment was deleted from Reddit: still counted, never linked.
        self.assertIsNone(next(m for m in neg if m["author"] == "n1")["permalink"])
        recs = self.client.get("/api/restaurants/alpha/voices?voice=recommenders&limit=200").json()
        by = {m["author"]: m["voice"] for m in recs["items"]}
        self.assertEqual((by["pe"], by["dup"]), ("endorse", "pos"))
        self.assertNotIn("sk", by)
        self.assertNotIn("dt", by)

    def test_ledger_rows_carry_the_rating(self):
        items = self.client.get("/api/ledger?category=top&window=7").json()["items"]
        alpha = next(i for i in items if i["entity_key"] == "alpha")
        self.assertEqual(alpha["rating"]["recommenders"], 18)

    def test_without_the_views_the_rating_is_null(self):
        with mock.patch.object(queries, "rating_ready", return_value=False):
            items = self.client.get("/api/ledger?category=top&window=7").json()["items"]
            self.assertTrue(items and all(i["rating"] is None for i in items))
            one = self.client.get("/api/ledger/entity?key=alpha").json()
            self.assertIsNone(one["rating"])
            self.assertIsNone(self.client.get("/api/restaurants/alpha").json()["rating"])
            self.assertEqual(self.client.get("/api/boards").status_code, 503)
            self.assertEqual(self.client.get("/api/boards/pins").status_code, 503)
            self.assertEqual(self.client.get("/api/restaurants/alpha/voices").status_code, 503)
