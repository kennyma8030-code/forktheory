"""A small made-up city for the tests of Ask's tools: a dozen invented places,
what invented people say of them, and the search data built from that by the
real builder (serving_search.py) and read back by the real reader
(app/searchpack.py).

Meaning is made up too. What a text is about is told by its words (TOPICS),
and texts on one subject lie near one another, so which comments speak to
"quiet enough to talk" does not hang on a network's opinion.

People are p1, p2 and so on; the same number at two places is one person.
"""

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import numpy as np
from psycopg2.extras import Json

import apptest
import pgtest
from apptest import AppCase

import embedding
import serving_search
import subreddits
from app import geo, meaning, queryvec, reading, search, searchcodec, searchpack
from app.ask import look

SUB = subreddits.HOME
NOW = datetime.now(timezone.utc).replace(microsecond=0)      # Reddit gives whole seconds

TOPICS = {
    "quiet": ("quiet", "loud", "hear", "noise", "noisy"),
    "line": ("line", "wait", "queue", "reservation", "reservations"),
    "money": ("$", "price", "bill", "expensive", "cheap", "dollars"),
    "change": ("closed", "moved", "sold", "reopened", "shut"),
    "noodles": ("noodles", "noodle"),
    "tipping": ("tip", "tipping"),
}


def axes(n):
    """Vectors that lie where the codes look, and square to one another."""
    rng = np.random.default_rng(3)
    c = searchcodec.codec()
    z = (rng.random((n, searchcodec.KEPT)) - 0.5) * c.step * 6
    return np.linalg.qr((z @ np.linalg.pinv(c.doc)).T)[0].T.astype(np.float32)


_axes = axes(len(TOPICS) + 1)


def vector(text):
    """What a text is about, as the vector of it."""
    said = text.lower()
    v = sum((_axes[i] for i, words in enumerate(TOPICS.values()) if any(w in said for w in words)), 0.2 * _axes[-1])
    return (v / np.linalg.norm(v)).astype(np.float32)


