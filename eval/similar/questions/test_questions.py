"""The logic of the questions method that can go wrong quietly.

    python -m pytest eval/similar/questions/test_questions.py
"""

import os
import sys
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "2")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import pytest  # noqa: E402
import scipy.sparse as sp  # noqa: E402

import data  # noqa: E402
import method  # noqa: E402
import names  # noqa: E402
import reasons  # noqa: E402

ALIKE = [("via carota", "via carotta"), ("tacos el gordo", "tacos el gordo chula vista"), ("los tacos", "los tacos no 1"),
         ("ccg", "cherry creek grill"), ("il buco", "il bucco"), ("milk bar", "milkbar"), ("engima", "enigma"), ("suarte", "suerte"),
         ("via carota", "carota via carota")]
OTHER = [("thai", "thai cafe"), ("atomic", "atomix"), ("ki sushi", "ko sushi"), ("joes pizza", "johns pizza"), ("pho dan", "pho van"), ("marcel", "marvel")]


@pytest.mark.parametrize("a,b", ALIKE[:-1])
def test_other_spellings_are_the_same_place(a, b):
    assert names.same(a, b) and names.same(b, a)


@pytest.mark.parametrize("a,b", OTHER)
def test_other_places_are_not(a, b):
    assert not names.same(a, b) and not names.same(b, a)


def test_the_fast_lookup_finds_what_the_rule_says():
    left = sorted({n for p in ALIKE + OTHER for n in p})
    got = names.pairs(left, left)
    for a in left:
        assert got[a] == {b for b in left if b != a and names.same(a, b)}, a


def test_a_place_is_in_a_title_only_by_its_own_words():
    assert data.in_title("lucali", "Is Lucali worth the wait?")
    assert not data.in_title("pizza", "Best pizza in town?")
    assert not data.in_title("rose", "Best rosewater desserts")


def test_words_in_a_title_are_used_once_longest_first():
    terms = {"soup dumpling", "soup", "dumpling", "date night"}
    assert data.found("Best soup dumplings for date night", terms) == ["soup dumpling", "date night"]


@pytest.mark.parametrize("title,gone", [("NYC restaurants I miss", True), ("If you could bring back one restaurant", True),
                                        ("What closes late near Penn?", False), ("Closest ramen to me", False),
                                        ("Best grilled octopus", False)])
def test_posts_about_closed_places(title, gone):
    t = pd.Series([title])
    assert bool((t.str.contains(data.GONE) & ~t.str.contains(data.CLOSING_TIME))[0]) == gone


def test_pick_leaves_out_the_seed_and_a_match_named_twice():
    cand = ["via carotta", "lartusi", "l artusi", "don angie"]
    same = names.pairs(["via carota"] + cand, cand)
    assert [cand[j] for j in method.pick("via carota", [0, 1, 2, 3], cand, same, 5)] == ["lartusi", "don angie"]
    assert len(method.pick("via carota", [0, 1, 2, 3], cand, same, 1)) == 1


def test_scales_are_set_by_the_first_few_and_silence_stays_silent():
    s = np.array([[10, 2, 2, 2, 2, 1.0], [0, 0, 0, 0, 0, 0]])
    got = method.by_top(s)
    assert got[0, 0] == pytest.approx(10 / 3.6) and not got[1].any()


class Toy(method.City):
    """Posts 0 and 1 ask for the same thing, 2 for another."""

    def __init__(self, a, near=0.8, **cfg):
        self.cfg, self.sub = {"shrink": 0.1, **cfg}, "toy"
        self.a, self.ac = sp.csr_matrix(np.array(a, np.float32)), None
        k = np.eye(3, dtype=np.float32)
        k[0, 1] = k[1, 0] = near
        self.k, self.cand = sp.csr_matrix(k), np.arange(len(a))


def scores(city):
    return np.vstack([s for _, s in city.scores()])


def test_similar_posts_join_places_that_never_share_one():
    s = scores(Toy([[1, 0, 0], [0, 1, 0], [0, 0, 1]]))
    assert s[0, 1] > 0 and s[0, 2] == 0


def test_a_place_named_everywhere_is_not_near_everything():
    s = scores(Toy([[1, 0, 0], [1, 0, 0], [1, 5, 5]], near=0.0))
    assert s[0, 1] > s[0, 2]


def test_many_small_links_beat_one_large_one():
    a = [[1, 1, 1], [3, 0, 0], [1, 1, 1]]
    plain, spread = scores(Toy(a, near=0, beta=0)), scores(Toy(a, near=0, beta=0, spread=0.5))
    assert plain[0, 1] == pytest.approx(plain[0, 2])
    assert spread[0, 2] > spread[0, 1]


def test_reasons_name_the_posts_that_carried_the_score():
    city = Toy([[2, 0, 1], [0, 2, 1], [0, 0, 1]])
    r = reasons.Reasons.__new__(reasons.Reasons)
    r.city, r.at, r.k, r.heft = city, {"a": 0, "b": 1, "c": 2}, city.k.tocsc(), np.zeros(3, np.float32)
    got = r.pairs("a", ["b", "c"])
    assert got["b"] == [(0, 1), (2, 2)] and got["c"] == [(2, 2)]
    assert not r.heft.any()


def test_a_long_title_is_cut_at_a_word():
    t = reasons.cut("word " * 40)
    assert len(t) <= reasons.SHOW + 3 and t.endswith("word...")
