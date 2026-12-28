"""Ask's lookups, find, place and comments (app/ask/), over a made-up city
(tests/askcity.py) packed by the real builder, and what they share: the
reading of a comment (app/ask/look.py) and the deadline and the checks of
arguments (app/ask/common.py).

A tool's reply is text for a model, so what is tested is what the text says
of a place and whose words it gives, and never its layout beyond that. What a
reply lists as its ids is what an answer may cite: every id it shows has to be
among them. The database half needs TEST_DATABASE_URL (tests/pgtest.py) and
pgvector there.
"""

import datetime as dt
import re
import threading
import time
import unittest
from contextlib import contextmanager
from unittest import mock

import askcity
from askcity import NOW, SUB, AskCity
from fakes import ROOT  # noqa: F401  (puts the repo root on sys.path)

from app import search, searchpack
from app.ask import comments, common, find, look, loop, place, session, tools


def ctx(seconds=30.0):
    return session.Session(sub=SUB, today=NOW.date()).call(time.monotonic() + seconds)


def shown(text):
    """The ids a reply shows, as the model is told to read them: [t1_...],
    [t3_...] and [p:key]."""
    return set(re.findall(r"\[(t[13]_[0-9a-z]+)\]", text)) | set(re.findall(r"\[p:([^\]]+)\]", text))


def ago(days):
    return str(NOW.date() - dt.timedelta(days=days))


