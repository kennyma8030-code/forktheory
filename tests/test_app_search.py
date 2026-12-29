"""Search: reading a query, and what comes back for it.

The first half needs nothing but a hand-built vocabulary and the local
stand-in for Anthropic's API (tests/fake_anthropic.py). The second half
needs TEST_DATABASE_URL (tests/pgtest.py), and its last class needs pgvector
on that server as well.
"""

import gc
import io
import json
import os
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

import psycopg2
import psycopg2.extensions

from fakes import ROOT  # noqa: F401  (puts the repo root on sys.path)
import apptest
import fake_anthropic as fake
import pgtest
from apptest import AppCase

from app import geo, main, meaning, parse, queries, queryvec, reading, search, searchcodec, searchpack  # before numpy

import numpy as np

import embedding
import load_codes
import serving_search
import subreddits
from app.routers import search as search_routes
from app.search import Filter, Term, Vocabulary


def vocab():
    """A small city: two cuisines, two areas, a few words and three names."""
    cuisines = {"italian": Term("cuisine", "Italian", 2, frozenset({"lilia", "via carota"})),
                "pizza": Term("cuisine", "Pizza", 1, frozenset({"lucali"})),
                "steakhouse": Term("cuisine", "Steakhouse", 1, frozenset({"peter luger"}))}
    areas = {"brooklyn": Term("area", "Brooklyn", 3, frozenset({"lilia", "lucali", "peter luger"})),
             "west village": Term("area", "west village", 1, frozenset({"via carota"}))}
    tags = {t: Term("tag", t, 9) for t in ("romantic", "date night", "cash only", "west")}
    dishes = {t: Term("dish", t, 9) for t in ("bagels", "salt and pepper shrimp", "ramen")}
    names = {"lilia": "lilia", "via carota": "via carota", "lucali": "lucali",
             "peter luger": "peter luger", "peter lugers": "peter luger", "katzs": "katzs"}
    labels = {"lilia": "Lilia", "via carota": "Via Carota", "lucali": "Lucali",
              "peter luger": "Peter Luger Steak House", "katzs": "Katz's Delicatessen"}
    v = Vocabulary(sub=subreddits.HOME, version=1,
                   terms={"cuisine": cuisines, "area": areas, "tag": tags, "dish": dishes},
                   names=names, labels=labels, boroughs=["Brooklyn", "Manhattan"])
    places = [{"entity_key": k, "people": 50, "aliases": [], "official_name": None, "is_chain": False,
               "cuisine": next((t.label for t in cuisines.values() if k in t.keys), None),
               "boroughs": ["Brooklyn"] if k in areas["brooklyn"].keys else ["Manhattan"]} for k in labels]
    v.reader = reading.Lexicon(v, meaning.Meaning(v.sub, {"places": places, "areas": [
        {"entity_key": "via carota", "term": "west village", "n": 9}]}))
    return v


def few(case):
    """A cuisine with fewer places than reading.FEW becomes words, and every
    cuisine of these small cities has fewer. The real Katz's is pinned to a
    neighborhood by the files in app/data; the one of these tests is not."""
    for p in (mock.patch.multiple(reading, FEW=1, AREA_KNOWN=1, AREA_SAID=1),
              mock.patch.object(meaning.hoods, "lookup", return_value={}),
              mock.patch.object(meaning.geo, "pins", return_value={})):
        p.start()
        case.addCleanup(p.stop)


def answer(search_text="", include=(), exclude=(), no_data=(), hard=False):
    return {"search_text": search_text,
            "include": [{"type": t, "value": v} for t, v in include],
            "exclude": [{"type": t, "value": v} for t, v in exclude],
            "no_data": list(no_data), "hard": hard}


def says(obj):
    """A fake API that answers every request with `obj` as the JSON text."""
    return fake.FakeAnthropic(answer=lambda params: (200, fake.message(json.dumps(obj))))


def kinds(filters):
    return [(f.kind, f.label) for f in filters]


class Words(unittest.TestCase):
    def test_fold_meets_the_stored_form(self):
        self.assertEqual(search.fold("Katz’s  Café!"), "katzs cafe")
        self.assertEqual(search.name_key("The Cheese & Wine Restaurant"), "cheese wine")
        self.assertEqual(search.name_key("Joe and Pat's NYC"), "joe pats")

    def test_normalize_keeps_punctuation(self):
        self.assertEqual(search.normalize("  Not   Italian?? "), "not italian??")


class ReadQuery(unittest.TestCase):
    """What the reader's findings become (the reading itself is
    tests/test_app_reading.py)."""

    def setUp(self):
        few(self)

    def read(self, q):
        return search.read_query(q, vocab())[0]

    def test_filters_and_what_to_embed(self):
        p = self.read("romantic itallian in Brooklyn")
        self.assertEqual(kinds(p.include), [("cuisine", "Italian"), ("area", "Brooklyn")])
        # The whole query, the slip put right.
        self.assertEqual((p.search_text, p.embed_text), ("romantic", "romantic italian in Brooklyn"))

    def test_a_name_is_a_restaurant_filter(self):
        p = self.read("Peter Luger's")
        self.assertEqual(kinds(p.include), [("restaurant", "Peter Luger Steak House")])
        self.assertEqual((p.include[0].keys, p.drop), (frozenset({"peter luger"}), frozenset()))

    def test_the_place_a_query_is_like_is_left_out_and_said(self):
        p = self.read("like via carota but in brooklyn")
        self.assertEqual((p.similar, p.include[0].kind), ("via carota", "area"))
        self.assertIn("via carota", search._filters(p)[1])
        self.assertIn("Places like Via Carota", p.notes[0])

    def test_only_filler_is_the_whole_board(self):
        p = self.read("best restaurants in nyc")
        self.assertEqual((p.search_text, p.include, p.exclude), ("", [], []))


class Resolve(unittest.TestCase):
    def res(self, a, q="q"):
        return search.resolve(parse.clean(a), vocab(), q, "model")

    def test_exclusion_resolves_to_places(self):
        p = self.res(answer(exclude=[("cuisine", "Italian")], include=[("area", "Brooklyn")]))
        self.assertEqual(kinds(p.exclude), [("cuisine", "Italian")])
        self.assertEqual(p.exclude[0].keys, frozenset({"lilia", "via carota"}))
        self.assertEqual(kinds(p.include), [("area", "Brooklyn")])

    def test_a_wanted_thing_nobody_knows_joins_the_text(self):
        p = self.res(answer("late night", include=[("cuisine", "Omakase")]))
        self.assertEqual((p.search_text, p.include), ("late night Omakase", []))

    def test_an_unwanted_thing_nobody_knows_is_reported(self):
        p = self.res(answer("steak", exclude=[("restaurant", "Nowhere Grill")]))
        self.assertEqual((p.exclude, p.ignored), ([], ["Nowhere Grill"]))

    def test_the_wrong_type_still_resolves(self):
        p = self.res(answer(include=[("cuisine", "West Village")],
                            exclude=[("area", "Lucali")]))
        self.assertEqual(kinds(p.include), [("area", "west village")])
        self.assertEqual(kinds(p.exclude), [("restaurant", "Lucali")])

    def test_a_typo_resolves_and_a_guess_does_not(self):
        self.assertEqual(kinds(self.res(answer(include=[("restaurant", "Peter Lugar")])).include),
                         [("restaurant", "Peter Luger Steak House")])
        self.assertEqual(kinds(self.res(answer(include=[("cuisine", "Itallian")])).include),
                         [("cuisine", "Italian")])
        self.assertEqual(self.res(answer(exclude=[("restaurant", "Peter Piper")])).exclude, [])

    def test_an_empty_reading_falls_back_to_the_words(self):
        self.assertEqual(self.res(answer(), q="hmm what").search_text, "hmm what")

    def test_clean_drops_what_the_schema_does_not_allow(self):
        c = parse.clean({"search_text": "  a\n b ", "include": [{"type": "dish", "value": "x"},
                                                              {"type": "area", "value": " "}, "junk"],
                         "exclude": None, "no_data": ["hours", "weather"], "hard": "yes",
                         "extra": 1})
        self.assertEqual(c, {"search_text": "a b", "include": [], "exclude": [],
                             "no_data": ["hours"], "hard": False})
        with self.assertRaises(parse.ParseFailed):
            parse.clean([])


class Understand(unittest.TestCase):
    """The model path, against the fake API and with no database: the parse
    cache's table reads as absent."""

    def setUp(self):
        few(self)
        search.forget()
        down = mock.patch.object(search, "connection", side_effect=psycopg2.OperationalError("no db"))
        down.start()
        self.addCleanup(down.stop)
        self.addCleanup(search.forget)

    def ask(self, api, q, mode="full", caller="1.2.3.4"):
        with mock.patch.dict(os.environ, {parse.KEY_VAR: "sk-test"}), \
                mock.patch.object(parse, "BASE_URL", api.base_url):
            return search.understand(subreddits.HOME, q, mode, vocab(), caller)

    def test_fast_never_calls_and_answers_with_what_code_read(self):
        with says(answer()) as api:
            p = self.ask(api, "blorptown not italian", mode="fast")
            self.assertEqual(api.requests, [])
        self.assertEqual((p.source, p.needs_model, p.include, kinds(p.exclude)),
                         ("unparsed", True, [], [("cuisine", "Italian")]))

    def test_fast_without_a_model_to_ask_asks_for_no_second_pass(self):
        # No key: mode=full could read no more than this, so the browser is
        # not sent back for it.
        with mock.patch.dict(os.environ, {parse.KEY_VAR: ""}):
            p = search.understand(subreddits.HOME, "blorptown not italian", "fast", vocab(), "x")
        self.assertEqual((p.source, p.needs_model, kinds(p.exclude)),
                         ("vocabulary", False, [("cuisine", "Italian")]))

    def test_fast_answers_from_a_reading_already_kept(self):
        with says(answer("romantic", exclude=[("cuisine", "Italian")])) as api:
            self.ask(api, "blorptown romantic but not italian")
            p = self.ask(api, "Blorptown romantic but not Italian", mode="fast")
            self.assertEqual(len(api.requests), 1)
        self.assertEqual((p.source, p.needs_model, kinds(p.exclude)),
                         ("cache", False, [("cuisine", "Italian")]))

    def test_a_query_the_vocabulary_explains_never_calls(self):
        with says(answer()) as api:
            p = self.ask(api, "romantic italian in brooklyn")
            self.assertEqual(api.requests, [])
        self.assertEqual((p.source, p.needs_model), ("vocabulary", False))

    def test_the_model_reads_what_is_left_and_the_answer_is_kept(self):
        with says(answer("romantic", exclude=[("cuisine", "Italian")])) as api:
            p = self.ask(api, "Blorptown romantic but NOT italian")
            again = self.ask(api, "blorptown romantic  but not Italian")
            self.assertEqual(len(api.requests), 1)
            sent = api.requests[0]
        self.assertEqual((p.source, again.source), ("model", "cache"))
        self.assertEqual((p.search_text, kinds(p.exclude)), ("romantic", [("cuisine", "Italian")]))
        self.assertEqual(again.as_json(), p.as_json())
        # The request: the query as data in its tag, the labels in the
        # instructions, a strict schema, and nothing that slows it down.
        self.assertEqual(sent["messages"], [{"role": "user",
                                             "content": "<query>blorptown romantic but not italian</query>"}])
        self.assertIn("Cuisine labels: Italian, Pizza, Steakhouse", sent["system"][0]["text"])
        self.assertIn("Boroughs: Brooklyn, Manhattan", sent["system"][0]["text"])
        self.assertNotIn("romantic", sent["system"][0]["text"].split("Cuisine labels:")[1])
        self.assertEqual(sent["output_config"]["format"]["schema"], parse.SCHEMA)
        self.assertEqual(sent["model"], parse.MODEL)
        self.assertNotIn("thinking", sent)

    def test_a_failed_call_falls_back_and_is_not_kept(self):
        with fake.FakeAnthropic(answer=lambda p: fake.error(529, "overloaded_error")) as api:
            p = self.ask(api, "blorptown not italian")
            self.assertEqual(len(api.requests), 1)       # one attempt, no retry
            self.ask(api, "blorptown not italian")
            self.assertEqual(len(api.requests), 2)
        self.assertEqual(p.source, "fallback")

    def test_a_refusal_or_a_cut_answer_falls_back(self):
        for stop in ("refusal", "max_tokens"):
            search.forget()
            with fake.FakeAnthropic(answer=lambda p: (200, fake.message("{", stop=stop))) as api:
                self.assertEqual(self.ask(api, "blorptown not italian").source, "fallback", stop)

    def test_model_calls_are_capped_per_caller(self):
        with says(answer("x")) as api, mock.patch.object(search, "MODEL_CALLS", search.Window([(2, 60)])):
            sources = [self.ask(api, f"{w} italian").source for w in ("blorptown", "grivvelish", "snorptag")]
            other = self.ask(api, "quaxomund italian", caller="5.6.7.8").source
        self.assertEqual((sources, other), (["model", "model", "fallback"], "model"))

    def test_the_prompt_hash_moves_with_the_labels(self):
        a = parse.prompt_hash(parse.system_prompt(subreddits.HOME, ["Thai", "Italian"], ["Queens"]))
        b = parse.prompt_hash(parse.system_prompt(subreddits.HOME, ["Italian", "Thai"], ["Queens"]))
        c = parse.prompt_hash(parse.system_prompt(subreddits.HOME, ["Italian"], ["Queens"]))
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)


