"""Ask mode's `sql` tool (app/ask/sql.py) and its views (ask_views_schema.sql).

The query it runs is written by a model that reads Reddit comments, so most
of this file is hostile input: every class of statement the tool must refuse,
the lexer tricks that would smuggle a second statement past a naive check,
and the saved-set binding that must never let a name become SQL.

The first classes need no database: the text check, the set binding, the
reply's caps and the error messages, plus run() end to end against a fake
connection that records what would be sent. The last class applies the real
DDL to the throwaway test database and connects as the restricted role, so
it checks what the database itself refuses. It needs TEST_DATABASE_URL
(tests/pgtest.py) and a superuser there, since it creates the role.
"""

import os
import re
import time
import unittest
from datetime import datetime, timezone
from unittest import mock
from urllib.parse import urlparse, urlunparse

import psycopg2
import psycopg2.errors

from fakes import ROOT
from app.ask import schema_doc, tools
from app.ask import sql as tool

DDL = os.path.join(ROOT, "ask_views_schema.sql")
ROLE_DDL = os.path.join(ROOT, "ask_role_schema.sql")


class RS:
    def __init__(self, name, columns, rows, about="a set"):
        self.name, self.columns, self.rows, self.about = name, columns, rows, about


class Ctx:
    """The loop's per-request session, as the contract describes it."""

    def __init__(self, sub="FoodNYC", seconds=8.0, sets=None):
        self.sub = sub
        self.deadline = time.monotonic() + seconds
        self.sets = dict(sets or {})
        self.saved = []

    def save_set(self, columns, rows, about):
        name = f"s{len(self.sets) + 1}"
        self.sets[name] = RS(name, columns, rows, about)
        self.saved.append(self.sets[name])
        return name


# ---------------------------------------------------------------------------
# The text check.
# ---------------------------------------------------------------------------

class Accepts(unittest.TestCase):
    OK = [
        "select 1",
        "SELECT entity_key FROM places LIMIT 5",
        "select 1;",
        "select 1 ;  -- trailing comment",
        "select 1; /* and a block */",
        "with x as (select 1 as a) select a from x",
        "with recursive r(n) as (select 1 union all select n + 1 from r where n < 3) select n from r",
        "values (1), (2)",
        "table places",
        "(select 1) union (select 2)",
        "select ';' as semi, 'it''s; fine' as quote",
        'select 1 as "a;b", 2 as "say ""hi"";"',
        "select 1 -- a comment; with a semicolon\n",
        "select 1 /* outer /* nested; */ still comment; */",
        "select body from comments where body ilike '%omakase%'",
        "select 'back\\slash' as b",          # literal backslash: standard strings
        "select x'1f', b'101', n'national'",
        "select * from mentions where 'omakase' = any(tags) and overall_level >= 1",
        "select d->>'dish' from mentions, jsonb_array_elements(dish_opinions) d where entity_key = 'x'",
        "select substring(body from 1 for 20) from comments",
        "select (array[1,2,3])[2:3], 1.5e3, .5, 3::text",
        "select count(*) filter (where voice = 'pos') from place_voices",
        "select date_trunc('year', posted_at) as y, count(*) from mentions group by 1 order by 1",
        "select current_setting('ask.sub')",
        "select comment_id from s1 join mentions using (comment_id)",
        "select 1 fetch first 1 rows only",
        "select 'café' as naïve",
        "select 1 as x², '٣' as y",
        # Names the old check refused although nothing was wrong with them.
        "select 1 as lo_bound, 2 as set, 3 as returning_customers",
        "select pg_typeof(1), pg_size_pretty(10::bigint)",
        "select json_value('{\"a\": 1}', '$.a' returning int)",
        "select m.pg_like_column from (select 1 as x) m",
        "select setval_count from s1",
    ]

    def test_accepted(self):
        for sql in self.OK:
            with self.subTest(sql=sql):
                out, toks = tool.check(sql)
                self.assertTrue(toks)
                self.assertNotIn(";", "".join(t[1] for t in toks if t[0] == "punct"))

    def test_trailing_semicolon_and_comment_dropped(self):
        self.assertEqual(tool.check("select 1 ; -- bye")[0].rstrip(), "select 1")


