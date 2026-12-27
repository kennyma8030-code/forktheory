"""The words a reader's comment search is split into (queries.find_terms).
frontend/tests/find.test.ts holds the frontend's copy to the same cases."""

import unittest
from unittest import mock

from fakes import ROOT  # noqa: F401  (puts the repo root on sys.path)

from app import queries
from app.models import MentionQuery


class FindTerms(unittest.TestCase):
    def test_words_and_phrases(self):
        cases = {
            "pastrami": ["pastrami"],
            "  cash   only ": ["cash", "only"],
            '"cash only" line': ["cash only", "line"],
            'say "worth  the wait" loudly': ["say", "worth the wait", "loudly"],
            "Wait wait WAIT": ["Wait"],
            "a an it": ["an", "it"],
            '"unclosed phrase': ["unclosed", "phrase"],
            '""': [],
            "": [],
            None: [],
            "100% _sure_": ["100%", "_sure_"],
        }
        for text, want in cases.items():
            with self.subTest(text=text):
                self.assertEqual(queries.find_terms(text), want)

    def test_no_more_than_the_limit(self):
        words = [f"w{i}" for i in range(20)]
        self.assertEqual(queries.find_terms(" ".join(words)), words[:queries.FIND_TERMS])


class MentionsSql(unittest.TestCase):
    """What mentions_page asks the database for, with the database faked."""

    def run_page(self, **kw):
        seen = []

        def fetch_all(conn, sql, params=None):
            seen.append((sql, list(params or [])))
            return []

        def fetch_value(conn, sql, params=None, default=None):
            seen.append((sql, list(params or [])))
            return 0 if "count(*)" in sql else False
        with mock.patch.object(queries.placepages, "ready", return_value=False):
            queries.mentions_page(None, "FoodNYC", "katzs delicatessen", MentionQuery(**kw), fetch_all, fetch_value)
        return [s for s in seen if "live_mentions" in s[0]]

    def test_each_term_narrows_the_count_and_the_page(self):
        for sql, params in self.run_page(q='pastrami "50% off" under_score'):
            self.assertEqual(sql.count("c.body ilike %s"), 3)
            # Bound, and the characters LIKE reads as wildcards escaped.
            self.assertEqual(params[2:5], ["%pastrami%", "%50\\% off%", "%under\\_score%"])

    def test_no_search_no_condition(self):
        for q in (None, "", " ", "a"):
            for sql, _ in self.run_page(q=q):
                self.assertNotIn("ilike", sql)


if __name__ == "__main__":
    unittest.main()
