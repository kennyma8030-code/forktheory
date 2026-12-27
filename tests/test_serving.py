"""The contract of the serving_<area>.sql files (serving.py): applied when
they change, rebuilt for what changed, never empty under a reader, and one
version number that moves last."""

import io
import os
import tempfile
import unittest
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

    def ready(self):
        def fetch_all(conn, sql, params):
            import psycopg2.extras
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(sql, params)
                return cur.fetchall()
        return serving.ready(self.conn, fetch_all, self.dir.name)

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
