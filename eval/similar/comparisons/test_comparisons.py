"""The parts of the comparisons method that are pure logic."""

import sys
from collections import namedtuple
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import gain  # noqa: E402
import kinds  # noqa: E402
import names  # noqa: E402
import rank  # noqa: E402
import twins  # noqa: E402

Row = namedtuple("Row", "person kind")


def test_names_are_written_the_way_the_pipeline_writes_them():
    assert names.normalize("Joe's Pizza") == "joes pizza"
    assert names.normalize("L'Artusi") == "lartusi"


def test_a_person_counts_once_for_the_most_telling_thing_they_said():
    by, score = rank.tallied([Row("a", "chose"), Row("a", "ranked"), Row("a", "ranked"), Row("b", "like")], rank.WORTH)
    assert by == {"ranked": 1, "like": 1}
    assert abs(score - 1.3) < 1e-9


def test_a_sort_with_no_worth_is_not_counted():
    assert rank.tallied([Row("a", "asked in text")], rank.WIDER) == ({}, 0)


def test_one_person_is_enough_between_like_places_and_not_between_unlike_ones():
    assert rank.chance(0.8, 0.4) > rank.ENOUGH > rank.chance(0.8, 0.02)
    assert rank.chance(5, 0.2) > rank.chance(1, 0.2)
    assert rank.chance(1, None) < rank.ENOUGH


def test_saying_nothing_is_not_being_unlike():
    assert kinds.alike({}, {"ramen": 1.0}) is None
    assert kinds.alike({"ramen": 1.0}, {"pizza": 1.0}) == 0


def test_two_spellings_of_one_place_are_told_from_two_places():
    assert twins.related("rubi rosa", "rubirosa") == "spacing"
    assert twins.related("riot", "riot bbq") == "same name"
    assert twins.related("smith wollinsky", "smith wollensky") == "misspelling"
    assert twins.related("joes pizza", "johns pizza") is None
    assert twins.related("thai diner", "thai villa") is None


def test_only_a_much_better_known_place_is_taken_for_the_real_one():
    pairs = {"slip": {"real": "misspelling"}, "real": {"slip": "misspelling"}}
    assert twins.known_self("slip", {"slip": 3, "real": 90}, pairs) == "real"
    assert twins.known_self("real", {"slip": 3, "real": 90}, pairs) is None
    assert twins.known_self("slip", {"slip": 40, "real": 90}, pairs) is None


def test_the_interval_holds_its_mean_and_shuts_when_every_seed_gains_alike():
    m, lo, hi = gain.interval([0.2, 0.0, 0.4, 0.6])
    assert lo <= m <= hi and lo < hi
    assert [round(x, 9) for x in gain.interval([0.2] * 5)] == [0.2] * 3
