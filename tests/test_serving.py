"""The contract of the serving_<area>.sql files (serving.py): applied when
they change, rebuilt for what changed, never empty under a reader, and one
version number that moves last."""

import io
import os
import tempfile
import unittest
from unittest import mock
from contextlib import redirect_stderr

from pgtest import PgCase

import serving

PLACES = """
-- after: base
create table if not exists t_place (subreddit text, entity_key text, n int, tags text[], primary key (subreddit, entity_key));
create or replace function serving_place(p_city text, p_places text[]) returns bigint language plpgsql as $$
begin
  drop table if exists pg_temp.fresh;
  create temp table fresh on commit drop as
    select subreddit, entity_key, sum(n)::int as n, array_agg(distinct tag order by tag) as tags from t_base
    where subreddit = p_city and (p_places is null or entity_key = any(p_places)) group by 1, 2;
  return serving_merge('t_place', 'pg_temp.fresh', p_city, p_places);
end $$;
"""
BASE = """
create table if not exists t_base (subreddit text, entity_key text, n int, tag text);
create or replace function serving_base(p_city text, p_places text[]) returns bigint language sql as 'select 0::bigint';
"""


class Files(unittest.TestCase):
    def folder(self, **files):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        for name, sql in files.items():
            with open(os.path.join(d.name, f"serving_{name}.sql"), "w", encoding="utf-8") as f:
                f.write(sql)
        return d.name

    def test_each_area_comes_after_the_ones_it_reads(self):
        d = self.folder(a="-- after: c, b\nselect 1", b="-- after: c\nselect 1", c="select 1")
        self.assertEqual([a.name for a in serving.areas(d)], ["c", "b", "a"])

    def test_a_circle_and_a_missing_area_are_refused(self):
        with self.assertRaisesRegex(ValueError, "circle"):
            serving.areas(self.folder(a="-- after: b", b="-- after: a"))
        with self.assertRaisesRegex(ValueError, "no serving_z"):
            serving.areas(self.folder(a="-- after: z"))

    def test_a_reworded_comment_is_the_same_file(self):
        one, = serving.areas(self.folder(a="-- why\nselect  1;"))
        two, = serving.areas(self.folder(a="-- because\nselect 1;\n"))
        self.assertEqual(one.sha, two.sha)

    def test_the_files_in_the_repository_are_in_order(self):
        serving.areas()


