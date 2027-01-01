"""Reading a query without a model (app/reading.py) over a small made-up city.

Every case is one thing people do in a search box: rule something out, say an
area by its nickname, misspell, name a place or ask for one like it.
"""

import datetime
import unittest
from unittest import mock

import subreddits
from app import geo, reading
from app.meaning import Meaning
from app.search import Term, Vocabulary, fold, name_key

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
WEEK = {d: ["11:00-22:00"] for d in DAYS}
LATE = {d: ["17:00-04:00"] for d in DAYS}


def place(key, people=50, cuisine=None, boroughs=(), chain=False):
    return {"entity_key": key, "official_name": None, "aliases": [], "people": people, "cuisine": cuisine,
            "boroughs": list(boroughs), "is_chain": chain}


def city():
    places = [place(f"italian {i}", cuisine="Italian", boroughs=["Brooklyn"] if i % 2 else ["Manhattan"]) for i in range(20)]
    places += [place(f"sushi {i}", cuisine="Japanese", boroughs=["Manhattan"]) for i in range(20)]
    places += [place(f"taverna {i}", cuisine="Greek") for i in range(5)]
    places += [place("via carota", 900), place("via carotta", 3), place("minetta tavern", 700), place("ippudo", 500),
               place("ippudo 5th ave", 4), place("ichiran", 400), place("home", 60), place("shut cafe", 40),
               place("greek astoria", 12), place("starbucks", 80, chain=True), place("tatiana", 600), place("tadhana", 25),
               place("best sushi", 60), place("astoria", 45), place("ramen", 6), place("burst", 90), place("tranquil", 16)]
    places += [place(f"sweet {i}", cuisine="Bakery Products/Desserts") for i in range(6)] + [place(f"pie {i}", cuisine="Pizza") for i in range(12)]
    areas = [(f"italian {i}", "west village") for i in range(10)] + [(f"sushi {i}", "williamsburg") for i in range(10)]
    areas += [(f"taverna {i}", "astoria") for i in range(5)]
    extra = {"price": {"italian 0": 4, "italian 12": 4, "italian 1": 1, "sushi 0": 3},
             "hours": {**{f"italian {i}": WEEK for i in range(12)}, **{f"sushi {i}": LATE for i in range(10)}},
             "pinned": {}, "closed": {"shut cafe": [9, 12], "ichiran": [3, 300], "burst": [8, 12, 1, 4]},
             "heard": {"loud": {"italian 3": 5, "italian 5": 1, "italian 6": 4}, "quiet": {"italian 6": 9}, "packed": {"via carota": 60},
                       "tasting menu only": {"sushi 7": 9}, "does not have birria tacos": {"sushi 4": 2, "sushi 12": 3},
                       "does not have birria tacos broth": {"sushi 5": 4}, "open until 2": {"taverna 1": 1}}}
    posts = {"omakase": [(f"sushi {i}", 40) for i in range(5)], "romantic": [("italian 3", 30)],
             "vegan": [(f"italian {i}", 25) for i in range(9)], "fine dining": [("sushi 7", 45)],
             "food truck": [("taverna 2", 30)], "sit down": [("taverna 3", 9)], "burger": [("pie 1", 20), ("pie 2", 40)], "smash burger": [("pie 1", 9), ("pie 2", 4)], "birria tacos": [("sushi 4", 3), ("sushi 12", 1)], "soup dumplings": [("sushi 4", 3), ("sushi 12", 1)]}
    rows = {"places": places, "areas": [{"entity_key": k, "term": t, "n": 9} for k, t in areas], "extra": extra}
    m = Meaning(subreddits.HOME, rows, lambda term: posts.get(term, []))
    names, labels = {}, {}
    for p in sorted(places, key=lambda p: -p["people"]):
        names.setdefault(name_key(p["entity_key"]), p["entity_key"])
        labels[p["entity_key"]] = p["entity_key"].title()

    def terms(kind, found):
        return {fold(t): Term(kind, t, n) for t, n in found}
    text = {"tag": terms("tag", (("omakase", 900), ("romantic", 300), ("live music", 50), ("crowded", 20), ("cozy", 90))),
            "dish": terms("dish", (("sushi", 5000), ("ramen", 4000), ("soup dumplings", 400), ("birria tacos", 300),
                                   ("burger", 900), ("smash burger", 60), ("salt and pepper shrimp", 40)))}
    vocab = Vocabulary(sub=subreddits.HOME, version=1, terms={"cuisine": {}, "area": {}, **text}, names=names,
                       labels=labels, boroughs=["Brooklyn", "Manhattan"])
    return reading.Lexicon(vocab, m)