class Lookups(AskCity):
    """One class for the three of them, since the city takes seconds to build
    and no test changes it."""

    def call(self, tool, **args):
        reply = tool.run(ctx(), args)
        self.assertIsInstance(reply, look.Reply)
        self.assertLessEqual(shown(reply.text), set(reply.ids), "an id is shown that may not be cited")
        self.assertLess(len(reply.text), loop.RESULT_CEILING)
        return reply

    def text(self, tool, **args):
        return self.call(tool, **args).text

    def refused(self, tool, **args):
        with self.assertRaises(ValueError) as e:
            tool.run(ctx(), args)
        return str(e.exception)

    def order(self, **args):
        """The places a find lists, in its order."""
        return re.findall(r"^\d+\. \[p:([^\]]+)\]", self.text(find, **{"quotes": 0, **args}), re.M)

    def part(self, text, key):
        """What a reply says of one place."""
        blocks = re.split(r"\n\n(?=(?:\d+\. )?\[p:)", "\n\n" + text)
        [own] = [b for b in blocks if re.match(rf"(?:\d+\. )?\[p:{key}\]", b)]
        return own

    # find

    def test_a_query_is_read_and_each_condition_answered_at_each_place(self):
        text = self.text(find, query="quiet thai")
        self.assertIn("Read as: cuisine Thai", text)
        self.assertNotIn("zorbello", text)
        self.assertIn("[t1_q1]", self.part(text, "quillfin"))
        text = self.text(find, places=["zorbello"], check=["quiet enough to talk", "how long the line is"])
        self.assertRegex(text, r"quiet enough to talk: noted by 3 as quiet and by 0 as loud\n +\[t1_z1\]")
        self.assertIn("how long the line is: nobody found saying it", text)

    def test_the_filters(self):
        every = {"zorbello", "quillfin", "marrowby", "dunmarsh", "ostrelle", "fennimore"}
        for args, want in (({"area": ["Queens"]}, {"zorbello"}),
                           ({"area": ["near Queens", "brooklyn"]}, {"zorbello", "dunmarsh", "ostrelle"}),
                           ({"cuisine": ["thai"]}, {"quillfin", "marrowby"}),
                           ({"cuisine": ["thai", "Italian"], "area": ["Manhattan"]}, {"quillfin", "marrowby"}),
                           # Only what is known to be dearer, or shut, is left out.
                           ({"max_price": 2}, every - {"quillfin"}),
                           ({"max_price": 4}, every),
                           ({"open_at": "mon 18:00"}, every - {"zorbello"}),
                           ({"open_at": "Friday 10pm"}, every),
                           ({"open_at": "sat 00:30"}, every - {"zorbello"}),       # past midnight is the evening before
                           ({"exclude": ["Quillfin", "pizza", "queens"]}, {"marrowby", "fennimore"}),
                           ({"places": ["Zorbello", "ostrelle"]}, {"zorbello", "ostrelle"}),
                           ({"places": ["Zorbelo"]}, {"zorbello"}),                  # a slip
                           ({"chains": True}, every | {"tumblegate"}),
                           ({}, every)):
            with self.subTest(args=args):
                self.assertEqual(set(self.order(sort="people", **args)), want)

    def test_open_now_is_the_citys_own_hour(self):
        for at, open_ in (((0, "18:00"), False), ((1, "18:00"), True)):
            with mock.patch("app.reading.clock", return_value=at):
                self.assertEqual("zorbello" in self.order(open_at="now", sort="people"), open_)

    def test_hours_are_shown_when_they_were_asked_for(self):
        text = self.text(find, open_at="tue 19:00", sort="people", quotes=0)
        self.assertIn("hours: Mon closed, Tue-Sat 17:00-23:00, Sun 11:00-15:00 and 17:00-21:00", self.part(text, "zorbello"))
        self.assertIn("hours: not known", self.part(text, "ostrelle"))

    def test_what_it_did_not_understand_is_said(self):
        self.assertIn("no area called 'Nowhereville' is known", self.text(find, area=["Nowhereville", "Queens"]))
        self.assertIn("near it: brooklyn", self.text(find, area=["Brooklin"]).lower())
        self.assertIn("nothing called 'Blorp' is known", self.text(find, exclude=["Blorp"]))
        self.assertIn("no place called 'Blorp'", self.text(find, places=["Blorp", "zorbello"]))
        self.assertIn("No place passes these filters", self.text(find, area=["Queens"], cuisine=["thai"], sort="people"))

    def test_bad_arguments_to_find(self):
        for args, words in (({"cuisine": ["martian"]}, "put it in the query"),
                            ({"open_at": "late"}, 'must be "now" or a day and a time'),
                            ({"open_at": "someday 22:00"}, 'must be "now" or a day and a time'),
                            ({"places": ["Blorp"]}, "none of those places are known here: Blorp"),
                            ({"area": 5}, "area must be a list of strings"), ({"check": ["x", 3]}, "check must be a list of strings"),
                            ({"sort": "tastiest"}, "sort must be one of match, people"), ({"by": "street"}, "by must be one of area, cuisine, dish"),
                            ({"max_price": 7}, "max_price must be from 1 to 4"), ({"limit": 31}, "limit must be from 1 to 30"),
                            ({"limit": "ten"}, "limit must be a whole number"), ({"quotes": 9}, "quotes must be from 0 to 4"),
                            ({"since": "last week"}, "since must be a date as YYYY"), ({"chains": "yes"}, "chains must be true or false")):
            with self.subTest(args=args):
                self.assertIn(words, self.refused(find, **args))

    def test_a_null_is_an_argument_not_given(self):
        self.assertEqual(self.text(find, query="thai"), self.text(find, query="thai", **{k: None for k in (
            "check", "places", "area", "cuisine", "max_price", "open_at", "exclude", "sort", "by", "since", "until", "chains", "quotes", "limit")}))

    def test_the_orders(self):
        for sort, first in (("people", ["quillfin", "zorbello", "dunmarsh", "ostrelle"]), ("rating", ["zorbello", "quillfin"]),
                            ("recommended", ["zorbello", "quillfin", "ostrelle"]), ("taste", ["zorbello", "quillfin"]),
                            ("divisive", ["quillfin"]), ("declined", ["quillfin"]), ("falling", ["dunmarsh"]),
                            ("rising", ["quillfin", "zorbello", "ostrelle"]), ("longest_wait", ["quillfin", "ostrelle"]), ("service", [])):
            with self.subTest(sort=sort):
                self.assertEqual(self.order(sort=sort)[:len(first) or 9], first)
        for sort in find.SORTS:
            self.assertIn(sort, find.ORDER)

    def test_an_order_says_the_number_it_is_by(self):
        self.assertIn("10 people said it has got worse", self.text(find, sort="declined"))
        self.assertIn("2 people complain of the wait or of getting in", self.part(self.text(find, sort="longest_wait"), "quillfin"))
        self.assertIn("14 people recommend it", self.part(self.text(find, sort="recommended"), "zorbello"))
        self.assertIn("1 people in the past year, 8 the year before", self.text(find, sort="falling"))
        # "This month": those who came up since, against as many days before it.
        text = self.text(find, sort="rising", since=ago(40), quotes=0)
        self.assertRegex(text, r"^1 of|^2 of")
        self.assertIn("8 people in those", self.part(text, "ostrelle"))

    def test_a_period_counts_only_its_own_people(self):
        text = self.text(find, sort="people", since=ago(100), quotes=0)
        self.assertIn("8 people in that period, 8 ever", self.part(text, "ostrelle"))
        self.assertIn("1 people in that period, 9 ever", self.part(text, "dunmarsh"))
        text = self.text(find, sort="people", until=ago(400), quotes=0)
        self.assertEqual(re.findall(r"\[p:(\w+)\]", text), ["dunmarsh"])

    def test_people_who_knock_a_place_are_counted_among_its_people(self):
        """The search box leaves them out of its own data, and every count of
        people was once short by them."""
        c = searchpack.current(SUB)
        self.assertEqual([h is c for h in look.halves(c)], [True, False])
        served = c.a["m_place"] == c.index["quillfin"]
        self.assertEqual(len(set(c.a["m_person"][served].tolist())), 11)
        self.assertIn("22 people ever, 22 in the past year", self.part(self.text(find, sort="people", quotes=0), "quillfin"))
        # One who is in both halves is one person: p1 praises Zorbello and knocks Quillfin.
        self.assertEqual(look.everybody(c), [52, 8])

    def test_groups(self):
        areas = self.text(find, by="area")
        self.assertEqual(re.findall(r"^(\w+): (\d+) people, (\d+) places", areas, re.M),
                         [("Manhattan", "26", "3"), ("Brooklyn", "17", "2"), ("Queens", "15", "1")])
        self.assertIn("Most talked about: [p:quillfin] (22), [p:marrowby] (3), [p:fennimore] (1)", areas)
        self.assertRegex(self.text(find, by="cuisine", limit=1), r"\nThai: 25 people, 2 places, 5\d% positive over them")
        self.assertNotIn("Pizza", self.text(find, by="cuisine", limit=1))
        dishes = self.text(find, by="dish")
        self.assertEqual(re.findall(r"^(\w+): (\d+) people", dishes, re.M), [("slice", "15"), ("noodles", "12"), ("pasta", "9")])
        # Of the places that pass, and of what is asked for there.
        self.assertEqual(re.findall(r"^(\w+): (\d+) people", self.text(find, by="cuisine", query="noodles"), re.M), [("Thai", "12")])
        self.assertEqual(re.findall(r"^(\w+): (\d+) people", self.text(find, by="dish", area=["Queens"]), re.M), [("pasta", "9")])
        self.assertIn("Nothing is said", self.text(find, by="dish", area=["Queens"], until="2015"))

    def test_the_limit_and_the_quotes_are_kept_to(self):
        self.assertEqual(len(self.order(sort="people", limit=2)), 2)
        for n in (1, 2, 3):
            text = self.text(find, places=["zorbello"], check=["quiet enough to talk"], quotes=n)
            self.assertEqual(len(re.findall(r"^ {5}\[t1_", text, re.M)), n)
        self.assertNotIn("[t1_", self.text(find, places=["zorbello"], check=["quiet enough to talk"], quotes=0))

    def test_only_the_first_five_conditions_are_looked_up(self):
        text = self.text(find, places=["zorbello"], check=[f"condition number {i}" for i in range(1, 8)])
        self.assertEqual(re.findall(r"condition number (\d)", text), list("12345"))

    # place

    def test_one_place_in_full(self):
        text = self.text(place, places=["Zorbello"])
        for said in ("Zorbello: Italian, Queens by what people say, $$, 2 branches: 12 Larkspur Street; 9 Mill Lane",
                     "15 people ever, 15 in the past year, 0 the year before", "93% positive (13 for, 1 against, past year)",
                     "taste 100% of 9", "Phone: 555-0100", "Mon closed, Tue-Sat 17:00-23:00", "tell the reader to confirm",
                     "pasta 9 (9 praise, 0 knock)", "In the whole city 52 people named a place in the past year, 8 the year before"):
            self.assertIn(said, text)
        # Without topics: what is said for it, and what against.
        self.assertIn("[t1_z1]", text)
        self.assertRegex(text, r"\[t1_z3\] \w+ \d+, 2 up knock:")

    def test_topics_are_answered_one_by_one(self):
        text = self.text(place, places=["zorbello"], about=["noise level", "price per person", "parking"])
        noise, rest = text.split('On "price per person"')
        price, parking = rest.split('On "parking"')
        self.assertIn("[t1_z1]", noise)
        self.assertIn("[t1_z4]", price)
        self.assertNotIn("[t1_z1]", price)
        self.assertIn("nobody found speaking to it", parking)

    def test_one_of_the_quotes_is_a_knock_where_somebody_knocks_it(self):
        text = self.text(place, places=["zorbello"], about=["noise level"], quotes=2).split("The newest comments")[0]
        self.assertRegex(text, r"\[t1_z3\] [^\n]*knock: Zorbello on a Friday is so loud")
        self.assertEqual(len(re.findall(r"^  \[t1_", text, re.M)), 2)

    def test_the_newest_comments_stand_beside_the_ones_asked_for(self):
        def newest(**args):
            _, _, after = self.text(place, about=["noise level"], quotes=1, **args).partition("The newest comments that say something of it")
            return re.findall(r"^  \[(t1_\w+)\]", after, re.M)
        # z1 is newer than these and was quoted above them.
        self.assertEqual(newest(places=["zorbello"]), ["t1_q2", "t1_z2", "t1_z3"])
        self.assertIn("t1_o71", newest(places=["zorbello", "ostrelle"]))
        # With a date, or with many places, there are none.
        self.assertEqual(newest(places=["zorbello"], since=ago(60)), [])
        self.assertEqual(newest(places=["zorbello", "ostrelle", "quillfin"]), [])

    def test_a_bare_name_or_a_long_list_is_no_news_of_a_place(self):
        c, real = searchpack.current(SUB), look.bodies

        def ids():
            return [r["comment_id"] for _, r in look.latest(self.conn, c, "zorbello", 20)]

        def listed(conn, rows):
            return {i: {**r, "others": ["A", "B", "C", "D", "E"]} if r["comment_id"] == "t1_z1" else r for i, r in real(conn, rows).items()}
        self.assertEqual(ids()[:3], ["t1_z1", "t1_q2", "t1_z2"])
        self.assertNotIn("t1_a2", ids())                        # "Zorbello, easily"
        with mock.patch.object(look, "bodies", listed):
            self.assertEqual(ids()[:2], ["t1_q2", "t1_z2"])
        self.assertEqual(look.latest(self.conn, c, "blorp"), [])

    def test_a_comment_on_two_places_speaks_of_each_only_beside_its_name(self):
        text = self.text(place, places=["zorbello", "quillfin"], about=["noise level"], quotes=8)
        ours, theirs = self.part(text, "zorbello"), self.part(text, "quillfin")
        self.assertRegex(ours, r"\[t1_q2\][^\n]*Zorbello stays quiet even when it is full")
        self.assertNotIn("noisy bar", ours)
        self.assertRegex(theirs, r"\[t1_q2\][^\n]*Quillfin has a noisy bar downstairs")
        self.assertNotIn("stays quiet", theirs)

    def test_what_may_have_changed_is_said_unasked(self):
        for tool, args in ((place, {"places": ["marrowby"]}), (find, {"query": "thai"})):
            with self.subTest(tool.__name__):
                text = self.part(self.text(tool, **args), "marrowby")
                self.assertRegex(text, r"(?i)may have changed: \[t1_m3\] \w+ \d{4}: Sad news, Marrowby closed for good last week\. "
                                       r"\(0 people named it since\)")
        # "Closed on Mondays" is an hour and no change.
        self.assertNotIn("hanged:", self.text(place, places=["dunmarsh"]))
        self.assertNotIn("hanged:", self.text(place, places=["zorbello"]))

    def test_names(self):
        self.assertIn("Matched to 'Quilfin'", self.text(place, places=["Quilfin"]))
        self.assertNotIn("Matched to", self.text(place, places=["QUILLFIN"]))
        reply = self.call(place, places=["Xyzzyq", "zorbello"])
        self.assertIn("No place called 'Xyzzyq' is known", reply.text)
        self.assertIn("zorbello", reply.ids)
        reply = self.call(place, places=["Xyzzyq"])
        self.assertEqual(reply.ids, [])
        # The same place under two spellings is one.
        self.assertEqual(self.text(place, places=["zorbello", "Zorbello"]).count("[p:zorbello] Zorbello:"), 1)

    def test_since_leaves_older_comments_out(self):
        self.assertIn("nobody found speaking to it", self.text(place, places=["zorbello"], about=["noise level"], since=ago(10)))

    def test_bad_arguments_to_place(self):
        for args, words in (({}, "places must name at least one place"), ({"places": []}, "places must name at least one place"),
                            ({"places": ["zorbello"], "quotes": 0}, "quotes must be from 1 to 8"),
                            ({"places": ["zorbello"], "about": [1]}, "about must be a list of strings"),
                            ({"places": ["zorbello"], "since": "2026-13"}, "since must be a date")):
            with self.subTest(args=args):
                self.assertIn(words, self.refused(place, **args))

    def test_the_rating_is_the_one_the_page_shows(self):
        [[pos, neg]] = self.q("select pos, neg from entity_rating where entity_key = 'quillfin'")
        self.assertIn(f"{look.percent(pos, neg)} positive ({pos} for, {neg} against, past year)", self.text(place, places=["quillfin"]))

    # comments

    def found(self, **args):
        """The comments of a reply in its order, those of threads left out."""
        return re.findall(r"^\[(t1_\w+)\]", self.text(comments, **args), re.M)

    def test_by_meaning_with_the_threads_that_asked(self):
        text = self.text(comments, about=["quiet places"])
        self.assertIn('Thread [t3_quiet] "Quiet places for a first date?"', text)
        self.assertIn("People in these threads recommend: [p:fennimore] (1), [p:zorbello] (1)", text)
        self.assertEqual(set(self.found(about=["quiet places"])), {"t1_z1", "t1_z2", "t1_z3", "t1_q1", "t1_q2"})
        # What knocks a place is found as well as what praises one.
        self.assertRegex(text, r"\[t1_q1\][^\n]*knock")

    def test_the_first_look_asks_for_threads_alone(self):
        text = self.text(comments, about=["quiet places"], threads_only=True)
        self.assertIn("[t3_quiet]", text)
        self.assertNotIn("[t1_z1]", text)
        self.assertNotIn("threads_only", str(comments.TOOL))

    def test_by_words_over_every_comment_of_the_city(self):
        self.assertEqual(self.found(words=["tip"], sort="upvotes"), ["t1_w2", "t1_w1"])
        self.assertEqual(self.found(words=["tip"], sort="newest"), ["t1_w1", "t1_w2"])
        self.assertEqual(self.found(words=["tip"], sort="oldest"), ["t1_w2", "t1_w1"])
        self.assertEqual(self.found(words=["tip -takeout"]), ["t1_w1"])
        self.assertEqual(self.found(words=["tip"], since=ago(100)), ["t1_w1"])
        self.assertEqual(self.found(words=["tip"], until=ago(100)), ["t1_w2"])
        self.assertEqual(self.found(words=["deleted"]), [])
        self.assertNotIn("t1_far", self.text(comments, words=["city"]))

    def test_a_dollar_among_the_words_is_any_amount_of_money(self):
        self.assertEqual(self.found(words=["pasta $"]), ["t1_z4"])
        self.assertEqual(self.found(words=["$"], place="zorbello"), ["t1_z4"])
        self.assertEqual(self.found(words=["$"], place="ostrelle"), [])
        # Alone it asks for every price in the city. That search is turned down
        # and the ones beside it are still made.
        text = self.text(comments, words=["$", "pasta"])
        self.assertIn("'$' needs a word beside it, or a place.", text)
        self.assertIn("Comments with the words 'pasta': ", text)

    def test_a_places_own_comments_in_order(self):
        text = self.text(comments, place="Quillfin", sort="upvotes", limit=2)
        self.assertIn("Comments on [p:quillfin]: 22 in all, most upvoted first", text)
        self.assertEqual(self.found(place="Quillfin", sort="upvotes", limit=2), ["t1_q1", "t1_q2"])
        self.assertEqual(self.found(place="dunmarsh", sort="newest", limit=1), ["t1_d1"])
        self.assertEqual(self.found(place="dunmarsh", sort="oldest", limit=1), ["t1_d69"])
        self.assertEqual(self.found(place="zorbello", words=["quiet"], sort="upvotes"), ["t1_z1", "t1_q2"])

    def test_full_texts(self):
        text = self.text(comments, ids=["t1_a1", "t1_a3", "t1_none", "t1_far", "t3_quiet"])
        self.assertIn('in [t3_quiet] "Quiet places for a first date?"', text)
        self.assertIn("reply [t1_a3]", text)
        self.assertIn("answering [t1_a1]: Fennimore", text)
        self.assertIn("t1_none: no such comment in this city", text)
        self.assertIn("t1_far: no such comment in this city", text)       # another city's
        self.assertNotIn("whatever the tip", text)
        self.assertIn("Somewhere we can hear each other.", text)

    def test_a_long_comment_is_cut(self):
        self.assertLess(len(self.text(comments, ids=["t1_w4"])), 4300)
        self.assertLess(len(self.text(comments, words=["etiquette"])), 700)

    def test_bad_arguments_to_comments(self):
        for args, words in (({}, "give about, words, place or ids"), ({"ids": ["katzs", "t1_; drop"]}, "give about, words, place or ids"),
                            ({"place": "Xyzzyq"}, "no place called 'Xyzzyq' is known here"), ({"about": ["x"], "sort": "hot"}, "sort must be one of"),
                            ({"words": "x", "limit": 61}, "limit must be from 1 to 60"), ({"about": [None]}, "about must be a list of strings")):
            with self.subTest(args=args):
                self.assertIn(words, self.refused(comments, **args))

    # what they share

    def test_without_the_citys_data_a_tool_is_unavailable_and_not_wrong(self):
        for tool, args in ((find, {"query": "thai"}), (place, {"places": ["zorbello"]}), (comments, {"about": ["tips"]})):
            with self.subTest(tool.__name__), mock.patch.object(searchpack, "current", return_value=None), \
                    self.assertRaises(tools.ToolUnavailable):
                tool.run(ctx(), args)

    def test_the_largest_replies_stay_under_the_loops_ceiling(self):
        keys = [k for (k,) in self.q("select entity_key from entity_leaderboard order by 1")]
        self.call(find, places=keys, check=["quiet enough to talk", "the noodles", "price", "the wait", "closed"], quotes=4)
        self.call(place, places=keys[:6], about=["quiet", "noodles", "price", "wait", "closed", "tips"], quotes=8)
        self.call(comments, about=["quiet", "noodles", "price"], words=["pasta", "slice", "noodles", "tip"], limit=30)

    def test_each_call_takes_one_connection_and_gives_it_back(self):
        import apptest
        for tool, args in ((find, {"query": "quiet thai"}), (find, {"by": "area"}), (place, {"places": ["zorbello"], "about": ["noise"]}),
                           (comments, {"about": ["quiet"], "words": ["tip"]})):
            taken, real = [], common.pooled

            @contextmanager
            def counted(wait=None):
                with real(wait) as conn:
                    taken.append(apptest.in_use())
                    yield conn
            with mock.patch.object(common, "pooled", counted):
                tool.run(ctx(), args)
            self.assertEqual(taken, [1], tool.__name__)
        self.assertEqual(apptest.in_use(), 0)

    def test_a_call_without_time_is_told_so(self):
        for tool, args in ((find, {"query": "thai"}), (place, {"places": ["zorbello"]}), (comments, {"words": ["tip"]})):
            with self.assertRaisesRegex(ValueError, "no time left"):
                tool.run(ctx(0.1), args)

    def test_a_name_in_a_sentence(self):
        vocab = search.vocabulary(SUB)
        for text, want in (("is Zorbello better than Quillfin?", ["zorbello", "quillfin"]), ("zorbello, quillfin or somewhere else", ["zorbello", "quillfin"]),
                           ("where is the best slice", [])):
            self.assertEqual(look.places_named(text, vocab), want, text)


