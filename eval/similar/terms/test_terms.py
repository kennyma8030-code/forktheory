"""The rules that decide what counts as one name, one term and one place."""

import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
import terms as T  # noqa: E402
from names import Names  # noqa: E402
from words import canon, parts, respell  # noqa: E402

KEYS = """animae;anime;ace eat serve;ace;ace pizza;le gourmand;la gourmand;via carota;via carotta;pho 79;pho 89;bobboi;bobboi gelato;
duke of york;duke of kent;denver biscuit company;dbc;civil works;civil liberties;saigon cafe;pho saigon;saigon a;saigon b;saigon c;saigon d;
saigon e;saigon f;momofuku noodle bar;momofuku ssam bar;harbs;ans;ans gelato""".replace("\n", "").split(";")


@pytest.mark.parametrize("a,b,same", [
    ("animae", "anime", True), ("ace", "ace eat serve", True), ("ace pizza", "ace eat serve", False),
    ("le gourmand", "la gourmand", True), ("via carota", "via carotta", True), ("pho 79", "pho 89", False),
    ("bobboi", "bobboi gelato", True), ("duke of york", "duke of kent", False), ("dbc", "denver biscuit company", True),
    ("civil works", "civil liberties", False), ("saigon cafe", "pho saigon", False),
    ("momofuku noodle bar", "momofuku ssam bar", False), ("ans", "ans gelato", True)])
def test_one_place_or_two(a, b, same):
    n = Names(KEYS)
    assert n.same(a, b) is same and n.same(b, a) is same
    assert (b in n.others([a], KEYS)[a]) is same


@pytest.mark.parametrize("a,b", [("Bahn Mi", "banh mi"), ("cacio e pepe", "cacio pepe"), ("tacos", "taco spot"), ("Thai food", "thai"),
                                 ("NY-style pizza", "new york style pizza"), ("ayce", "all-you-can-eat"), ("jalapeños", "jalapeno"),
                                 ("smashburgers", "smash burger"), ("potatoes", "potato"), ("pastries", "pastry")])
def test_one_term_under_two_spellings(a, b):
    assert canon(a) == canon(b)


def test_a_term_is_never_emptied():
    assert canon("spot") == "spot" and canon("the food") == "food"


def test_a_rare_misspelling_joins_the_common_term_and_a_real_word_does_not():
    assert respell({"carbonara": 500, "carbonera": 3, "sundae": 500, "sunday": 3, "tamale": 40, "tamals": 9}) == {"carbonera": "carbonara"}


def test_a_long_term_says_the_known_terms_inside_it():
    assert parts("detroit pizza", {"pizza", "deep dish"}) == ["detroit pizza", "pizza"]


def test_a_name_made_of_two_words_is_kept_whole():
    assert canon("food hall", whole=True) == "food_hall" and canon("fast food", whole=True) != canon("fast casual", whole=True)
    assert canon("thai food", whole=True) == "thai"


def near(bag, cfg, n=5):
    """The nearest places in a little city: {key: {term: people}}."""
    b = pd.DataFrame([(k, t, p) for k, ts in bag.items() for t, p in ts.items()], columns=["key", "term", "people"])
    x, terms = T.matrix(b, list(bag), cfg)
    import numpy as np
    return {s: [m for m, _ in ms] for s, ms in T.top(x, terms, list(bag), np.ones(len(bag), bool), cfg, n).items()}


CITY = {"a": {"ramen": 5, "late night": 1}, "b": {"ramen": 9, "late night": 2}, "c": {"ramen": 7}, "d": {"pizza": 3}, "e": {"pizza": 8, "slice": 2}}


def test_two_shared_terms_are_needed_unless_one_says_it_all():
    assert near(CITY, T.BASE)["a"] == ["b"] and near(CITY, T.BASE)["d"] == []
    assert near(CITY, {**T.BASE, "strong": 0.3})["d"] == ["e"]


def test_a_place_is_never_its_own_answer():
    assert all(k not in ms for k, ms in near(CITY, {**T.BASE, "min_shared": 1}).items())


def test_other_names_of_the_seed_go_and_a_place_is_listed_once():
    keys = ["bobboi", "bobboi gelato", "harbs", "via carota", "via carotta"]
    n = Names(keys)
    people = {"bobboi": 9, "bobboi gelato": 40, "harbs": 30, "via carota": 90, "via carotta": 10}
    found = [("bobboi gelato", 0.9), ("via carotta", 0.5), ("via carota", 0.4), ("harbs", 0.3)]
    assert T.apart("bobboi", found, n, n.others(keys, keys), people, 5) == [("via carota", 0.5), ("harbs", 0.3)]


def test_words_are_borrowed_only_from_a_name_that_agrees():
    keys = ["le gourmand", "la gourmand", "stanleys", "stanleys grill"]
    n = Names(keys)
    b = pd.DataFrame([("la gourmand", "cookie", 2), ("le gourmand", "cookie", 30), ("le gourmand", "cafe", 9),
                      ("stanleys grill", "greek", 2), ("stanleys", "fried chicken", 30)], columns=["key", "term", "people"])
    people = {"le gourmand": 90, "la gourmand": 3, "stanleys": 90, "stanleys grill": 3}
    near_ = {"la gourmand": [("le gourmand", 0.8)], "stanleys grill": [("stanleys", 0.02)]}
    got, twin = T.lend(b, near_, n, n.others(keys, keys), people)
    bag = got.set_index(["key", "term"]).people
    assert twin == {"la gourmand": "le gourmand"}
    assert bag["la gourmand", "cafe"] == 9 and ("stanleys grill", "fried chicken") not in bag.index


def test_a_reason_is_told_once_and_in_full():
    assert T.reasons({"wine bar": 0.3, "wine": 0.2, "bar": 0.1, "cozy": 0.05}) == ["wine bar", "cozy"]
    assert T.reasons({"diner": 0.3, "late night diner": 0.02}) == ["diner"]
    assert T.reasons({"mac": 0.2, "mac cheese": 0.19}) == ["mac cheese"]


def test_every_set_is_made_of_development_seeds():
    import label
    if label.lab.SNAP.exists():
        assert sum(map(len, label.sets().values())) == 178