LX = city()


def read(q, now=(4, "20:00")):
    return reading.read(q, LX, now)


def named(fs):
    return [(kind, label) for kind, label, _ in fs]


def keys_of(fs, kind):
    return next(keys for k, _, keys in fs if k == kind)


class Reading(unittest.TestCase):
    def test_cuisine_and_area_are_filters_and_leave_no_text(self):
        r = read("best italian in the west village")
        self.assertEqual(named(r.include), [("cuisine", "Italian"), ("area", "West Village")])
        self.assertEqual((r.text, r.exclude), ("", []))

    def test_what_is_ruled_out_is_never_asked_for(self):
        for q in ("date night, not italian", "anything but italian", "no italian please",
                  "somewhere romantic that isn't italian", "sick of italian", "sushi or ramen but not italian"):
            r = read(q)
            self.assertIn(("cuisine", "Italian"), named(r.exclude), q)
            self.assertNotIn(("cuisine", "Italian"), named(r.include), q)

    def test_an_exclusion_reaches_over_or_but_not_over_a_comma(self):
        r = read("sushi not in brooklyn or williamsburg")
        self.assertEqual(sorted(named(r.exclude)), [("area", "Brooklyn"), ("area", "Williamsburg")])
        r = read("not italian, japanese")
        self.assertEqual((named(r.exclude), named(r.include)), ([("cuisine", "Italian")], [("cuisine", "Japanese")]))

    def test_ruling_out_a_place_rules_out_its_doubles(self):
        r = read("ramen besides ippudo and ichiran")
        self.assertEqual(r.text, "ramen")
        self.assertEqual(frozenset().union(*(keys for _, _, keys in r.exclude)), {"ippudo", "ippudo 5th ave", "ichiran"})

    def test_a_not_that_rules_nothing_out(self):
        for q in ("not sure, italian maybe", "why not italian", "not just italian"):
            self.assertEqual(read(q).exclude, [], q)

    def test_not_pricey_is_a_price(self):
        r = read("italian not too pricey")
        self.assertIn("italian 0", keys_of(r.exclude, "price"))

    def test_like_a_place_is_not_the_place(self):
        for q in ("like via carota but cheaper", "somewhere similar to via carota", "via carota vibes",
                  "if i love via carota where else"):
            r = read(q)
            self.assertEqual((r.similar, r.place), ("via carota", None), q)

    def test_names(self):
        self.assertEqual(read("via carota").place, "via carota")
        self.assertEqual(read("minneta tavern").place, "minetta tavern")
        # The few who misspelled it made a place of their own: both are shown.
        r = read("via carotta")
        self.assertEqual(named(r.include), [("restaurant", "Via Carota"), ("restaurant", "Via Carotta")])
        self.assertIn("only 3 people wrote “Via Carotta”", r.notes[0])
        # A name ten people use, or one with a licence, is nobody's slip.
        self.assertEqual(read("tadhana").place, "tadhana")

    def test_praise_and_a_dish_is_a_wish_and_no_name(self):
        for q in ("best sushi", "the best sushi", "best sushi in williamsburg", "best sushi, not ippudo"):
            r = read(q)
            self.assertIsNone(r.place, q)
            self.assertEqual(r.text or named(r.include)[0][1], "Sushi" if not r.text else "sushi", q)
        self.assertIn("There is also a place called Best Sushi.", read("best sushi").notes)
        self.assertEqual(read("is best sushi any good").place, "best sushi")

    def test_a_name_that_is_also_a_wish_comes_first(self):
        r = read("astoria")
        self.assertEqual((r.place, r.also, named(r.include)), (None, "astoria", [("area", "Astoria")]))
        self.assertIn("comes first", r.notes[0])
        # A handful of people's name for a place does not stand before a dish everybody means.
        self.assertIsNone(read("ramen").also)
        self.assertIsNone(read("astoria sushi").also)

    def test_names_in_a_question_shortened_and_misspelled(self):
        for q, key in (("is home any good", "home"), ("thoughts on ippudo?", "ippudo"), ("has anyone been to minetta tavern", "minetta tavern"),
                       ("ichiran menu", "ichiran"), ("is ichirran worth the hype", "ichiran")):
            self.assertEqual(read(q).place, key, q)
        # The dish and the cuisine stay what they are in the same words.
        for q in ("is sushi any good", "best sushi", "italian menu"):
            self.assertIsNone(read(q).place, q)

    def test_a_word_that_is_also_a_name_stays_a_word(self):
        self.assertIsNone(read("sushi").place)
        self.assertIsNone(read("cozy home cooking").place)
        self.assertEqual(named(read("greek astoria").include), [("cuisine", "Greek"), ("area", "Astoria")])

    def test_what_is_dismissed_after_it_is_named(self):
        for q in ("ramen but ippudo is out", "ippudo aside, ramen", "never again ippudo, somewhere for ramen", "ramen, neither ippudo nor ichiran"):
            r = read(q)
            self.assertIn("ippudo", keys_of(r.exclude, "restaurant"), q)
            self.assertIsNone(r.place, q)
        r = read("williamsburg is too expensive, where instead")
        self.assertEqual((named(r.include), named(r.exclude)), ([], [("area", "Williamsburg")]))

    def test_sums_in_words(self):
        for q, label in (("dinner thirty a head", "over $30"), ("omakase sub 100", "over $100"), ("wine bar 40ish each", "over $40"),
                         ("about 150 for the two of us", "over $75"), ("sushi 25pp", "over $25"), ("up to 60 per person", "over $60")):
            self.assertIn(("price", label), named(read(q).exclude), q)
        for q in ("two kids under five", "within 10 minutes", "open past 11", "party of 12"):
            self.assertNotIn("price", dict(named(read(q).exclude)), q)

    def test_areas_written_short_or_with_a_slip(self):
        for q in ("italian west vlg", "italian w village", "italian west vilage"):
            self.assertIn(("area", "West Village"), named(read(q).include), q)

    def test_a_common_word_is_no_slip_for_a_street(self):
        """"Which places in chicago have lines" names no Chicago Ave."""
        with mock.patch.dict(LX.areas, {"chicago ave": "chicago ave"}):
            said = "places in chicago have lines".split()
            self.assertEqual(reading._area_slips(said, LX), (said, []))
            self.assertEqual(reading._area_slips("thai chicago avr".split(), LX), (["thai", "chicago", "ave"], [("avr", "ave")]))

    def test_what_a_name_among_other_words_is_there_for(self):
        for q in ("ippudo is always packed, what else", "a sibling of ippudo", "ippudo but i can sit down", "next best thing after ippudo",
                  "is there an ippudo in astoria", "ippudo is my favorite. more like it"):
            r = read(q)
            self.assertEqual((r.similar, r.place), ("ippudo", None), q)
        for q in ("minetta tavern dress code", "is minetta tavern good for a vegetarian"):
            self.assertEqual(read(q).place, "minetta tavern", q)
        self.assertEqual(named(read("ippudo or ichiran").include), [("restaurant", "Ippudo"), ("restaurant", "Ichiran")])

    def test_what_they_just_had_or_say_not_to_name(self):
        for q in ("williamsburg but we did italian last night", "we had italian yesterday, dinner in williamsburg", "italian doesnt count. dinner in williamsburg"):
            r = read(q)
            self.assertIn(("cuisine", "Italian"), named(r.exclude), q)
            self.assertEqual(named(r.include), [("area", "Williamsburg")], q)
        r = read("ramen, dont tell me ippudo or ichiran")
        self.assertEqual([k for k, _, _ in r.exclude], ["restaurant", "restaurant"])
        self.assertNotIn("cuisine", dict(named(read("we had a great dinner last night, want ramen").exclude)))

    def test_a_correction_takes_the_place_of_what_was_said(self):
        self.assertEqual(named(read("italian in astoria, sorry i meant west village").include), [("cuisine", "Italian"), ("area", "West Village")])

    def test_where_somebody_comes_from_is_no_wish(self):
        self.assertEqual(named(read("visiting from italy, ramen in williamsburg").include), [("area", "Williamsburg")])

    def test_an_allergy_comes_with_a_word_of_care(self):
        self.assertTrue(any("ask the restaurant" in n for n in read("shellfish allergy ramen").notes))

    def test_what_is_ordered_at_a_place_tells_its_price(self):
        # "sushi 7" has no known price and is called fine dining; "italian 5" neither.
        dear = keys_of(read("cheap sushi").exclude, "price")
        self.assertIn("sushi 7", dear)
        self.assertNotIn("italian 5", dear)

    def test_misspelled_words(self):
        r = read("omikase in willamsburg")
        self.assertEqual((named(r.include), r.text), ([("area", "Williamsburg")], "omakase"))
        self.assertEqual(r.fixed, [("omikase", "omakase"), ("willamsburg", "williamsburg")])

    def test_cheap_leaves_out_what_is_known_or_said_to_be_dear(self):
        dear = keys_of(read("cheap sushi").exclude, "price")
        self.assertEqual(dear & {"italian 0", "italian 1", "sushi 0", "sushi 7", "sushi 9"}, {"italian 0", "sushi 0", "sushi 7"})
        self.assertIn(("price", "over $20"), named(read("dinner under $20").exclude))
        self.assertNotIn("price", dict(named(read("table for 2").exclude)))

    def test_open_now_keeps_to_known_hours(self):
        keys = keys_of(read("sushi open now", (4, "23:30")).include, "hours")
        self.assertEqual(keys, {f"sushi {i}" for i in range(10)})

    def test_late_leaves_out_only_the_ones_known_to_close(self):
        shut = keys_of(read("late night sushi").exclude, "hours")
        self.assertIn("italian 0", shut)
        self.assertNotIn("sushi 15", shut)            # nothing is known of its hours

    def test_a_diet_filters_only_where_enough_places_are_left(self):
        self.assertIn(("diet", "vegan"), named(read("vegan").include))
        r = read("vegan sushi in williamsburg")
        self.assertNotIn(("diet", "vegan"), named(r.include))
        self.assertIn("vegan", r.text)

    def test_a_cuisine_nobody_has_becomes_words(self):
        r = read("hungarian")
        self.assertEqual((r.include, r.text), ([], "Hungarian food"))
        self.assertIn("No Hungarian places are known here", r.notes[0])

    def test_a_thin_fact_does_not_push_out_the_dish(self):
        # Ten sushi places are open late, five of them known for omakase: too few to keep to.
        self.assertIn(("hours", "open late"), named(read("somewhere open late").include))
        self.assertNotIn(("hours", "open late"), named(read("late night omakase").include))

    def test_one_wish_carries_every_tag_that_says_it(self):
        r = read("dog ok patio")
        self.assertEqual(r.terms[0], ("dog friendly",))
        self.assertIn("outdoor seating", r.terms[1])

    def test_closed_for_good(self):
        self.assertEqual(LX.m.gone, {"shut cafe"})

    def test_one_thread_does_not_close_a_place(self):
        self.assertNotIn("burst", LX.m.gone)
        self.assertEqual(read("shut cafe").place, "shut cafe")
        self.assertEqual(read("shut cafe").notes, ["Commenters say Shut Cafe has closed."])

    def left_out(self, q, label):
        return next((keys for _, name, keys in read(q).exclude if name == label), None)

    def test_what_speaks_against_a_wish_leaves_a_place_out(self):
        # Four call the other loud too, and nine quiet; one voice in fifty is none.
        self.assertEqual(self.left_out("quiet italian", "loud"), {"italian 3"})
        self.assertEqual(self.left_out("italian that isn't loud", "loud"), {"italian 3"})
        self.assertIsNone(self.left_out("italian", "loud"))
        self.assertIn("sushi 7", self.left_out("sushi a la carte", "tasting menu only"))
        self.assertIn("via carota", self.left_out("like minetta tavern but easier to get into", "packed"))

    def test_nobody_is_sent_to_a_truck_for_an_anniversary(self):
        self.assertIn("taverna 2", self.left_out("greek for our anniversary", "counter service"))
        self.assertNotIn("taverna 3", self.left_out("sit down greek", "counter service"))
        self.assertIsNone(self.left_out("birthday cake", "counter service"))
        self.assertIn("taverna 2", self.left_out("greek, not a cart", "cart"))

    def test_where_somebody_ate_at_that_hour(self):
        m = LX.m
        self.assertEqual((m.until("01:00"), m.until("02:00"), m.until("03:00")), ({"taverna 1"}, {"taverna 1"}, frozenset()))

    def test_who_names_the_dish(self):
        self.assertEqual(read("soup dumplings").tell[0], {"sushi 4", "sushi 12"})
        self.assertEqual(read("cozy").tell, [])
        self.assertEqual(read("sushi in williamsburg").tell, [])

    def test_a_place_like_another_is_of_its_kind(self):
        with mock.patch.object(reading, "KIND", 10):
            r = read("like italian 12")
        self.assertEqual(r.similar, "italian 12")
        self.assertTrue({"sushi 1", "taverna 1", "italian 1"} <= r.unlike)       # italian 1 costs a quarter
        self.assertNotIn("italian 2", r.unlike)

    def test_a_vegetarian_place_is_that_before_its_cuisine(self):
        with mock.patch.object(reading, "KIND", 5):
            r = read("like italian 0")
        self.assertIn("italian 15", r.unlike)
        self.assertNotIn("italian 2", r.unlike)

    def test_not_a_bakery_leaves_out_those_with_the_licence(self):
        r = read("dinner, not a bakery")
        self.assertIn(("cuisine", "Bakery"), named(r.exclude))
        self.assertIn("sweet 0", keys_of(r.exclude, "cuisine"))

    def test_without_the_crowds_leaves_out_the_packed(self):
        self.assertEqual(self.left_out("dinner without the crowds", "packed"), {"via carota"})

    def test_an_ordinary_word_is_no_name_inside_a_sentence(self):
        self.assertIsNone(read("a tranquil spot to read").place)
        self.assertEqual(read("tranquil").place, "tranquil")

    def test_pizza_but_not_a_slice_joint_is_after_pizza(self):
        r = read("pizza, but not a slice joint")
        self.assertIn(("cuisine", "Pizza"), named(r.include))
        self.assertNotIn(("cuisine", "Pizza"), named(r.exclude))

    def test_a_dish_that_more_people_miss_than_find(self):
        # Two say sushi 4 no longer has them and three that it has; at sushi
        # 12 one has them and three did not find any.
        r = read("birria tacos")
        self.assertEqual({"sushi 4", "sushi 12"} & r.unlike, {"sushi 12"})
        self.assertNotIn("sushi 12", r.tell[0])
        # Who lacks the bread that goes with it does not lack the dish.
        self.assertNotIn("sushi 5", r.unlike)

    def test_not_that_kind_of_a_food(self):
        # Nobody calls pie 1 "smash"; what they say is "smash burger".
        r = read("burger, not smash")
        gone = keys_of(r.exclude, "tag")
        self.assertIn("pie 1", gone)
        self.assertNotIn("pie 2", gone)             # one in ten who name its burger

    def test_a_portion_and_a_pie(self):
        self.assertEqual(read("a slice of cheesecake").include, [])
        self.assertIn("by the slice", read("slice of pizza").text)

    def test_search_data_without_the_notes_still_reads(self):
        rows = {"places": [place("a", 90)], "areas": [], "extra": {"price": {}, "hours": {}, "pinned": {}, "closed": {}}}
        m = Meaning(subreddits.HOME, rows, lambda term: ())
        self.assertEqual((m.spoiled("loud"), m.spoiled("counter"), m.until("02:00")), (frozenset(),) * 3)

    def test_a_neighborhood_that_holds_two_names(self):
        def areas(sub, pinned, said=()):
            rows = {"places": [place(k, 90) for k in pinned], "areas": [{"entity_key": k, "term": t, "n": 9} for k, t in said],
                    "extra": {"price": {}, "hours": {}, "pinned": pinned, "closed": {}}}
            with mock.patch.object(geo, "_LOCATIONS", {}):
                return Meaning(sub, rows, lambda term: ())
        # One area under two names is that area, whichever is typed.
        m = areas("FoodSanDiego", {"a": "Convoy / Kearny Mesa", "b": "Hillcrest"})
        self.assertEqual({m.area_words[w] for w in ("convoy", "kearny mesa")}, {"convoy"})
        self.assertEqual((m.areas["convoy"], m.area_label["convoy"]), ({"a"}, "Convoy / Kearny Mesa"))
        # Two areas in one: the half people name keeps its own places, and the
        # half nobody has named is the whole.
        m = areas("denverfood", {"a": "RiNo / Five Points", "b": "RiNo / Five Points"}, [("a", "rino")])
        self.assertEqual(m.areas[m.area_words["rino"]], {"a"})
        self.assertEqual(m.areas[m.area_words["five points"]], {"a", "b"})
        self.assertEqual(m.areas[m.area_words["rino five points"]], {"a", "b"})
        # Austin had its names before, and a half is no area there.
        self.assertNotIn("slaughter", areas("austinfood", {"a": "Dittmar / Slaughter"}).area_words)

    def test_a_time_that_is_ruled_out(self):
        r = read("sushi not open late")
        self.assertEqual(named(r.exclude), [("hours", "open late")])
        self.assertIn("sushi 0", keys_of(r.exclude, "hours"))
        self.assertNotIn("italian 0", keys_of(r.exclude, "hours"))
        for q in ("sushi not open now", "sushi not sunday"):
            r = read(q)
            self.assertEqual((named(r.include), named(r.exclude)), ([], []), q)
            self.assertTrue(r.ignored, q)

    def test_a_not_that_belongs_to_the_sentence(self):
        for q in ("i have not had good sushi", "i havent found any decent sushi", "cant find good sushi"):
            r = read(q)
            self.assertEqual((r.text, named(r.exclude), r.ignored), ("sushi", [], []), q)
        r = read("sushi not far from astoria")
        self.assertEqual((named(r.include), named(r.exclude)), ([("area", "Astoria")], []))

    def test_any_sum_is_a_sum(self):
        for q in ("dinner under $20...", "sushi for $1.50.", "sushi $1.2.3", "sushi under $", "sushi $,", "$٣ sushi", "$²"):
            read(q)
        self.assertIn(("price", "over $1.50"), named(read("sushi for $1.50.").exclude))

    def test_a_reader_that_fails_still_answers(self):
        from unittest import mock
        with mock.patch.object(reading, "_read", side_effect=ValueError), self.assertLogs("uvicorn.error"):
            self.assertEqual(read("the best sushi in astoria").text, "sushi astoria")

    def test_nothing_breaks_it(self):
        for q in ("", "   ", "???", "not", "no", "like", "$", "under", "near", "$$$$$", "not not not", "🍣", "a" * 200,
                  "or or or", "24", "open", "within", "24/7", "w/", "under $", "like like via carota", "not in", "except"):
            read(q)


class Clock(unittest.TestCase):
    def test_summer_time(self):
        def at(*t):
            return reading.clock("America/New_York", datetime.datetime(*t))
        self.assertEqual(at(2027, 3, 14, 6, 59), (6, "01:59"))
        self.assertEqual(at(2027, 3, 14, 7, 0), (6, "03:00"))
        self.assertEqual(at(2026, 11, 1, 5, 59), (6, "01:59"))
        self.assertEqual(at(2026, 11, 1, 6, 0), (6, "01:00"))
        self.assertEqual(reading.clock("America/Los_Angeles", datetime.datetime(2026, 12, 27, 7, 0)), (5, "23:00"))

    def test_every_city_has_a_clock(self):
        from app import narrow
        self.assertLessEqual(set(narrow.ZONES.values()), set(reading.BEHIND))


if __name__ == "__main__":
    unittest.main()
