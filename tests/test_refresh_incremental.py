"""A refresh that takes in only what changed leaves the same scores as a
rebuild from nothing, row for row, and as the materialized views it replaced
(tests/scoring_compare.py): mentions added, edited, deleted and merged, votes,
names, lists, whole cities, and time going by."""

import datetime as dt
import random
import re
import threading
import os
import tempfile
import unittest
from unittest import mock

import pgtest
from psycopg2.extras import Json, execute_values

import refresh
import scoring_compare

NOW = dt.datetime(2026, 12, 20, 12, tzinfo=dt.timezone.utc)
CITIES = ("FoodNYC", "chicagofood", "austinfood")
NAMES = ["katzs delicatessen", "katz", "katzs", "lucali", "joes pizza", "joes", "via carota", "semma", "los tacos",
         "tacos", "golden diner", "keens", "keens steakhouse", "empire", "the corner store", "noodle house"]
LISTED = ["katzs delicatessen", "lucali", "joes pizza", "via carota", "keens steakhouse", "empire diner", "golden diner"]
PEOPLE = [f"u{i}" for i in range(14)] + ["[deleted]", "[deleted]", "AutoModerator", None]


class Corpus(pgtest.PgCase):
    """A small city or three, written through the same tables production has."""

    def setUp(self):
        super().setUp()
        with open(refresh.os.path.join(refresh.HERE, "extract_v6_schema.sql"), encoding="utf-8") as f:
            self.sql(f.read())
        self.sql("set lock_timeout = 0; update extraction_settings set read_version = 'v6'")
        self.r = random.Random(self.id())
        self.n = 0
        self.now = NOW
        patches = (mock.patch.object(refresh, "_now", lambda conn: self.now), mock.patch.object(refresh, "PAUSE", 0))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def sql(self, text, *args):
        with self.conn.cursor() as cur:
            cur.execute(text, args or None)
        self.conn.commit()

    def lists(self):
        for i, name in enumerate(LISTED):
            self.sql("insert into restaurants (name, name_key, cuisine, boroughs, is_chain, closed) values (%s, %s, %s, %s, %s, %s)",
                     name.upper(), name, "Pizza" if "pizza" in name else "American", ["Manhattan"], i == 2, i == 5)
        for city in CITIES[1:]:
            for name in LISTED[1:]:
                self.sql("insert into city_restaurants (subreddit, name, name_key, areas, source) values (%s, %s, %s, %s, 's')",
                         city, name.title(), name, ["Loop"])

    def thread(self, city):
        self.n += 1
        words = self.r.choice(["Best pizza?", "Is Katz worth it", "Thoughts on Lucali", "Weekend plans"])
        self.sql("insert into threads (id, subreddit, title, selftext, created_utc) values (%s, %s, %s, %s, %s)",
                 f"t3_{self.n}", city, words, self.r.choice([None, "we like joes pizza"]), self.now)
        return f"t3_{self.n}"

    def comment(self, city, thread, parent=None, days=None):
        self.n += 1
        cid = f"t1_{self.n}"
        days = self.r.choice([self.r.uniform(0, 30), self.r.uniform(0, 400), self.r.uniform(300, 1300)]) if days is None else days
        self.sql("""insert into comments (id, subreddit, thread_id, parent_id, parent_comment_id, root_comment_id, body, permalink,
                                          created_utc, author, score, score_settled)
                    values (%s, %s, %s, %s, %s, %s, 'b', 'p', %s, %s, %s, %s)""",
                 cid, city, thread, parent or thread, parent, self.r.choice([parent, None]) if parent else cid,
                 self.now - dt.timedelta(days=days), self.r.choice(PEOPLE), self.r.randint(-5, 60), self.r.random() < .8)
        return cid

    def mention(self, comment, name=None, **over):
        r = self.r
        level = r.choice([None, -2, -1, 0, 1, 2])
        row = dict(comment_id=comment, restaurant_raw="x", entity_key=name or r.choice(NAMES), aspects=Json(r.choice([
                       {}, {"food": .67, "wait": None}, {"food": -.67, "service": .33}, {"food": .3}, {"value": -1.0},
                       {"food": 1.0, "value": .67, "service": 0, "atmosphere": .33, "wait": -.33}, {"food": "good"}])),
                   is_firsthand=r.choice([True, False, None]), is_negated=r.random() < .1, model_version="m",
                   prompt_hash="p6", schema_version=6, kind=r.choice(["restaurant"] * 8 + ["grocery"]),
                   opinion=r.choice(["stated", "stated", "endorse", "none"]), overall_level=level,
                   taste_level=r.choice([None, level]), wait_level=r.choice([None, 1, -1]), value_level=r.choice([None, 0]),
                   avoid=r.choice([None, False, False, False, True]), timeframe=r.choice([None, "current", "current", "past"]),
                   trend=r.choice([None, None, "declined", "improved"]), status=r.choice([None] * 9 + ["closed"]))
        row.update(over)
        cols = ", ".join(row)
        with self.conn.cursor() as cur:
            cur.execute(f"insert into mentions ({cols}) values ({', '.join(['%s'] * len(row))}) "
                        "on conflict do nothing returning id", list(row.values()))
            got = cur.fetchone()
            cur.execute("""insert into extraction_state (item_id, version, kind, prompt_hash, extracted_at)
                           values (%s, 'v6', 'comment', %s, now()) on conflict do nothing""", (comment, "p6"))
        self.conn.commit()
        return got[0] if got else None

    def talk(self, city, n):
        """n comments on a few threads, most of them naming a place or two."""
        threads, comments = [self.thread(city) for _ in range(max(1, n // 12))], []
        for _ in range(n):
            t = self.r.choice(threads)
            parents = [c for c, of in comments if of == t]
            c = self.comment(city, t, self.r.choice(parents) if parents and self.r.random() < .5 else None)
            comments.append((c, t))
            for _ in range(self.r.choice([0, 1, 1, 2, 3])):
                self.mention(c)
        return [c for c, _ in comments]

    def fill(self):
        self.lists()
        for city, n in zip(CITIES, (90, 40, 25)):
            self.talk(city, n)
        self.sql("insert into alias_overrides (subreddit, entity_key, resolved_key) values ('FoodNYC', 'katz', 'katzs delicatessen')")
        self.sql("insert into excluded_entities (subreddit, entity_key) values ('FoodNYC', 'the corner store')")

    def refresh(self, **kw):
        """Only what changed, unless told otherwise: NOW is days ago by the real clock."""
        kw.setdefault("decay_hours", 1e6)
        return refresh.refresh_views(self.conn, verbose=False, **kw)

    def assert_same(self, told=""):
        """What stands is what the old views would say at this clock, and what
        a rebuild from nothing gives."""
        scoring_compare.oracle(self.conn, self.now)
        self.assertEqual(scoring_compare.differences(self.conn, now=self.now), {}, told)
        self.assertEqual(self.q("select kind, key from score_changes where kind <> 'score'"), [], told)


class Same(Corpus):
    def test_a_first_build_is_the_old_views(self):
        self.fill()
        refresh.apply_sql(self.conn, verbose=False)
        self.assertGreater(self.q("select count(*) from entity_rating")[0][0], 10)
        self.assertGreater(self.q("select count(*) from mention_weights where prompted")[0][0], 5)
        self.assert_same()

    def test_every_kind_of_change_one_at_a_time(self):
        self.fill()
        refresh.apply_sql(self.conn, verbose=False)
        self.refresh()
        nyc = self.q("select w.mention_id, w.comment_id, w.thread_id from mention_weights w where subreddit = 'FoodNYC' order by 1")
        one = nyc[7]
        steps = {
            "a new comment on an old thread": lambda: self.mention(self.comment("FoodNYC", one[2], one[1], days=1)),
            "a name nobody typed before": lambda: self.mention(one[1], "brand new place"),
            "a mention edited": lambda: self.sql("update mentions set overall_level = 2, opinion = 'stated', avoid = false, "
                                                 "aspects = '{\"food\": 1.0}' where id = %s", nyc[3][0]),
            "a mention renamed": lambda: self.sql("update mentions set entity_key = 'renamed place' where id = %s", nyc[4][0]),
            "a mention deleted": lambda: self.sql("delete from mentions where id = %s", nyc[5][0]),
            "a comment read by another prompt": lambda: self.sql(
                "update extraction_state set prompt_hash = 'other' where item_id = %s", nyc[6][1]),
            "and by the first one again": lambda: self.sql(
                "update extraction_state set prompt_hash = 'p6' where item_id = %s", nyc[6][1]),
            "an author gone": lambda: self.sql("update comments set author = '[deleted]' where id = %s", nyc[8][1]),
            "a thread that names a place now": lambda: self.sql(
                "update threads set title = 'semma or lucali' where id = %s", one[2]),
            "two places merged": lambda: self.sql(
                "insert into alias_overrides (entity_key, resolved_key) values ('joes', 'joes pizza')"),
            "merged elsewhere": lambda: self.sql(
                "update alias_overrides set resolved_key = 'semma' where entity_key = 'joes'"),
            "and split again": lambda: self.sql("delete from alias_overrides where entity_key = 'joes'"),
            "a place excluded": lambda: self.sql("insert into excluded_entities (entity_key) values ('lucali')"),
            "and let back in": lambda: self.sql("delete from excluded_entities where entity_key = 'lucali'"),
            "a cuisine label": lambda: self.sql(
                "insert into place_labels (subreddit, name_key, cuisine) values ('chicagofood', 'lucali', 'Italian')"),
            "a new name on the list": lambda: self.sql(
                "insert into restaurants (name, name_key, cuisine) values ('Semma', 'semma', 'Indian')"),
            "a list loaded again": lambda: self.sql("delete from city_restaurants where name_key = 'via carota'; "
                                                    "update city_restaurants set is_chain = true where name_key = 'lucali'"),
            "a city's last mention gone": lambda: self.sql(
                "delete from mentions where comment_id in (select id from comments where subreddit = 'austinfood')"),
            "a city that begins": lambda: self.talk("austinfood", 5),
        }
        for told, change in steps.items():
            with self.subTest(told):
                change()
                self.assertTrue(self.refresh(), told)
                # Cities nobody touched stand at the same clock, so all compare.
                self.assert_same(told)

    def test_many_changes_at_random_and_time_going_by(self):
        self.fill()
        refresh.apply_sql(self.conn, verbose=False)
        for turn in range(6):
            r = self.r
            for city in r.sample(CITIES, 2):
                self.talk(city, r.randint(1, 12))
            ids = [i for i, in self.q("select id from mentions order by id")]
            self.sql("delete from mentions where id = any(%s)", r.sample(ids, 4))
            self.sql("update mentions set overall_level = -1, opinion = 'stated', status = null where id = any(%s)", r.sample(ids, 5))
            self.sql("""update comments set score = score + 7, score_settled = true
                        where id in (select comment_id from mentions where id = any(%s))""", r.sample(ids, 9))
            a, b = r.sample(NAMES, 2)
            self.sql("""insert into alias_overrides (subreddit, entity_key, resolved_key) values (%s, %s, %s)
                        on conflict (subreddit, entity_key) do update set resolved_key = excluded.resolved_key""",
                     r.choice(CITIES), a, b)
            # Mentions leave the rating's year and v2's three as the clock moves.
            self.now += dt.timedelta(days=r.choice([1.5, 9, 40]))
            self.assertEqual(sorted(self.refresh(decay_hours=0)), sorted(CITIES))
            self.assert_same(f"turn {turn}")
            self.assertEqual(self.q("select count(*) from score_changes"), [(0,)])

    def test_a_rebuild_from_nothing_changes_nothing(self):
        self.fill()
        refresh.apply_sql(self.conn, verbose=False)
        self.talk("FoodNYC", 10)
        self.sql("insert into alias_overrides (entity_key, resolved_key) values ('tacos', 'los tacos')")
        self.refresh()
        self.sql("create schema kept")
        for t in refresh.TABLES:
            self.sql(f"create table kept.{t} as select * from {t}")
        self.assertEqual(refresh.apply_sql(self.conn, verbose=False, force=True), list(refresh.SQL_FILES))
        self.assertEqual(scoring_compare.differences(self.conn, old="kept", tables=refresh.TABLES, now=self.now), {})
        self.sql("drop schema kept cascade")


class When(Corpus):
    """What a refresh does, and leaves alone."""

    def setUp(self):
        super().setUp()
        self.fill()
        refresh.apply_sql(self.conn, verbose=False)
        self.refresh()

    def version(self):
        return dict(self.q("select subreddit, version from data_version"))

    def test_nothing_new_is_nothing_done(self):
        self.now = self.q("select now()")[0][0]
        self.refresh(decay_hours=0)
        before, rows = self.version(), self.q("select xmin::text from entity_leaderboard")
        with mock.patch.object(refresh, "refresh_city") as city:
            self.assertEqual(self.refresh(decay_hours=24), [])
        city.assert_not_called()
        self.assertEqual(self.version(), before)
        self.assertEqual(self.q("select xmin::text from entity_leaderboard"), rows)

    def settled(self):
        """Every city just scored, by the real clock."""
        self.now = self.q("select now()")[0][0]
        self.refresh(decay_hours=0)

    def test_only_the_city_that_changed_is_scored(self):
        self.settled()
        before = self.version()
        c = self.q("select comment_id from mention_weights where subreddit = 'chicagofood' limit 1")[0][0]
        self.mention(c, "one more")
        self.assertEqual(self.refresh(), ["chicagofood"])
        after = self.version()
        self.assertEqual({k for k in after if after[k] != before[k]}, {"", "chicagofood"})

    def test_votes_alone_wait_for_the_day(self):
        self.settled()
        c = self.q("select comment_id from mention_weights where subreddit = 'chicagofood' limit 1")[0][0]
        self.sql("update comments set score = 500, score_settled = true where id = %s", c)
        self.assertEqual(self.refresh(), [])
        self.assertEqual(self.q("select kind from score_changes"), [("score",)])
        self.sql("update scoring_clock set as_of = as_of - interval '25 hours' where subreddit = 'chicagofood'")
        self.assertEqual(self.refresh(decay_hours=24), ["chicagofood"])
        self.assertEqual(self.q("select max(score) from mention_weights where comment_id = %s", c), [(500,)])
        self.assertEqual(self.q("select kind from score_changes"), [])

    def test_a_comment_without_a_mention_notes_nothing(self):
        self.settled()
        c = self.comment("FoodNYC", self.thread("FoodNYC"))
        self.sql("update comments set score = 9, score_settled = true, was_deleted_later = true where id = %s", c)
        self.assertEqual(self.q("select * from score_changes"), [])

    def test_news_that_is_no_score_goes_to_the_serving_tables_alone(self):
        self.settled()
        c, place = self.q("select comment_id, entity_key from mention_weights where subreddit = 'FoodNYC' limit 1")[0]
        self.sql("update comments set was_deleted_later = true where id = %s", c)
        self.sql("""insert into restaurant_details (subreddit, entity_key, field, value, source_url, confidence, checked_at)
                    values ('chicagofood', 'lucali', 'phone', '1', 'u', 'high', now())""")
        with mock.patch.object(refresh.serving, "rebuild") as rebuild:
            self.assertEqual(self.refresh(), [])
        told = rebuild.call_args.args[1]
        self.assertIn(place, told["FoodNYC"])
        self.assertEqual(self.q("select distinct comment_id from mention_weights where was_deleted_later"), [(c,)])
        self.assertEqual(told["chicagofood"], ["lucali"])
        self.assertEqual(self.q("select * from score_changes"), [])

    def test_a_refresh_that_dies_halfway_is_carried_on(self):
        self.mention(self.q("select comment_id from mention_weights where subreddit = 'FoodNYC' limit 1")[0][0], "semma",
                     prompt_hash="p6", kind="restaurant")
        self.sql("delete from mentions where id = (select min(mention_id) from mention_weights where subreddit = 'FoodNYC')")
        with mock.patch.object(refresh, "_do", side_effect=RuntimeError("killed")), self.assertRaises(RuntimeError):
            self.refresh()
        self.conn.rollback()
        self.assertEqual({k for k, in self.q("select kind from score_changes")}, {"place"})
        self.assertEqual(self.refresh(), ["FoodNYC"])
        self.assert_same()

    def test_a_change_made_during_a_refresh_is_kept_for_the_next(self):
        c = self.q("select comment_id from mention_weights where subreddit = 'FoodNYC' limit 1")[0][0]
        self.mention(c, "first")
        real, other = refresh.serving.rebuild, pgtest.connect()

        def meanwhile(*a, **k):
            with other.cursor() as cur:
                cur.execute("delete from mentions where id = (select max(mention_id) from mention_weights)")
            other.commit()
            return real(*a, **k)
        try:
            with mock.patch.object(refresh.serving, "rebuild", meanwhile):
                self.refresh()
        finally:
            other.close()
        self.assertTrue(self.q("select 1 from score_changes where kind = 'mention'"))
        self.refresh()
        self.assert_same()

    def serve(self):
        """One serving area: how often each place is mentioned, and a log of
        what it was asked for. Returns that log's reader, which empties it."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        with open(os.path.join(folder.name, "serving_said.sql"), "w", encoding="utf-8") as f:
            f.write("""
                create table if not exists asked (city text, places text[]);
                create table if not exists said_here (subreddit text, entity_key text, n bigint, volume float8,
                                                      primary key (subreddit, entity_key));
                create or replace view serving_said_now as
                  select subreddit, entity_key, raw_mentions as n, decayed_volume as volume from entity_leaderboard;
                create or replace function serving_said(p_city text, p_places text[]) returns bigint language plpgsql as $$
                begin
                  insert into asked values (p_city, p_places);
                  drop table if exists pg_temp.fresh;
                  create temp table fresh on commit drop as select * from serving_said_now
                    where subreddit = p_city and (p_places is null or entity_key = any(p_places));
                  return serving_merge('said_here', 'pg_temp.fresh', p_city, p_places);
                end $$;""")
        real = refresh.serving.areas
        for patch in (mock.patch.object(refresh.serving, "areas", lambda _=None: real(folder.name)),
                      mock.patch.object(refresh, "PAUSE", 0)):
            patch.start()
            self.addCleanup(patch.stop)
        self.settled()

        def asked():
            rows = self.q("select city, places from asked")
            self.sql("delete from asked")
            return dict(rows)
        self.assertEqual(set(asked()), set(CITIES))
        self.assert_served()
        return asked

    def assert_served(self):
        self.assertEqual(self.q("""select count(*) from entity_leaderboard l full join said_here s using (subreddit, entity_key)
                                   where l.raw_mentions is distinct from s.n"""), [(0,)])

    def test_a_serving_area_is_told_of_every_place_that_changed(self):
        asked = self.serve()
        c, place = self.q("select comment_id, entity_key from mention_weights where subreddit = 'FoodNYC' "
                          "order by mention_id desc limit 1")[0]
        votes, voted = self.q("select comment_id, entity_key from mention_weights where subreddit = 'FoodNYC' "
                              "and entity_key <> %s and not was_deleted_later order by mention_id limit 1", place)[0]
        self.mention(c, "one more")
        self.sql("update comments set score = 77, score_settled = true where id = %s", votes)
        self.refresh()
        self.assertLessEqual({"one more", voted}, set(asked()["FoodNYC"]))
        self.assert_served()
        # Marked deleted by hand, and a reply whose parent arrived late, which
        # puts it into another chain.
        self.sql("update comments set was_deleted_later = true where id = %s", votes)
        self.assertEqual(self.refresh(), [])
        self.assertIn(voted, asked()["FoodNYC"])
        self.sql("update comments set root_comment_id = %s where id = %s", c, votes)
        self.mention(c, "and another")
        self.refresh()
        self.assertIn(voted, asked()["FoodNYC"])
        self.sql("insert into alias_overrides (subreddit, entity_key, resolved_key) values ('FoodNYC', 'one more', %s)", place)
        self.refresh()
        self.assertLessEqual({"one more", place}, set(asked()["FoodNYC"]), "both sides of a merge")
        self.assert_served()
        self.assertEqual(self.q("select 1 from said_here where entity_key = 'one more'"), [])

    def test_a_changed_scoring_file_brings_the_serving_tables_along(self):
        asked, real = self.serve(), refresh._file
        self.mention(self.q("select comment_id from mention_weights where subreddit = 'FoodNYC' limit 1")[0][0], "one more")
        version = self.version()
        with mock.patch.object(refresh, "_file", lambda n: real(n) + "\n-- changed\n" * (n == "scoring_mentions.sql")):
            refresh.apply_sql(self.conn, verbose=False)
            self.assertEqual(asked(), dict.fromkeys(CITIES), "whole")
            self.assert_served()
            self.assertEqual({c for c in CITIES if self.version()[c] > version[c]}, set(CITIES))
            # Killed right after the swap: what it dropped and left behind is
            # made up for by the next pass.
            with mock.patch.object(refresh.serving, "apply", side_effect=RuntimeError("killed")), \
                    self.assertRaises(RuntimeError):
                refresh.apply_sql(self.conn, verbose=False, force=True)
            self.conn.rollback()
            self.sql("update said_here set n = -1")
            self.assertEqual(self.refresh(), [])
            self.assertEqual(asked(), dict.fromkeys(CITIES))
            self.assert_served()

    def test_scores_moved_by_older_code_are_followed(self):
        asked = self.serve()
        self.mention(self.q("select comment_id from mention_weights where subreddit = 'FoodNYC' limit 1")[0][0], "one more")
        self.now += dt.timedelta(minutes=1)
        with mock.patch.object(refresh.serving, "rebuild"), mock.patch.object(refresh.serving, "apply"):
            self.assertEqual(self.refresh(), ["FoodNYC"])
        self.assertEqual(asked(), {})
        self.assertEqual(self.refresh(), [])
        self.assertEqual(asked(), {"FoodNYC": None})
        self.assert_served()

    def test_a_second_refresh_waits_or_leaves(self):
        other = pgtest.connect()
        with other.cursor() as cur:
            cur.execute("select pg_advisory_lock(%s)", (refresh.REFRESH_LOCK_KEY,))
        other.commit()
        self.assertIsNone(self.refresh(wait=False))
        threading.Timer(0.3, other.close).start()
        self.assertIsNotNone(self.refresh())
        # This database's: the cluster may run another suite beside this one.
        self.assertEqual(self.q("select count(*) from pg_locks where locktype = 'advisory' and database = "
                                "(select oid from pg_database where datname = current_database())"), [(0,)])

    def test_the_view_for_reading_every_mention_has_the_same_ones(self):
        self.sql("update mentions set schema_version = null where id % 7 = 0")
        for version in ("v6", "legacy"):
            self.sql("update extraction_settings set read_version = %s", version)
            self.assertGreater(self.q("select count(*) from live_mentions")[0][0], 5, version)
            for one, other in (("live_mentions", "live_mentions_whole"), ("live_mentions_whole", "live_mentions")):
                self.assertEqual(self.q(f"select id from {one} except select id from {other}"), [], version)

    def test_a_live_mentions_from_before_the_last_columns(self):
        """As in production: `select m.*` is written out on the day a view is
        made, and mentions has had two columns added since."""
        view = self.q("select pg_get_viewdef('live_mentions'::regclass)")[0][0]
        self.sql("drop view live_mentions cascade; "
                 "alter table mentions drop column better_than, drop column worse_than")
        self.sql("create view live_mentions as " + re.sub(r",\s+(better|worse)_than\b", "", view))
        self.sql("alter table mentions add column better_than jsonb, add column worse_than jsonb")
        columns = "select count(*) from pg_attribute where attrelid = %s::regclass and attnum > 0 and not attisdropped"
        self.assertEqual(self.q(columns, "live_mentions")[0][0], self.q(columns, "mentions")[0][0] - 2)
        self.talk("FoodNYC", 5)
        refresh.apply_sql(self.conn, verbose=False, force=True)
        self.assert_same()
        self.talk("chicagofood", 5)
        self.refresh()
        self.assert_same()

    def test_a_backfill_builds_everything_again(self):
        self.talk("chicagofood", 8)
        with mock.patch.object(refresh, "MANY", 3), mock.patch.object(refresh, "refresh_city") as city:
            self.assertEqual(sorted(self.refresh()), sorted(CITIES))
        city.assert_not_called()
        self.assert_same()

    def test_reading_other_mentions_builds_everything_again(self):
        self.sql("update extraction_settings set read_version = 'legacy'")
        self.sql("""insert into mentions (comment_id, restaurant_raw, entity_key, model_version, prompt_hash, aspects)
                    select id, 'x', 'old ' || (row_number() over () % 5), 'm', 'v1', '{"food": 0.3}' from comments""")
        self.assertEqual(sorted(self.refresh()), sorted(CITIES))
        self.assert_same()
        self.assertEqual(self.refresh(), [])


if __name__ == "__main__":
    unittest.main()