def rows():
    """[(id, thread, parent, author, days ago, upvotes, body, [(place as
    written, key, more columns)])] of every comment."""
    out = []

    def say(cid, author, days, body, places=(), up=3, thread="t3_talk", parent=None):
        out.append((f"t1_{cid}", thread, parent and f"t1_{parent}", author, days, up, body,
                    [(p[0], p[0].lower(), p[1] if len(p) > 1 else {}) for p in places]))
    good, bad = {"level": 1}, {"level": -1}

    # Zorbello: Italian, liked, quiet; its talk is of the past year.
    say("z1", "p1", 20, "Zorbello is quiet enough to talk all evening.", [("Zorbello", {**good, "tags": ["quiet"]})], 30)
    say("z2", "p2", 30, "We could hear each other at Zorbello, lovely room.", [("Zorbello", {**good, "tags": ["quiet"]})], 9)
    say("z3", "p3", 40, "Zorbello on a Friday is so loud I left with a headache.", [("Zorbello", bad)], 2)
    say("z4", "p4", 50, "Paid $45 a person at Zorbello for pasta and a glass of wine.", [("Zorbello", good)], 5)
    for i in range(5, 14):
        say(f"z{i}", f"p{i}", 60 + i, "Zorbello never lets me down, the pasta is wonderful.",
            [("Zorbello", {**good, "dishes": ["pasta"], "dish": ("pasta", 1), "taste": 1})])
    # Quillfin: Thai, talked about by more people, half of whom knock it.
    say("q1", "p1", 15, "Quillfin is so loud you cannot hear a word.", [("Quillfin", {**bad, "tags": ["loud"]})], 12)
    # One comment on two places: each is told only what stands beside its name.
    say("q2", "p21", 25, "Quillfin has a noisy bar downstairs. Zorbello stays quiet even when it is full.",
        [("Quillfin", {"level": 0}), ("Zorbello", {**good, "tags": ["quiet"]})], 7)
    for i in range(22, 32):
        say(f"q{i}", f"p{i}", 100 + i, "The noodles at Quillfin are superb.",
            [("Quillfin", {**good, "dishes": ["noodles"], "dish": ("noodles", 2), "taste": 2, "tags": ["thai"]})])
    for i in range(32, 42):
        say(f"q{i}", f"p{i}", 100 + i, "Quillfin has gone downhill, bland and pricey for what it is.",
            [("Quillfin", {**bad, "trend": "declined", "taste": -1, "tags": ["thai"], **({"wait": -1} if i < 34 else {})})])
    # Marrowby: Thai, few people, said to have closed.
    say("m1", "p51", 300, "Marrowby makes the best noodles in town.", [("Marrowby", {**good, "dishes": ["noodles"], "tags": ["thai"]})])
    say("m2", "p52", 200, "Marrowby noodles are my comfort food.", [("Marrowby", {**good, "dishes": ["noodles"], "tags": ["thai"]})])
    say("m3", "p53", 45, "Sad news, Marrowby closed for good last week.", [("Marrowby", {"level": 0, "status": "closed"})], 21)
    # Dunmarsh: pizza, much named two years ago and little since. Closed on
    # Mondays is no news of it.
    say("d1", "p61", 35, "Dunmarsh is closed on Mondays, go another day.", [("Dunmarsh", {"level": 0})])
    for i in range(62, 70):
        say(f"d{i}", f"p{i}", 420 + i, "Dunmarsh does a fine square slice.", [("Dunmarsh", {**good, "dishes": ["slice"]})])
    # Ostrelle: pizza, all of its talk is new.
    for i in range(71, 78):
        say(f"o{i}", f"p{i}", i - 60, "Ostrelle is the slice everyone wants now.", [("Ostrelle", {**good, "dishes": ["slice"]})])
    say("o1", "p78", 12, "Expect an hour in line at Ostrelle.", [("Ostrelle", {"level": 0, "wait": -1})], 6)
    # A chain, left out unless asked for.
    for i in range(81, 85):
        say(f"t{i}", f"p{i}", i, "Tumblegate is fine in a pinch.", [("Tumblegate", good)])
    # A post that asks for quiet places: names given without a word more, and
    # an answer that turns on what it replies to.
    say("a1", "p91", 80, "Fennimore", [("Fennimore", {"opinion": "endorse", "level": 1})], 40, "t3_quiet")
    say("a2", "p92", 80, "Zorbello, easily", [("Zorbello", {"opinion": "endorse", "level": 1})], 25, "t3_quiet")
    say("a3", "p93", 79, "Seconded, went twice", [], 4, "t3_quiet", "a1")
    # A subject without a place, for the search by words.
    say("w1", "p94", 10, "Twenty percent is the usual tip here, whatever the machine suggests.", [], 15)
    say("w2", "p95", 500, "Nobody tips on takeout and nobody minds.", [], 50)
    say("w3", "p96", 11, "[deleted]", [])
    say("w4", "p97", 13, "On the etiquette of sharing plates: " + "nobody agrees about it. " * 400, [], 8)
    return out


THREADS = (("t3_talk", "What did you eat this week?", None, 60), ("t3_quiet", "Quiet places for a first date?", "Somewhere we can hear each other.", 12))
PLACES = (("ZORBELLO", "Italian", "Queens"), ("QUILLFIN", "Thai", "Manhattan"), ("MARROWBY", "Thai", "Manhattan"),
          ("DUNMARSH", "Pizza", "Brooklyn"), ("OSTRELLE", "Pizza", "Brooklyn"), ("TUMBLEGATE", "Burgers", "Manhattan"),
          ("FENNIMORE", "French", "Manhattan"))
WEEK = {d: ["17:00-23:00"] for d in ("tue", "wed", "thu", "fri", "sat")} | {"sun": ["11:00-15:00", "17:00-21:00"], "mon": []}
DETAILS = (("zorbello", "price_tier", "$$"), ("zorbello", "hours", json.dumps(WEEK)), ("zorbello", "phone", "555-0100"),
           ("quillfin", "price_tier", "$$$$"), ("quillfin", "hours", json.dumps({d: ["12:00-02:00"] for d in look.DAYS})))
PINS = {"zorbello": [[40.76, -73.92, "12 LARKSPUR STREET", "Queens"], [40.70, -73.99, "9 Mill Lane", "Brooklyn"]]}