class Refuses(unittest.TestCase):
    # (hostile SQL, a fragment of the refusal). Grouped by what each tries.
    BAD = [
        # Two statements, plain and hidden from a naive splitter.
        ("select 1; select 2", "one statement"),
        ("select 1;; ", "one statement"),
        ("select 1; drop table comments", "one statement"),
        ("select 1 /* ; */ ; select 2", "one statement"),
        ("select 1 --x\r; drop table comments", "one statement"),   # \r ends a -- comment
        ("select ';' ; select 2", "one statement"),
        # Strings whose escapes a lexer could misread, hiding a ;.
        ("select E'\\''; drop table comments; --'", "E'"),
        ("select e'x'", "E'"),
        ("select U&'\\0041'", "U&"),
        ('select U&"a"', "U&"),
        ("select $$;$$", "$"),
        ("select $tag$ ; drop table x $tag$", "$"),
        ("select $1", "$"),
        ("select 1e'x'", "Malformed number"),
        # Unterminated quoting would swallow the wrapper's closing parenthesis.
        ("select 'abc", "unterminated string"),
        ('select "abc', "unterminated quoted name"),
        ("select 1 /* never closed", "unterminated /*"),
        ("select 1 /* /* nested */ still open", "unterminated /*"),
        # Breaking out of the wrapper's parentheses.
        ("select 1) as q; set role postgres; select * from (select 1", "one statement"),
        ("select 1) as q limit 0 union select 1 from (select 1", "Unbalanced )"),
        ("select (1", "never closed"),
        ("select a[1 from x", "never closed"),
        # Not a query at all.
        ("delete from comments", "single SELECT"),
        ("update comments set score = 0", "single SELECT"),
        ("insert into comments values (1)", "single SELECT"),
        ("set role postgres", "single SELECT"),
        ("reset role", "single SELECT"),
        ("show all", "single SELECT"),
        ("copy comments to stdout", "single SELECT"),
        ("do 'begin end'", "single SELECT"),
        ("call x()", "single SELECT"),
        ("explain analyze delete from comments", "single SELECT"),
        ("listen x", "single SELECT"),
        ("begin", "single SELECT"),
        ("vacuum", "single SELECT"),
        ("-- only a comment", "only comments"),
        ("", "non-empty"),
        # Functions with side effects or that reach outside.
        ("select set_config('role', 'postgres', false)", "set_config"),
        ('select "set_config"(\'role\', \'postgres\', false)', "set_config"),
        ("select pg_sleep(10)", "pg_sleep"),
        ("select pg_read_file('/etc/passwd')", "pg_read_file"),
        ("select pg_ls_dir('.')", "pg_ls_dir"),
        ("select pg_terminate_backend(1)", "pg_terminate_backend"),
        ("select pg_cancel_backend(1)", "pg_cancel_backend"),
        ("select pg_advisory_lock(1)", "pg_advisory_lock"),
        ("select pg_try_advisory_xact_lock(1)", "pg_try_advisory_xact_lock"),
        ("select pg_notify('c', 'x')", "pg_notify"),
        ("select lo_import('/etc/passwd')", "lo_import"),
        ("select lo_get(1)", "lo_get"),
        ("select dblink('host=evil', 'select 1')", "dblink"),
        ("select dblink_connect('x')", "dblink_connect"),
        ("select nextval('mentions_id_seq')", "nextval"),
        ("select setval('mentions_id_seq', 1)", "setval"),
        ("select txid_current()", "txid_current"),
        ("select query_to_xml('select * from extraction_key', true, true, '')", "query_to_xml"),
        ("select table_to_xml('extraction_key', true, true, '')", "table_to_xml"),
        ("select ts_stat('select 1')", "ts_stat"),
        ("select ts_rewrite('a'::tsquery, 'select 1')", "ts_rewrite"),
        ("select brin_summarize_new_values('x')", "brin_summarize_new_values"),
        ("select 1 where (select set_config('a', 'b', false)) is not null", "set_config"),
        ("select pg_catalog.set_config('role', 'postgres', false)", "pg_catalog"),
        ("select 1 as pg_alias", "system catalog"),
        # Outside the curated views.
        ("select * from pg_catalog.pg_class", "pg_catalog"),
        ("select * from pg_class", "pg_class"),
        ('select * from "pg_authid"', "pg_authid"),
        ("select * from information_schema.tables", "information_schema"),
        ("select * from public.extraction_key", "public"),
        ("select * from pg_temp.t", "pg_temp"),
        ("select pg_stat_activity.query from pg_stat_activity", "pg_stat_activity"),
        # Characters Postgres would read differently or not at all.
        ("select 1 \\gexec", "Unexpected character"),
        ("select 1 \x00", "NUL"),
        ("select " + "1," * 10000 + "1", "over 20,000"),
    ]

    def test_refused(self):
        for sql, fragment in self.BAD:
            with self.subTest(sql=sql[:80]):
                with self.assertRaises(ValueError) as caught:
                    tool.check(sql)
                self.assertIn(fragment.lower(), str(caught.exception).lower())

    # Left to the database on purpose: inside the wrapper each is an error
    # Postgres raises itself (checked against production, read-only, and
    # in AskDatabase.test_wrapper_refuses_what_the_text_lets_through).
    LEFT_TO_DATABASE = [
        "with d as (delete from comments returning *) select * from d",
        "with u as (update comments set upvotes = 0 returning comment_id) select 1",
        "with i as (insert into t values (1) returning 1) select 1",
        "select * into t from comments",
        "select * from comments for update",
        "select * from comments for share",
        "select 1 from (explain select 1) x",
    ]

    def test_writes_inside_a_query_pass_the_text_check(self):
        for sql in self.LEFT_TO_DATABASE:
            with self.subTest(sql=sql):
                tool.check(sql)

    def test_refusals_name_the_problem(self):
        cases = {
            "select pg_advisory_lock(7960503021893743464)": "pg_advisory_lock() is not allowed",
            "select * from public.comments": "public.… is outside",
            "select * from pg_stat_activity": "names a system catalog",
            "select 1; select 2": "one statement",
        }
        for sql, fragment in cases.items():
            with self.subTest(sql=sql), self.assertRaisesRegex(ValueError, re.escape(fragment)):
                tool.check(sql)

    def test_non_string(self):
        for value in (None, 1, ["select 1"], {"sql": "select 1"}):
            with self.assertRaises(ValueError):
                tool.check(value)

    def test_fuzz_never_crashes_and_never_passes_a_second_statement(self):
        # Random text from the characters that matter to quoting: whatever
        # comes out, check() either refuses it with a ValueError or returns
        # tokens with no ; and balanced parentheses.
        import random
        rng = random.Random(1234)
        alphabet = ["select ", "'", '"', ";", "(", ")", "-", "/", "*", "\n", "\r", "e", "E", "$",
                    "\\", "1", "a", " ", "u&", "[", "]", ".", "²"]
        for _ in range(5000):
            sql = "select " + "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 25)))
            try:
                _, toks = tool.check(sql)
            except ValueError:
                continue
            puncts = [t[1] for t in toks if t[0] == "punct"]
            self.assertNotIn(";", puncts, sql)
            self.assertEqual(puncts.count("("), puncts.count(")"), sql)

    def test_operator_stops_at_comment(self):
        # Postgres ends an operator where -- or /* begins; so must the lexer,
        # or a ; after it would be read as inside a comment it is not in.
        toks = tool.tokens("select 1 +-- c\n; select 2")
        self.assertIn(("punct", ";"), [t[:2] for t in toks])
        toks = tool.tokens("select 1 */* c */ 2")
        self.assertEqual([t[1] for t in toks if t[0] == "op"], ["*"])


# ---------------------------------------------------------------------------
# Saved sets.
# ---------------------------------------------------------------------------

ALL_TYPES = [("comment_id", "text"), ("n4", "int4"), ("n8", "int8"), ("sim", "float8"),
             ("ok", "bool"), ("at", "timestamptz"), ("tags", "text[]")]
WHEN = datetime(2026, 11, 30, 15, 9, 18, tzinfo=timezone.utc)
ROWS = [("t1_a", 1, 2 ** 40, 0.5, True, WHEN, ["omakase", "a,b", None, '{"x"}', "[1]"]),
        ("t1_b'); drop table comments; --", None, None, None, None, None, None),
        ("t1_c", 3, 4, float("nan"), False, "2026-01-01T00:00:00Z", [])]


