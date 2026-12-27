"""ops/pipeline_alerts.ts, the hourly alarm, run as it is against a real Postgres.

Each stage is seeded healthy and then broken, and the script's own output
says what it would tell of. It is a Bun script (a Railway function), so these
run where Bun is installed (`bun` on the PATH, or BUN=its path) and skip
elsewhere. Messages go to a server in the test, never to a real webhook.
"""

import datetime as dt
import http.server
import json
import os
import re
import shutil
import subprocess
import threading
import unittest

import embedding
import pgtest
from fakes import ROOT

SCRIPT = os.path.join(ROOT, "ops", "pipeline_alerts.ts")
BUN = os.environ.get("BUN") or shutil.which("bun")
NYC, DEN = "FoodNYC", "denverfood"


class Constants(unittest.TestCase):
    def test_the_vector_key_is_the_one_embed_py_writes(self):
        with open(SCRIPT, encoding="utf-8") as f:
            self.assertEqual(re.findall(r'const MODEL_KEY = "([^"]+)"', f.read()), [embedding.MODEL_KEY])


@unittest.skipUnless(BUN, "the alarm's tests need Bun: put it on the PATH or set BUN to it")
class Alerts(pgtest.PgCase):
    def setUp(self):
        super().setUp()
        import refresh
        self.healthy()
        refresh.apply_sql(self.conn, verbose=False)
        self.conn.commit()

    def x(self, sql, *args):
        with self.conn.cursor() as cur:
            cur.execute(sql, args)
        self.conn.commit()

    def refreshed(self):
        import refresh
        refresh.refresh_views(self.conn, verbose=False)
        self.conn.commit()

    def healthy(self):
        """Two cities, a post every six hours for eight days with four comments each
        that arrive within the hour. Everything over 60 hours old is read, names a
        place, has its vector, and was seen by the place's summary."""
        self.x("update extraction_settings set read_version = 'v6'")
        for sub in (NYC, DEN):
            self.x("""insert into threads (id, subreddit, title, selftext, author, created_utc, first_seen_at)
                      select 't3_' || %(s)s || h, %(s)s, 'post', '', 'op', now() - h * interval '1 hour',
                             now() - h * interval '1 hour'
                      from generate_series(1, 193, 6) h""".replace("%(s)s", "'" + sub + "'"))
        self.x("""insert into comments (id, subreddit, thread_id, parent_id, author, body, permalink, created_utc, first_seen_at)
                  select 't1_' || substr(t.id, 4) || '_' || n, t.subreddit, t.id, t.id, 'a' || t.id || n, 'Good place', '/c',
                         t.created_utc + n * interval '10 minutes', t.created_utc + n * interval '15 minutes'
                  from threads t, generate_series(1, 4) n""")
        self.read("c.created_utc < now() - interval '60 hours'")
        self.x("""insert into place_summaries (subreddit, resolved_key, summary, written_at, seen_comment_ids)
                  select c.subreddit, m.entity_key, 'x', now(), array_agg(c.id)
                  from mentions m join comments c on c.id = m.comment_id group by 1, 2""")
        self.x("insert into summary_state (last_pass_at) values (now() - interval '2 hours')")
        self.x("""insert into summary_calls (resolved_key, model, prompt_hash, outcome, cost_usd, called_at)
                  values ('katz', 'm', 'h', 'written', 0, now() - interval '50 hours')""")

    def read(self, which, place="katz", hours=0, vector=True, after="interval '56 hours'"):
        """Extract the comments `which` picks, as the daily run stores them: some
        days after they arrived, or `hours` ago."""
        at = f"now() - interval '{hours} hours'" if hours else f"least(c.first_seen_at + {after}, now())"
        self.x(f"""insert into mentions (comment_id, restaurant_raw, entity_key, model_version, prompt_hash, schema_version,
                                         kind, aspects, created_at)
                   select c.id, %s, %s, 'm', 'p', 6, 'restaurant', '{{"food": 0.5}}', {at} from comments c where {which}""",
               place, place)
        self.x(f"""insert into extraction_state (item_id, version, kind, prompt_hash, extracted_at)
                   select c.id, 'v6', 'comment', 'p', {at} from comments c where {which}""")
        if vector:
            self.x(f"""insert into comment_embeddings (comment_id, model, input_hash, embedding)
                       select c.id, %s, 'h', array_fill(0.1, array[1024])::halfvec(1024) from comments c where {which}""",
                   embedding.MODEL_KEY)

    def run_script(self, **env):
        clean = {k: v for k, v in os.environ.items()
                 if not k.startswith(("EXTRACT_", "EMBED_", "SUMMARY_", "ALERT_")) and k != "SITE_URL"}
        p = subprocess.run([BUN, SCRIPT], capture_output=True, text=True, encoding="utf-8", timeout=120, cwd=ROOT,
                           env={**clean, "EMBED_SUBREDDITS": "all", "SUMMARY_SUBREDDITS": "all",
                                "DATABASE_URL": pgtest.URL, **env})
        self.assertEqual(p.stderr, "")
        self.assertNotIn("postgresql://", p.stdout)
        return p

    def told(self, **env):
        """{stage: message} of every problem found, told of this hour or not."""
        out = self.run_script(**env).stdout
        return dict(re.findall(r"^(?:ALERT|still) (.+?): (.*)$", out, re.M))

    def test_a_healthy_pipeline_is_quiet(self):
        p = self.run_script(ALERT_EVERY_RUN="1")
        self.assertEqual((p.returncode, re.findall(r"^(?:ALERT|still).*", p.stdout, re.M)), (0, []), p.stdout)
        for stage in ("Polling", f"Polling r/{DEN}", f"Extraction r/{NYC}", f"Extraction r/{DEN}", "Embeddings",
                      "Summaries", "Scores", "Database"):
            self.assertIn(f"ok    {stage}: ", p.stdout)

    # ------------------------------------------------------------ polling
    def test_polling_stopped_everywhere_and_in_one_city(self):
        self.x("""delete from comments where subreddit = %s and first_seen_at > now() - interval '40 hours'""", DEN)
        self.assertEqual(list(self.told()), [f"Polling r/{DEN}"])
        # Old history loaded for that city now is not polling.
        self.x("""insert into comments (id, subreddit, thread_id, parent_id, author, body, permalink, created_utc)
                  select 't1_old' || n, subreddit, id, id, 'x', 'old', '/c', now() - interval '400 days'
                  from threads, generate_series(1, 30) n where id = 't3_denverfood193'""")
        self.assertEqual(list(self.told()), [f"Polling r/{DEN}"])
        self.x("delete from comments where first_seen_at > now() - interval '7 hours'")
        self.assertIn("no new comment in any city", self.told()["Polling"])

    # ------------------------------------------------------------ extraction
    def unread(self, which):
        self.x(f"delete from mentions m using comments c where c.id = m.comment_id and {which}")
        self.x(f"delete from extraction_state s using comments c where c.id = s.item_id and {which}")

    def test_extraction_notices_one_stalled_city_and_a_backlog(self):
        recent = "c.created_utc > now() - interval '110 hours'"
        self.unread(f"c.subreddit = '{DEN}' and {recent}")
        self.assertEqual(list(self.told()), [f"Extraction r/{DEN}"])
        # A city the run is not asked to read is not late.
        self.assertEqual(self.told(EXTRACT_SUBREDDITS=NYC), {})
        # New York too, but for the newest it can read: a capped run, newest first.
        self.unread(f"c.subreddit = '{NYC}' and {recent} and c.created_utc < now() - interval '86 hours'")
        self.assertEqual(set(self.told()), {f"Extraction r/{DEN}", f"Extraction r/{NYC}"})

    def test_a_few_unread_or_parked_comments_are_not_a_stall(self):
        self.unread("c.id in (select id from comments where created_utc < now() - interval '90 hours' "
                    "and created_utc > now() - interval '150 hours' limit 9)")
        self.assertEqual(self.told(), {})
        self.x("update extraction_state set extracted_at = null, extract_error = 'refused'")
        self.assertEqual({k for k in self.told() if k.startswith("Extraction")}, set())

    # ------------------------------------------------------------ embeddings
    def test_embeddings_count_only_what_should_have_a_vector(self):
        gone = "delete from comment_embeddings e using comments c where c.id = e.comment_id "
        self.x(gone + "and c.subreddit = %s", DEN)
        self.assertEqual(self.told(EMBED_SUBREDDITS=NYC), {})            # a city it is not told to embed
        self.assertEqual(self.told(EMBED_SUBREDDITS=""), {})             # as embed.py: New York alone
        self.assertEqual(list(self.told()), ["Embeddings"])
        self.x("""insert into embedding_errors (kind, item_id, model, input_hash, error, failures, failed_at)
                  select 'comment', id, %s, 'h', 'e', 3, now() - interval '3 days' from comments""", embedding.MODEL_KEY)
        self.assertEqual(self.told(), {})                                # given up on: --retry-errors brings it back
        self.x("update embedding_errors set failures = 1")
        self.assertEqual(list(self.told()), ["Embeddings"])              # due again, and not retried
        # Comments read and naming no place are never embedded.
        self.x("delete from embedding_errors")
        self.x("delete from mentions m using comments c where c.id = m.comment_id and c.subreddit = %s", DEN)
        self.assertNotIn("Embeddings", self.told())

    def test_a_big_load_in_one_city_does_not_hide_another(self):
        # More of Denver's mentions than a check looks at, all newer than New York's that wait.
        self.x("""insert into mentions (comment_id, restaurant_raw, entity_key, model_version, prompt_hash, schema_version,
                                        kind, aspects, created_at)
                  select (select m.comment_id from mentions m join comments c on c.id = m.comment_id
                          where c.subreddit = %s limit 1), 'x' || n, 'x' || n, 'm', 'p', 6, 'restaurant', '{}',
                         now() - interval '25 hours'
                  from generate_series(1, 10050) n""", DEN)
        self.x("delete from comment_embeddings e using comments c where c.id = e.comment_id and c.subreddit = %s", NYC)
        self.x("update place_summaries set seen_comment_ids = '{}' where subreddit = %s", NYC)
        told = self.told(EMBED_SUBREDDITS=NYC, SUMMARY_SUBREDDITS=NYC)
        self.assertIn("Embeddings", told)
        self.assertIn("Summaries", told)

    # ------------------------------------------------------------ summaries
    def test_summaries_notice_a_stopped_step_and_a_refused_key(self):
        self.x("update summary_state set last_pass_at = now() - interval '13 hours'")
        self.assertIn("has not started", self.told()["Summaries"])
        self.x("update summary_state set last_pass_at = now()")
        # Passes start and nothing is written: what the last days said is unseen.
        self.x("update place_summaries set seen_comment_ids = seen_comment_ids[1:0] where subreddit = %s", NYC)
        told = self.told()
        self.assertEqual(list(told), ["Summaries"])
        self.assertIn("1 places have been due", told["Summaries"])
        self.assertIn("2.1 days ago", told["Summaries"])
        self.assertEqual(self.told(SUMMARY_SUBREDDITS=DEN), {})
        self.x("update place_summaries set attempts = 3")                # parked
        self.assertEqual(self.told(), {})
        self.x("update place_summaries set attempts = 0")
        self.assertEqual(self.told(SUMMARY_MIN_MENTIONS="5000"), {})     # too few comments to be written at all

    # ------------------------------------------------------------ scores
    def test_scores_notice_a_refresh_that_stopped(self):
        late = f"c.subreddit = '{NYC}' and c.created_utc between now() - interval '60 hours' and now() - interval '50 hours'"
        # An excluded place's newer comment: never on the board, refreshed or not.
        self.x("insert into excluded_entities (subreddit, entity_key) values (%s, 'wholefoods')", NYC)
        self.read(f"{late} and c.id like '%%\\_1'", "wholefoods", hours=14)
        self.refreshed()
        self.assertEqual(self.told(), {})
        # A known place's newer comment, with no refresh since.
        self.read(f"{late} and c.id like '%%\\_2'", "katz", hours=14)
        self.assertEqual(list(self.told()), ["Scores"])
        self.refreshed()
        self.assertEqual(self.told(), {})
        # A name no refresh has seen.
        self.read(f"{late} and c.id like '%%\\_3'", "brand new", hours=14)
        self.assertEqual(list(self.told()), ["Scores"])
        self.refreshed()
        self.assertEqual(self.told(), {})
        # Just stored: the next refresh is not late yet.
        self.read(f"{late} and c.id like '%%\\_4'", "newer still", hours=3)
        self.assertEqual(self.told(), {})
        # Nothing new, and still not scored for the decay.
        self.x("update scoring_clock set as_of = now() - interval '40 hours' where subreddit = %s", DEN)
        self.assertIn("last scored 40 hours ago", self.told()["Scores"])

    def test_site_tables_that_cannot_be_built(self):
        self.x("insert into serving_cities (area, subreddit, sha, failures, failed_since) "
               "values ('lists', %s, 'x', 1, now() - interval '1 hour') "
               # The refresh in setUp has already built this city's lists.
               "on conflict (area, subreddit) do update set failures = 1, failed_since = excluded.failed_since", NYC)
        self.assertEqual(self.told(), {}, "the next pass may have it")
        self.x("update serving_cities set failures = 9, failed_since = now() - interval '5 hours' "
               "where area = 'lists' and subreddit = %s", NYC)
        self.assertIn("lists for r/FoodNYC", self.told()["Site tables"])

    # ------------------------------------------------------------ telling
    def test_told_for_three_hours_and_then_at_two_hours_of_the_day(self):
        def first_word(hours):
            self.x("update summary_state set last_pass_at = date_trunc('hour', now()) - %s * interval '1 hour'", hours)
            p = self.run_script()
            word = re.search(r"^(ok|ALERT|still) +Summaries: .*(?:step for|limit)", p.stdout, re.M).group(1)
            self.assertEqual(p.returncode, 1 if word == "ALERT" else 0)
            return word
        reminded = dt.datetime.now(dt.timezone.utc).hour in (13, 14)
        self.assertEqual([first_word(h) for h in (11, 12, 13, 14, 15, 36)],
                         ["ok", "ALERT", "ALERT", "ALERT"] + ["ALERT" if reminded else "still"] * 2)

    def test_the_webhook_gets_the_words_and_nothing_is_written(self):
        got = []

        class Hook(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                got.append(json.loads(self.rfile.read(int(self.headers["content-length"]))))
                self.send_response(204)
                self.end_headers()

            def log_message(self, *a):
                pass
        srv = http.server.HTTPServer(("127.0.0.1", 0), Hook)
        threading.Thread(target=srv.serve_forever, args=(0.01,), daemon=True).start()
        self.x("update summary_state set last_pass_at = now() - interval '5 days'")
        wrote = "select sum(n_tup_ins + n_tup_upd + n_tup_del) from pg_stat_user_tables"
        had = self.q(wrote)
        try:
            p = self.run_script(ALERT_EVERY_RUN="1", ALERT_WEBHOOK_URL=f"http://127.0.0.1:{srv.server_port}/x")
        finally:
            srv.shutdown()
        self.assertEqual(p.returncode, 1)
        self.assertEqual(self.q(wrote), had)
        self.assertEqual(len(got), 1)
        self.assertIn("Summaries: the poller has not started its summary step for 5.0 days", got[0]["content"])

    def test_one_stage_that_cannot_be_read_does_not_hide_the_others(self):
        self.x("update summary_state set last_pass_at = now() - interval '5 days'")
        self.x("drop table embedding_errors")
        told = self.told()
        self.assertEqual(set(told), {"Embeddings", "Summaries"})
        self.assertIn("could not be checked", told["Embeddings"])


if __name__ == "__main__":
    unittest.main()
