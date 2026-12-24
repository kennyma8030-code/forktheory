"""The one line a list row shows, cut from a place's summary (app/brief.py).

The sentences are real ones from place_summaries, some shortened. No database:
it is text in, text out."""

import unittest

from fakes import ROOT  # noqa: F401  (puts the repo root on sys.path)

from app import brief


class Cut(unittest.TestCase):
    def check(self, summary, line):
        self.assertEqual(brief.cut(summary), line)

    def test_no_summary_no_line(self):
        for text in (None, "", "  \n "):
            self.assertIsNone(brief.cut(text))

    def test_a_short_first_sentence_is_the_line(self):
        self.check("Commenters are divided on Eataly. Many praise its counters.", "Commenters are divided on Eataly.")

    def test_a_long_one_ends_at_a_clause(self):
        self.check("Commenters overwhelmingly praise Haldi in the Southlands area of Aurora as consistently good North "
                   "Indian food, with several calling the lamb tender and the service kind.",
                   "Commenters overwhelmingly praise Haldi in the Southlands area of Aurora as consistently good North "
                   "Indian food.")

    def test_a_short_summary_gives_its_first_sentence_whole(self):
        # The short ones never say "commenters", and begin with the detail.
        self.check("A gorgeous lounge upstairs from Eleven Madison Park, pouring cocktails that some rank above any "
                   "other bar's. The vegan food is good too, but the bill climbs fast.",
                   "A gorgeous lounge upstairs from Eleven Madison Park, pouring cocktails that some rank above any "
                   "other bar's.")
        self.check("The Ocean Beach California burrito starts fights: legit to fans, outright bad to detractors. Skip "
                   "the sauces.", "The Ocean Beach California burrito starts fights: legit to fans, outright bad to "
                                  "detractors.")

    def test_a_short_summary_that_says_only_closed_goes_on(self):
        self.check("Closed. It was the last place around still pulling noodles by hand. Dinner was cheap.",
                   "Closed. It was the last place around still pulling noodles by hand.")
        self.check("The Yonge and Eglinton branch has closed. Elsewhere, smoked meat piled high on rye.",
                   "The Yonge and Eglinton branch has closed. Elsewhere, smoked meat piled high on rye.")

    def test_a_long_first_sentence_loses_an_extra_but_never_the_other_side(self):
        self.check("Rochester-style garbage plates in Wheat Ridge that are close to the real thing and far tastier than "
                   "they look, plus wings that go toe to toe with the ones people drive to Buffalo for.",
                   "Rochester-style garbage plates in Wheat Ridge that are close to the real thing and far tastier than "
                   "they look.")
        split = ("Hand-milled pasta at special-occasion prices, and a real split over it: superb to some, bland and "
                 "overrated to others, with certain early fans saying the place has slipped.")
        self.check(split, split)

    def test_a_list_is_left_at_its_first_item(self):
        self.check("Commenters widely recommend Tigres Fuego in Redondo Beach, especially for its breakfast burritos, "
                   "carne asada, quesadillas and salsas, which many call the best in the South Bay.",
                   "Commenters widely recommend Tigres Fuego in Redondo Beach, especially for its breakfast burritos.")

    def test_a_list_of_describing_words_is_never_left_without_its_noun(self):
        line = brief.cut("Commenters mostly recommend Lost Well as a cheap, old-school Austin dive with good drink prices, "
                         "happy hour deals, pinball and a jukebox that a few single out as the best on the east side.")
        self.assertNotIn("as a cheap.", line)

    def test_describing_words_are_followed_to_what_they_describe(self):
        self.check("Commenters overwhelmingly recommend Raku, a udon shop with several locations, mainly for its chewy, "
                   "mochi-like noodles and dishes such as the niku (beef) udon, kitsune udon, and tatsuta-age.",
                   "Commenters overwhelmingly recommend Raku, a udon shop with several locations, mainly for its chewy, "
                   "mochi-like noodles and dishes.")

    def test_a_line_says_what_the_place_is_liked_for(self):
        self.check("Commenters overwhelmingly praise Mano's in Ridgewood, Queens, calling it one of the best slice shops in "
                   "the city and singling out its classic NY-style cheese slice, buffalo chicken slice, square slices, "
                   "and the manopella and sicilian.",
                   "Commenters overwhelmingly praise Mano's in Ridgewood, Queens, calling it one of the best slice shops.")
        self.check("Commenters overwhelmingly praise Salsa's in Queens. Several call its square slice the best in the "
                   "borough.", "Several call its square slice the best in the borough.")

    def test_a_full_stop_inside_a_name_does_not_end_the_sentence(self):
        self.check("Commenters widely recommend Jacob's & Co. Steakhouse on St. Clair. Some call it pricey.",
                   "Commenters widely recommend Jacob's & Co. Steakhouse on St. Clair.")
        self.check("Commenters mostly recommend Moreno Burger Co. Several praise its smoked burger.",
                   "Commenters mostly recommend Moreno Burger Co.")

    def test_a_divided_place_stays_divided_and_no_side_is_given_alone(self):
        self.check("Commenters are split on Zucker's, with many recommending it as a convenient, decent bagel and deli "
                   "option, especially its salt and chewy bagels, whitefish salad, and breakfast sandwiches.",
                   "Commenters are split on Zucker's.")
        self.check("Commenters are sharply divided on Tso, but criticism dominates: many say the food has declined over "
                   "the years, with smaller portions, higher prices, a delivery fee and tip charges.",
                   "Commenters are sharply divided on Tso, but criticism dominates.")

    def test_a_closed_place_is_said_to_be_closed(self):
        line = brief.cut("Foxface Natural, the small East Village restaurant that many remember for its raw fish, game "
                         "and wine list, appears to have closed, with commenters in 2026 asking whether it will reopen.")
        self.assertIn("closed", line)

    def test_the_verb_gets_what_it_needs(self):
        line = brief.cut("Commenters describe Recess, a Highlands beer garden and bar, as a patio spot for dogs and an "
                         "easy pick for a night out, with several naming the frozen drinks and the shaded tables.")
        self.assertIn(" as a patio spot", line)

    def test_the_subreddits_name_is_dropped(self):
        self.check("Commenters on r/austinfood are divided on El Arroyo. Its sign is loved.",
                   "Commenters are divided on El Arroyo.")

    def test_only_a_sentence_with_nowhere_to_stop_ends_in_dots(self):
        long = "Commenters " + "really " * 30 + "like it."
        line = brief.cut(long)
        self.assertTrue(line.endswith("…"))
        self.assertLessEqual(len(line), brief.LONG + 1)
        self.assertTrue(long.startswith(line[:-1]))

    def test_every_word_is_the_summarys_own(self):
        text = ("Commenters mostly praise Huafeng in Chinatown, especially its crispy pork belly, char siu and roast duck, "
                "with several calling it on par with or better than New Great Wall.")
        self.assertTrue(text.startswith(brief.cut(text)[:-1]))


if __name__ == "__main__":
    unittest.main()
