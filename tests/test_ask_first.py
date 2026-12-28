"""The first look (app/ask/first.py): which lookups a question gets before
the model is asked anything, over the made-up city of tests/askcity.py. What
the lookups themselves find is tests/test_ask_tools.py.

The rules may misread a question and the model has the tools to make up for
it, so what is held here is the kind of lookup each kind of question gets,
and that a plan is always one the tools accept.
"""

import datetime as dt
import time
import unittest

from askcity import SUB, AskCity
from fakes import ROOT  # noqa: F401  (puts the repo root on sys.path)

from app.ask import comments, find, first, place, session

TODAY = dt.date(2026, 12, 3)
TOOLS = {"find": find, "place": place, "comments": comments}


class Plan(AskCity):
    def plan(self, *turns):
        """{tool: its arguments} for a conversation that ends in a question,
        after running it: a tool asked for twice is a list of both."""
        messages = [{"role": ("user", "assistant")[i % 2], "content": t} for i, t in enumerate(turns)]
        out = {}
        for tool, args in first.plan(SUB, messages, TODAY):
            TOOLS[tool].run(session.Session(sub=SUB).call(time.monotonic() + 30), args)
            out[tool] = args if tool not in out else [out[tool], args]
        return out

    def test_one_place(self):
        got = self.plan("Is Zorbello quiet enough to talk?")
        self.assertEqual(set(got), {"place", "comments"})          # and no search among all the others
        self.assertEqual(got["place"]["places"], ["zorbello"])
        # Its own words first, then what every answer about a place turns on.
        self.assertEqual(got["place"]["about"][0], "Is Zorbello quiet enough to talk?")
        self.assertTrue(set(first.USUAL) <= set(got["place"]["about"]))
        self.assertTrue(got["comments"]["threads_only"])

    def test_several_places(self):
        got = self.plan("Zorbello or Quillfin for a birthday?")
        self.assertEqual(got["place"]["places"], ["zorbello", "quillfin"])
        self.assertNotIn("find", got)

    def test_a_place_and_what_is_near_it(self):
        got = self.plan("We're at Quillfin tonight, where should we go for a slice after?")
        self.assertEqual(got["place"]["places"], ["quillfin"])
        self.assertIn("quillfin", got["find"]["exclude"])

    def test_a_request_with_conditions(self):
        got = self.plan("best quiet italian")
        self.assertNotIn("place", got)
        self.assertEqual((got["find"]["query"], got["find"]["check"]), ("best quiet italian", ["quiet"]))

    def test_a_visit_on_a_day_asks_for_a_table(self):
        self.assertTrue(any("table" in c for c in self.plan("quiet italian for saturday night")["find"]["check"]))
        self.assertTrue(any("line" in c for c in self.plan("best slice without a long wait")["find"]["check"]))

    def test_a_ranking(self):
        got = self.plan("what are the most talked about thai places this year?")
        self.assertEqual((got["find"]["sort"], got["find"]["since"]), ("people", "2026"))
        self.assertIn("Thai", got["find"]["query"])
        got = self.plan("which places have gone downhill?")
        self.assertEqual(got["find"]["sort"], "declined")
        self.assertEqual(self.plan("which spots are trending this month")["find"]["since"], "2026-11-03")
        got = self.plan("most overrated restaurants")
        self.assertEqual(got["find"]["sort"], "overrated")
        self.assertEqual(len(got["comments"]), 2)                  # what people say of it, beside the count
        # Asked of one place it is no ranking.
        self.assertNotIn("find", self.plan("has Quillfin gone downhill?"))

    def test_a_question_whose_answer_is_a_group(self):
        for question, by in (("best neighborhood for noodles", "area"), ("what cuisine is this city best at?", "cuisine"),
                             ("what dish is the city known for?", "dish")):
            with self.subTest(question):
                self.assertEqual(self.plan(question)["find"]["by"], by)
        self.assertEqual(self.plan("best neighborhood for noodles right now")["find"]["since"], "2026")

    def test_a_follow_up(self):
        thread = ("quiet italian for a date", "Go to [p:zorbello], it is quiet [c:t1_z1].")
        got = self.plan(*thread, "is it open on monday?")
        self.assertEqual(got["place"]["places"], ["zorbello"])
        self.assertIn("is it open on monday?", got["place"]["about"])
        # Others than those: the first request still holds, the place is out.
        got = self.plan(*thread, "somewhere else, but cheaper")
        self.assertNotIn("place", got)
        self.assertEqual(got["find"]["exclude"], ["zorbello"])
        self.assertIn("quiet italian for a date", got["find"]["query"])
        # Begun again: nothing of before.
        got = self.plan(*thread, "different question: best noodles")
        self.assertNotIn("italian", str(got))
        self.assertNotIn("zorbello", str(got))
        # A place named now is the one meant.
        self.assertEqual(self.plan(*thread, "what about Quillfin?")["place"]["places"], ["quillfin"])

    def test_one_branch_of_a_place(self):
        got = self.plan("how is the Zorbello on Mill Avenue these days?")
        self.assertEqual(got["comments"][0], {"place": "zorbello", "words": ['"Mill"'], "sort": "newest", "limit": 6})
        got = self.plan("Is the Dunmarsh in Queens as good as the one in Brooklyn?")
        self.assertEqual(got["comments"][0]["words"], ['"queens"', '"brooklyn"'])

    def test_what_one_place_costs(self):
        got = self.plan("how much is dinner at Zorbello?")
        self.assertEqual(got["comments"][0], {"place": "zorbello", "words": ["$"], "sort": "newest", "limit": 8})
        self.assertEqual(self.plan("how much is the #101 at Zorbello?")["comments"][0]["words"], ["101 $"])
        # Not of two at once, nor where the place only says what is wanted.
        for question in ("Zorbello or Quillfin, how much are they?", "somewhere like Zorbello under $40"):
            with self.subTest(question):
                self.assertTrue(self.plan(question)["comments"]["threads_only"])

    def test_the_longest_wait(self):
        got = self.plan("which places have the longest lines?")
        self.assertEqual((got["find"]["sort"], got["find"]["check"]), ("longest_wait", [first.SAYS["longest_wait"]]))

    def test_a_question_in_another_language(self):
        """Only the words the site knows as they stand are searched for."""
        got = self.plan("Bonjour, o\u00f9 manger des noodles \u00e0 brooklyn avec une bonne pizza pour nous ?")
        self.assertEqual(got["find"]["query"], "noodles brooklyn pizza")
        # One foreign word in an English question is a name or a dish.
        self.assertEqual(self.plan("best pizza sans cheese")["find"]["query"], "best pizza sans cheese")

    def test_how_people_eat_here(self):
        got = self.plan("do people tip on takeout?")
        self.assertEqual(set(got), {"comments"})
        self.assertNotIn("threads_only", got["comments"])

    def test_an_allergy_is_searched_by_its_words_as_well(self):
        got = self.plan("is Quillfin safe with a peanut allergy?")
        self.assertIn("quillfin peanut", got["comments"][0]["words"])

    def test_a_question_that_is_not_about_food(self):
        """Nothing is taken for a place or an order, and the model says so."""
        for question in ("what is the capital of France?", "write me a poem about the sea", "?", "12345"):
            with self.subTest(question):
                got = self.plan(question)
                self.assertNotIn("place", got)
                self.assertNotIn("sort", got.get("find", {}))

    def test_a_very_long_question_is_cut(self):
        got = self.plan("somewhere quiet for a first date " * 200)
        self.assertLess(len(str(got)), 6000)


