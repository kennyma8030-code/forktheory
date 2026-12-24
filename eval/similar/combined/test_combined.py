"""python -m pytest eval/similar/combined/test_combined.py"""

import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import closed  # noqa: E402
import combine  # noqa: E402

COLUMNS = ["seed", "match", "p_rank", "q_rank", "t_rank", "p_all", "q_score", "t_words", "t_topic", "f_together_worth", "c_people",
           "s_one", "m_one", "m_people"]


def pairs(*rows):
    base = dict(seed="s", p_rank=1, p_all=0.5, t_words=0, t_topic=0, s_one=0.2, m_one=0.2, m_people=10)
    return pd.DataFrame([{**base, **r} for r in rows], columns=COLUMNS)


def test_a_method_that_found_nothing_takes_nothing_away():
    d = pairs({"match": "a"}, {"match": "b", "q_score": 1.0})
    a, b = combine.lean(d)
    assert a == pytest.approx(0.5) and b == pytest.approx(0.64)


def test_one_dish_place_is_marked_down_only_beside_a_broader_one():
    cafe, shop = combine.lean(pairs({"match": "cookies", "s_one": 0.1, "m_one": 0.9}, {"match": "cookies", "s_one": 0.9, "m_one": 0.9}))
    assert cafe < shop == pytest.approx(0.5)


def test_a_dropped_method_takes_its_candidates_with_it():
    d = pairs({"match": "a"}, {"match": "b", "p_rank": None, "t_rank": 1}, {"match": "c", "p_rank": None, "q_rank": 1})
    assert list(combine.lean(d).notna()) == [True, False, True]


def test_choose_leaves_out_the_seed_and_names_a_place_once():
    d = pairs({"match": "s 2", "p_all": 0.9}, {"match": "joe", "p_all": 0.8, "m_people": 10}, {"match": "joes", "p_all": 0.7, "m_people": 90},
              {"match": "other", "p_all": 0.6})
    alias = {"s": 0, "s 2": 0, "joe": 1, "joes": 1, "other": 2}
    got = combine.choose(d, combine.lean(d), lambda a, b: alias[a] == alias[b], {"joe": 10, "joes": 90, "other": 10, "s 2": 10})
    assert [m for m, _ in got["s"]] == ["joes", "other"]


def said(*rows):
    """(day, person, status, timeframe)"""
    return pd.DataFrame([{"key": "x", "created_utc": f"2026-{d}", "person": p, "status": s, "timeframe": t or "current"} for d, p, s, t in rows])


def shut(*rows):
    return closed.is_closed(closed.counts(said(*rows)))


def test_one_report_and_silence_since_is_a_closing():
    assert shut(("01-01", "a", None, None), ("02-01", "b", "closed", "past"))


def test_a_rumour_that_people_eat_through_is_not():
    assert not shut(("02-01", "a", "closed", "past"), ("03-01", "b", None, None), ("03-02", "c", None, None))


def test_missing_it_counts_as_closed():
    assert shut(("02-01", "a", "closed", "past"), ("03-01", "b", None, "past"), ("03-02", "c", None, None))


def test_one_branch_of_a_busy_chain_is_not_the_chain():
    crowd = [("02-02", f"p{i}", None, None) for i in range(20)]
    assert not shut(("02-01", "a", "closed", "past"), *crowd, ("02-03", "b", "closed", "past"))


def test_two_people_saying_it_is_back_undo_a_closing_until_it_shuts_again():
    gone = [(f"02-0{i}", f"p{i}", "closed", "past") for i in range(1, 7)]
    back = [("05-01", "x", "opened", None), ("05-02", "y", "opened", None)]
    assert shut(*gone) and not shut(*gone, *back)
    assert shut(*gone, *back, *[(f"08-0{i}", f"q{i}", "closed", "past") for i in range(1, 4)])


def test_nobody_said_closed():
    assert not shut(("02-01", "a", None, "past"))


def test_one_persons_word_does_not_close_a_place_many_know():
    before = [("01-01", f"p{i}", None, None) for i in range(closed.ALONE)]
    assert not shut(*before, ("02-01", "a", "closed", "past"))
    assert shut(*before, ("02-01", "a", "closed", "past"), ("02-02", "b", "closed", "past"))
    assert shut(*before[:20], ("02-01", "a", "closed", "past"))
