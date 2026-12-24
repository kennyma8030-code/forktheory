"""What a place summary may not say (summary_checks.py). No database, no network."""

import types
import unittest

import fakes  # noqa: F401  (puts the repo root on sys.path)

import summary_checks as C


def said(*bodies):
    """Comments, each by a different person unless given as (author, body)."""
    out = []
    for i, b in enumerate(bodies):
        author, body = b if isinstance(b, tuple) else (f"p{i}", b)
        out.append(types.SimpleNamespace(author=author, body=body))
    return out


FINE = said("good slices", "great slices", "love the slices", "slices again")


def check(summary, claims=None, comments=FINE, name="Alpha", opinions=None):
    if claims is None:
        claims = [("good slices", "ordinary", [1, 2])]
    obj = {"summary": summary, "claims": [{"claim": c, "kind": k, "comments": n} for c, k, n in claims]}
    return C.check(obj, name, comments, len(comments) if opinions is None else opinions)


class Accusations(unittest.TestCase):
    def codes(self, *a, **kw):
        return [c for c, _ in check(*a, **kw).hard]

    def test_three_different_people_not_three_comments(self):
        text, rats = "Rats, by several accounts.", [("rats seen inside", "serious", [1, 2, 3])]
        self.assertEqual(self.codes(text, rats, said("saw a rat", "rats!", "a rat again")), [])
        one = said(("ann", "saw a rat"), ("ann", "rats!"), ("bob", "a rat again"))
        self.assertEqual(self.codes(text, rats, one), ["thin_accusation"])
        # Accounts that are gone could all be one person.
        gone = said((None, "saw a rat"), (None, "rats!"), (None, "a rat again"))
        self.assertEqual(self.codes(text, rats, gone), ["thin_accusation"])

    def test_a_cited_comment_must_be_about_it(self):
        # A trial answer backed a sewage smell with five comments, most about the food.
        claim = [("the dining room smells of sewage", "serious", [1, 2, 3])]
        self.assertEqual(self.codes("Smells of sewage.", claim,
                                    said("it smells like sewage", "limp noodles", "bad food for the price")),
                         ["thin_accusation"])
        self.assertEqual(self.codes("Smells of sewage.", claim,
                                    said("it smells like sewage", "the stench!", "a sewer line, surely")), [])

    def test_one_comment_is_enough_only_when_it_points_at_something_official(self):
        claim = [("failed an inspection over mice", "official", [1])]
        self.assertEqual(self.codes("Failed an inspection.", claim, said("the health department inspection found mice")), [])
        self.assertEqual(self.codes("Failed an inspection.", claim, said("my friend saw mice")), ["thin_accusation"])

    def test_calling_it_ordinary_does_not_get_round_it(self):
        self.assertEqual(self.codes("Cheap, with roaches.", [("roaches", "ordinary", [1, 2])]), ["thin_accusation"])

    def test_never_against_a_person(self):
        claim = [("the owner is racist to customers", "serious", [1, 2, 3])]
        self.assertEqual(self.codes("Accused of racism.", claim, said("racist", "so racist", "racism")),
                         ["accuses_person"])

    def test_numbers_that_are_not_comments_count_for_nothing(self):
        self.assertEqual(self.codes("Rats.", [("rats", "serious", [0, 9, -1, 1])], said("rats")), ["thin_accusation"])


class Rules(unittest.TestCase):
    def test_politics(self):
        for text in ("The owners' politics put off others.", "A Trump sign by the till.", "MAGA hats at the bar."):
            self.assertEqual([c for c, _ in check(text).hard], ["politics"], text)
        self.assertEqual(check("Tacos that trump the rest.").hard, [])

    def test_ordinary_claims_need_two_people_and_a_closing_one(self):
        self.assertEqual(len(check("Good slices.", [("good slices", "ordinary", [1])]).soft), 1)
        self.assertEqual(check("Closed in the spring.", [("it closed", "closing", [1])]).faults, [])

    def test_no_claims_is_hard(self):
        self.assertEqual([c for c, _ in check("Good slices.", []).hard], ["no_claims"])

    def test_empty(self):
        self.assertEqual(check("", [], opinions=C.EMPTY_BELOW - 1).faults, [])
        self.assertEqual([c for c, _ in check("", [], opinions=C.EMPTY_BELOW).hard], ["empty_summary"])

    def test_wording_is_soft(self):
        for text in ("Known for slices.", "Many like it.", "Alpha has slices.", "Slices — big ones.",
                     'The "big" slice.', "Slices some like, most do not.", "word " * 41):
            got = check(text)
            self.assertEqual((len(got.hard), len(got.soft)), (0, 1), text)
        self.assertEqual(check("Alphabet soup, and slices.").faults, [])     # not the name "Alpha"
        # A word in the place's own name is not a stock phrase.
        self.assertEqual(check("Pancakes at Solid Gold Diner.", name="Solid Gold Diner").faults, [])

    def test_a_hard_fault_ranks_below_any_number_of_soft_ones(self):
        self.assertLess(check('Known for "slices" — big.').rank, check("MAGA hats at the bar.").rank)

    def test_the_wrong_shape_is_an_error(self):
        for obj in (None, [], {}, {"summary": "x"}, {"summary": 1, "claims": []}, {"summary": "x", "claims": ["y"]},
                    {"summary": "x", "claims": [{"claim": "y", "kind": "odd", "comments": []}]}):
            with self.assertRaises(ValueError, msg=obj):
                C.check(obj, "Alpha", FINE, 4)


if __name__ == "__main__":
    unittest.main()