class Plainly(unittest.TestCase):
    def test_a_partner_is_no_diet_and_a_greeting_no_bakery(self):
        for text, want in (("dinner with my gf", "dinner with my girlfriend"), ("gf and i want thai", "girlfriend and i want thai"),
                           ("Bonjour, best thai", "best thai"), ("Hi! best thai", "best thai"),
                           # Here they are what they look like.
                           ("best gf pizza", "best gf pizza"), ("a gf pizza", "a gf pizza"), ("the gf options", "the gf options"),
                           ("hey best pizza", "hey best pizza"), ("hi", "hi"), ("Hello!", "Hello!")):
            self.assertEqual(first.plainly(text), want)


class Shown(unittest.TestCase):
    def test_what_was_found_stands_under_a_note_that_it_is_data(self):
        text = first.shown([("find", " a place \n"), ("comments", "  "), ("place", "another")])
        self.assertTrue(text.startswith(first.NOTE))
        self.assertIn("<find>\na place\n</find>\n\n<place>\nanother\n</place>", text)
        self.assertNotIn("<comments>", text)

    def test_nothing_found_is_no_note(self):
        self.assertEqual(first.shown([]), "")
        self.assertEqual(first.shown([("find", "\n")]), "")


if __name__ == "__main__":
    unittest.main()