class Texts(unittest.TestCase):
    """look.py's reading of one comment: no database."""

    def snippet(self, body, raw, others=None, **kw):
        return look.snippet(body, raw, None, others=others, **kw)[0]

    def test_only_what_stands_beside_the_name(self):
        body = "Zorbello was fine. The steak at Quillfin was a joke. Never again. Zorbello has the better wine."
        self.assertEqual(self.snippet(body, "Zorbello", ["Quillfin"]), "Zorbello was fine. … Zorbello has the better wine.")
        self.assertNotIn("Zorbello", self.snippet(body, "Quillfin", ["Zorbello"]))
        self.assertIn("Never again", self.snippet(body, "Quillfin", ["Zorbello"]))
        # Of itself, a longer or a shorter name is no other place.
        self.assertEqual(self.snippet("Zorbello Bar is fun. Loud too.", "Zorbello", ["Zorbello Bar"]), "Zorbello Bar is fun. Loud too.")

    def test_a_long_comment_is_cut_around_the_name(self):
        body = "Something else entirely. " * 40 + "Zorbello is the one. " + "And more of that. " * 40
        text = self.snippet(body, "Zorbello")
        self.assertIn("Zorbello is the one.", text)
        self.assertLess(len(text), look.SNIPPET + 10)
        self.assertTrue(text.startswith("… ") and text.endswith(" …"))
        self.assertLess(len(self.snippet("x" * 5000, "Zorbello")), look.SNIPPET + 10)
        self.assertEqual(self.snippet("", "Zorbello"), "")

    def test_a_link_shows_its_words(self):
        self.assertEqual(self.snippet("Go to [Zorbello](https://example.com/z).", "Zorbello"), "Go to Zorbello.")

    def test_a_bare_name_is_told_from_a_description(self):
        self.assertTrue(look.snippet("Zorbello, easily", "Zorbello")[2])
        self.assertFalse(look.snippet("Zorbello has the best crust anywhere in town", "Zorbello")[2])

    def test_the_first_line_of_a_place_and_its_addresses(self):
        """Which branch is in which area is not on record, so only a single
        address stands beside the area as if it were there."""
        def head(*at, area="Astoria"):
            return look.head({"kind": "Thai", "area": area, "boroughs": ["Queens"], "seems": None, "at": list(at), "gone": False, "closed": False,
                              "is_chain": False, "details": {"price_tier": "$$"}})
        self.assertEqual(head("12 ELM STREET"), "Thai, Astoria, $$, 12 Elm Street")
        self.assertEqual(head(), "Thai, Astoria by what people say, $$")
        self.assertEqual(head("1 A St", "2 B St", area=None), "Thai, Queens by what people say, $$, 2 branches: 1 A St; 2 B St")
        self.assertEqual(head("1 A St", "2 B St", "3 C St", "4 D St"),
                         "Thai, Astoria by what people say, $$, 4 branches: 1 A St; 2 B St; 3 C St and more")

    def test_a_quote_that_does_not_name_its_place_says_whom_else_it_may_mean(self):
        r = {"raw": "Zorbello", "others": ["quillfin", "Quillfin", "Zorbello"]}
        self.assertEqual(look.besides("Under $75 a person.", r), " (the comment also names Quillfin: it may mean that one)")
        self.assertEqual(look.besides("Zorbello is under $75 a person.", r), "")
        self.assertEqual(look.besides("Under $75 a person.", {"raw": "Zorbello", "others": []}), "")
        self.assertEqual(look.besides("Under $75 a person.", {"raw": "Zorbello"}), "")
        self.assertIn("names A, B, C: it", look.besides("Fine.", {"raw": "Zorbello", "others": list("ABCDE")}))

    def test_changes_and_what_only_sounds_like_one(self):
        def change(text):
            return bool(look.CHANGED.search(look.HOURLY.sub(" ", text)))
        for text in ("it closed for good", "they moved to Queens", "new owners since May", "it burned down", "it reopened last month"):
            self.assertTrue(change(text), text)
        for text in ("closed on Mondays", "they close at ten", "open for lunch", "we moved recently", "I closed the tab"):
            self.assertFalse(change(text), text)

    def test_what_a_short_reply_answers(self):
        self.assertEqual(look.answering({"parent": "Is  it any good?"}), ' (answering: "Is it any good?")')
        for parent in (None, "", "[deleted]", "[removed]"):
            self.assertEqual(look.answering({"parent": parent}), "")
        self.assertLess(len(look.answering({"parent": "word " * 100})), 140)

    def test_hours(self):
        self.assertEqual(look.hours({d: ["09:00-17:00"] for d in look.DAYS}), "Mon-Sun 09:00-17:00")
        self.assertEqual(look.hours('{"sat": ["18:00-02:00"]}'), "Mon-Fri closed, Sat 18:00-02:00, Sun closed")

    def test_a_reply_lists_each_id_once(self):
        self.assertEqual(look.Reply("x", ["a", "b", "a"]).ids, ["a", "b"])