class Building(unittest.TestCase):
    """The vocabulary's first build, with the scans faked: one computation
    per city, shared by everyone waiting, and no city waiting on another."""

    def setUp(self):
        search.forget()
        self.addCleanup(search.forget)
        self.go = threading.Event()
        self.calls = []

    def load(self, sub):
        self.calls.append(sub)
        if sub == "slow":
            self.go.wait(5)
        if sub == "broken":
            self.go.wait(5)
            raise psycopg2.OperationalError("no db")
        return Vocabulary(sub=sub, version=1, terms={}, names={}, labels={}, boroughs=[])

    def together(self, sub, n=4):
        """n requests for one city at once, released together: what each got."""
        got = []

        def ask():
            try:
                got.append(search.vocabulary(sub))
            except Exception as e:
                got.append(e)
        threads = [threading.Thread(target=ask) for _ in range(n)]
        for t in threads:
            t.start()
        deadline = time.monotonic() + 5
        while self.calls.count(sub) < 1 and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(0.05)                    # the others have joined the wait
        return threads, got

    def test_requests_for_one_city_share_one_build(self):
        with mock.patch.object(search, "_load", side_effect=self.load):
            threads, got = self.together("slow")
            self.go.set()
            for t in threads:
                t.join(5)
        self.assertEqual(self.calls, ["slow"])
        self.assertEqual(len(got), 4)
        self.assertTrue(all(v is got[0] for v in got))

    def test_a_failed_build_reaches_every_waiter_and_is_not_rerun_for_them(self):
        with mock.patch.object(search, "_load", side_effect=self.load):
            threads, got = self.together("broken")
            self.go.set()
            for t in threads:
                t.join(5)
            self.assertEqual(self.calls, ["broken"])
            self.assertEqual([type(e) for e in got], [psycopg2.OperationalError] * 4)
            # Not remembered either: the next request builds again.
            self.assertRaises(psycopg2.OperationalError, search.vocabulary, "broken")
        self.assertEqual(self.calls, ["broken", "broken"])

    def test_one_citys_build_does_not_hold_up_another(self):
        with mock.patch.object(search, "_load", side_effect=self.load):
            threads, _ = self.together("slow", n=1)
            started = time.monotonic()
            self.assertEqual(search.vocabulary("quick").sub, "quick")
            self.assertLess(time.monotonic() - started, 1)
            self.go.set()
            threads[0].join(5)

    def test_a_waiter_gives_up_after_a_bounded_wait(self):
        with mock.patch.object(search, "_load", side_effect=self.load), \
                mock.patch.object(search._VOCAB, "wait", 0.05):
            threads, _ = self.together("slow", n=1)
            self.assertRaises(psycopg2.errors.QueryCanceled, search.vocabulary, "slow")
            self.go.set()
            threads[0].join(5)

    def test_a_stale_copy_is_served_while_one_thread_replaces_it(self):
        with mock.patch.object(search, "_load", side_effect=self.load), \
                mock.patch.object(search, "_rebuild", side_effect=self.load) as rebuild, \
                mock.patch.object(search, "connection"), \
                mock.patch.object(queries, "facets_version", return_value=2):
            old = search.vocabulary("quick")
            old.checked -= search.VOCAB_CHECK + 1
            self.assertIs(search.vocabulary("quick"), old)       # no wait
            deadline = time.monotonic() + 5
            while search._VOCAB.peek("quick") is old and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertIsNot(search._VOCAB.peek("quick"), old)
            rebuild.assert_called_once_with("quick")


class TextWords(unittest.TestCase):
    def test_the_words_looked_for_as_typed(self):
        self.assertEqual(search.text_words("Best jalapeño  tacos, tacos!"), ["jalapeño", "tacos"])
        self.assertEqual(search.text_words("the best"), [])

    def test_only_what_has_a_letter_or_a_digit_is_a_word(self):
        # Punctuation standing alone, or a single letter, is in no comment's
        # dishes: asked for, it matched nothing.
        self.assertEqual(search.text_words("mac & cheese"), ["mac", "cheese"])
        self.assertEqual(search.text_words("mac 'n' cheese"), ["mac", "cheese"])
        self.assertEqual(search.text_words("pizza - cheap"), ["pizza", "cheap"])
        self.assertEqual(search.text_words("“pizza”, (cheap)... $$ 24/7?"), ["pizza", "cheap", "24"])
        self.assertEqual(search.text_words("katz's pan-fried soup_dumplings"),
                         ["katz's", "pan-fried", "soup", "dumplings"])
        self.assertEqual(search.text_words("& - !!"), [])

    def test_the_words_of_a_question_are_not_looked_for(self):
        self.assertEqual(search.text_words("Where should I take my parents for dinner?"),
                         ["take", "parents", "dinner"])
        self.assertEqual(search.text_words("what's cheap near me"), ["cheap"])
        # A word that turns the phrase round stays, so the match stays strict.
        self.assertEqual(search.text_words("not crowded"), ["not", "crowded"])

    def test_a_long_query_is_a_bounded_scan(self):
        words = search.text_words(" ".join(f"word{i}" for i in range(40)))
        self.assertEqual(len(words), search.TEXT_WORDS_MAX)


class FakeConn:
    """Stands in for a pooled connection; the queries are faked beside it."""
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def hit(key, people, comments, ids, total, need):
    return {"entity_key": key, "people": people, "comments": comments, "mention_ids": ids,
            "total": total, "need": need}


class Degrading(unittest.TestCase):
    """What a search does before its city's arrays are here, with the database
    faked: which statements are sent and what the answer says. The statements
    themselves run in the classes below."""

    def setUp(self):
        search.forget()
        self.addCleanup(search.forget)
        self.q = mock.Mock()
        self.q.search_board.return_value = ([{"entity_key": "katzs", "people": 4}], 1)
        self.q.board_evidence.return_value = []
        self.q.search_evidence.return_value = []
        self.q.search_places.return_value = []
        self.q.top_neighborhoods.return_value = []
        self.q.summaries_for.return_value = {"katzs": "Regulars love the pastrami."}
        self.q.text_matches.return_value = [hit("cellos", 2, 70, [5, 6], 1, 2)]
        for name, value in (("queries", self.q), ("connection", FakeConn)):
            p = mock.patch.object(search, name, value)
            p.start()
            self.addCleanup(p.stop)

    def find(self, text="cash only", **parsed):
        return search.retrieve(subreddits.HOME, search.Parsed(search_text=text, **parsed), 20)

    def test_a_text_match_that_timed_out_is_the_board_and_not_an_error(self):
        self.q.text_matches.side_effect = psycopg2.errors.QueryCanceled("statement timeout")
        with self.assertLogs("uvicorn.error", "WARNING"):
            out = self.find()
        self.assertEqual((out["semantic"], out["ranked_by"]), ("unavailable", "people"))
        self.assertEqual([i["entity_key"] for i in out["items"]], ["katzs"])
        self.assertIn("took too long", out["notes"][0])
        self.assertIn("most talked-about", out["notes"][0])
        self.assertNotIn("why", out)
        self.assertNotIn("slow", out)

    def test_a_busy_pool_is_not_swallowed(self):
        from app.db import PoolTimeout
        self.q.text_matches.side_effect = PoolTimeout("busy")
        with self.assertRaises(PoolTimeout):
            self.find()

    def test_the_note_says_which_words_were_matched(self):
        out = self.find("cash only")
        self.assertEqual(out["matched"], {"words": ["cash", "only"], "need": 2})
        self.assertEqual(out["notes"], [
            "Matching by meaning is not available right now, so these are the places whose "
            "comments use the words “cash” and “only”."])
        # Loose unless a word turns the phrase round.
        self.assertIs(self.q.text_matches.call_args.args[3], True)

        self.q.text_matches.return_value = [hit("cellos", 2, 2, [5, 6], 1, 1)]
        out = self.find("where should we take my parents for dinner")
        self.assertEqual(out["matched"], {"words": ["take", "parents", "dinner"], "need": 1})
        self.assertTrue(out["notes"][0].endswith(
            "and no comment uses all of the words “take”, “parents” and “dinner”, so these "
            "are the places whose comments use any of them."), out["notes"])

        self.q.text_matches.return_value = [hit("cellos", 2, 2, [5, 6], 1, 2)]
        out = self.find("cheap parents dinner")
        self.assertIn("use at least 2 of them.", out["notes"][0])

        out = self.find("tacos")
        self.assertIn("use the word “tacos”.", out["notes"][0])

        self.find("not crowded")
        self.assertIs(self.q.text_matches.call_args.args[3], False)

        self.q.text_matches.return_value = []
        out = self.find("zzz qqq")
        self.assertEqual((out["semantic"], out["items"], out["notes"][-1]),
                         ("text", [], "No comments use those words."))

    def test_a_text_match_names_a_bounded_number_of_its_comments(self):
        out = self.find()
        self.assertEqual(self.q.text_matches.call_args.args[-2], search.TEXT_IDS)
        cellos = out["items"][0]
        # The count is all seventy; two are named and the rest are paged.
        self.assertEqual((cellos["people"], cellos["comment_count"], cellos["mention_ids"]),
                         (2, 70, [5, 6]))

    def test_the_board_shows_a_places_line_and_a_match_its_comments(self):
        # The comments say why it is here; with the board's own count its line does.
        self.assertIsNone(self.find()["items"][0]["brief"])
        out = self.find("")
        self.assertEqual(out["items"][0]["brief"], "Regulars love the pastrami.")
        self.assertEqual((out["semantic"], out["items"][0]["comment_count"],
                          out["items"][0]["mention_ids"]), ("none", None, None))

    def test_the_rest_of_a_text_match_is_read_a_page_at_a_time(self):
        self.q.text_match_ids.return_value = [{"mention_id": 9}, {"mention_id": 7}, {"mention_id": 8}]
        self.q.search_evidence.return_value = [{"mention_id": 7}, {"mention_id": 9}]
        rows = search.matched_comments(subreddits.HOME, "cellos", ["Cash", "&", "only", "the"], 9, 50, 50)
        # In the match's order, without the comment gone since.
        self.assertEqual(rows, [{"mention_id": 9}, {"mention_id": 7}])
        args = self.q.text_match_ids.call_args.args
        # Only what a search could have asked: its words, and no more of
        # them than there are.
        self.assertEqual(args[1:7], (subreddits.HOME, "cellos", ["cash", "only"], 2, 50, 50))
        self.q.text_match_ids.reset_mock()
        self.assertEqual(search.matched_comments(subreddits.HOME, "cellos", ["&", "the"], 1, 0, 50), [])
        self.q.text_match_ids.assert_not_called()

    def test_a_waiter_outlasts_the_slowest_retrieval(self):
        self.assertGreater(search.RETRIEVED_WAIT, search.POOL_TIMEOUT + search.STATEMENT_TIMEOUT_MS / 1000)


class Statements(unittest.TestCase):
    """The text match's SQL, as far as it can be read without a database:
    every word is a parameter, and the place a page is for is one too."""

    def sent(self, call, *args):
        seen = {}

        def fetch_all(conn, sql, params):
            seen.update(sql=sql, params=params)
            return []
        call(None, subreddits.HOME, *args, fetch_all)
        # Every placeholder has its parameter, and nothing typed is in the text.
        seen["sql"] % {k: "?" for k in seen["params"]}
        return seen["sql"], seen["params"]

    def test_text_matches(self):
        sql, params = self.sent(queries.text_matches, ["50%", "o'brien"], True, (("a",),), ("b",),
                                False, 20, 50)
        self.assertEqual((params["w0"], params["w1"]), ("%50\\%%", "%o'brien%"))
        self.assertNotIn("o'brien", sql)
        self.assertEqual((params["floor"], params["ids"], params["limit"]), (1, 50, 20))
        self.assertIn("rn <= %(ids)s", sql)
        _, params = self.sent(queries.text_matches, ["a", "b", "c"], False, (), (), False, 20, 50)
        self.assertEqual(params["floor"], 3)

    def test_text_match_ids(self):
        sql, params = self.sent(queries.text_match_ids, "cellos", ["cash", "only"], 2, 50, 25)
        self.assertEqual((params["key"], params["floor"], params["offset"], params["limit"]),
                         ("cellos", 2, 50, 25))
        self.assertIn("w.entity_key = %(key)s", sql)