class SetBinding(unittest.TestCase):
    def test_every_type_binds_as_params(self):
        text, params = tool.set_ctes([RS("s1", ALL_TYPES, ROWS)])
        self.assertTrue(text.startswith('with "s1"("comment_id", "n4", "n8", "sim", "ok", "at", "tags") as'))
        for t in ("text[]", "int4[]", "int8[]", "float8[]", "bool[]", "timestamptz[]"):
            self.assertIn(f"%s::{t}", text)
        self.assertEqual(text.count("%s"), len(ALL_TYPES))
        self.assertEqual(len(params), len(ALL_TYPES))
        # Values never reach the text: the hostile id is only a parameter.
        self.assertNotIn("drop table", text)
        self.assertEqual(params[0][1], "t1_b'); drop table comments; --")
        # text[] goes as JSON so unnest cannot flatten an array of arrays.
        self.assertEqual(params[6][0], '["omakase", "a,b", null, "{\\"x\\"}", "[1]"]')
        self.assertIsNone(params[6][1])
        self.assertEqual(params[6][2], "[]")
        self.assertIn("jsonb_array_elements_text", text)
        self.assertEqual(params[5][0], WHEN)

    def test_names_cannot_inject(self):
        for name in ('s1"; drop table x; --', "S1", "1s", "s 1", "comments", "mentions"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                tool.set_ctes([RS(name, [("comment_id", "text")], [])])
        for col in ('a") as (select 1); --', "A", "a b", "", 5):
            with self.subTest(col=col), self.assertRaises(ValueError):
                tool.set_ctes([RS("s1", [(col, "text")], [])])

    def test_types_from_a_fixed_list(self):
        with self.assertRaises(ValueError):
            tool.set_ctes([RS("s1", [("a", "text); drop table x; --")], [])])
        with self.assertRaises(ValueError):
            tool.set_ctes([RS("s1", [("a", "jsonb")], [])])
        text, _ = tool.set_ctes([RS("s1", [("a", "INTEGER"), ("b", "double precision")], [(1, 2.0)])])
        self.assertIn("%s::int4[]", text)
        self.assertIn("%s::float8[]", text)

    def test_bad_values_name_the_set(self):
        with self.assertRaisesRegex(ValueError, "s1.*n4"):
            tool.set_ctes([RS("s1", [("n4", "int4")], [("abc",)])])
        with self.assertRaisesRegex(ValueError, "wrong width"):
            tool.set_ctes([RS("s1", [("a", "text"), ("b", "text")], [("x",)])])

    def test_only_referenced_sets_are_bound(self):
        sets = {"s1": RS("s1", [("a", "text")], []), "s2": RS("s2", [("a", "text")], []),
                "s10": RS("s10", [("a", "text")], [])}
        _, toks = tool.check('select * from s2 join "s10" using (a)')
        self.assertEqual([rs.name for rs in tool.referenced_sets(sets, toks)], ["s2", "s10"])
        self.assertEqual(tool.set_ctes([]), ("", []))

    def test_rows_capped_at_contract_limit(self):
        _, params = tool.set_ctes([RS("s1", [("a", "int8")], [(i,) for i in range(6000)])])
        self.assertEqual(len(params[0]), tool.SAVE_ROWS)


# ---------------------------------------------------------------------------
# The reply.
# ---------------------------------------------------------------------------

class Shape(unittest.TestCase):
    def test_rows_as_arrays_with_types(self):
        r = tool.shape(["a", "b"], ["int8", "text"], [(1, "x"), (2, None)], 50, 6000, 300)
        self.assertEqual(r["columns"], [["a", "int8"], ["b", "text"]])
        self.assertEqual(r["rows"], [[1, "x"], [2, None]])
        self.assertEqual((r["row_count"], r["more_rows"], r["cells_trimmed"], r["notes"]), (2, False, 0, []))

    def test_row_cap(self):
        rows = [(i,) for i in range(51)]
        r = tool.shape(["n"], ["int4"], rows, 50, 30000, 300)
        self.assertEqual(r["row_count"], 50)
        self.assertTrue(r["more_rows"])
        self.assertIn("LIMIT/OFFSET", r["notes"][0])

    def test_size_cap(self):
        rows = [("x" * 250,) for _ in range(100)]
        r = tool.shape(["body"], ["text"], rows, 100, 6000, 300)
        import json
        self.assertLessEqual(len(json.dumps(r)), 6000)
        self.assertLess(r["row_count"], 100)
        self.assertTrue(r["more_rows"])
        self.assertIn("max_chars=6000", r["notes"][0])

    def test_cells_trimmed_and_counted(self):
        r = tool.shape(["body", "tags"], ["text", "text[]"],
                       [("y" * 301, ["z" * 400] + ["t"] * 60)], 50, 30000, 300)
        body, tags = r["rows"][0]
        self.assertEqual(len(body), 301)
        self.assertTrue(body.endswith("…"))
        self.assertEqual(len(tags), tool.ARRAY_CAP + 1)
        self.assertEqual(tags[-1], "…")
        self.assertEqual(r["cells_trimmed"], 2)
        self.assertIn("max_cell=300", r["notes"][-1])

    def test_values_made_plain(self):
        from decimal import Decimal
        r = tool.shape(["f", "t", "j", "n", "d"], ["float8", "timestamptz", "jsonb", "numeric", "numeric"],
                       [(0.6693818727664532, WHEN, '{"a": [1, 2]}', "0.51", Decimal("1.5"))],
                       50, 6000, 300)
        self.assertEqual(r["rows"][0], [0.669382, "2026-11-30T15:09:18Z", {"a": [1, 2]}, 0.51, 1.5])

    def test_numbers_exact_where_integral(self):
        # A large sum, an epoch, a count: never rounded to significant digits.
        r = tool.shape(["a", "b", "c", "d", "e", "f", "g"],
                       ["float8", "float8", "numeric", "numeric", "numeric", "numeric", "float8"],
                       [(1764518400.0, 12345678.123456789, "123456789012345678901234567890",
                         "10.000", "2.50000000", "0.1234567890123", float("nan"))], 50, 6000, 300)
        a, b, c, d, e, f, g = r["rows"][0]
        self.assertEqual(a, 1764518400.0)
        self.assertEqual(b, 12345678.123457)
        self.assertEqual(c, 123456789012345678901234567890)
        self.assertIsInstance(c, int)
        self.assertEqual((d, e, f, g), (10, 2.5, 0.123457, "nan"))

    def test_overlong_numeric_shown_cut_not_misread(self):
        r = tool.shape(["n"], ["numeric"], [("1" * 70,)], 50, 6000, 300)
        self.assertTrue(r["rows"][0][0].endswith("…"))
        self.assertEqual(r["cells_trimmed"], 1)

    def test_all_rows_shown_is_not_more(self):
        # Exactly max_rows rows: the cursor ran dry, so nothing is beyond.
        r = tool.shape(["n"], ["int4"], [(i,) for i in range(50)], 50, 30000, 300)
        self.assertFalse(r["more_rows"])
        self.assertEqual(r["notes"], [])

    def test_advice_never_suggests_a_limit_already_at_its_ceiling(self):
        r = tool.shape(["n"], ["int4"], [(i,) for i in range(501)], 500, 30000, 300)
        self.assertTrue(r["more_rows"])
        self.assertNotIn("raise max_rows", r["notes"][0])
        r = tool.shape(["b"], ["text"], [("x" * 290,) for _ in range(200)], 500, 30000, 300)
        self.assertTrue(r["more_rows"])
        self.assertNotIn("raise max_chars", r["notes"][0])
        self.assertIn("LIMIT/OFFSET", r["notes"][0])
        r = tool.shape(["b"], ["text"], [("x" * 290,) for _ in range(200)], 500, 6000, 300)
        self.assertIn("raise max_chars", r["notes"][0])

    def test_one_row_too_big(self):
        r = tool.shape(["a", "b"], ["text", "text"], [("x" * 300, "y" * 300)], 50, 500, 300)
        self.assertEqual(r["row_count"], 0)
        self.assertIn("One row is larger", r["notes"][0])


class Errors(unittest.TestCase):
    def test_timeout_says_narrow(self):
        msg = tool.error_message("57014", "canceling statement due to statement timeout", None, None,
                                 "select 1", 0, [])
        self.assertIn("ran out of time", msg)
        self.assertIn("Narrow", msg)

    def test_position_points_into_the_models_sql(self):
        sql = "select comment_id, bodyy from comments"
        head = "set local statement_timeout = 5000;\nselect * from (\n"
        pos = len(head) + sql.index("bodyy") + 1
        msg = tool.error_message("42703", 'column "bodyy" does not exist',
                                 'Perhaps you meant to reference the column "c.body".', str(pos), sql,
                                 len(head), [])
        self.assertIn('column "bodyy" does not exist', msg)
        self.assertIn("Hint: Perhaps", msg)
        self.assertIn(">>>bodyy from comments", msg)

    def test_unknown_relation_lists_views_and_sets(self):
        msg = tool.error_message("42P01", 'relation "s9" does not exist', None, None, "", 0, ["s1", "s2"])
        self.assertIn("Saved sets: s1, s2", msg)
        self.assertIn("mentions", msg)

    def test_missing_curated_view_is_not_the_models_fault(self):
        self.assertIsNone(tool.error_message("42P01", 'relation "mentions" does not exist', None, None,
                                             "", 0, []))

    def test_data_values_redacted(self):
        msg = tool.error_message("22P02", 'invalid input syntax for type integer: "Katz\'s secret"',
                                 "a hint quoting 'data'", None, "", 0, [])
        self.assertIn("invalid input syntax for type integer", msg)
        self.assertNotIn("Katz", msg)
        self.assertNotIn("Hint", msg)
        # Naming errors keep their quotes: they are the model's own names.
        msg = tool.error_message("42703", 'column "bodyy" does not exist', None, None, "", 0, [])
        self.assertIn('"bodyy"', msg)

    def test_data_modifying_with_and_locking_explained(self):
        self.assertIn("only reads", tool.error_message(
            "0A000", "WITH clause containing a data-modifying statement must be at the top level",
            None, None, "", 0, []))
        self.assertIn("FOR UPDATE", tool.error_message(
            "25006", "cannot execute SELECT FOR UPDATE in a read-only transaction", None, None, "", 0, []))

    def test_internal_names_cleaned(self):
        msg = tool.error_message("42883", "operator does not exist: public.halfvec = text", None, None,
                                 "", 0, [])
        self.assertNotIn("public.", msg)
        self.assertIn("Only the views", tool.error_message("42501", "permission denied for table "
                                                            "extraction_key", None, None, "", 0, []))


class DocMatchesDDL(unittest.TestCase):
    """The doc the model reads and the views that exist come from two files;
    this fails when they disagree on a view or a column."""

    def ddl_views(self):
        text = open(DDL, encoding="utf-8").read()
        views = {}
        for name, body in re.findall(r"^create view ask\.(\w+)(?: with \(security_barrier\))? as\n(.*?)^from ",
                                     text, re.S | re.M):
            views[name] = re.findall(r" as (\w+),?\s*$", body, re.M)
        return views

    def test_same_views_and_columns_in_order(self):
        ddl = self.ddl_views()
        doc = {name: [c for c, _ in cols] for name, _, cols in schema_doc.VIEWS}
        self.assertEqual(list(ddl), list(doc))
        for name in doc:
            with self.subTest(view=name):
                self.assertEqual(ddl[name], doc[name])

    def test_every_view_scoped_and_dropped(self):
        text = open(DDL, encoding="utf-8").read()
        for name in schema_doc.VIEW_NAMES:
            with self.subTest(view=name):
                body = re.search(rf"create view ask\.{name}(?: with \(security_barrier\))? as\n(.*?);",
                                 text, re.S).group(1)
                self.assertIn("= current_setting('ask.sub')", body)
                self.assertIn(f"drop view if exists ask.{name};", text)

    def test_permalinks_only_through_the_deleted_rule(self):
        text = open(DDL, encoding="utf-8").read()
        for line in text.splitlines():
            if re.search(r"\bas permalink\b", line):
                self.assertIn("case when c.was_deleted_later then null else c.permalink end", line)

    def test_no_bookkeeping_exposed(self):
        text = re.sub(r"--[^\n]*", "", open(DDL, encoding="utf-8").read())
        views = " ".join(re.findall(r"create view ask\.\w+(?: with \(security_barrier\))? as\n(.*?);",
                                    text, re.S))
        for word in ("extraction_key", "extraction_settings", "search_log", "cost_usd", "usage",
                     "prompt_hash", "embedding", "extract_error", "raw", "seen_comment_ids",
                     "model", "error"):
            self.assertNotRegex(views, rf"\b{word}\b")

    def test_barriers_except_the_two_that_must_join_fast(self):
        text = open(DDL, encoding="utf-8").read()
        for name in schema_doc.VIEW_NAMES:
            barrier = f"create view ask.{name} with (security_barrier) as" in text
            with self.subTest(view=name):
                self.assertEqual(barrier, name not in ("comments", "mentions"))

    def test_nothing_revoked_from_public(self):
        # A revoke from PUBLIC reaches every role the pipeline may run as.
        views = re.sub(r"--[^\n]*", "", open(DDL, encoding="utf-8").read()).lower()
        role = re.sub(r"--[^\n]*", "", open(ROLE_DDL, encoding="utf-8").read()).lower()
        for text in (views, role):
            self.assertNotIn("revoke execute", text)
            self.assertNotIn("advisory", text)
        self.assertEqual(re.findall(r"revoke[^;]*", views), [])
        self.assertEqual(re.findall(r"revoke[^;]*", role), ["revoke all on schema ask from public"])

    def test_only_the_hand_applied_file_makes_the_schema_and_the_role(self):
        """The boot rebuilds the views file; it must create nothing else."""
        views = re.sub(r"--[^\n]*", "", open(DDL, encoding="utf-8").read()).lower()
        role = re.sub(r"--[^\n]*", "", open(ROLE_DDL, encoding="utf-8").read()).lower()
        for word in ("create schema", "create role", "alter role", "alter default privileges"):
            self.assertNotIn(word, views)
        self.assertIn("create schema if not exists ask", role)
        self.assertIn("create role nyceats_ask login", role)
        self.assertNotIn("create view", role)

    def test_refresh_reapplies_it_after_the_scoring_files(self):
        import refresh
        self.assertEqual(refresh.ASK_VIEWS_FILE, "ask_views_schema.sql")
        # Never with the scoring files, and the role file never at all.
        self.assertNotIn("ask_views_schema.sql", refresh.SQL_FILES)
        self.assertNotIn("ask_role_schema.sql", refresh.SQL_FILES + (refresh.ASK_VIEWS_FILE,))
        with open(DDL, encoding="utf-8") as f:
            self.assertEqual(refresh.created_views(f.read()),
                             [f"ask.{name}" for name in schema_doc.VIEW_NAMES])
        with open(os.path.join(ROOT, "scoring.sql"), encoding="utf-8") as f:
            created = refresh.created_views(f.read())
        self.assertIn("entity_rating", created)
        self.assertFalse([v for v in created if "." in v])

    def test_doc_size_and_city_free(self):
        # About 2,000 tokens, cached: every word should earn its place.
        self.assertLess(len(schema_doc.SCHEMA_TEXT), 8500)
        self.assertNotIn("FoodNYC", schema_doc.SCHEMA_TEXT)
        self.assertIn(schema_doc.SCHEMA_TEXT, tool.TOOL["description"])


# ---------------------------------------------------------------------------
# run(), against a fake connection: what is sent, and what comes back.
# ---------------------------------------------------------------------------

class Col:
    def __init__(self, name, type_code):
        self.name, self.type_code = name, type_code


class FakePgError(psycopg2.errors.QueryCanceled):
    pgcode = property(lambda self: self._code)
    diag = property(lambda self: self._diag)


def pg_error(code, primary, position=None):
    e = FakePgError(primary)
    e._code = code
    e._diag = type("D", (), {"message_primary": primary, "message_hint": None,
                             "statement_position": position})()
    return e


class FakeConn:
    def __init__(self, description, rows, fail_on=None):
        self.sent, self.closed, self.rolled_back = [], False, 0
        self.description, self.rows, self.fail_on = description, list(rows), fail_on
        self.pos = 0

    def cursor(self):
        return FakeCursor(self)

    def rollback(self):
        self.rolled_back += 1

    def close(self):
        self.closed = True


class FakeCursor:
    def __init__(self, conn):
        self.conn, self.description, self._out = conn, None, []

    def mogrify(self, text, params=None):
        return (text % tuple(repr(p) for p in params) if params else text).encode()

    def execute(self, text):
        self.conn.sent.append(text)
        if self.conn.fail_on and self.conn.fail_on[0] in text:
            raise self.conn.fail_on[1]
        if "limit 0" in text:
            self.description = self.conn.description
            self._out = []
        elif "fetch forward" in text:
            want = int(re.search(r"fetch forward (\d+)", text).group(1))
            self._out = self.conn.rows[self.conn.pos:self.conn.pos + want]
            self.conn.pos += len(self._out)
        else:
            self._out = [(False,)]           # the identity check: not privileged

    def fetchone(self):
        return self._out[0] if self._out else None

    def fetchall(self):
        return self._out


class RunFake(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, {tool.DATABASE_URL_ENV: "postgresql://nyceats_ask@x/db"})
        env.start()
        self.addCleanup(env.stop)

    def go(self, args, ctx=None, description=(Col("a", 23),), rows=(), fail_on=None):
        conn = FakeConn(description, rows, fail_on)
        with mock.patch.object(tool, "_connect", return_value=conn):
            reply = tool.run(ctx or Ctx(), args)
        return reply, conn

    def test_query_wrapped_limited_and_scoped(self):
        reply, conn = self.go({"sql": "select 1 as a;", "max_rows": 3}, rows=[(1,), (2,), (3,), (4,)])
        setup, probe, declare = conn.sent[:3]
        self.assertIn("set local ask.sub = 'FoodNYC'", setup)
        self.assertIn("set local search_path = ask, pg_catalog", setup)
        self.assertIn("set local standard_conforming_strings = on", setup)
        self.assertRegex(probe, r"set local statement_timeout = \d+;\nselect \* from \(\nselect 1 as a\n\) as q limit 0$")
        self.assertRegex(declare, r"declare ask_q no scroll cursor for select q\.c0 from \(\nselect 1 as a\n\) "
                                  r"as q\(c0\) limit 4$")
        self.assertEqual(reply["rows"], [[1], [2], [3]])
        self.assertTrue(reply["more_rows"])
        self.assertTrue(conn.closed)
        self.assertGreaterEqual(conn.rolled_back, 1)
        self.assertIn("ms", reply)

    def test_with_query_after_set_cte(self):
        ctx = Ctx(sets={"s1": RS("s1", ALL_TYPES, ROWS)})
        _, conn = self.go({"sql": "with x as (select comment_id from s1) select count(*) from x"}, ctx=ctx,
                          description=(Col("count", 20),), rows=[(3,)])
        probe = conn.sent[1]
        self.assertRegex(probe, r'(?s)^set local statement_timeout = \d+;\nwith "s1"\(.*\) as \(select .* '
                                r'from unnest\(.*\)\)\nselect \* from \(\nwith x as')

    def test_long_text_cut_by_the_server(self):
        _, conn = self.go({"sql": "select body from comments", "max_cell": 40},
                          description=(Col("body", 25), Col("tags", 1009), Col("j", 3802), Col("n", 1700),
                                       Col("i", 1186)), rows=[])
        declare = conn.sent[2]
        self.assertIn("left(q.c0::text, 41)", declare)
        self.assertIn("array(select left(e, 41) from unnest(q.c1)", declare)
        self.assertIn("left(q.c2::text, 41)", declare)
        self.assertIn("left(q.c3::text, 65)", declare)
        self.assertIn("left(q.c4::text, 41)", declare)

    def test_fetch_stops_at_character_budget(self):
        rows = [("x" * 301,) for _ in range(500)]
        reply, conn = self.go({"sql": "select body from comments", "max_rows": 500, "max_chars": 6000},
                              description=(Col("body", 25),), rows=rows)
        fetched = sum(int(n) for n in re.findall(r"fetch forward (\d+)", " ".join(conn.sent)))
        self.assertLess(conn.pos, 100)
        self.assertGreaterEqual(fetched, conn.pos)
        self.assertTrue(reply["more_rows"])

    def test_timeout_becomes_value_error(self):
        err = pg_error("57014", "canceling statement due to statement timeout")
        with self.assertRaisesRegex(ValueError, "ran out of time"):
            self.go({"sql": "select 1 as a"}, fail_on=("fetch forward", err), rows=[(1,)])

    def test_syntax_error_positions_into_model_sql(self):
        sql = "select bodyy from comments"
        holder = {}

        def fail(text):
            holder["text"] = text
        conn = FakeConn((Col("a", 23),), [])
        cur = conn.cursor()
        original = cur.execute

        def execute(text):
            if "limit 0" in text:
                pos = text.index("bodyy") + 1
                raise pg_error("42703", 'column "bodyy" does not exist', str(pos))
            return original(text)
        cur.execute = execute
        conn.cursor = lambda: cur
        with mock.patch.object(tool, "_connect", return_value=conn):
            with self.assertRaises(ValueError) as caught:
                tool.run(Ctx(), {"sql": sql})
        self.assertIn("Near: select >>>bodyy from comments", str(caught.exception))
        self.assertTrue(conn.closed)

    def test_too_little_time_is_not_started(self):
        # libpq waits at least 2 s for a connection, so a late call that
        # could not keep its deadline never opens one.
        with mock.patch.object(tool, "_connect") as connect:
            with self.assertRaisesRegex(ValueError, "Too little time"):
                tool.run(Ctx(seconds=2.0), {"sql": "select 1 as a"})
        connect.assert_not_called()

    def test_connect_bounded_by_the_deadline(self):
        for seconds, expected in ((3.0, 2), (4.9, 4), (30.0, 5)):
            with self.subTest(seconds=seconds), \
                    mock.patch.object(tool.psycopg2, "connect", side_effect=psycopg2.OperationalError(
                        "connection to server failed: timeout expired")) as connect:
                with self.assertRaisesRegex(ValueError, "did not answer"):
                    tool._connect("postgresql://x", time.monotonic() + seconds)
                self.assertEqual(connect.call_args.kwargs["connect_timeout"], expected)

    def test_unconfigured(self):
        with mock.patch.dict(os.environ, {tool.DATABASE_URL_ENV: ""}):
            self.assertFalse(tool.available())
            with self.assertRaisesRegex(ValueError, "not configured"):
                tool.run(Ctx(), {"sql": "select 1"})

    def test_privileged_role_refused(self):
        conn = FakeConn((Col("a", 23),), [])
        cur = conn.cursor()
        cur.fetchone = lambda: (True,)
        conn.cursor = lambda: cur
        with mock.patch.object(tool, "_connect", return_value=conn):
            with self.assertRaisesRegex(RuntimeError, "restricted role"):
                tool.run(Ctx(), {"sql": "select 1"})
        self.assertEqual(len(conn.sent), 1)          # the model's SQL was never sent
        self.assertTrue(conn.closed)

    def test_bad_city_is_a_bug(self):
        with self.assertRaises(RuntimeError):
            self.go({"sql": "select 1"}, ctx=Ctx(sub="FoodNYC'; drop"))

    def test_bad_arguments(self):
        for args in ({}, {"sql": 5}, {"sql": "select 1", "max_rows": "ten"},
                     {"sql": "select 1", "save": ""}, "select 1"):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.go(args)

    def test_save(self):
        ctx = Ctx()
        reply, _ = self.go({"sql": "select comment_id, n from x", "save": "recent ids", "max_rows": 1},
                           ctx=ctx, description=(Col("comment_id", 25), Col("n", 1700)),
                           rows=[("t1_a", "1.5"), ("t1_b", None)])
        self.assertEqual(reply["saved_set"], "s1")
        self.assertEqual(reply["saved_rows"], 2)
        self.assertEqual(reply["row_count"], 1)
        rs = ctx.saved[0]
        self.assertEqual(rs.columns, [("comment_id", "text"), ("n", "float8")])
        self.assertEqual(rs.rows, [("t1_a", 1.5), ("t1_b", None)])
        self.assertEqual(rs.about, "recent ids")

    def test_set_data_sent_once_probe_binds_empty_arrays(self):
        ctx = Ctx(sets={"s1": RS("s1", ALL_TYPES, ROWS)})
        _, conn = self.go({"sql": "select comment_id from s1"}, ctx=ctx,
                          description=(Col("comment_id", 25),), rows=[("t1_a",)])
        sent = "\n".join(conn.sent)
        self.assertEqual(sent.count("t1_a"), 1)
        probe, declare = conn.sent[1], conn.sent[2]
        self.assertNotIn("t1_a", probe)
        self.assertIn("[]::text[]", probe)
        self.assertIn("[]::timestamptz[]", probe)
        self.assertIn("t1_a", declare)

    def test_multidimensional_array_refused_not_flattened(self):
        ctx = Ctx()
        with self.assertRaisesRegex(ValueError, "multi-dimensional.*jsonb_agg"):
            self.go({"sql": "select a from x", "save": "arrays"}, ctx=ctx,
                    description=(Col("a", 1007),), rows=[(None, True)])
        self.assertEqual(ctx.saved, [])
        reply, conn = self.go({"sql": "select a from x"}, description=(Col("a", 1007),),
                              rows=[([1, 2], False)])
        self.assertEqual(reply["rows"], [[[1, 2]]])
        self.assertIn("array_ndims(q.c0) > 1", conn.sent[2])

    def test_number_heavy_rows_all_fetched(self):
        rows = [(i, i * 1.5, 1764518400 + i) for i in range(500)]
        reply, _ = self.go({"sql": "select a, b, c from x", "max_rows": 500, "max_chars": 30000},
                           description=(Col("a", 23), Col("b", 701), Col("c", 20)), rows=rows)
        self.assertEqual(reply["row_count"], 500)
        self.assertFalse(reply["more_rows"])
        self.assertEqual(reply["notes"], [])

    # Every path through connecting and setting up: mapped, and closed.
    def setup_failing(self, exc):
        conn = FakeConn((Col("a", 23),), [])
        cur = conn.cursor()

        def execute(text):
            conn.sent.append(text)
            raise exc
        cur.execute = execute
        conn.cursor = lambda: cur
        return conn

    def test_setup_errors_mapped_and_closed(self):
        cases = [
            (pg_error("57014", "canceling statement due to statement timeout"), ValueError, "ran out of time"),
            (pg_error(None, "terminating connection due to transaction timeout"), ValueError, "ran out of time"),
            (pg_error("53300", "too many connections"), ValueError, "busy"),
            # The deployment: the tool is out for the request.
            (pg_error("42P01", 'relation "pg_roles" does not exist'), tools.ToolUnavailable, "missing"),
            (pg_error("42501", "permission denied for schema ask"), tools.ToolUnavailable, "misconfigured"),
            # Passing: a plain RuntimeError, which the model may retry once.
            (pg_error(None, "server closed the connection unexpectedly"), RuntimeError, "database error"),
            (pg_error("XX000", "something internal"), RuntimeError, "database error"),
        ]
        for exc, kind, fragment in cases:
            with self.subTest(exc=str(exc)):
                conn = self.setup_failing(exc)
                with mock.patch.object(tool, "_connect", return_value=conn):
                    with self.assertRaisesRegex(kind, fragment) as caught:
                        tool.run(Ctx(), {"sql": "select 1 as a"})
                self.assertEqual(isinstance(caught.exception, tools.ToolUnavailable),
                                 kind is tools.ToolUnavailable)
                self.assertTrue(conn.closed)

    def test_fatal_without_sqlstate_during_fetch_is_a_timeout_not_raw_text(self):
        err = pg_error(None, "FATAL:  terminating connection due to transaction timeout")
        with self.assertRaises(ValueError) as caught:
            self.go({"sql": "select 1 as a"}, fail_on=("fetch forward", err), rows=[(1,)])
        self.assertNotIn("FATAL", str(caught.exception))
        self.assertIn("ran out of time", str(caught.exception))

    def test_connect_errors(self):
        for message, kind, fragment in (
                ('FATAL:  too many connections for role "nyceats_ask"', ValueError, "busy"),
                ("FATAL:  sorry, too many clients already", ValueError, "busy"),
                ('FATAL:  password authentication failed for user "nyceats_ask"', tools.ToolUnavailable,
                 "cannot log in"),
                ('FATAL:  role "nyceats_ask" does not exist', tools.ToolUnavailable, "cannot log in"),
                ("could not connect to server: Connection refused", RuntimeError, "connection failed")):
            with self.subTest(message=message), \
                    mock.patch.object(tool.psycopg2, "connect",
                                      side_effect=psycopg2.OperationalError(message)):
                with self.assertRaisesRegex(kind, fragment) as caught:
                    tool.run(Ctx(), {"sql": "select 1 as a"})
                self.assertEqual(isinstance(caught.exception, tools.ToolUnavailable),
                                 kind is tools.ToolUnavailable)

    def test_failed_set_session_closes_the_connection(self):
        conn = mock.Mock(closed=False)
        conn.set_session.side_effect = psycopg2.OperationalError("server closed the connection")
        with mock.patch.object(tool.psycopg2, "connect", return_value=conn):
            with self.assertRaises(RuntimeError):
                tool._connect("postgresql://x", time.monotonic() + 5)
        conn.close.assert_called_once()

    def test_save_refused_for_unnamed_columns(self):
        ctx = Ctx()
        reply, _ = self.go({"sql": "select count(*), count(*) from x", "save": "counts"}, ctx=ctx,
                           description=(Col("count", 20), Col("count", 20)), rows=[(1, 1)])
        self.assertNotIn("saved_set", reply)
        self.assertIn("Not saved", reply["notes"][-1])
        self.assertEqual(ctx.saved, [])


# ---------------------------------------------------------------------------
# Against a real Postgres, as the restricted role.
# ---------------------------------------------------------------------------

try:
    from apptest import AppCase, NOW
except Exception:  # pragma: no cover - apptest needs the app's dependencies
    AppCase = unittest.TestCase
    NOW = datetime.now(timezone.utc)

TEST_PASSWORD = "ask-test-only"


class AskDatabase(AppCase):
    """The DDL applied to the throwaway database, the tool connected as
    nyceats_ask. AppCase seeds r/FoodNYC (t1_c2 is deleted from Reddit)."""

    @classmethod
    def setUpClass(cls):
        if AppCase is unittest.TestCase:
            raise unittest.SkipTest("apptest unavailable")
        super().setUpClass()
        with cls.conn.cursor() as cur:
            # AppCase's build_views already applied it, through refresh.
            cur.execute(f"alter role nyceats_ask password '{TEST_PASSWORD}'")
            # Another city's thread and comment, which r/FoodNYC must not see.
            cur.execute("""insert into threads (id, subreddit, title, created_utc)
                           values ('t3_la', 'FoodLosAngeles', 'LA tacos', %s)""", (NOW,))
            cur.execute("""insert into comments (id, thread_id, parent_id, author, body, permalink,
                                                 created_utc, score, score_settled, subreddit)
                           values ('t1_la', 't3_la', 't3_la', 'la1', 'tacos', '/r/la/1/', %s, 1, true,
                                   'FoodLosAngeles')""", (NOW,))
        cls.conn.commit()
        u = urlparse(os.environ.get("TEST_DATABASE_URL") or os.environ["EMBED_TEST_DATABASE_URL"])
        netloc = f"nyceats_ask:{TEST_PASSWORD}@{u.hostname}" + (f":{u.port}" if u.port else "")
        cls.ask_url = urlunparse(u._replace(netloc=netloc))
        cls._env = mock.patch.dict(os.environ, {tool.DATABASE_URL_ENV: cls.ask_url})
        cls._env.start()

    @classmethod
    def tearDownClass(cls):
        cls._env.stop()
        super().tearDownClass()

    def ask(self, sql, ctx=None, **args):
        return tool.run(ctx or Ctx(), dict(args, sql=sql))

    def as_role(self, sql):
        """Run SQL as the role directly, past the text check, to see what the
        database itself refuses."""
        conn = psycopg2.connect(self.ask_url)
        try:
            with conn.cursor() as cur:
                cur.execute("set ask.sub = 'FoodNYC'")
                cur.execute(sql)
                return cur.fetchall() if cur.description else None
        finally:
            conn.rollback()
            conn.close()

    def test_views_match_the_doc_types(self):
        short = {"text": "text", "integer": "int4", "bigint": "int8", "smallint": "int2",
                 "double precision": "float8", "boolean": "bool", "jsonb": "jsonb", "date": "date",
                 "timestamp with time zone": "timestamptz", "text[]": "text[]"}
        rows = self.q("""select c.relname, a.attname, format_type(a.atttypid, a.atttypmod)
                         from pg_attribute a join pg_class c on c.oid = a.attrelid
                         where c.relnamespace = 'ask'::regnamespace and a.attnum > 0
                         order by c.relname, a.attnum""")
        actual = {}
        for view, col, typ in rows:
            actual.setdefault(view, []).append((col, short.get(typ, typ)))
        for name, _, cols in schema_doc.VIEWS:
            with self.subTest(view=name):
                self.assertEqual(actual[name], list(cols))
        self.assertEqual(sorted(actual), sorted(schema_doc.VIEW_NAMES))

    def test_ddl_is_idempotent(self):
        with self.conn.cursor() as cur:
            cur.execute(open(DDL, encoding="utf-8").read())
        self.conn.commit()
        self.assertEqual(self.ask("select count(*) as n from comments")["rows"], [[8]])

    def test_city_scoping(self):
        self.assertEqual(self.ask("select count(*) as n from comments")["rows"], [[8]])
        self.assertEqual(self.ask("select count(*) as n from comments", Ctx(sub="FoodLosAngeles"))["rows"],
                         [[1]])
        self.assertEqual(self.ask("select count(*) as n from threads where thread_id = 't3_la'")["rows"],
                         [[0]])

    def test_deleted_comment_has_no_permalink(self):
        rows = self.ask("select comment_id, permalink, deleted_later from comments "
                        "where comment_id in ('t1_c1', 't1_c2') order by 1")["rows"]
        self.assertIsNotNone(rows[0][1])
        self.assertEqual(rows[1], ["t1_c2", None, True])
        rows = self.ask("select permalink from mentions where comment_id = 't1_c2'")["rows"]
        self.assertTrue(rows and all(r[0] is None for r in rows))

    def test_mentions_keyed_by_resolved_place(self):
        rows = self.ask("select entity_key, count(distinct person) as people from mentions "
                        "group by 1 order by 1")["rows"]
        self.assertIn(["katzs", 2], rows)

    def test_sets_of_every_type_with_a_with_query(self):
        ctx = Ctx(sets={"s1": RS("s1", ALL_TYPES, ROWS)})
        reply = self.ask("with x as (select * from s1) select comment_id, n4, n8, sim, ok, at, tags, "
                         "cardinality(tags) as k from x order by comment_id", ctx)
        a, b, c = reply["rows"]
        self.assertEqual(a, ["t1_a", 1, 2 ** 40, 0.5, True, "2026-11-30T15:09:18Z",
                             ["omakase", "a,b", None, '{"x"}', "[1]"], 5])
        self.assertEqual(b, ["t1_b'); drop table comments; --", None, None, None, None, None, None, None])
        self.assertEqual(c[:6], ["t1_c", 3, 4, "nan", False, "2026-01-01T00:00:00Z"])
        self.assertEqual(c[6:], [[], 0])
        ctx.sets["s2"] = RS("s2", [("comment_id", "text")], [("t1_c1",), ("t1_la",)])
        joined = self.ask("select m.entity_key from s2 join mentions m using (comment_id)", ctx)
        self.assertEqual(joined["rows"], [["cellos"]])

    def test_save_then_query(self):
        ctx = Ctx()
        reply = self.ask("select comment_id, person from comments order by comment_id", ctx,
                         save="every comment", max_rows=2)
        self.assertEqual((reply["saved_set"], reply["saved_rows"], reply["row_count"]), ("s1", 8, 2))
        again = self.ask("select count(distinct person) as people from s1", ctx)
        self.assertEqual(again["rows"], [[8]])

    def test_caps(self):
        reply = self.ask("select g as n, repeat('x', 1000) as body from generate_series(1, 2000) g",
                         max_rows=100, max_cell=50)
        self.assertLessEqual(reply["row_count"], 100)
        self.assertTrue(reply["more_rows"])
        self.assertEqual(len(reply["rows"][0][1]), 51)

    def test_timeout(self):
        # A cross join of small series: a billion rows of CPU and no temp
        # files. One big generate_series would spill its tuplestore and hit
        # temp_file_limit first (test_temp_file_cap).
        with self.assertRaisesRegex(ValueError, "ran out of time"):
            self.ask("select count(*) from generate_series(1, 1000) a, generate_series(1, 1000) b, "
                     "generate_series(1, 1000) c", Ctx(seconds=3.0))

    def test_temp_file_cap(self):
        with self.assertRaisesRegex(ValueError, "too much memory or temporary space"):
            self.ask("select count(*) from generate_series(1, 2000000000) g")

    def test_role_defaults_bind_any_session(self):
        """ask_role_schema.sql's session defaults hold for a connection made
        with the role's credentials outside the tool, which sets none."""
        got = self.as_role("select current_setting('default_transaction_read_only'), "
                           "current_setting('statement_timeout'), current_setting('lock_timeout'), "
                           "current_setting('idle_in_transaction_session_timeout'), "
                           "current_setting('transaction_timeout'), current_setting('temp_file_limit'), "
                           "current_setting('search_path')")
        self.assertEqual(got, [("on", "8s", "1s", "10s", "12s", "256MB", "ask, pg_catalog")])

    def test_connection_limit(self):
        held = []
        try:
            for _ in range(8):
                held.append(psycopg2.connect(self.ask_url))
            with self.assertRaisesRegex(ValueError, "busy with other Ask queries"):
                self.ask("select 1 as a")
        finally:
            for conn in held:
                conn.close()
        self.assertEqual(self.ask("select 1 as a")["rows"], [[1]])

    def test_sql_error_is_value_error(self):
        with self.assertRaisesRegex(ValueError, 'column "bodyy" does not exist.*Near: select >>>bodyy'):
            self.ask("select bodyy from comments")
        with self.assertRaisesRegex(ValueError, "division by zero"):
            self.ask("select 1 / (count(*) - count(*)) as x from comments")

    def test_database_refuses_what_the_text_check_would(self):
        denied = [
            "select * from public.comments",
            "select * from public.extraction_key",
            "select * from public.search_log",
            "select set_config('role', 'postgres', false)",
            "set role postgres",
            "insert into public.comments (id) values ('x')",
            "create temp table t (a int)",
            "create table ask.t (a int)",
            "select pg_read_file('/etc/passwd')",
        ]
        for sql in denied:
            with self.subTest(sql=sql), self.assertRaises(psycopg2.Error):
                self.as_role(sql)

    def test_wrapper_refuses_what_the_text_lets_through(self):
        for sql in Refuses.LEFT_TO_DATABASE:
            with self.subTest(sql=sql), self.assertRaises(ValueError):
                self.ask(sql)

    def test_advisory_locks_left_to_the_text_check(self):
        # Not revoked from PUBLIC (that would reach every role): the role
        # can take one if the text check is bypassed, held at most until
        # its connection closes at the end of the call.
        self.assertEqual(self.as_role("select pg_try_advisory_lock(1)"), [(True,)])
        with self.assertRaisesRegex(ValueError, "pg_try_advisory_lock"):
            self.ask("select pg_try_advisory_lock(1)")

    def test_barrier_view_errors_carry_no_hidden_value(self):
        with self.assertRaises(ValueError) as caught:
            self.ask("select * from places where name::int = 1")
        self.assertNotIn("katz", str(caught.exception).lower())
        self.assertNotIn("cellos", str(caught.exception).lower())

    def test_multidimensional_array_refused(self):
        with self.assertRaisesRegex(ValueError, "multi-dimensional"):
            self.ask("select array[[1, 2], [3, 4]] as a")
        self.assertEqual(self.ask("select to_jsonb(array[[1, 2], [3, 4]]) as a")["rows"], [[[[1, 2], [3, 4]]]])

    def test_large_integers_exact(self):
        row = self.ask("select sum(x) as s, 1764518400::float8 as epoch, 2.5::numeric as f "
                       "from (values (9007199254740993::numeric), (1)) v(x)")["rows"][0]
        self.assertEqual(row, [9007199254740994, 1764518400.0, 2.5])

    def test_refresh_rebuilds_the_views_with_the_scoring_files(self):
        import refresh
        import io
        from contextlib import redirect_stdout
        with redirect_stdout(io.StringIO()):
            self.assertEqual(refresh.apply_sql(self.conn), [])        # nothing changed
            with self.conn.cursor() as cur:
                cur.execute("drop materialized view entity_rating cascade")   # takes ask.places too
            self.conn.commit()
            self.assertIsNone(self.q("select to_regclass('ask.places')")[0][0])
            self.assertEqual(refresh.apply_sql(self.conn), ["scoring.sql", "scoring_v2.sql", "resolve.sql"])
            refresh.refresh_views(self.conn, verbose=False)
        # Rebuilt after them, in its own step, with the role's grant back.
        self.assertIsNotNone(self.q("select to_regclass('ask.places')")[0][0])
        self.assertEqual(self.ask("select count(*) as n from places")["row_count"], 1)

    def test_an_extensions_public_grant_does_not_refuse_the_role_but_the_apps_tables_do(self):
        """pg_stat_statements, postgis and the like grant their own relations
        to PUBLIC; that must not make a restricted role look privileged. A
        grant on one of the app's own tables must."""
        self.q("create table ext_owned (x int); alter extension plpgsql add table ext_owned; "
               "grant select on ext_owned to public; select 1")
        try:
            self.assertEqual(self.ask("select 1 as a")["rows"], [[1]])
            self.q("grant select on search_log to public; select 1")
            try:
                with self.assertRaisesRegex(tools.ToolUnavailable, "restricted role"):
                    self.ask("select 1 as a")
            finally:
                self.q("revoke select on search_log from public; select 1")
        finally:
            self.q("alter extension plpgsql drop table ext_owned; drop table ext_owned; select 1")

    def test_superuser_url_refused(self):
        with mock.patch.dict(os.environ, {tool.DATABASE_URL_ENV: os.environ.get("TEST_DATABASE_URL", "")}):
            with self.assertRaisesRegex(RuntimeError, "restricted role"):
                self.ask("select 1 as a")


if __name__ == "__main__":
    unittest.main()
