"""Is a suggestion the seed itself, or one already listed, under another name?

Each method wrote its own test for this and each misses some the others catch.
A pair of names is put to all of them here, and dropped when enough agree or
when one that is nearly always right says so. What is counted on is in
RESULTS.md: how often each was right on the pairs people labelled as repeats.
"""

import functools
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import lab  # noqa: E402


def _module(folder, name, needs=()):
    """A file of another method's folder under a name of its own: four folders
    have a names.py, and Python would hand back whichever came first."""
    d = HERE.parent / folder
    before = {n: sys.modules.pop(n, None) for n in needs}
    sys.path.insert(0, str(d))
    try:
        spec = importlib.util.spec_from_file_location(f"{folder}_{name}", d / f"{name}.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(d))
        for n, m in before.items():
            sys.modules.pop(n, None)
            if m is not None:
                sys.modules[n] = m
    return mod


class Same:
    """The five tests, for one city."""

    def __init__(self, sub):
        self.t = _module("terms", "names")
        self.p = _module("profile", "names", ("facts",))
        self.f = _module("fans", "names")
        self.q = _module("questions", "names")
        self.c = _module("comparisons", "twins", ("names", "kinds"))
        keys = list(lab.seeds(sub).key)
        h = lab.load("mentions", sub, ["neighborhood_hint"]).neighborhood_hint.dropna().str.lower().value_counts()
        self.names, self.words = self.t.Names(keys, h[h >= 20].index), self.f.city_words(keys)
        self.votes, self._either = functools.lru_cache(None)(self._votes), functools.lru_cache(None)(self._any)

    def _votes(self, a, b):
        return {"terms": bool(self.names.same(a, b)), "profile": bool(self.p.same_place(a, b)), "fans": bool(self.f.same_place(a, b, self.words)),
                "questions": bool(self.q.same(a, b)), "comparisons": self.c.related(a, b) is not None}

    def __call__(self, a, b, need=2):
        a, b = sorted((a, b))
        return sum(self.votes(a, b).values()) >= need

    def either(self, a, b):
        """Terms' test, profile's or fans'. A lone vote from one of these was
        right 16 times in 20 on the other folders' labels and is worth taking,
        since a repeat wastes a slot for sure and a place wrongly dropped is
        replaced by the next. A lone vote from questions was wrong ten times
        in twelve ("banh" is not Banh Anh Em), and comparisons never catches
        what the rest miss."""
        return self._either(*sorted((a, b)))

    def _any(self, a, b):
        return bool(self.names.same(a, b) or self.p.same_place(a, b) or self.f.same_place(a, b, self.words))