class KeptParses(unittest.TestCase):
    """mode=fast must cost no connection for a query it has just learned has
    no kept parse, and must never fail for want of the cache."""

    def setUp(self):
        search.forget()
        self.addCleanup(search.forget)
        self.get = mock.Mock(return_value=None)
        for name, value in (("connection", FakeConn),
                            ("queries", mock.Mock(search_parse_get=self.get))):
            p = mock.patch.object(search, name, value)
            p.start()
            self.addCleanup(p.stop)

    def fast(self, q, v):
        with mock.patch.dict(os.environ, {parse.KEY_VAR: "sk-test"}):
            return search.understand(subreddits.HOME, q, "fast", v, "1.2.3.4")

    def test_a_miss_is_remembered_and_the_prompt_is_built_once(self):
        v = vocab()
        with mock.patch.object(parse, "system_prompt", wraps=parse.system_prompt) as built:
            for _ in range(3):
                p = self.fast("blorptown not italian", v)
            self.fast("blorptown not pizza", v)
            self.assertEqual(built.call_count, 1)
        self.assertEqual((p.source, p.needs_model), ("unparsed", True))
        self.assertEqual(self.get.call_count, 2)        # once a query, not once a request
        # Not for good: the other worker may keep one.
        later = time.monotonic() + search.MISS_TTL + 1
        with mock.patch.object(search.time, "monotonic", return_value=later):
            self.fast("blorptown not italian", v)
        self.assertEqual(self.get.call_count, 3)

    def test_the_full_pass_always_looks(self):
        v = vocab()
        self.fast("blorptown not italian", v)
        key = (subreddits.HOME, "blorptown not italian", parse.MODEL, v.prompt()[1])
        self.assertIsNone(search._kept(key))
        self.assertEqual(self.get.call_count, 2)

    def test_a_parse_kept_meanwhile_ends_the_miss(self):
        v = vocab()
        self.fast("blorptown not italian", v)
        key = (subreddits.HOME, "blorptown not italian", parse.MODEL, v.prompt()[1])
        search._remember(key, answer(exclude=[("cuisine", "Italian")]))
        p = self.fast("blorptown not italian", v)
        self.assertEqual((p.source, p.needs_model), ("cache", False))

    def test_a_busy_pool_is_a_miss_and_not_a_failure(self):
        from app.db import PoolTimeout
        v = vocab()
        with mock.patch.object(search, "connection", side_effect=PoolTimeout("busy")) as taken:
            p = self.fast("blorptown not italian", v)
            self.fast("blorptown not italian", v)
            self.assertEqual(taken.call_count, 1)
        self.assertEqual((p.source, p.needs_model), ("unparsed", True))


# --- with a database ---------------------------------------------------------

_base_seed = apptest.seed


def seed(conn):
    """apptest's comments, plus what search reads: official cuisines and
    boroughs, a cuisine known only from tags, a neighbourhood, and a knock."""
    _base_seed(conn)
    with conn.cursor() as cur:
        cur.execute("""insert into restaurants (name, name_key, cuisine, boroughs) values
                         ('CELLOS', 'cellos', 'Pizza', '{Brooklyn}'),
                         ('ABC KITCHEN', 'abc', 'Italian', '{Manhattan}')""")
        # katzs has no official record: commenters call it pizza, twice.
        for c in ("t1_c7", "t1_c8"):
            cur.execute("""insert into mentions (comment_id, restaurant_raw, entity_key, descriptors,
                                                 neighborhood_hint, model_version, prompt_hash)
                           values (%s, 'Katz''s', 'katzs', '["Pizza"]', 'Lower East Side', 'm', 'p')""",
                        (c,))
        # A ninth comment, by u1 again, warning people off abc.
        cur.execute("""insert into comments (id, thread_id, parent_id, author, body, permalink,
                                             created_utc, score, score_settled)
                       values ('t1_c9', 't3_a', 't3_a', 'u1', 'skip abc', %s, now(), 99, true)""",
                    (f"/r/{subreddits.HOME}/comments/a/9/",))
        cur.execute("""insert into mentions (comment_id, restaurant_raw, entity_key, is_negated,
                                             model_version, prompt_hash)
                       values ('t1_c9', 'abc', 'abc', true, 'm', 'p')""")
    conn.commit()


