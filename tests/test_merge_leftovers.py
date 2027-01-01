"""What the site looks up by a place's name has to follow the place when its
name is merged into another.

The comments follow by themselves, because every mention is counted under the
name alias_overrides gives it. The files do not: the pins, New York's
neighborhoods, the labels and the dish groups are read by the kept name, so an
entry left under the retired one is never read again, and nothing says so. The
merges of November and December 2026 left 11 places without their neighborhood,
58 short of a pin and 135 without their dish groups that way.

So every merge is held against every file here, run or not. They come from the
migrations, and from live_merges.json for those no file in the repo records:
the November 2026 reviews of Chicago and New York, which were written straight
to the database (names only, read from it on 2026-12-31). A merge written by
hand from now on belongs in a migration, or this cannot see it."""

import collections
import glob
import json
import os
import re
import unittest

import locations
from app import geo
from fakes import ROOT

DATA = os.path.join(ROOT, "app", "data")
INSERT = re.compile(r"^insert into (alias_overrides|excluded_entities) \(([^)]*)\) values(.*?);$", re.M | re.S)
TEXT = r"'((?:[^']|'')*)'"

# Chicago's label stayed under the spelling on the left and the place has none.
# The fix is a row in place_labels.json, which is loaded into production by
# hand; take the three out of here with it.
LABELS_LEFT = {("chicagofood", "new wave coffee"), ("chicagofood", "sweet green"),
               ("chicagofood", "taco bell cantina")}


def rows(sql, table, width):
    """The rows a migration upserts into `table`, (subreddit, names...): a file
    from before the other cities names no subreddit and means New York."""
    sql = re.sub(r"^\s*--.*$", "", sql, flags=re.M)
    for name, columns, values in INSERT.findall(sql):
        if name != table:
            continue
        has_sub = columns.split(",")[0].strip() == "subreddit"
        n = width + has_sub
        for found in re.findall(r"^\s*\(" + r",\s*".join([TEXT] * n) + r",", values, re.M):
            found = tuple(x.replace("''", "'") for x in (found if n > 1 else (found,)))
            yield found if has_sub else ("FoodNYC", *found)


def decisions():
    """({(subreddit, retired name): kept name}, {(subreddit, hidden name)}). The
    files are read in the order of their names, which is the order they were
    written in wherever two decide one name."""
    with open(os.path.join(ROOT, "tests", "live_merges.json"), encoding="utf-8") as f:
        to = {(sub, k): t for sub, names in json.load(f).items() for k, t in names.items()}
    hidden = set()
    for path in sorted(glob.glob(os.path.join(ROOT, "migrations", "*.sql"))):
        with open(path, encoding="utf-8") as f:
            sql = f.read()
        to.update({(sub, k): t for sub, k, t in rows(sql, "alias_overrides", 2)})
        hidden.update(rows(sql, "excluded_entities", 1))
    return {k: t for k, t in to.items() if t != k[1]}, hidden


def load(name):
    with open(os.path.join(DATA, name), encoding="utf-8") as f:
        return json.load(f)


class Leftovers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        merges, hidden = decisions()
        cls.merges = collections.defaultdict(dict)
        for (sub, key), to in merges.items():
            if (sub, to) not in hidden:
                cls.merges[sub][key] = to

    def test_every_source_of_merges_is_read(self):
        # A pattern that stops matching would pass everything below.
        self.assertEqual({s: len(m) > 1000 for s, m in self.merges.items()},
                         dict.fromkeys(self.merges, True))
        self.assertEqual(len(self.merges), 7)
        for sub, key, to in [("FoodNYC", "joes", "joes pizza"), ("FoodNYC", "dba", "d b a"),
                             ("chicagofood", "hopleaf", "hopleaf bar"), ("FoodToronto", "hotpot", "hot pot")]:
            self.assertEqual(self.merges[sub].get(key), to)
        for sub, key in [("FoodNYC", "moes"), ("chicagofood", "georges"), ("FoodToronto", "empire")]:
            self.assertNotIn(key, self.merges[sub])

    def test_no_pin_is_left_on_a_retired_name(self):
        for sub, path in geo.FILES.items():
            pins = load(os.path.basename(path))
            left = []
            for key in pins.keys() & self.merges[sub].keys():
                to = self.merges[sub][key]
                have = pins.get(to, [])
                # A chain's list is full at the cap, and then it is not missing one by mistake.
                if len(have) < locations.MAX_LOCATIONS and locations.carry({to: have, key: pins[key]}, {key: to})[to] != have:
                    left.append((key, to))
            with self.subTest(city=sub):
                self.assertEqual(sorted(left), [])

    def test_no_neighborhood_is_left_on_a_retired_name(self):
        hoods = load("nyc_neighborhoods.json")
        self.assertEqual([(k, t) for k, t in sorted(self.merges["FoodNYC"].items()) if k in hoods and t not in hoods], [])

    def test_no_label_is_left_on_a_retired_name(self):
        with open(os.path.join(ROOT, "place_labels.json"), encoding="utf-8") as f:
            labels = {(sub, key): (cuisine, hood) for sub, key, cuisine, hood in json.load(f)}
        left = set()
        for (sub, key), had in labels.items():
            to = self.merges[sub].get(key)
            if to and any(a and not b for a, b in zip(had, labels.get((sub, to), (None, None)))):
                left.add((sub, key))
        self.assertEqual(left, LABELS_LEFT)

    def test_no_dish_group_is_left_on_a_retired_name(self):
        # Even where the kept name has groups of its own: the retired one's are read by nobody.
        files = glob.glob(os.path.join(DATA, "dish_groups_*.json"))
        self.assertEqual(len(files), 4)
        for path in files:
            sub = os.path.basename(path)[len("dish_groups_"):-len(".json")]
            with self.subTest(city=sub):
                self.assertEqual(sorted(load(path).keys() & self.merges[sub].keys()), [])


if __name__ == "__main__":
    unittest.main()