class Database(PgCase):
    def setUp(self):
        super().setUp()
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.write(base=BASE, place=PLACES)
        self.run_sql("create table momentum_windows as select unnest(array['A', 'B']) as subreddit")

    def write(self, **files):
        for name, sql in files.items():
            with open(os.path.join(self.dir.name, f"serving_{name}.sql"), "w", encoding="utf-8") as f:
                f.write(sql)

    def run_sql(self, sql, *args):
        with self.conn.cursor() as cur:
            cur.execute(sql, args)
        self.conn.commit()

    def apply(self, **kw):
        return serving.apply(self.conn, verbose=False, folder=self.dir.name, waits=(), **kw)

    def rebuild(self, changes=None, **kw):
        return serving.rebuild(self.conn, changes, verbose=False, folder=self.dir.name, **kw)

    def ready(self, **kw):
        def fetch_all(conn, sql, params):
            import psycopg2.extras
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(sql, params)
                return cur.fetchall()
        return serving.ready(self.conn, fetch_all, self.dir.name, **kw)

    def version(self, city=""):
        return self.q("select version from data_version where subreddit = %s", city)[0][0]

    def test_applied_once_and_again_when_changed(self):
        self.assertEqual(self.ready(), set())
        self.assertEqual(self.apply(), ["base", "place"])
        self.assertEqual(self.apply(), [])
        self.assertEqual(self.ready(), set(), "applied but not filled")
        self.assertEqual(self.rebuild(), [])
        self.assertEqual(self.ready(), {"base", "place"})
        self.write(place=PLACES + "\ncreate index if not exists t_i on t_place(n);")
        self.assertEqual(self.ready(), {"base"}, "built by another file")
        self.assertEqual(self.apply(), ["place"])
        self.rebuild({})
        self.assertEqual(self.ready(), {"base", "place"}, "a changed file is rebuilt whole whatever changed")
        self.assertEqual(self.apply(force=True), ["base", "place"])
        self.assertEqual(self.ready(), {"base", "place"})

    def test_a_rebuild_writes_only_what_differs(self):
        self.apply()
        self.run_sql("""insert into t_base values ('A', 'x', 1, 'p'), ('A', 'y', 2, null), ('A', 'z', 3, 'q'),
                                                  ('B', 'x', 9, 'p')""")
        self.rebuild()
        before = dict(self.q("select subreddit || entity_key, xmin::text from t_place"))
        self.run_sql("update t_base set n = 5 where subreddit = 'A' and entity_key = 'x'; "
                     "delete from t_base where entity_key = 'z'; insert into t_base values ('A', 'w', 1, 'p')")
        self.rebuild({"A": ["x", "y", "z"]})
        self.assertEqual(self.q("select subreddit, entity_key, n from t_place order by 1, 2"),
                         [("A", "x", 5), ("A", "y", 2), ("B", "x", 9)], "w was not named")
        after = dict(self.q("select subreddit || entity_key, xmin::text from t_place"))
        self.assertEqual({k for k in after if after[k] == before[k]}, {"Ay", "Bx"})
        self.rebuild({"A": None})
        self.assertEqual(len(self.q("select 1 from t_place where entity_key = 'w'")), 1)

    def test_the_version_moves_for_the_cities_that_changed(self):
        self.apply()
        self.rebuild()
        all_, a, b = self.version(), self.version("A"), self.version("B")
        self.rebuild({"A": []})
        self.assertEqual((self.version(), self.version("A"), self.version("B")), (all_ + 1, a + 1, b))

    def test_one_failure_is_only_its_own_and_is_made_up_whole(self):
        self.apply()
        self.rebuild()
        self.write(broken="create table if not exists broken_t (a int); "
                          "create or replace function serving_broken(p_city text, p_places text[]) returns bigint "
                          "language plpgsql as $$ begin perform 1 / (select count(*)::int from broken_t); return 0; end $$")
        self.assertEqual(self.apply(), ["broken"])
        self.run_sql("insert into t_base values ('A', 'x', 1, 'p')")
        with redirect_stderr(io.StringIO()) as err:
            self.assertEqual(self.rebuild({"A": ["x"]}), ["broken"])
        self.assertIn("serving_broken.sql not rebuilt", err.getvalue())
        self.assertEqual(self.ready(), {"base", "place"})
        self.assertEqual(self.q("select n from t_place"), [(1,)])
        self.run_sql("insert into broken_t values (1)")
        self.assertEqual(self.rebuild({}), [])
        self.assertIn("broken", self.ready())

    def poison(self, city, how="raise exception 'poison'"):
        """serving_place fails for one city."""
        self.write(place=PLACES.replace("begin", f"begin if p_city = '{city}' then {how}; end if;", 1))
        self.assertIn(f"p_city = '{city}'", open(os.path.join(self.dir.name, "serving_place.sql")).read())
        self.apply()

    def test_a_city_that_fails_stops_no_other_and_is_not_read(self):
        self.apply()
        self.rebuild()
        self.assertEqual(self.ready(), {"base", "place"})
        self.poison("A")
        self.run_sql("insert into t_base values ('A', 'x', 1, 'p'), ('B', 'x', 2, 'p')")
        before = self.version("B")
        for _ in range(2):
            with redirect_stderr(io.StringIO()) as err:
                self.assertEqual(self.rebuild({"A": ["x"], "B": ["x"]}), ["place"])
            self.assertIn("serving_place.sql not rebuilt for r/A: RaiseException: poison", err.getvalue())
        self.assertEqual(self.q("select subreddit from t_place"), [("B",)])
        self.assertGreater(self.version("B"), before)
        self.assertNotIn("place", self.ready())
        self.assertNotIn("place", self.ready(city="A"))
        self.assertEqual(self.q("select failures, stale, distrusted, failed_since is not null from serving_cities "
                                "where area = 'place' and subreddit = 'A'"), [(2, True, True, True)])
        self.write(place=PLACES)
        self.apply()
        self.assertEqual(self.rebuild({}), [])
        self.assertEqual(self.ready(), {"base", "place"})
        self.assertEqual(self.q("select error from serving_files where area = 'place'"), [(None,)])

    def test_a_failure_later_on_takes_the_tables_from_the_site_at_once(self):
        self.apply()
        self.rebuild()
        self.run_sql("""alter function serving_place(text, text[]) rename to serving_place_ok;
                        create function serving_place(p_city text, p_places text[]) returns bigint language plpgsql as
                        $$ begin if p_city = 'A' then raise exception 'full'; end if;
                                 return serving_place_ok(p_city, p_places); end $$""")
        version = self.version("A")
        with redirect_stderr(io.StringIO()):
            self.rebuild({"A": ["x"]})
        self.assertEqual(self.ready(), {"base"})
        self.assertEqual(self.ready(city="B"), {"base", "place"}, "nothing is wrong with B")
        self.assertGreater(self.version("A"), version, "or the site would not look again")
        self.run_sql("drop function serving_place(text, text[]); "
                     "alter function serving_place_ok(text, text[]) rename to serving_place")
        self.rebuild({})
        self.assertEqual(self.ready(), {"base", "place"})

    def test_one_missed_lock_is_tried_again_and_forgiven_once(self):
        self.apply()
        self.rebuild()
        self.run_sql("""create sequence turns;
                        alter function serving_place(text, text[]) rename to serving_place_ok;
                        create function serving_place(p_city text, p_places text[]) returns bigint language plpgsql as
                        $$ begin if nextval('turns') <= 2 then raise lock_not_available; end if;
                                 return serving_place_ok(p_city, p_places); end $$""")
        with mock.patch.object(serving, "RETRY_WAITS", (0, 0)):
            self.assertEqual(self.rebuild({"A": ["x"]}), [], "the third try had it")
            self.run_sql("alter sequence turns minvalue -100 restart with -100")
            with redirect_stderr(io.StringIO()):
                self.assertEqual(self.rebuild({"A": ["x"]}), ["place"])
                self.assertEqual(self.ready(), {"base", "place"}, "a moment old, and next in line")
                self.assertEqual(self.rebuild({}), ["place"])
                self.assertEqual(self.ready(), {"base"}, "twice in a row")
            self.run_sql("select setval('turns', 10)")
            self.assertEqual(self.rebuild({}), [])
        self.assertEqual(self.ready(), {"base", "place"})

    def test_scores_moved_by_someone_else_are_noticed(self):
        self.run_sql("create table scoring_clock (subreddit text primary key, as_of timestamptz); "
                     "insert into scoring_clock select x, now() from unnest(array['A', 'B']) x")
        self.apply()
        self.rebuild()
        self.run_sql("insert into t_base values ('A', 'x', 1, 'p'), ('A', 'y', 2, 'p')")
        version = self.version("A"), self.version("B")
        self.rebuild({})
        self.assertEqual(self.q("select 1 from t_place"), [], "nothing said so")
        self.run_sql("update scoring_clock set as_of = now() where subreddit = 'A'")
        self.rebuild({})
        self.assertEqual(len(self.q("select 1 from t_place")), 2)
        self.assertEqual((self.version("A"), self.version("B")), (version[0] + 1, version[1]))
        # Our own scoring says what it started from, and its list is enough.
        was = serving.clocks(self.conn)
        self.run_sql("update scoring_clock set as_of = now() where subreddit = 'A'; update t_base set n = 7")
        self.rebuild({"A": ["x"]}, since=was)
        self.assertEqual(self.q("select entity_key, n from t_place order by 1"), [("x", 7), ("y", 2)])
        # Unless that is not what the tables were made from.
        self.run_sql("update scoring_clock set as_of = now() where subreddit = 'A'")
        was = serving.clocks(self.conn)
        self.run_sql("update scoring_clock set as_of = now() where subreddit = 'A'")
        self.rebuild({"A": ["x"]}, since=was)
        self.assertEqual(self.q("select entity_key, n from t_place order by 1"), [("x", 7), ("y", 7)])

    def test_other_code_builds_again(self):
        """A release may build differently from the same scores and the same SQL."""
        def write(name, text):
            with open(os.path.join(self.dir.name, name), "w", encoding="utf-8") as f:
                f.write(text)
        write("serving_coded.sql", "-- code: serving_coded.py helper.py\ncreate table if not exists t_coded (n int)")
        write("serving_coded.py", "def build(conn, verbose):\n"
                                  "    with conn.cursor() as cur:\n        cur.execute('insert into t_coded values (1)')\n")
        write("helper.py", "WIDTH = 1\n")
        try:
            self.apply()
            self.rebuild({})
            self.rebuild({})
            self.assertEqual(self.q("select count(*) from t_coded"), [(1,)], "nothing changed")
            write("helper.py", "WIDTH = 2\n")
            self.apply()
            self.rebuild({})
            self.assertEqual(self.q("select count(*) from t_coded"), [(2,)])
        finally:
            self.run_sql("drop table if exists t_coded")

    def test_an_area_filled_by_python(self):
        self.write(packed="-- after: base\ncreate table if not exists packed (n int)")
        with open(os.path.join(self.dir.name, "serving_packed.py"), "w", encoding="utf-8") as f:
            f.write("def build(conn, verbose=True):\n"
                    "    with conn.cursor() as cur:\n"
                    "        cur.execute('insert into packed select count(*) from packed')\n")
        self.apply()
        self.rebuild()
        self.assertEqual(self.q("select n from packed"), [(0,)])
        self.assertIn("packed", self.ready())
        self.rebuild({})
        self.assertEqual(self.q("select count(*) from packed"), [(1,)], "nothing changed")
        self.rebuild({"A": []})
        self.assertEqual(self.q("select count(*) from packed"), [(2,)])

    def test_a_file_that_does_not_apply_stops_nothing(self):
        self.write(bad="create tabel x")
        with redirect_stderr(io.StringIO()):
            self.assertEqual(self.apply(), ["base", "place"])
        self.assertEqual(self.rebuild(), [])
        self.assertEqual(self.ready(), {"base", "place"})


if __name__ == "__main__":
    unittest.main()