class SearchCase(AppCase):
    @classmethod
    def setUpClass(cls):
        with mock.patch.object(apptest, "seed", seed):
            super().setUpClass()

    def setUp(self):
        few(self)
        search.forget()
        for name, value in (("TERM_MIN", 1), ("AREA_MIN", 1)):
            p = mock.patch.object(search, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(search.forget)

    def get(self, q, **params):
        r = self.client.get("/api/search/query", params={"q": q, **params})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def keys(self, body):
        return [i["entity_key"] for i in body["items"]]


class Endpoint(SearchCase):
    """Before a city's arrays are here: the live tables answer."""
    NOTE, FOUND_BY = "not available right now", "_from_tables"

    def fresh(self):
        """Search again as after a refresh."""
        search.forget()

    def test_a_scan_past_its_time_still_leaves_a_search(self):
        """On a database that has not been read for a while the scans of the
        mentions time out: names and official cuisines work at once, and the
        whole vocabulary comes from the thread behind it."""
        search.forget()
        self.addCleanup(search.forget)
        real, late = queries.vocab_areas, threading.Event()

        def areas(*args):
            if not late.is_set():
                raise psycopg2.errors.QueryCanceled("statement timeout")
            return real(*args)
        held = threading.Event()

        def rebuild(sub, of=search._rebuild):
            held.wait(5)
            late.set()
            return of(sub)
        with mock.patch.object(queries, "vocab_areas", side_effect=areas), \
                mock.patch.object(search, "_rebuild", side_effect=rebuild):
            first = search.vocabulary("FoodNYC")
            self.assertTrue(first.partial)
            self.assertTrue(first.names)
            self.assertEqual({t.label: t.n for t in first.terms["cuisine"].values()}, {"Pizza": 1, "Italian": 1})
            self.assertEqual((first.terms["dish"], first.terms["tag"]), ({}, {}))
            self.assertEqual(self.client.get("/api/search/vocabulary").headers["cache-control"], "no-store")
            held.set()
            deadline = time.monotonic() + 5
            while search._VOCAB.peek("FoodNYC") is first and time.monotonic() < deadline:
                time.sleep(0.01)
        whole = search.vocabulary("FoodNYC")
        self.assertFalse(whole.partial)
        self.assertEqual(whole.terms["cuisine"]["pizza"].n, 2)

    def test_the_longer_limit_does_not_stay_on_the_connection(self):
        with search.connection() as conn:
            before = search.fetch_value(conn, "show statement_timeout")
        search._rebuild("FoodNYC")
        with search.connection() as conn:
            self.assertEqual(search.fetch_value(conn, "show statement_timeout"), before)

    def test_vocabulary(self):
        r = self.client.get("/api/search/vocabulary")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.headers["cache-control"], "public, max-age=300")
        v = r.json()
        # Pizza: cellos by the city's label, katzs by the commenters' tags.
        self.assertEqual(dict(map(tuple, v["cuisines"])), {"Pizza": 2, "Italian": 1})
        self.assertEqual(dict(map(tuple, v["areas"])),
                         {"Brooklyn": 1, "Manhattan": 1, "lower east side": 1})
        self.assertIn(["cash only", 3], v["tags"])
        self.assertIn("slice", [t for t, _ in v["dishes"] + v["tags"]])
        # A tag that is a cuisine is the cuisine, not a second row.
        self.assertNotIn("pizza", [t for t, _ in v["tags"]])

    def test_a_filter_alone_ranks_by_people_and_shows_its_comments(self):
        body = self.get("best pizza")
        self.assertEqual((body["source"], body["semantic"], body["ranked_by"], body["needs_model"]),
                         ("vocabulary", "none", "people", False))
        self.assertEqual(body["parse"]["include"], [{"type": "cuisine", "value": "Pizza"}])
        self.assertEqual(self.keys(body), ["katzs", "cellos"])
        self.assertEqual([i["people"] for i in body["items"]], [4, 3])
        self.assertEqual(body["total"], 2)
        cellos = body["items"][1]
        self.assertEqual((cellos["name"], cellos["cuisine"], cellos["borough"]),
                         ("Cellos", "Pizza", "Brooklyn"))
        self.assertEqual(body["items"][0]["neighborhood"], "Lower East Side")
        self.assertEqual(len(cellos["comments"]), 3)
        # Click-through, and never a link to a deleted comment.
        links = {c["comment_id"]: c["permalink"] for c in cellos["comments"]}
        self.assertIsNone(links["t1_c2"])
        self.assertTrue(links["t1_c1"].endswith("/a/1/"))

    def test_a_result_is_pinned_where_the_ledger_pins_it(self):
        where = {subreddits.HOME: {"katzs": [[40.7223, -73.9874, "205 E HOUSTON ST", "Manhattan"],
                                             [40.7, -73.9, "", ""]]}}
        with mock.patch.object(geo, "_LOCATIONS", where):
            katzs, cellos = self.get("best pizza")["items"]
        # The first location, as the ledger's rows have it; none is no pin.
        self.assertEqual(katzs["location"], {"lat": 40.7223, "lng": -73.9874,
                                             "address": "205 E HOUSTON ST", "borough": "Manhattan"})
        self.assertIsNone(cellos["location"])

    def test_kinds_combine_and_a_knock_is_never_evidence(self):
        body = self.get("italian in manhattan")
        self.assertEqual(self.keys(body), ["abc"])
        self.assertEqual([c["comment_id"] for c in body["items"][0]["comments"]], ["t1_c4"])
        # Katz's has no official borough, but commenters put it on the Lower
        # East Side, which is in Manhattan.
        self.assertEqual(self.keys(self.get("pizza in manhattan")), ["katzs"])
        self.assertEqual(self.get("italian in brooklyn")["items"], [])

    def test_a_name_is_that_place(self):
        body = self.get("Katz's")
        self.assertEqual(body["parse"]["include"], [{"type": "restaurant", "value": "Katzs"}])
        self.assertEqual(self.keys(body), ["katzs"])

    def test_fast_then_full_with_the_model(self):
        with says(answer(exclude=[("cuisine", "Pizza")])) as api, \
                mock.patch.dict(os.environ, {parse.KEY_VAR: "sk-test"}), \
                mock.patch.object(parse, "BASE_URL", api.base_url):
            fast = self.get("blorptown not pizza", mode="fast")
            full = self.get("blorptown not pizza")
            again = self.get("Blorptown NOT  pizza")
            self.assertEqual(len(api.requests), 1)
        self.assertEqual((fast["source"], fast["needs_model"], fast["parse"]["exclude"]),
                         ("unparsed", True, [{"type": "cuisine", "value": "Pizza"}]))
        self.assertEqual((full["source"], again["source"]), ("model", "cache"))
        self.assertEqual(full["parse"]["exclude"], [{"type": "cuisine", "value": "Pizza"}])
        self.assertEqual(self.keys(full), ["abc"])
        # Kept for good, as the model said it; and every search is logged
        # once: the provisional fast answer is not a search of its own.
        self.assertEqual(self.q("select query, model, parse->'exclude' from search_parses"),
                         [("blorptown not pizza", parse.MODEL, [{"type": "cuisine", "value": "Pizza"}])])
        search._lines.join()
        self.assertEqual(self.q("select query, mode, source, results from search_log "
                                "where query = 'blorptown not pizza' order by id"),
                         [("blorptown not pizza", "full", "model", 1), ("blorptown not pizza", "full", "cache", 1)])
        # A new process finds it in the table.
        search.forget()
        with mock.patch.dict(os.environ, {parse.KEY_VAR: "sk-test"}):
            self.assertEqual(self.get("blorptown not pizza")["source"], "cache")

    def test_notes_say_what_the_site_cannot_know(self):
        with says(answer("open late", no_data=["hours"], hard=True,
                         exclude=[("restaurant", "Nowhere Grill")])) as api, \
                mock.patch.dict(os.environ, {parse.KEY_VAR: "sk-test"}), \
                mock.patch.object(parse, "BASE_URL", api.base_url):
            body = self.get("open late tonight but not blorptown grill")
        notes = " ".join(body["notes"])
        self.assertIn("Opening hours are not known", notes)
        self.assertIn("Nowhere Grill", notes)
        self.assertIn("more of a question", notes)
        self.assertIn(self.NOTE, notes)
        self.assertEqual(body["parse"]["ignored"], ["Nowhere Grill"])

    def as_text(self, text):
        """The reading of a query that is all words: "slice" is a pizza place
        to the reader, and here a word every comment's thread has."""
        return mock.patch.object(search, "read_query", return_value=(search.Parsed(search_text=text), []))

    def test_text_without_vectors_is_matched_as_words_and_says_so(self):
        body = self.get("cash only")
        self.assertEqual((body["parse"]["search_text"], body["semantic"], body["ranked_by"]),
                         ("cash only", "text", "matching_people"))
        # One person each wrote "cash only" of these three; nobody of a fourth.
        self.assertEqual(self.keys(body), ["abc", "cellos", "katzs"])
        self.assertEqual([i["people"] for i in body["items"]], [1, 1, 1])
        self.assertEqual(body["total"], 3)
        self.assertEqual([c["comment_id"] for c in body["items"][2]["comments"]], ["t1_c5"])
        self.assertIn(self.NOTE, " ".join(body["notes"]))

    def test_a_question_matches_the_words_some_comment_uses(self):
        # Nobody wrote "cash", "only" and "parents" of one place, so the
        # comments that use the most of them together count, and the note
        # says so. Asked for strictly, this was an empty list.
        body = self.get("where should I take my parents, cash only?")
        self.assertEqual(body["matched"], {"words": ["take", "parents", "cash", "only"], "need": 2})
        self.assertEqual(self.keys(body), ["abc", "cellos", "katzs"])
        self.assertEqual([i["people"] for i in body["items"]], [1, 1, 1])
        self.assertIn("at least 2 of them", " ".join(body["notes"]))
        # A word that turns the phrase round keeps the match strict.
        with self.as_text("not zzz slice"):
            body = self.get("not zzz slice")
        self.assertEqual((body["semantic"], body["items"]), ("text", []))

    def test_punctuation_is_not_a_word_to_match(self):
        self.assertEqual(self.keys(self.get("cash & only")), ["abc", "cellos", "katzs"])

    def test_a_long_text_match_is_named_in_part_and_read_in_pages(self):
        with self.as_text("slice"), mock.patch.object(search, "TEXT_IDS", 2):
            body = self.get("slice")
        katzs = body["items"][0]
        self.assertEqual((katzs["entity_key"], katzs["people"], katzs["comment_count"],
                          len(katzs["mention_ids"])), ("katzs", 4, 4, 2))
        self.assertEqual(body["matched"], {"words": ["slice"], "need": 1})
        with self.as_text("slice"):
            whole = self.get("slice", limit=19)["items"][0]["mention_ids"]
        self.assertEqual(whole[:2], katzs["mention_ids"])
        page = {"key": "katzs", "words": ["slice"], "need": 1}
        r = self.client.get("/api/search/matched", params={**page, "offset": 2, "limit": 1})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([c["mention_id"] for c in r.json()], whole[2:3])
        r = self.client.get("/api/search/matched", params={**page, "offset": 3})
        self.assertEqual([c["mention_id"] for c in r.json()], whole[3:])
        self.assertEqual(self.client.get("/api/search/matched", params={**page, "offset": 4}).json(), [])
        # Another city's place has none of these; and a request is bounded.
        other = self.client.get("/api/search/matched",
                                params={**page, "offset": 0, "subreddit": "austinfood"})
        self.assertEqual((other.status_code, other.json()), (200, []))
        for bad in ({"limit": 51}, {"need": 0}, {"words": ["x" * 201]},
                    {"words": [f"w{i}" for i in range(search.TEXT_WORDS_MAX + 1)]}):
            r = self.client.get("/api/search/matched", params={**page, "offset": 0, **bad})
            self.assertEqual(r.status_code, 422, bad)

    def test_filters_hold_under_the_text_match(self):
        self.assertEqual(self.keys(self.get("cash only pizza")), ["cellos", "katzs"])
        # abc's only comment in the thread that is not a knock is c4.
        self.assertEqual(self.keys(self.get("cash only in manhattan")), ["abc", "katzs"])

    def test_text_with_no_word_to_match_is_the_board_and_says_so(self):
        out = search.retrieve(subreddits.HOME, search.Parsed(search_text="the best"), 20)
        self.assertEqual((out["semantic"], out["ranked_by"]), ("unavailable", "people"))
        self.assertEqual([i["entity_key"] for i in out["items"]], ["katzs", "cellos", "abc"])
        self.assertIn("most talked-about", " ".join(out["notes"]))

    def test_a_city_with_nothing_in_it_lists_nothing(self):
        # The typed word filters the list: nobody in this empty city wrote
        # it, so nothing is listed, not everything.
        r = self.client.get("/api/search/query", params={"q": "tacos", "subreddit": "austinfood"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["semantic"], r.json()["items"]), ("text", []))
        r = self.client.get("/api/search/query", params={"q": "best", "subreddit": "austinfood"})
        self.assertEqual((r.status_code, r.json()["items"]), (200, []))

    def test_another_citys_words_filter_its_own_list(self):
        self.q("""insert into threads (id, subreddit, title, created_utc)
                  values ('t3_x', 'austinfood', 'Lunch?', now())""")
        self.q("""insert into comments (id, thread_id, parent_id, subreddit, author, body, permalink,
                                        created_utc, score, score_settled)
                  values ('t1_x1', 't3_x', 't3_x', 'austinfood', 'ua', 'go', '/r/austinfood/x/1/', now(), 3, true),
                         ('t1_x2', 't3_x', 't3_x', 'austinfood', 'ub', 'go', '/r/austinfood/x/2/', now(), 2, true)""")
        self.q("""insert into mentions (comment_id, restaurant_raw, entity_key, dishes, model_version, prompt_hash)
                  values ('t1_x1', 'Veracruz', 'veracruz', '["migas tacos"]', 'm', 'p'),
                         ('t1_x2', 'Franklin', 'franklin', '["brisket"]', 'm', 'p')""")
        apptest.build_views(self.conn)
        self.fresh()
        r = self.client.get("/api/search/query", params={"q": "tacos", "subreddit": "austinfood"})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual((body["semantic"], self.keys(body)), ("text", ["veracruz"]))
        self.assertEqual([c["comment_id"] for c in body["items"][0]["comments"]], ["t1_x1"])

    def test_without_a_key_what_is_ruled_out_is_left_out(self):
        with mock.patch.dict(os.environ, {parse.KEY_VAR: ""}):
            body = self.get("not pizza", mode="fast")
        self.assertEqual((body["source"], body["needs_model"]), ("vocabulary", False))
        self.assertEqual(self.keys(body), ["abc"])
        # One request was the whole search, so it is the one logged.
        search._lines.join()
        self.assertEqual(self.q("select mode, source from search_log where query = 'not pizza'"),
                         [("fast", "vocabulary")])

    def test_the_second_pass_reuses_the_first_ones_retrieval(self):
        with fake.FakeAnthropic(answer=lambda p: fake.error(529, "overloaded_error")) as api, \
                mock.patch.dict(os.environ, {parse.KEY_VAR: "sk-test"}), \
                mock.patch.object(parse, "BASE_URL", api.base_url), \
                mock.patch.object(search, self.FOUND_BY, wraps=getattr(search, self.FOUND_BY)) as retrieved:
            fast = self.get("blorptown romantic", mode="fast")
            full = self.get("blorptown romantic")
            self.assertEqual(retrieved.call_count, 1)
        self.assertEqual((fast["source"], full["source"]), ("unparsed", "fallback"))
        self.assertEqual(fast["items"], full["items"])
        search._lines.join()
        self.assertEqual(self.q("select mode, source from search_log where query = 'blorptown romantic'"),
                         [("full", "fallback")])

    def test_the_whole_count_can_be_opened(self):
        # Every mention is in the thread "Best slice?", so each place's
        # count for "slice" is all of its people who did not knock it.
        with self.as_text("slice"):
            body = self.get("slice")
        self.assertEqual([(i["entity_key"], i["people"]) for i in body["items"]],
                         [("katzs", 4), ("cellos", 3), ("abc", 1)])
        katzs, cellos, _ = body["items"]
        # Three comments come with the answer; the ids name all four.
        self.assertEqual((len(katzs["comments"]), len(katzs["mention_ids"])), (3, 4))
        self.assertEqual([c["mention_id"] for c in katzs["comments"]], katzs["mention_ids"][:3])
        r = self.client.get("/api/search/comments", params={"ids": katzs["mention_ids"]})
        self.assertEqual(r.status_code, 200, r.text)
        rest = r.json()
        self.assertEqual([c["mention_id"] for c in rest], katzs["mention_ids"])
        self.assertEqual({c["author"] for c in rest}, {"u5", "u6", "u7", "u8"})
        # Never a link to a deleted comment, here either.
        r = self.client.get("/api/search/comments", params={"ids": cellos["mention_ids"]})
        links = {c["comment_id"]: c["permalink"] for c in r.json()}
        self.assertIsNone(links["t1_c2"])
        self.assertTrue(links["t1_c1"].endswith("/a/1/"))
        # Ids are only ever this city's mentions; and a request is bounded.
        other = self.client.get("/api/search/comments",
                                params={"ids": katzs["mention_ids"], "subreddit": "austinfood"})
        self.assertEqual((other.status_code, other.json()), (200, []))
        self.assertEqual(self.client.get("/api/search/comments",
                                         params={"ids": list(range(51))}).status_code, 422)
        self.assertEqual(self.client.get("/api/search/comments").status_code, 422)

    def test_the_boards_own_count_names_no_comments_of_its_own(self):
        body = self.get("pizza")
        self.assertEqual({i["mention_ids"] for i in body["items"]}, {None})

    def test_an_id_no_comment_can_have(self):
        for ids, code in (("9" * 20, 422), (str(1 << 63), 422), ("-1", 422), (str((1 << 63) - 1), 200), ("0", 200)):
            r = self.client.get("/api/search/comments", params={"ids": ids})
            self.assertEqual((r.status_code, code == 200 and r.json()), (code, [] if code == 200 else False), ids)

    def test_rate_limit_and_bad_input(self):
        with mock.patch.object(search, "REQUESTS", search.Window([(2, 60)])):
            codes = [self.client.get("/api/search/query", params={"q": "pizza"},
                                     headers={"x-forwarded-for": "9.9.9.9, 7.7.7.7"}).status_code
                     for _ in range(3)]
            # The first X-Forwarded-For entry is the client's to forge; only
            # the last one, the edge's, tells callers apart.
            forged = self.client.get("/api/search/query", params={"q": "pizza"},
                                     headers={"x-forwarded-for": "1.1.1.1, 7.7.7.7"}).status_code
            other = self.client.get("/api/search/query", params={"q": "pizza"},
                                    headers={"x-forwarded-for": "9.9.9.9, 8.8.8.8"}).status_code
        self.assertEqual((codes, forged, other), ([200, 200, 429], 429, 200))
        self.assertEqual(self.client.get("/api/search/query", params={"q": "   "}).status_code, 422)
        self.assertEqual(self.client.get("/api/search/query", params={"q": "x" * 201}).status_code, 422)

    def test_one_search_too_many_is_told_so_at_once_and_lets_the_next_in(self):
        def look():
            return self.client.get("/api/search/query", params={"q": "pizza"})
        with mock.patch.object(search_routes, "_IN", threading.BoundedSemaphore(1)):
            with search_routes._IN:
                full = look()
            self.assertEqual(full.status_code, 429)
            # Short enough for the page to sit it out unseen (lib/patience.ts).
            self.assertLessEqual(int(full.headers["retry-after"]), 5)
            self.assertIn("Many people are searching", full.json()["detail"])
            # A search gives its place back, one that failed too.
            with mock.patch.object(search, "run", side_effect=RuntimeError):
                self.assertRaises(RuntimeError, look)
            self.assertEqual([look().status_code for _ in range(2)], [200, 200])

    def test_searches_that_wait_leave_threads_for_the_pages(self):
        self.assertLess(search_routes.AT_ONCE, main.THREADS)

    def test_a_search_survives_a_database_that_cannot_be_written(self):
        with mock.patch.object(queries, "search_log_put",
                               side_effect=psycopg2.errors.ReadOnlySqlTransaction("read only")):
            self.assertEqual(self.keys(self.get("pizza")), ["katzs", "cellos"])
            search._lines.join()
        # And the next one is written down again.
        self.get("pizza")
        search._lines.join()
        self.assertTrue(self.q("select 1 from search_log where query = 'pizza'"))


