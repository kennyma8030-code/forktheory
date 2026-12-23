"""The pure parts: who counts, what a shared thread is worth, and which names
are one place. Run with: python -m pytest eval/similar/fans/test_fans.py"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import scipy.sparse as sp

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fans  # noqa: E402
import final  # noqa: E402
import names  # noqa: E402


def rows(*r):
    return pd.DataFrame(r, columns=["p", "thread_id", "k"])


def test_a_critic_is_never_a_fan():
    m = pd.DataFrame({"is_negated": [False, False, False, True, False],
                      "opinion": ["endorse", "stated", "none", "endorse", "stated"],
                      "overall_level": [np.nan, -1, np.nan, 1, 1],
                      "avoid": pd.array([None, None, None, None, True], dtype="boolean")})
    assert list(fans.fans(m, "positive").index) == [0]
    assert list(fans.fans(m, "named").index) == [0, 2]


def test_pairs_come_from_one_person_in_one_thread():
    q = fans.occasions(rows((0, "t", 1), (0, "t", 2), (0, "u", 3), (1, "t", 3)))
    assert q[["p", "a", "b", "n"]].values.tolist() == [[0, 1, 2, 2]]


def test_repeating_a_list_counts_once_and_long_lists_count_less():
    short = fans.occasion_matrix(rows((0, "t", 0), (0, "t", 1), (0, "u", 0), (0, "u", 1)), 2)
    assert short[0, 1] == short[1, 0] == 1
    long = fans.occasion_matrix(rows(*[(0, "t", k) for k in range(8)]), 8)
    assert np.isclose(long[0, 1], 1 / 3)
    two = fans.occasion_matrix(rows((0, "t", 0), (0, "t", 1), (1, "t", 0), (1, "t", 1)), 2)
    assert two[0, 1] == 2


def test_a_title_counts_when_its_places_are_what_it_asks_for():
    titles = pd.Series({"r": "Best ramens?", "v": "Where to eat Friday"})
    said = {(k, "ramen") for k in range(6)} | {(6, "friday")}
    named = pd.DataFrame([("r", k) for k in range(5)] + [("v", k) for k in range(6)], columns=["thread_id", "k"])
    f, fit = fans.focus(titles, said, named, prior=0)
    assert f["r"] == 1 and f["v"] == 0
    # nothing much is said of these places, so each gets its thread's number
    assert fit["r", 0] == 1 and fit["v", 0] == 0


def test_an_off_topic_place_does_not_fit_its_thread():
    titles = pd.Series({"r": "Best ramen"})
    said = {(k, "ramen") for k in range(4)} | {(4, w) for w in ("steak", "wine", "date")}
    named = pd.DataFrame([("r", k) for k in range(5)], columns=["thread_id", "k"])
    _, fit = fans.focus(titles, said, named, prior=0)
    assert np.isclose(fit["r", 0], 0.8) and fit["r", 4] == 0
    m = rows((0, "r", 0), (0, "r", 4), (1, "r", 0), (1, "r", 1))
    c = fans.occasion_matrix(m, 5, None, fit)
    assert c[0, 4] == 0 and np.isclose(c[0, 1], 0.8)


def test_a_thread_worth_half_gives_half():
    m = rows((0, "t", 0), (0, "t", 1))
    assert fans.occasion_matrix(m, 2, pd.Series({"t": 0.5}))[0, 1] == 0.5


def test_strength_divides_out_popularity_and_shrinks_little_evidence():
    s = fans.strength(sp.csr_matrix([[1.0, 1.0]]), np.array([4.0]), np.array([4.0, 100.0]), 1)
    assert np.isclose(s[0, 0], 1 / 4 * 1 / 2) and s[0, 1] < s[0, 0]


def test_scale_leaves_an_empty_seed_alone():
    x, top = fans.scale(sp.csr_matrix([[2.0, 1.0], [0.0, 0.0]]))
    assert x.toarray().tolist() == [[1, 0.5], [0, 0]] and list(top) == [2, 0]


def test_spellings_and_branches_of_one_place():
    w = names.city_words(["via carota", "carota", "riot bbq", "riot chicken", "joes pizza", "joes shanghai", "pho duy"])
    same = lambda a, b: names.same_place(a, b, w)  # noqa: E731
    assert same("sripraphai", "sri pra phai") and same("jeune et jolie", "juene et jolie")
    assert same("riot bbq", "riot") and same("duy", "pho duy") and same("gerrard st bakery", "gerrard street bakery")
    assert same("ccg", "cherry creek grill") and same("walters 303", "walters303 pizzeria publik house")


def test_different_places_with_similar_names():
    w = names.city_words(["pho 777", "pho 888", "taste of peru", "taste of persia", "riot bbq", "riot chicken", "thai pastry"])
    same = lambda a, b: names.same_place(a, b, w)  # noqa: E731
    assert not same("pho 777", "pho 888") and not same("taste of peru", "taste of lebanon")
    assert not same("riot bbq", "riot chicken") and not same("thai pastry", "thai")


def test_twins_finds_what_same_place_would():
    ks = ["sripraphai", "sri pra phai", "hfs", "hawaiian fresh seafood", "duy", "pho duy", "zahav", "eileens", "eileens special cheesecake"]
    w = names.city_words(ks)
    slow = {(a, b) for a in ks for b in ks if names.same_place(a, b, w)}
    assert names.twins(ks, ks, w) == slow and len(slow) == len(ks) + 8


def test_evidence_shows_both_halves_and_counts_a_person_once():
    q = pd.DataFrame([(1, 0, 1, "t1", 1.0), (1, 0, 1, "t2", 0.5), (2, 0, 1, "t3", 0.6), (3, 0, 2, "t4", 1.0)], columns=["p", "a", "b", "thread", "w"])
    comments = {(1, "t1", 0): ["c1"], (1, "t1", 1): ["c1", "c2"], (2, "t3", 0): ["c3"], (2, "t3", 1): ["c4"]}
    got = final.together(q, comments, [(1, 0)], 6)
    assert got == {(0, 1): (2, 1.6, ["c1", "c3", "c4"])}
    assert final.together(q, comments, [(0, 1)], 2)[0, 1][2] == ["c1"]


def test_a_bridge_is_the_strongest_path_or_none():
    left = sp.csr_matrix([[0.9, 0.5, 0], [0, 0, 0.4]])
    right = sp.csr_matrix([[0.1, 0], [0.8, 0], [0, 0.7]])
    assert final.best_bridges(left, right, [(0, 0), (1, 1), (1, 0)]).tolist() == [1, 2, -1]
