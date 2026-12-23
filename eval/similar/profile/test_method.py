"""The logic that decides an answer, on toy data. Run: python -m pytest test_method.py"""

import facts  # noqa: F401  (first: it sets the paths)
import numpy as np
import pandas as pd

import cards
import draw
import final
import names
import rank


def counted(*rows):
    return pd.DataFrame(rows, columns=["key", "field", "term", "n"])


def test_weigh_counts_a_place_once_per_term():
    c = facts.weigh(counted(("a", "said", "ramen", 4), ("a", "dish", "ramen", 1), ("b", "said", "soba", 1)), 10)
    assert list(c.df) == [1, 1, 1]
    assert np.isclose(c.w[0], (1 + np.log(4)) * np.log(10))


def test_weigh_never_goes_negative():
    c = facts.weigh(counted(("a", "said", "food", 1), ("b", "said", "food", 1)), 2, "sqrt", 0.5)
    assert (c.w == 0).all()


def test_merged_keeps_the_field_most_people_used():
    c = cards.merged(counted(("a", "said", "ramen", 1), ("a", "dish", "ramen", 5)))
    assert len(c) == 1 and c.iloc[0].field == "dish"


def test_words_ignore_plurals():
    assert cards.words("asada tacos") == cards.words("asada taco")


def test_same_place_under_another_spelling():
    assert names.same_place("golden mill", "golden mill food hall")
    assert names.same_place("house of kebab", "house of kabob")
    assert not names.same_place("sushi yuzu", "sushi tomoki")


def test_top_leaves_out_the_seed_its_other_spelling_and_repeats():
    cands = ["easy street pizza", "easy street", "joes pizza", "joe's pizza", "milly", "nothing"]
    row = np.array([1, .9, .8, .7, .6, 0])
    got = [m for m, _ in rank.top(row, cands, "easy street pizza", 5, once=True)]
    assert got == ["joes pizza", "milly"]
    assert rank.top(row, cands, "easy street pizza", 1)[0][0] == "easy street"


# Four words in three directions: soba and buckwheat are near, pizza is far off.
T = np.array([[1, 0, 0], [.9, np.sqrt(1 - .81), 0], [0, 0, 1]], np.float32)
BAG = {"seed": (np.array([0]), np.array([2.], np.float32)), "near": (np.array([1]), np.array([3.], np.float32)),
       "far": (np.array([2]), np.array([9.], np.float32)), "same": (np.array([0]), np.array([1.], np.float32))}


def soft(power, **more):
    r = {"power": power, **more}
    return rank.soft_scores(None, r, ["seed", "blank"], ["near", "far", "blank", "same"], None, (BAG, T))


def test_soft_scores_by_closeness_and_not_by_size():
    s = soft(3)
    assert np.allclose(s[0], [.9 ** 3, 0, 0, 1], atol=1e-5)
    assert not s[1].any()       # a place nobody described matches nothing


def test_high_power_turns_soft_matching_into_plain_overlap():
    assert soft(200)[0, 0] < 1e-6 and np.isclose(soft(200)[0, 3], 1)


def test_cover_wants_every_word_met():
    bag = {"seed": (np.array([0, 2]), np.array([1, 1], np.float32)), "one": (np.array([0]), np.array([1.], np.float32)),
           "both": (np.array([0, 2]), np.array([1, 3], np.float32))}
    s = rank.soft_scores(None, {"power": 3, "cover": 1}, ["seed"], ["one", "both"], None, (bag, T))
    assert np.allclose(s[0], [np.sqrt(.5), 1], atol=1e-5)


def test_reasons_name_the_closest_words_once():
    terms = ["soba", "buckwheat noodles", "pizza"]
    got = final.pairs((np.array([0, 2]), np.array([2., 1.])), (np.array([1, 2]), np.array([1., 1.])), T, terms, 3)
    assert got == [("soba", "buckwheat noodles"), ("pizza", "pizza")]
    assert final.say(*got[0]) == "soba there, buckwheat noodles here" and final.say(*got[1]) == "both: pizza"


def test_reasons_need_close_words_and_a_comment():
    t = np.array([[1, 0, 0], [.4, np.sqrt(1 - .16), 0], [0, 0, 1]], np.float32)
    a, b = (np.array([0, 2]), np.array([9., 1.])), (np.array([1, 2]), np.array([9., 1.]))
    assert final.pairs(a, b, t, ["strip club", "supper club", "burgers"], 2) == [("burgers", "burgers")]
    assert final.pairs(a, b, t, ["strip club", "supper club", "burgers"], 2, shown=lambda x, y: False) == []


def test_fresh_draw_skips_used_seeds_and_balances_tiers():
    places = {**{f"p{i}": 60 for i in range(5)}, **{f"k{i}": 20 for i in range(5)}, **{f"t{i}": 4 for i in range(5)}}
    got = draw.draw(places, {"p0", "k0"}, "FoodNYC", {"popular", "thin"})
    assert [k[0] for k in got] == ["p", "p", "k", "t", "t"] and not {"p0", "k0"} & set(got)
    assert got == draw.draw(places, {"p0", "k0"}, "FoodNYC", {"popular", "thin"})


def test_text_only_reorders_places_that_share_a_word():
    got = rank.blend(np.array([[0.5, 0.0]]), np.array([[-0.5, 1.0]]), 0.2)
    assert np.allclose(got, [[0.4, 0.0]])