class FromPacks:
    """For a SearchCase: its city packed, and searched from the arrays."""

    def setUp(self):
        super().setUp()
        # Windows deletes no file that is still mapped, whoever let go of it.
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        p = mock.patch.object(searchpack, "DIR", folder.name)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(search.forget)
        self.fresh()

    def fresh(self):
        search.forget()
        self.conn.commit()
        serving_search.build(self.conn, verbose=False, full=True)
        searchpack.sync(self.conn)
        self.assertIsNotNone(searchpack.current(subreddits.HOME))

    def add(self, comment, author, key, descriptors=None, notes=None, negated=False):
        """One more comment about a place, scored; gone after the test."""
        def gone():
            self.q("delete from comment_embeddings where comment_id = %s", comment)
            self.q("delete from mentions where comment_id = %s", comment)
            self.q("delete from comments where id = %s", comment)
            apptest.build_views(self.conn)
        self.addCleanup(gone)
        self.q("""insert into comments (id, thread_id, parent_id, author, body, permalink, created_utc, score,
                                        score_settled)
                  values (%s, 't3_a', 't3_a', %s, 'more', '/r/x/', now(), 1, true)""", comment, author)
        self.q("""insert into mentions (comment_id, restaurant_raw, entity_key, descriptors, notes, is_negated, model_version, prompt_hash)
                  values (%s, %s, %s, %s, %s, %s, 'm', 'p')""", comment, key, key, descriptors, notes, negated)
        apptest.build_views(self.conn)


