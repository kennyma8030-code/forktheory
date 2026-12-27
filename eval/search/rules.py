"""What is ruled out has to be ruled out, whatever it is and however it is
said: every cuisine and every named area of a city, in many wordings, read and
compared with what they stand for. Made by rule, so it says nothing about how
people talk; the graded queries do that.
"""

CUISINE = ("not {}", "dinner, not {}", "anything but {}", "no {} please", "date night but not {}", "somewhere good that isnt {}",
           "tired of {}", "everything except {}", "besides {}, what is good", "sushi, never {}", "skip the {}", "non {} dinner",
           "avoid {} places", "we had enough {}", "{} is out, what else")
AREA = ("dinner not in {}", "ramen outside of {}", "ramen, anywhere but {}", "date spot, no {}", "good pasta away from {}", "tacos except {}")
KEEP = ("{} in {}", "best {} {}", "good {} near {}", "{} {} open late", "where to get {} in {}")


def cases(cuisines, areas):
    """[(kind, query, what)]; cuisines and areas as somebody types them."""
    out = [("not cuisine", way.format(c), c) for c in cuisines for way in CUISINE if c not in way]
    out += [("not area", way.format(a), a) for a in areas for way in AREA]
    out += [("both", way.format(c, a), (c, a)) for i, c in enumerate(cuisines) for a in areas[i % 7::7] for way in KEEP]
    return out


# Praise, or a price, and something to eat: always a wish, whatever place has
# named itself "Best Pizza".
WISH = ("best {}", "the best {}", "best {} in town", "good {} near me", "{} under $20", "{} under $15...", "{} for $12.50.", "great {} under 30 bucks")


def wishes(foods):
    """[(query, the cuisine or dish in it, whether it names a price)]."""
    return [(way.format(f), f, "$" in way or "bucks" in way) for f in foods for way in WISH]