def seed(conn):
    with conn.cursor() as cur:
        cur.execute("update extraction_settings set read_version = 'v6'")
        for tid, title, text, n in THREADS:
            cur.execute("insert into threads (id, subreddit, title, selftext, created_utc, num_comments, score) values (%s, %s, %s, %s, %s, %s, 9)",
                        (tid, SUB, title, text, NOW - timedelta(days=90), n))
        cur.execute("insert into threads (id, subreddit, title, created_utc) values ('t3_far', 'FoodLosAngeles', 'Elsewhere', now())")
        cur.execute("""insert into comments (id, thread_id, parent_id, author, body, permalink, created_utc, score, score_settled, subreddit)
                       values ('t1_far', 't3_far', 't3_far', 'p1', 'Not this city, whatever the tip.', '/r/x/', now(), 1, true, 'FoodLosAngeles')""")
        for name, cuisine, borough in PLACES:
            cur.execute("insert into restaurants (name, name_key, cuisine, boroughs, is_chain) values (%s, %s, %s, %s, %s)",
                        (name, name.lower(), cuisine, [borough], name == "TUMBLEGATE"))
        for key, field, value in DETAILS:
            cur.execute("""insert into restaurant_details (subreddit, entity_key, field, value, source_url, confidence, checked_at)
                           values (%s, %s, %s, %s, 'https://example.com', 'high', now())""", (SUB, key, field, value))
        for cid, thread, parent, author, days, up, body, places in rows():
            cur.execute("""insert into comments (id, thread_id, parent_id, parent_comment_id, author, body, permalink, created_utc, score, score_settled)
                           values (%s, %s, %s, %s, %s, %s, %s, %s, %s, true)""",
                        (cid, thread, parent or thread, parent, author, body, f"/r/{SUB}/comments/x/{cid}/", NOW - timedelta(days=days), up))
            cur.execute("""insert into extraction_state (item_id, version, kind, prompt_hash, extracted_at)
                           values (%s, 'v6', 'comment', 'p6', now())""", (cid,))
            for raw, key, m in places:
                dish = m.get("dish")
                cur.execute("""insert into mentions (comment_id, restaurant_raw, entity_key, model_version, prompt_hash, schema_version, kind, opinion,
                                                     overall_level, taste_level, wait_level, status, trend, descriptors, dishes, dish_opinions, experience, avoid)
                               values (%s, %s, %s, 'm', 'p6', 6, 'restaurant', %s, %s, %s, %s, %s, %s, %s, %s, %s, 'firsthand', false)""",
                            (cid, raw, key, m.get("opinion", "stated"), m.get("level"), m.get("taste"), m.get("wait"), m.get("status"), m.get("trend"),
                             Json(m.get("tags", [])), Json(m.get("dishes", [])),
                             Json([{"dish": dish[0], "level": dish[1], "avoid": False}] if dish else [])))
                cur.execute("""insert into comment_embeddings (comment_id, model, input_hash, embedding) values (%s, %s, 'h', %s::halfvec)
                               on conflict do nothing""", (cid, embedding.MODEL_KEY, embedding.to_pgvector(vector(body).tolist())))
    conn.commit()


class AskCity(AppCase):
    """The city above, packed once for the class: nothing here writes to it."""

    @classmethod
    def setUpClass(cls):
        if not pgtest.URL:
            raise unittest.SkipTest(pgtest.SKIP_REASON)
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)    # Windows deletes no file that is still mapped
        cls.addClassCleanup(folder.cleanup)
        for p in (mock.patch.object(apptest, "seed", seed),
                  mock.patch.object(searchpack, "DIR", folder.name),
                  mock.patch.object(queryvec, "vector", vector), mock.patch.object(queryvec, "encoder", lambda: vector),
                  mock.patch.dict(geo._LOCATIONS, {SUB: PINS}),
                  mock.patch.object(meaning.hoods, "lookup", return_value={}),
                  # A cuisine of two places is too small for a filter in a real city.
                  mock.patch.multiple(reading, FEW=1, AREA_KNOWN=1, AREA_SAID=1), mock.patch.multiple(search, TERM_MIN=1, AREA_MIN=1)):
            p.start()
            cls.addClassCleanup(p.stop)
        super().setUpClass()
        cls.addClassCleanup(search.forget)
        cls.pack()

    @classmethod
    def pack(cls):
        search.forget()
        look._news_wish.clear()
        cls.conn.commit()
        serving_search.build(cls.conn, verbose=False, full=True)
        searchpack.sync(cls.conn)