class EndpointFromPacks(FromPacks, Endpoint):
    """Every one of the same answers, from the arrays a refresh packs. No
    comment here has a vector, so text is matched by its words as well."""
    NOTE, FOUND_BY = "not available for this city yet", "_from_pack"

    # Of the live tables only.
    test_a_scan_past_its_time_still_leaves_a_search = None
    test_the_longer_limit_does_not_stay_on_the_connection = None

    def test_the_words_are_those_of_the_live_tables(self):
        mine = search.vocabulary(subreddits.HOME)
        search.forget()
        theirs = search.vocabulary(subreddits.HOME)
        self.assertEqual(json.dumps(mine.compact()), json.dumps(theirs.compact()))
        for kind in mine.terms:
            self.assertEqual({k: t.keys for k, t in mine.terms[kind].items()},
                             {k: t.keys for k, t in theirs.terms[kind].items()})
        self.assertEqual((mine.names, mine.labels), (theirs.names, theirs.labels))

    def test_the_answers_are_those_of_the_live_tables(self):
        def ask():
            out = []
            for text in ("cash only", "slice", "pastrami", "slice cash", "nobody said this", ""):
                for include in ((), [Filter("cuisine", "Pizza", frozenset(["cellos", "katzs"]))]):
                    for exclude in ((), [Filter("restaurant", "abc", frozenset(["abc"]))]):
                        a = search.retrieve(subreddits.HOME, search.Parsed(
                            search_text=text, include=list(include), exclude=list(exclude)), 20)
                        a.pop("notes")
                        for i in a["items"]:
                            for c in i["comments"]:
                                c.pop("rn", None)
                        out.append(a)
            return out
        mine = ask()
        search.forget()
        self.assertEqual(mine, ask())

    def test_a_database_that_is_down_still_leaves_places_and_counts(self):
        search.vocabulary(subreddits.HOME)
        with mock.patch.object(search, "connection", side_effect=psycopg2.OperationalError("down")), \
                self.assertLogs("uvicorn.error", "WARNING"):
            body = self.get("cash only")
        self.assertEqual([(i["entity_key"], i["people"], i["comments"]) for i in body["items"]],
                         [("abc", 1, []), ("cellos", 1, []), ("katzs", 1, [])])
        self.assertIn("could not be read just now", " ".join(body["notes"]))
        # Not remembered: the comments are there again a moment later.
        self.assertTrue(self.get("cash only")["items"][0]["comments"])

    def test_searches_take_turns_at_the_arrays(self):
        lock, live, most, real = threading.Lock(), [0], [0], search._look

        def look(*args):
            with lock:
                live[0] += 1
                most[0] = max(most[0], live[0])
            time.sleep(.05)
            with lock:
                live[0] -= 1
            return real(*args)
        city = searchpack.current(subreddits.HOME)
        with mock.patch.object(search, "_look", look):
            threads = [threading.Thread(target=search._find, args=(city, search._wanted(
                search.Parsed(search_text=f"slice {n}"), 5))) for n in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(most[0], 2)

    def test_a_comment_deleted_since_loses_its_link(self):
        katzs = self.get("cash only")["items"][2]
        self.assertTrue(katzs["comments"][0]["permalink"])
        self.q("update comments set was_deleted_later = true where id = 't1_c5' returning 1")
        self.addCleanup(self.q, "update comments set was_deleted_later = false where id = 't1_c5' returning 1")
        search._RETRIEVED.clear()
        self.assertIsNone(self.get("cash only")["items"][2]["comments"][0]["permalink"])

    def test_a_slow_database_costs_the_comments_and_not_the_answer(self):
        other = pgtest.connect()
        self.addCleanup(other.close)
        with other.cursor() as cur:
            cur.execute("lock table threads in access exclusive mode")
        with mock.patch.object(search, "EVIDENCE_WAIT", .2), self.assertLogs("uvicorn.error", "WARNING"):
            began = time.monotonic()
            body = self.get("cash only")
            self.assertLess(time.monotonic() - began, 3)
        self.assertEqual(self.keys(body), ["abc", "cellos", "katzs"])
        self.assertEqual([i["comments"] for i in body["items"]], [[], [], []])
        self.assertIn("could not be read", " ".join(body["notes"]))
        other.rollback()
        self.assertTrue(self.get("cash only")["items"][0]["comments"])

    def test_a_refresh_is_picked_up_and_the_old_files_go(self):
        before = searchpack.current(subreddits.HOME)
        self.assertEqual(searchpack.sync(self.conn), [])
        self.assertIs(searchpack.current(subreddits.HOME), before)
        self.add("t1_e1", "u11", "cellos", descriptors='["cash only"]')
        # The refresh itself packed it (serving.py), so nothing is left to do.
        self.assertEqual(serving_search.build(self.conn, verbose=False), [])
        self.assertEqual(searchpack.sync(self.conn), [subreddits.HOME])
        after = searchpack.current(subreddits.HOME)
        self.assertNotEqual(before.version, after.version)
        self.assertEqual({i["entity_key"]: i["people"] for i in self.get("cash only")["items"]},
                         {"abc": 1, "cellos": 2, "katzs": 1})
        # The other process may still read the old ones for a moment.
        self.assertTrue(before.files - after.files)
        self.assertTrue(all(os.path.exists(p) for p in before.files))
        del before
        with mock.patch.object(searchpack, "KEEP_UNUSED", -1):
            searchpack._tidy()
        self.assertEqual({os.path.join(searchpack.DIR, n) for n in os.listdir(searchpack.DIR)
                          if n.startswith(subreddits.HOME + ".")}, after.files)

    def changed(self, sql, undo):
        """Something about a place, scored; put back after the test."""
        def back():
            self.q(undo + " returning 1")
            apptest.build_views(self.conn)
        self.addCleanup(back)
        self.q(sql + " returning 1")

    def test_an_excluded_place_is_gone_at_once_and_from_the_next_pack(self):
        self.changed("insert into excluded_entities (subreddit, entity_key) values ('FoodNYC', 'abc')",
                     "delete from excluded_entities where entity_key = 'abc'")
        named = self.get("cash only")["items"][0]
        self.assertEqual(named["entity_key"], "abc")
        searchpack._see(self.conn)
        self.assertEqual(self.keys(self.get("cash only")), ["cellos", "katzs"])      # nor the kept answer
        self.assertNotIn("abc", self.keys(self.get("best restaurants")))
        self.assertEqual(self.get("abc")["items"], [])
        self.assertEqual(searchpack.current(subreddits.HOME).place_of(named["mention_ids"]), {})
        # The scores have not moved; what is excluded is reason enough to pack again.
        self.assertEqual(serving_search.build(self.conn, verbose=False), [subreddits.HOME])
        searchpack.sync(self.conn)
        self.assertNotIn("abc", searchpack.current(subreddits.HOME).keys)

    def test_a_closed_place_is_not_packed_and_a_chain_only_when_named(self):
        self.changed("update restaurants set closed = true where name_key = 'abc'",
                     "update restaurants set closed = false where name_key = 'abc'")
        self.changed("update restaurants set is_chain = true where name_key = 'cellos'",
                     "update restaurants set is_chain = false where name_key = 'cellos'")
        apptest.build_views(self.conn)
        self.fresh()
        self.assertEqual(sorted(searchpack.current(subreddits.HOME).keys), ["cellos", "katzs"])
        self.assertEqual(self.keys(self.get("cash only")), ["katzs"])
        self.assertEqual(self.keys(self.get("best restaurants")), ["katzs"])
        self.assertEqual(self.keys(self.get("cellos")), ["cellos"])

    def test_a_place_people_say_has_closed_is_listed_only_by_name(self):
        gone = search.vocabulary(subreddits.HOME).reader.m
        with mock.patch.object(gone, "gone", frozenset({"abc"})):
            self.assertEqual(self.keys(self.get("cash only")), ["cellos", "katzs"])
            self.assertNotIn("abc", self.keys(self.get("best restaurants")))
            self.assertEqual(self.keys(self.get("abc")), ["abc"])

    def test_a_pack_behind_the_scores_serves_without_what_is_off_the_board(self):
        def clock(sql):
            self.q(sql + " returning 1")
            searchpack._see(self.conn)
        home = subreddits.HOME
        self.addCleanup(self.q, "delete from serving_cities where area = 'search' returning 1")
        clock(f"""insert into serving_cities (area, subreddit, sha, scored_at)
                  select 'search', '{home}', 'x', as_of from scoring_clock where subreddit = '{home}'
                  on conflict (area, subreddit) do update set scored_at = excluded.scored_at, distrusted = false, failures = 0""")
        self.assertEqual((searchpack._behind, dict(searchpack._hidden)), ({}, {}))
        with mock.patch.object(searchpack, "TOO_OLD", -1), self.assertLogs("uvicorn.error", "WARNING"):
            clock(f"update serving_cities set scored_at = scored_at - interval '1 day' where subreddit = '{home}' and area = 'search'")
        self.assertIn("hours behind the scores", searchpack._behind[home])
        self.assertEqual(self.keys(self.get("cash only")), ["abc", "cellos", "katzs"])
        # Not late yet, and a failure is news at once.
        searchpack._behind.clear()
        searchpack._see(self.conn)
        self.assertEqual(searchpack._behind, {})
        city = searchpack.current(home)
        city.a["place_key"] = np.frombuffer(city.a["place_key"].tobytes().replace(b"abc", b"xyz"), np.uint8)
        with self.assertLogs("uvicorn.error", "WARNING"):
            clock("update serving_cities set distrusted = true where area = 'search'")
        self.assertIn("could not be packed", searchpack._behind[home])
        self.assertEqual(searchpack.hidden(home), {"xyz"})
        with mock.patch.object(searchpack, "_thread", object()), mock.patch.object(searchpack, "_unseen", None):
            searchpack._stop.clear()
            body = self.client.get("/healthz").json()
        self.assertEqual(body["status"], "degraded")
        self.assertIn("r/FoodNYC could not be packed", body["detail"])

    def test_a_folder_that_was_deleted_costs_nothing_but_a_look(self):
        home = subreddits.HOME
        city, before = searchpack.current(home), self.keys(self.get("cash only"))
        for path in city.files:                 # Windows keeps what is mapped, so only the rest go
            if path not in searchpack._files or os.name != "nt":
                os.remove(path)
        search._VOCAB.discard(home)
        search._RETRIEVED.clear()
        with mock.patch.object(queries, "vocab_terms", side_effect=AssertionError("scanned")), \
                self.assertLogs("uvicorn.error", "ERROR"):
            self.assertEqual(self.keys(self.get("cash only")), before)
        held = search._VOCAB.peek(home)
        # Not even where the database has moved on, twice.
        self.q("update search_packs set version = 'new' where part = 'vocab' and subreddit = %s returning 1", home)
        search._VOCAB.discard(home)
        with self.assertLogs("uvicorn.error", "ERROR"):
            self.get("cash only")
        with mock.patch.object(search, "_load", side_effect=AssertionError("built again")):
            self.get("slice")
        self.q("update search_packs set version = %s where part = 'vocab' and subreddit = %s returning 1",
               held.version[1], home)
        # The next look makes the files anew.
        self.assertEqual(searchpack.sync(self.conn), [home])
        self.assertTrue(all(os.path.exists(p) for p in searchpack.current(home).files))
        self.assertEqual(searchpack.sync(self.conn), [])

    def test_a_file_whose_length_is_right_and_whose_bytes_are_not(self):
        paths = sorted(searchpack.current(subreddits.HOME).files)
        before = self.keys(self.get("cash only"))
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        search.forget()
        for path in paths:
            with open(path, "rb") as f:
                data = bytearray(f.read())
            data[len(data) // 2] ^= 1
            with open(os.path.join(folder.name, os.path.basename(path)), "wb") as f:
                f.write(data)
        with mock.patch.object(searchpack, "DIR", folder.name), self.assertLogs("uvicorn.error", "WARNING") as said:
            self.assertEqual(searchpack.sync(self.conn), [subreddits.HOME])
            self.assertEqual(self.keys(self.get("cash only")), before)
            self.assertTrue(all(searchpack.sound(p) for p in searchpack.current(subreddits.HOME).files))
        self.assertGreaterEqual(len([x for x in said.output if "is damaged" in x]), len(paths))

    def test_a_full_disk_is_not_asked_at_every_look(self):
        search.forget()
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        real = searchpack.write

        def full(path, data):
            if ".serve." in path:
                raise OSError(28, "No space left on device")
            real(path, data)
        with mock.patch.object(searchpack, "DIR", folder.name):
            with mock.patch.object(searchpack, "write", side_effect=full) as wrote:
                with self.assertLogs("uvicorn.error", "WARNING"):
                    searchpack.sync(self.conn)
                n = wrote.call_count
                self.assertEqual((n, searchpack.sync(self.conn), wrote.call_count), (1, [], 1))
                self.assertEqual(searchpack._missing, (subreddits.HOME,))
                with mock.patch.object(searchpack, "_thread", object()), mock.patch.object(searchpack, "_unseen", None):
                    self.assertIn(f"search data of r/{subreddits.HOME} could not be loaded: no space left on device", searchpack.trouble())
                version, tries, until = searchpack._again[subreddits.HOME]
                searchpack._again[subreddits.HOME] = (version, tries, 0)
                with self.assertLogs("uvicorn.error", "WARNING"):
                    searchpack.sync(self.conn)
                self.assertEqual((wrote.call_count, searchpack._again[subreddits.HOME][1]), (2, 2))
                self.assertGreater(searchpack._again[subreddits.HOME][2], until)
            searchpack._again[subreddits.HOME] = (version, tries, 0)
            self.assertEqual(searchpack.sync(self.conn), [subreddits.HOME])      # there is room again
            self.assertEqual((searchpack._again, searchpack._missing, searchpack._why), ({}, (), {}))

    def test_the_files_are_made_once_for_each_version(self):
        """By a process of their own, which leaves word of what it has made.
        Read wrongly, that word stopped every load after the first: a restart
        searched by words only, and no refresh was ever seen."""
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        made = mock.Mock(returncode=0)
        with mock.patch.object(searchpack, "DIR", folder.name), \
                mock.patch.object(searchpack.subprocess, "run", return_value=made) as run:
            for version, runs in (("a", 1), ("a", 1), ("b", 2), ("b", 2)):
                searchpack._prepare({subreddits.HOME: (version, "v")})
                self.assertEqual(run.call_count, runs)
            for _ in range(2):              # and through sync(), twice over
                search.forget()
                self.assertIn(subreddits.HOME, searchpack.sync(self.conn, helper=True))

    def test_a_file_is_whole_or_not_there(self):
        path = os.path.join(searchpack.DIR, "x")
        searchpack.write(path, b"one")

        def cut_short(tmp, at):
            self.assertNotEqual(tmp, path)
            self.assertTrue(searchpack.sound(path))         # the old one, while the new is written
            raise OSError("no room")
        with mock.patch.object(os, "replace", cut_short):
            self.assertRaises(OSError, searchpack.write, path, b"two")
        with open(path, "rb") as f:
            self.assertEqual(f.read()[:-searchpack.SUM], b"one")
        self.assertEqual([n for n in os.listdir(searchpack.DIR) if n.startswith("x")], ["x"])

    @unittest.skipIf(os.name == "nt", "Windows has no lock between the processes")
    def test_a_search_waits_a_moment_for_another_process_and_then_goes_on(self):
        search._VOCAB.discard(subreddits.HOME)
        with searchpack.one_at_a_time(f"lock.{subreddits.HOME}"), mock.patch.object(search, "LOCK_WAIT", .2):
            with mock.patch.object(searchpack, "one_at_a_time", side_effect=AssertionError("waited")):
                self.get("cash only")               # the words are in their file
            os.remove(search._words_file(searchpack.current(subreddits.HOME)))
            search._VOCAB.discard(subreddits.HOME)
            began = time.monotonic()
            self.get("cash only")
            self.assertLess(time.monotonic() - began, 5)

    def test_one_city_that_fails_stops_no_other(self):
        self.q("""with t as (insert into threads (id, subreddit, title, created_utc) values ('t3_z', 'austinfood', 'x', now())),
                       c as (insert into comments (id, thread_id, parent_id, author, body, permalink, created_utc, score, score_settled)
                             values ('t1_z', 't3_z', 't3_z', 'z', 'more', '/r/z/', now(), 1, true))
                  insert into mentions (comment_id, restaurant_raw, entity_key, model_version, prompt_hash)
                  values ('t1_z', 'franklin', 'franklin', 'm', 'p') returning 1""")

        def gone():
            self.q("delete from mentions where comment_id = 't1_z' returning 1")
            self.q("delete from comments where id = 't1_z' returning 1")
            self.q("delete from threads where id = 't3_z' returning 1")
            self.q("delete from search_packs where subreddit = 'austinfood' returning 1")
            apptest.build_views(self.conn)
        self.addCleanup(gone)
        real = serving_search.make_city

        def make(conn, sub, w, facts):
            if sub == subreddits.HOME:
                raise ValueError("a name nobody expected")
            return real(conn, sub, w, facts)
        old = self.q("select version from search_packs where subreddit = %s and part = 'serve'", subreddits.HOME)
        with mock.patch.object(serving_search, "make_city", make), redirect_stdout(io.StringIO()), \
                redirect_stderr(io.StringIO()):
            apptest.build_views(self.conn)
        self.assertEqual(self.q("select version from search_packs where subreddit = %s and part = 'serve'", subreddits.HOME), old)
        self.assertEqual(len(self.q("select 1 from search_packs where subreddit = 'austinfood'")), len(("serve", "vocab", "against")))
        state = dict(self.q("select subreddit, distrusted from serving_cities where area = 'search'"))
        self.assertEqual(state, {subreddits.HOME: True, "austinfood": False})
        # Tried again, by whoever builds next, though no score has moved.
        apptest.build_views(self.conn)
        self.assertEqual(dict(self.q("select subreddit, distrusted from serving_cities where area = 'search'")),
                         {subreddits.HOME: False, "austinfood": False})

    def test_a_build_and_a_reader_never_wait_for_one_another(self):
        # A site that reads the packs in a transaction it leaves open...
        other = pgtest.connect()
        self.addCleanup(other.close)
        searchpack._versions(other)
        self.assertEqual(other.get_transaction_status(), psycopg2.extensions.TRANSACTION_STATUS_IDLE)
        with other.cursor() as cur:
            cur.execute("select count(*) from search_codes, search_packs")
        # ...does not stop a build, which changes no table that is as it should be.
        with self.conn.cursor() as cur:
            cur.execute("set lock_timeout = '1s'")
        self.addCleanup(self.q, "set lock_timeout = 0; select 1")
        serving_search.build(self.conn, verbose=False, full=True)
        # And the site holds nothing while another process makes the files.
        search.forget()
        state = []
        with mock.patch.object(searchpack, "_prepare", lambda _: state.append(self.conn.get_transaction_status())):
            self.assertEqual(searchpack.sync(self.conn, helper=True), [subreddits.HOME])
        self.assertEqual(state, [psycopg2.extensions.TRANSACTION_STATUS_IDLE])

    def test_two_builds_are_kept_apart_and_the_second_does_not_wait_for_ever(self):
        other = pgtest.connect()
        self.addCleanup(other.close)
        with other.cursor() as cur:
            cur.execute("select pg_advisory_lock(%s)", (serving_search.LOCK_KEY,))
        with mock.patch.object(serving_search, "LOCK_WAIT", "200ms"):
            self.assertRaises(psycopg2.errors.LockNotAvailable, serving_search.build, self.conn, verbose=False)
        self.conn.rollback()
        with other.cursor() as cur:
            cur.execute("select pg_advisory_unlock(%s)", (serving_search.LOCK_KEY,))
        serving_search.build(self.conn, verbose=False)

    def test_a_damaged_file_is_made_again(self):
        names = [os.path.basename(p) for p in searchpack.current(subreddits.HOME).files]
        search.forget()
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        for name in names:
            if ".serve." in name or ".words." in name:
                with open(os.path.join(folder.name, name), "wb") as f:
                    f.write(b"half a file")
        p = mock.patch.object(searchpack, "DIR", folder.name)
        p.start()
        self.addCleanup(p.stop)
        with self.assertLogs("uvicorn.error", "WARNING"):
            self.assertEqual(searchpack.sync(self.conn), [subreddits.HOME])
        self.assertEqual(self.keys(self.get("cash only")), ["abc", "cellos", "katzs"])


class Watching(SearchCase):
    def test_a_database_without_the_tables_is_searched_as_before(self):
        self.q("drop table if exists search_packs, search_codes; select 1")
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(searchpack, "DIR", folder), \
                self.assertLogs("uvicorn.error", "WARNING") as logged:
            started = time.monotonic()
            searchpack.start(pgtest.connect, wait=20)
            self.addCleanup(searchpack.stop)
            self.assertLess(time.monotonic() - started, 10)
            self.assertEqual(self.keys(self.get("cash only")), ["abc", "cellos", "katzs"])
            searchpack.stop()
            searchpack._thread.join(10)
        self.assertIn("search data not checked", logged.output[0])

    def test_a_city_on_its_way_is_waited_for(self):
        coming = threading.Event()
        searchpack._coming["austinfood"] = coming
        self.addCleanup(searchpack._coming.clear)
        city = mock.Mock(sub="austinfood")
        threading.Timer(0.1, lambda: (searchpack.put(city), coming.set())).start()
        self.assertIs(searchpack.current("austinfood"), city)
        self.assertIsNone(searchpack.current("denverfood"))


class FromARefreshToAnAnswer(FromPacks, SearchCase):
    """The whole way, as on the site: comments come in, the poller's refresh
    scores and packs them, the watching thread has a process of its own fetch
    the packs, and the app answers from them. Each step has tests of its own;
    what went wrong was between two of them, and only from the second change
    on, so several are made here."""

    def setUp(self):
        super().setUp()
        search.forget()
        for p in (mock.patch.dict(os.environ, {"DATABASE_URL": pgtest.URL, "SEARCH_PACK_DIR": searchpack.DIR}),
                  mock.patch.object(searchpack, "CHECK", .1),
                  mock.patch.object(search, "REQUESTS", search.Window([(100_000, 60)]))):
            p.start()
            self.addCleanup(p.stop)
        self.runs, run = [], searchpack.subprocess.run

        def noted(*args, **kw):
            done = run(*args, **kw)
            self.runs.append((args[0][3:], done.returncode, done.stderr))
            return done
        p = mock.patch.object(searchpack.subprocess, "run", noted)
        p.start()
        self.addCleanup(p.stop)

        def stopped():
            searchpack.stop()
            searchpack._thread.join(60)
        self.addCleanup(stopped)
        searchpack.start(pgtest.connect, wait=60)

    def until(self, right, what):
        end = time.monotonic() + 60
        while True:
            body = self.get("cash only")            # every one is an answer, whatever goes on
            found = {i["entity_key"]: i["people"] for i in body["items"]}
            if right(found):
                return found
            self.assertLess(time.monotonic(), end, f"{what}: still {found}")
            time.sleep(.05)

    def test_every_change_arrives(self):
        self.until(lambda f: f == {"abc": 1, "cellos": 1, "katzs": 1}, "the start")
        with self.assertNoLogs("uvicorn.error", "WARNING"):
            for n in range(1, 5):
                self.add(f"t1_h{n}", f"v{n}", "cellos", '["cash only"]')
                apptest.refresh_board(self.conn)
                self.until(lambda f: f.get("cellos") == 1 + n, f"change {n}")
            self.add("t1_h9", "v9", "newplace", '["cash only"]')
            apptest.refresh_board(self.conn)
            self.until(lambda f: f.get("newplace") == 1, "a new place")
            self.q("insert into excluded_entities (subreddit, entity_key) values (%s, 'newplace') returning 1", subreddits.HOME)
            self.addCleanup(self.q, "delete from excluded_entities where entity_key = 'newplace' returning 1")
            self.until(lambda f: "newplace" not in f, "an exclusion")
        self.assertEqual(searchpack.trouble(), [])
        # By the process that is there for it, once for the start and for each change.
        self.assertGreaterEqual(len(self.runs), 6)
        self.assertEqual({(tuple(subs), code) for subs, code, _ in self.runs}, {((subreddits.HOME,), 0)}, self.runs)

    def test_the_change_arrives_whatever_happens_to_the_process_that_fetches(self):
        self.until(lambda f: len(f) == 3, "the start")
        with mock.patch.object(searchpack, "_prepare", side_effect=UnicodeDecodeError("ascii", b"x", 0, 1, "y")), \
                self.assertLogs("uvicorn.error", "WARNING") as said:
            self.add("t1_i1", "v1", "cellos", '["cash only"]')
            apptest.refresh_board(self.conn)
            self.until(lambda f: f.get("cellos") == 2, "without the helper")
        self.assertIn("made in the web process: UnicodeDecodeError", said.output[0])


def _axes(n):
    """Vectors that lie where the codes look, and square to one another."""
    rng = np.random.default_rng(3)
    c = searchcodec.codec()
    z = (rng.random((n, searchcodec.KEPT)) - 0.5) * c.step * 6
    return np.linalg.qr((z @ np.linalg.pinv(c.doc)).T)[0].T.astype(np.float32)


class Loading(FromPacks, SearchCase):
    """load_codes.py: codes from vectors on this computer."""

    def test_vectors_in_a_folder_become_codes_once(self):
        axes = _axes(3)
        ids = [r[0] for r in self.q("select id from comments order by id")] + ["t1_of_another_time"]
        vectors = axes[np.arange(len(ids)) % 3].astype(np.float16)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            at = os.path.join(folder, subreddits.HOME, "comments")
            os.makedirs(at)
            with open(os.path.join(at, "manifest.json"), "w", encoding="utf-8") as f:
                json.dump({"model": embedding.MODEL_KEY, "dims": embedding.DIMS}, f)
            np.save(os.path.join(at, "comments.npy"), vectors)
            np.save(os.path.join(at, "comments_ids.npy"), np.array([i.encode() for i in ids]))
            quiet = lambda s: None
            want = {part: len(serving_search._comments(self.conn, subreddits.HOME, part)[0]) for part in serving_search.PARTS}
            self.assertEqual(want["against"], 1)                # t1_c9, that warns people off abc
            self.assertFalse(searchpack.current(subreddits.HOME).meaning)
            for part, n in want.items():
                self.assertEqual(load_codes.load(self.conn, folder, subreddits.HOME, quiet, part=part), n)
                self.assertEqual(load_codes.load(self.conn, folder, subreddits.HOME, quiet, part=part), 0)
            self.assertEqual(dict(self.q("select codec, sum(n)::int from search_codes group by 1")),
                             {searchcodec.codec().version + ending: want[part] for part, ending in serving_search.PARTS.items()})
            self.assertEqual(searchpack.sync(self.conn), [subreddits.HOME])
            city = searchpack.current(subreddits.HOME)
            self.assertTrue(city.meaning and city.against.meaning)
            np.save(os.path.join(at, "comments.npy"), vectors * 2)
            self.q("delete from search_codes")
            self.assertRaises(SystemExit, load_codes.load, self.conn, folder, subreddits.HOME, quiet)
            with open(os.path.join(at, "manifest.json"), "w", encoding="utf-8") as f:
                json.dump({"model": "another", "dims": embedding.DIMS}, f)
            self.assertRaises(SystemExit, load_codes.load, self.conn, folder, subreddits.HOME, quiet)

    def test_a_city_nobody_searches_gives_its_memory_back_and_answers_again(self):
        city, before = searchpack.current(subreddits.HOME), self.keys(self.get("cash only"))

        def look(**limits):
            with mock.patch.object(subreddits, "HOME", "another"), mock.patch.multiple(searchpack, **limits):
                searchpack._rest_those_unused()
        look(IDLE=300)
        self.assertIsNotNone(city._keys)                # searched a moment ago
        for limits, words in (({"WARM": 0}, True), ({"IDLE": 0}, False)):
            with mock.patch.object(searchpack._File, "rest", autospec=True) as rest:
                look(**limits)
                look(**limits)                      # once is enough
            self.assertEqual(rest.call_count, len([p for p in city.files if p in searchpack._files]))
            self.assertEqual((city._keys is not None, search._VOCAB.peek(subreddits.HOME) is not None), (words, words))
            search._RETRIEVED.clear()
            self.assertEqual(self.keys(self.get("cash only")), before)


class Mark(unittest.TestCase):
    """The note that says for which packs the files are made."""

    def test_it_is_read_back_and_a_new_pack_replaces_it(self):
        with tempfile.TemporaryDirectory() as at, mock.patch.object(searchpack, "DIR", at), \
                mock.patch.object(searchpack.subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
            for i in range(20):                             # its checksum is seldom plain text
                version = {subreddits.HOME: (f"serve{i}", "vocab", (), "against", ())}
                searchpack._prepare(version)
                searchpack._prepare(version)                # a second process: nothing left to do
                self.assertEqual(run.call_count, i + 1)


class Semantic(FromPacks, SearchCase):
    """The retrieval itself, on real vectors. Needs pgvector."""

    @classmethod
    def setUpClass(cls):
        if not pgtest.URL:
            raise unittest.SkipTest(pgtest.SKIP_REASON)
        conn = pgtest.connect()
        try:
            if not pgtest.has_pgvector(conn):
                raise unittest.SkipTest("semantic search tests skipped: the test server has no pgvector")
        finally:
            conn.close()
        super().setUpClass()
        cls.axes = _axes(3)

        def toward(cos):
            return cos * cls.axes[0] + (1 - cos * cos) ** 0.5 * cls.axes[1]
        # The query is axis 0. cellos: three comments by three people, near.
        # katzs: four comments, one near and three far. abc: its praise (c4)
        # is nearest of all, and so is its knock (c9), which must not count.
        vectors = {"t1_c1": toward(0.90), "t1_c2": toward(0.88), "t1_c3": toward(0.86), "t1_c4": toward(0.92),
                   "t1_c5": toward(0.89), "t1_c6": cls.axes[2], "t1_c7": cls.axes[2],
                   "t1_c8": cls.axes[2], "t1_c9": toward(0.93)}
        with cls.conn.cursor() as cur:
            for cid, vec in vectors.items():
                cur.execute("""insert into comment_embeddings (comment_id, model, input_hash, embedding)
                               values (%s, %s, 'h', %s::halfvec)""",
                            (cid, embedding.MODEL_KEY, embedding.to_pgvector(vec.tolist())))
        cls.conn.commit()

    def setUp(self):
        super().setUp()
        for module, name, value in ((queryvec, "vector", lambda text: self.axes[0]),
                                    # What a place is like, and who says the words, is tested by itself.
                                    (searchpack, "FIT", 0.0), (searchpack, "SAID", 0.0), (searchpack, "TOLD", 0.0)):
            p = mock.patch.object(module, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_ranks_by_distinct_people_with_a_matching_comment(self):
        body = self.get("cash only")
        self.assertEqual((body["semantic"], body["ranked_by"]), ("ok", "matching_people"))
        # cellos 3 people; then abc and katzs with one each, abc's comment nearer.
        self.assertEqual(self.keys(body), ["cellos", "abc", "katzs"])
        self.assertEqual([i["people"] for i in body["items"]], [3, 1, 1])
        self.assertEqual(body["total"], 3)
        cellos, abc, katzs = body["items"]
        # Evidence is the matching comments, nearest first; the deleted one
        # shows without a link.
        self.assertEqual([c["comment_id"] for c in cellos["comments"]], ["t1_c1", "t1_c2", "t1_c3"])
        self.assertEqual(cellos["mention_ids"], [c["mention_id"] for c in cellos["comments"]])
        self.assertEqual(cellos["comment_count"], 3)
        self.assertIsNone(cellos["comments"][1]["permalink"])
        self.assertGreater(abc["best_similarity"], cellos["best_similarity"])
        # The knock is nearer than the praise and is neither counted nor shown.
        self.assertEqual([c["comment_id"] for c in abc["comments"]], ["t1_c4"])
        # Far comments are outside the band: one of katzs' four people matches.
        self.assertEqual(([c["comment_id"] for c in katzs["comments"]], katzs["total_people"]),
                         (["t1_c5"], 4))
        self.assertEqual(body["notes"], [])

    def test_what_knocks_a_place_is_kept_apart_for_ask(self):
        """A city of its own in the numbers of the first, so that the two can
        be counted together: u1 praises cellos and knocks abc."""
        city = searchpack.current(subreddits.HOME)
        against, abc = city.against, city.index["abc"]
        self.assertEqual((against.keys, against.a["m_place"].tolist()), (city.keys, [abc]))
        self.assertNotIn(int(against.a["m_id"][0]), city.a["m_id"].tolist())
        [praised] = self.q("select id from mentions where comment_id = 't1_c1'")
        self.assertEqual(against.a["m_person"].tolist(), city.a["m_person"][city.a["m_id"] == praised[0]].tolist())
        # Its comment is nearer the query than any that is searched.
        ask = searchcodec.codec().ask(self.axes[0])
        [knock] = against._similar(ask, against.j["comment_row"])
        self.assertGreater(knock, city._similar(ask, np.sort(city.j["comment_row"])).max())

    def test_complaints_of_another_version_of_the_city_are_left_out(self):
        """The two halves are written one after the other, and a number of the
        one means nothing in an older other."""
        city = searchpack.current(subreddits.HOME)
        a = {**city.against.a, "of": np.frombuffer(b"an older one", np.uint8)}
        self.assertIsNone(searchpack._complaints(city, a, []))
        # Without a code yet they are there, and nothing is near anything.
        bare = searchpack._complaints(city, city.against.a, [])
        self.assertFalse(bare.meaning)
        self.assertIsNone(bare.j)

    def test_a_city_packed_before_complaints_were_kept_still_answers(self):
        self.q("delete from search_packs where part = 'against'")
        self.addCleanup(self.fresh)
        searchpack.sync(self.conn)
        self.assertIsNone(searchpack.current(subreddits.HOME).against)
        self.assertEqual(self.keys(self.get("cash only")), ["cellos", "abc", "katzs"])

    def test_one_person_with_much_to_say_is_one(self):
        for c in ("t1_g1", "t1_g2", "t1_g3"):
            self.add(c, "u20", "abc")
            self.q("""insert into comment_embeddings (comment_id, model, input_hash, embedding)
                      values (%s, %s, 'h', %s::halfvec) returning 1""", c, embedding.MODEL_KEY,
                   embedding.to_pgvector((0.91 * self.axes[0] + 0.41 * self.axes[1]).tolist()))
        self.fresh()
        items = self.get("cash only")["items"]
        self.assertEqual([(i["entity_key"], i["people"], i["comment_count"]) for i in items][:2],
                         [("cellos", 3, 3), ("abc", 2, 4)])

    def test_filters_apply_before_the_nearest_are_taken(self):
        self.assertEqual(self.keys(self.get("cash only pizza")), ["cellos", "katzs"])
        self.assertEqual(self.keys(self.get("cash only in manhattan")), ["abc", "katzs"])
        search._RETRIEVED.clear()
        with mock.patch.object(searchpack, "COUNTED", 1):
            self.assertEqual(self.keys(self.get("cash only pizza")), ["cellos"])

    def test_a_comment_that_says_the_words_counts_from_further_away(self):
        # Only c3 says "cash only" of cellos, and it is the furthest of them.
        with mock.patch.multiple(searchpack, BAND=0.025, SAID=0.05):
            body = self.get("cash only pizza")
        self.assertEqual([c["comment_id"] for c in body["items"][0]["comments"]], ["t1_c3", "t1_c1", "t1_c2"])
        self.assertEqual(self.keys(body), ["cellos", "katzs"])

    def test_a_short_list_is_filled_from_as_far_again_and_no_further(self):
        # By their codes abc is at .518, cellos .016 behind it and katzs .021.
        for shown, expected in ((1, ["abc"]), (9, ["abc", "cellos"])):
            search._RETRIEVED.clear()
            with mock.patch.multiple(searchpack, BAND=0.009, SHOWN=shown):
                self.assertEqual(self.keys(self.get("cash only")), expected)

    def test_a_filter_alone_ranks_by_who_praises_it_as_that(self):
        body = self.get("pizza")
        self.assertEqual((body["semantic"], self.keys(body)), ("ok", ["cellos", "katzs"]))

    def test_no_place_left_is_an_empty_answer(self):
        out = search.retrieve(subreddits.HOME, search.Parsed(
            search_text="cash only", include=[Filter("area", "Nowhere", frozenset(["gone"]))]), 20)
        self.assertEqual((out["semantic"], out["items"], out["total"]), ("ok", [], 0))
        self.assertIn("closely enough", " ".join(out["notes"]))

    def test_who_names_the_dish_comes_first(self):
        def keys(*tell):
            return self.keys(search.retrieve(subreddits.HOME, search.Parsed(search_text="x", embed_text="x", tell=list(tell)), 20))
        self.assertEqual(keys(), ["cellos", "abc", "katzs"])
        self.assertEqual(keys(frozenset(["katzs"])), ["katzs", "cellos", "abc"])
        self.assertEqual(keys(frozenset(["katzs", "abc"]), frozenset(["abc"])), ["abc", "katzs", "cellos"])
        # With enough places that have it, the others are left off.
        with mock.patch.object(search, "TOLD_ENOUGH", 2):
            self.assertEqual(keys(frozenset(["katzs", "abc"])), ["abc", "katzs"])

    def test_a_mood_is_what_a_place_is_known_for(self):
        def keys(**more):
            search._RETRIEVED.clear()
            return self.keys(search.retrieve(subreddits.HOME, search.Parsed(search_text="x", embed_text="x", mood=True, **{"terms": [("quiet",)], **more}), 20))
        # One of the four who write about katzs says so.
        with mock.patch.multiple(search, KNOWN_FOR=0.3, TOLD_ENOUGH=2):
            self.assertEqual(keys(), ["cellos", "abc"])
            self.assertIn("katzs", keys(include=[Filter("cuisine", "Any", frozenset(["cellos", "abc", "katzs"]))]))
            self.assertIn("katzs", keys(tell=[frozenset(["katzs"])]))
            self.assertIn("katzs", keys(terms=[]))
        # Where that leaves too few, all are listed.
        with mock.patch.object(search, "KNOWN_FOR", 0.3):
            self.assertEqual(keys(), ["cellos", "abc", "katzs"])

    def test_a_place_under_two_names_is_shown_once(self):
        def shown(limit=20, **more):
            out = search.retrieve(subreddits.HOME, search.Parsed(search_text="x", embed_text="x", twice={"abc": "cellos", "katzs": "gone"}, **more), limit)
            return self.keys(out), out["total"]
        # katzs stays: the place it is a second name of did not come up.
        self.assertEqual(shown(), (["cellos", "katzs"], 2))
        search._RETRIEVED.clear()
        self.assertEqual(shown(2)[0], ["cellos", "katzs"])      # the row it leaves is filled
        search._RETRIEVED.clear()
        # Whoever names a place gets it, whatever it is called.
        self.assertEqual(shown(include=[Filter("restaurant", "abc", frozenset(["abc"]))])[0], ["abc"])

    def test_what_the_notes_say_is_counted_with_those_who_knock_the_place(self):
        loud = '[{"about": "atmosphere", "text": "very loud inside"}]'
        self.add("t1_n1", "u21", "cellos", notes=loud)
        self.add("t1_n2", "u22", "cellos", notes=loud, negated=True)
        self.fresh()
        self.assertEqual(search.vocabulary(subreddits.HOME).reader.m.heard["loud"], {"cellos": 2})

    def test_places_like_one_are_the_alike_by_people(self):
        out = search.retrieve(subreddits.HOME, search.Parsed(
            search_text="", embed_text="like cellos", similar="cellos", drop=frozenset(["cellos"])), 20)
        self.assertEqual((out["semantic"], out["ranked_by"], [i["entity_key"] for i in out["items"]]),
                         ("ok", "people", ["katzs"]))
        # Too few wrote about abc to say what it is like: its words are the query.
        out = search.retrieve(subreddits.HOME, search.Parsed(
            search_text="", embed_text="like abc", similar="abc", drop=frozenset(["abc"])), 20)
        self.assertEqual((out["ranked_by"], [i["entity_key"] for i in out["items"]]),
                         ("matching_people", ["cellos", "katzs"]))

    def test_without_the_network_the_words_are_matched(self):
        with mock.patch.object(queryvec, "vector", side_effect=FileNotFoundError("search_encoder.bin")), \
                self.assertLogs("uvicorn.error", "ERROR"):
            body = self.get("cash only")
        self.assertEqual((body["semantic"], self.keys(body)), ("text", ["abc", "cellos", "katzs"]))

    def test_odd_input_is_an_answer(self):
        for q in ("?", "\U0001f35c\U0001f35c", "a", "%", "'; drop table mentions; --", "ラーメン", "x " * 100, "not", "\x00soup"):
            r = self.client.get("/api/search/query", params={"q": q})
            self.assertEqual(r.status_code, 200, (q, r.text[:200]))

    def test_a_mention_deleted_since_the_refresh_is_not_counted(self):
        self.add("t1_f1", "u12", "abc")
        self.q("delete from mentions where comment_id = 't1_f1'")
        self.fresh()
        self.assertEqual(self.keys(self.get("cash only")), ["cellos", "abc", "katzs"])

    def test_new_comments_are_added_to_the_codes(self):
        self.add("t1_d1", "u10", "abc")
        self.q("""insert into comment_embeddings (comment_id, model, input_hash, embedding)
                  values ('t1_d1', %s, 'h', %s::halfvec) returning 1""",
               embedding.MODEL_KEY, embedding.to_pgvector((0.91 * self.axes[0] + 0.41 * self.axes[1]).tolist()))
        self.assertEqual(serving_search.build(self.conn, verbose=False), [subreddits.HOME])
        searchpack.sync(self.conn)
        body = self.get("cash only")
        self.assertEqual({i["entity_key"]: i["people"] for i in body["items"]}, {"cellos": 3, "abc": 2, "katzs": 1})


class Codes(unittest.TestCase):
    def test_a_code_is_as_near_a_query_as_its_vector(self):
        c, rng = searchcodec.codec(), np.random.default_rng(5)
        # Vectors that vary where and as much as comments do.
        v = (c.low + c.step * rng.random((200, searchcodec.KEPT)) * np.repeat([256, 16, 4], [searchcodec.WIDE, searchcodec.HALF, searchcodec.QUARTER])) @ np.linalg.pinv(c.doc)
        v = v.astype(np.float32)
        codes = c.encode(v)
        self.assertEqual((codes.shape, codes.dtype), ((200, searchcodec.CODE_BYTES), np.uint8))
        q = v[0] / np.linalg.norm(v[0])
        near = c.ask(q).similarity(codes[:, searchcodec.SIGN_BYTES:])
        self.assertLess(np.abs(near - v @ q).max(), 0.02 * np.abs(v @ q).max())
        z = c.decode(codes[:, searchcodec.SIGN_BYTES:])
        self.assertLess(np.abs(z - v @ c.doc).max() / c.step.max(), 0.51)


class QueryVectors(unittest.TestCase):
    def test_a_query_is_a_unit_vector_and_a_slip_lands_near_it(self):
        ramen, slip, tacos = (queryvec.encoder()(t) for t in ("spicy ramen", "spicy ramn", "fish tacos"))
        self.assertEqual((ramen.shape, ramen.dtype), ((embedding.DIMS,), np.float32))
        self.assertAlmostEqual(float(ramen @ ramen), 1, places=4)
        self.assertGreater(ramen @ slip, ramen @ tacos)

    def test_whatever_is_typed_has_one(self):
        for text in ("", "?!", "\U0001f35c", "ß" * 200, "word " * 60, "ラーメン"):
            self.assertTrue(np.isfinite(queryvec.encoder()(text)).all(), text)

    def afresh(self):
        """Forget everything, once no call is under way: one that an earlier
        case left behind would end this one's row of failures."""
        for _ in range(queryvec.ASK_AT_ONCE):
            self.assertTrue(queryvec._asking.acquire(timeout=10))
        queryvec._asking.release(queryvec.ASK_AT_ONCE)
        queryvec.forget()

    def asked(self, text, answer):
        """vector(text) with the large model answering `answer()`, and what it was asked."""
        self.afresh()
        self.addCleanup(queryvec.forget)
        texts = []

        def embed(batch, budget, **kw):
            texts.extend(batch)
            return [(answer(), None)]
        with mock.patch.object(embedding, "embed_batch", embed), mock.patch.object(queryvec, "ASK_WAIT", .2), \
                mock.patch.dict(os.environ, {embedding.KEY_VARS[0]: "x"}):
            return queryvec.vector(text), queryvec.vector(text), texts

    def test_what_the_network_was_not_taught_is_asked_for_once(self):
        far = np.eye(embedding.DIMS, dtype=np.float32)[3] * 2
        v, again, texts = self.asked("美味しい寿司", lambda: list(far))
        self.assertEqual((float(v[3]), len(texts)), (1.0, 1))
        self.assertIs(again, v)
        v, _, texts = self.asked("a place " * 8, lambda: list(far))
        self.assertEqual((float(v[3]), len(texts)), (1.0, 1))
        v, _, texts = self.asked("spicy ramen for a date", lambda: list(far))
        self.assertEqual(texts, [])

    def test_a_late_or_failed_answer_leaves_the_networks_own(self):
        own = queryvec.encoder()("laphet thoke")

        def fails():
            raise embedding.ServiceError("down")
        with self.assertLogs(queryvec.log, "WARNING") as said:
            v, again, texts = self.asked("laphet thoke", fails)
        self.assertIn("down", said.output[0])
        np.testing.assert_allclose(v, own, atol=1e-6)
        self.assertEqual(len(texts), 2)     # one that fails is no reason to stop
        far, gate = np.eye(embedding.DIMS, dtype=np.float32)[3], threading.Event()
        v, _, _ = self.asked("laphet thoke", lambda: gate.wait(5) and list(far))
        np.testing.assert_allclose(v, own, atol=1e-6)
        gate.set()
        for _ in range(100):                # the late one is there the next time
            if "laphet thoke" in queryvec._vectors:
                break
            time.sleep(.02)
        self.assertEqual(float(queryvec.vector("laphet thoke")[3]), 1.0)

    def calls(self, texts, embed):
        """How many of `texts` the large model is asked about."""
        self.afresh()
        self.addCleanup(queryvec.forget)
        queryvec.encoder()
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(searchpack, "DIR", folder), \
                mock.patch.object(embedding, "embed_batch", side_effect=embed) as asked, \
                mock.patch.dict(os.environ, {embedding.KEY_VARS[0]: "x"}):
            for text in texts:
                queryvec.vector(text)
            return asked.call_count

    def test_only_failures_in_a_row_stop_the_calls(self):
        words = [f"laphet{n}" for n in range(8)]
        far = [(list(np.eye(embedding.DIMS)[3]), None)]

        def turns(*what):
            left = iter(what)

            def embed(*a, **k):
                x = next(left)
                if isinstance(x, Exception):
                    raise x
                return x
            return embed
        down, refused = embedding.ServiceError("http 503"), embedding.InputRejected("http 400")
        with self.assertLogs(queryvec.log, "WARNING"):
            self.assertEqual(self.calls(words, turns(*[down] * 8)), queryvec.FAILURES)
            self.assertEqual(self.calls(words, turns(down, down, far, down, down, far, far, far)), 8)
            self.assertEqual(self.calls(words, turns(*[refused] * 8)), 8)
            self.assertEqual(self.calls(["laphet"] * 3, turns(refused)), 1)          # not asked for twice
            self.assertEqual(self.calls(words, turns(embedding.ServiceError("no credit", refused=True))), 1)

    def test_the_service_asks_so_many_times_a_day(self):
        far = [(list(np.eye(embedding.DIMS)[3]), None)]
        with mock.patch.object(queryvec, "ASK_PER_DAY", 3), self.assertLogs(queryvec.log, "WARNING") as said:
            self.assertEqual(self.calls([f"laphet{n}" for n in range(6)], lambda *a, **k: far), 3)
        self.assertEqual(len(said.output), 1)
        # What another process asked counts as well.
        queryvec.forget()
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(searchpack, "DIR", folder), \
                mock.patch.object(queryvec, "ASK_PER_DAY", 3):
            with open(os.path.join(folder, time.strftime("asked.%Y%m%d", time.gmtime())), "wb") as f:
                f.write(b"..")
            self.assertEqual([queryvec._allowed() for _ in range(3)], [True, False, False])

    def test_few_calls_are_under_way_at_once(self):
        gate, lock, live, most = threading.Event(), threading.Lock(), [0], [0]

        def slow(*a, **k):
            with lock:
                live[0] += 1
                most[0] = max(most[0], live[0])
            gate.wait(5)
            with lock:
                live[0] -= 1
            return [(list(np.eye(embedding.DIMS)[3]), None)]
        with mock.patch.object(queryvec, "ASK_WAIT", .05):
            self.assertEqual(self.calls([f"laphet{n}" for n in range(12)], slow), queryvec.ASK_AT_ONCE)
        gate.set()
        self.assertEqual(most[0], queryvec.ASK_AT_ONCE)
        self.assertLessEqual(queryvec.ASK_AT_ONCE, 8)


if __name__ == "__main__":
    unittest.main()
