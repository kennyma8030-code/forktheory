"""What the notes on a mention say of the place itself (app/heard.py)."""

import unittest

from app.heard import ALL_NIGHT, EASY, LACKS, LOUD, NO_SEATS, PACKED, QUIET, SIT_DOWN, TASTING_ONLY, TOURISTY, UNTIL, hears


def said(*texts):
    return hears([{"about": "tip", "text": t} for t in texts])


class Hears(unittest.TestCase):
    def test_how_a_place_is(self):
        for text, word in (("very loud inside", LOUD), ("quiet enough to talk", QUIET), ("always packed", PACKED),
                           ("no wait on a weeknight", EASY), ("very touristy", TOURISTY), ("tasting menu only", TASTING_ONLY),
                           ("sit down restaurant", SIT_DOWN), ("no seating", NO_SEATS)):
            self.assertIn(word, said(text), text)

    def test_the_hour_somebody_was_fed(self):
        self.assertIn(UNTIL + "2", said("open until 2am"))
        self.assertIn(ALL_NIGHT, said("open 24 hours"))

    def test_the_hour_of_a_booking_is_not_one(self):
        for text in ("reservations drop at midnight on resy", "tables released online at 12am", "used to be open until 4am"):
            self.assertFalse([w for w in said(text) if w.startswith(UNTIL) or w == ALL_NIGHT], text)

    def test_what_they_do_not_have(self):
        self.assertTrue([w for w in said("does not have lobster rolls") if w.startswith(LACKS)])

    def test_nothing_is_heard_in_nothing(self):
        for notes in (None, [], [{}], [{"about": "tip"}], [{"text": None}], [{"text": ""}], "words"):
            self.assertEqual(list(hears(notes)), [])


if __name__ == "__main__":
    unittest.main()
