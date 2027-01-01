"""Every neighborhood name a card can show, in every city, asked of Ask's tools.

A model writes an area as it read it on a card, so each of those names has to
be known to `find` (app/ask/find.py area_of) and to what is called before the
model (app/ask/first.py _around), and to stand for the places that show it."""

import collections
import unittest
from unittest import mock

import place_labels
import subreddits
from app import hoods, reading
from app.ask import find, first
from app.meaning import Meaning
from app.search import Vocabulary, name_key


def vocabulary(sub, known, hints=()):
    places = [{"entity_key": k, "official_name": None, "aliases": [], "people": 20, "cuisine": None, "boroughs": [],
               "is_chain": False} for k in known]
    rows = {"places": places, "areas": [{"entity_key": k, "term": t, "n": n} for k, t, n in hints], "extra": {"price": {}, "hours": {}, "pinned": known, "closed": {}}}
    vocab = Vocabulary(sub=sub, version=1, terms={"cuisine": {}, "area": {}, "tag": {}, "dish": {}},
                       names={name_key(k): k for k in known}, labels={k: k for k in known}, boroughs=[])
    vocab.reader = reading.Lexicon(vocab, Meaning(sub, rows, lambda term: ()))
    return vocab


class Areas(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.known = collections.defaultdict(dict)
        for sub, key, _, name in place_labels.read():
            if name:
                cls.known[sub][key] = name
        cls.known[subreddits.HOME] = hoods.lookup(None, subreddits.HOME, None)
        cls.vocab = {sub: vocabulary(sub, known) for sub, known in cls.known.items()}

    def test_every_city_is_here(self):
        self.assertEqual(set(self.known), set(subreddits.SUBREDDITS))

    def test_find_takes_every_name_and_gives_its_places(self):
        for sub, known in self.known.items():
            there = collections.defaultdict(set)
            for key, name in known.items():
                there[name].add(key)
            for name, keys in there.items():
                with self.subTest(city=sub, name=name):
                    self.assertLessEqual(keys, find.area_of(name, self.vocab[sub]))
                    self.assertEqual(find.area_of(f"near {name}", self.vocab[sub]), find.area_of(name, self.vocab[sub]))

    def test_the_places_near_one_are_looked_for_in_its_neighborhood(self):
        for sub, known in self.known.items():
            for name, n in collections.Counter(known.values()).items():
                if n < reading.AREA_KNOWN:
                    continue
                city = mock.Mock(index={"x": 0}, show=lambda i, name=name: {"neighborhood": name})
                with self.subTest(city=sub, name=name), mock.patch.object(first.look, "city", return_value=city):
                    self.assertEqual(first._around(sub, "x", self.vocab[sub]), [name])

    def test_an_area_only_commenters_name_has_to_have_more_places(self):
        known = {f"r{i}": "RiNo / Five Points" for i in range(3)}
        for n, found in ((reading.AREA_SAID - 1, []), (reading.AREA_SAID, ["Breckenridge"])):
            said = {f"b{i}": "Baker" for i in range(n)}
            vocab = vocabulary("denverfood", {**known, **said}, [(k, "Breckenridge", 3) for k in said])
            for name, want in (("Breckenridge", found), ("RiNo / Five Points", ["RiNo / Five Points"])):
                city = mock.Mock(index={"x": 0}, show=lambda i, name=name: {"neighborhood": name})
                with self.subTest(places=n, name=name), mock.patch.object(first.look, "city", return_value=city):
                    self.assertEqual(first._around("denverfood", "x", vocab), want)


if __name__ == "__main__":
    unittest.main()