# --------------------------------------------------------------- arguments and deadline
class Arguments(unittest.TestCase):
    def test_whole_numbers(self):
        self.assertEqual([common.arg_int(a, "n", 5, 1, 9) for a in ({}, {"n": None}, {"n": 3}, {"n": 4.0})], [5, 5, 3, 4])
        for v in (True, "3", 2.5, 0, 10):
            with self.subTest(v=v), self.assertRaises(ValueError):
                common.arg_int({"n": v}, "n", 5, 1, 9)

    def test_a_date_is_the_whole_of_what_it_names(self):
        for v, start, end in (("2026", "2026-01-01", "2027-01-01"), ("2026-12", "2026-12-01", "2027-01-01"), ("2026-02-28", "2026-02-28", "2026-03-01")):
            self.assertEqual((str(common.arg_date({"d": v}, "d")), str(common.arg_date({"d": v}, "d", end=True))), (start, end))
        for v in ("2026-13", "26", "yesterday", "2026-02-30", " ", 2026):
            with self.subTest(v=v), self.assertRaises(ValueError):
                common.arg_date({"d": v}, "d")


class FakeCursor:
    def __init__(self, log):
        self.log = log

    def execute(self, sql, params=None):
        self.log.append(sql)

    def close(self):
        pass


class Deadline(unittest.TestCase):
    """A call's deadline holds for every statement and for the wait before."""

    def statements(self, call, *sql):
        log = []
        conn = mock.Mock()
        conn.cursor.side_effect = lambda *a, **k: FakeCursor(log)
        bc = common._Bounded(conn, call)
        for s in sql:
            with bc.cursor() as cur:
                cur.execute(s)
        return [int(re.match(r"set statement_timeout = (\d+); ", s)[1]) for s in log]

    def test_each_statement_gets_the_time_left_then(self):
        call = ctx(5)
        first = self.statements(call, "select 1")[0]
        call.deadline -= 3                                      # three seconds pass
        second = self.statements(call, "select 2")[0]
        self.assertTrue(4000 < first <= 5000, first)
        self.assertTrue(1000 < second <= 2000, second)
        call.deadline -= 1.9
        with self.assertRaises(common.OutOfTime):
            self.statements(call, "select 3")

    def test_no_statement_outlasts_the_pools_own_timeout(self):
        self.assertEqual(self.statements(ctx(600), "select 1"), [common.appdb.STATEMENT_TIMEOUT_MS])

    def test_the_wait_for_a_connection_is_bounded_by_the_deadline(self):
        waits = []

        @contextmanager
        def no_connection(wait):
            waits.append(wait)
            raise common.appdb.PoolTimeout()
            yield                                              # pragma: no cover
        with mock.patch.object(common, "pooled", no_connection), self.assertRaisesRegex(ValueError, "busy"):
            with common.bounded(ctx(1.5)):
                pass
        self.assertLess(waits[0], 1.5)

    def test_a_full_pool_gives_up_at_the_wait_given(self):
        taken = threading.BoundedSemaphore(1)
        taken.acquire()
        with mock.patch.object(common.appdb, "open_pool"), mock.patch.object(common.appdb, "_slots", taken):
            start = time.monotonic()
            with self.assertRaises(common.appdb.PoolTimeout), common.pooled(0.1):
                pass
        self.assertLess(time.monotonic() - start, 1.0)

    def test_asks_share_of_the_pool_is_given_back(self):
        with mock.patch.object(common, "_db_slots", threading.BoundedSemaphore(1)) as slots, \
                mock.patch.object(common.appdb, "connection", side_effect=RuntimeError("no database")):
            for _ in range(2):
                with self.assertRaises(RuntimeError), common.pooled(0.1):
                    pass
            self.assertTrue(slots.acquire(blocking=False))


if __name__ == "__main__":
    unittest.main()
