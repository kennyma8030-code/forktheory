"""The answers for every seed of every city, with reasons and the comments behind them.

    python final.py [city ...]

Four runs are saved. "final" is the method compared with the five and leaves
closed places in, as they did. "product" is the same with closed places taken
out and the next best moved up, and only with matches somebody's comment stands
behind. "simple" and "simple product" are the same two for profile alone with
its two repairs, explained in profile's words only, since the point of it is
that nothing else has to run.
"""

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import signals  # noqa: E402  first: it caps the thread counts before numpy loads
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import closed  # noqa: E402
import combine  # noqa: E402
import lab  # noqa: E402
from names import Same, _module  # noqa: E402

SPARE = 20          # chosen for the product before the ones without a comment are dropped
STATE = {"closed", "permanently closed", "temporarily closed", "opened", "new", "reopened"}
COLUMNS = ["seed", "match", *(f"{s}_rank" for s in "tpq"), "p_all", "t_words", "t_topic", "q_score", "f_together_worth", "c_people",
           "s_one", "m_one", "m_people"]


class Why:
    """Reasons for any pair, in the words of the two methods that ranked it."""

    def __init__(self, sub):
        self.f = _module("profile", "final", ("cards", "rank", "recipes", "facts", "names", "store"))
        d = lab.DATA / "work" / "profile" / "final" / sub
        self.terms = (d / "terms.txt").read_text(encoding="utf-8").split("\n")
        self.t = np.fromfile(d / "terms.f16", np.float16).reshape(len(self.terms), 1024).astype(np.float32)
        b = pd.read_parquet(d / "bags.parquet")
        self.bag = {k: (g.term_row.to_numpy(), g.weight.to_numpy(np.float32)) for k, g in b.groupby("key", sort=False)}
        self.ids = self.f.spoken(sub, self.bag, self.terms)
        m = _module("questions", "method", ("data", "names", "reasons"))
        q = _module("questions", "reasons", ("data", "names"))
        self.cut = q.cut
        self.asked = q.Reasons(m.City(sub, m.VERSIONS[m.FINAL]))

    def words(self, seed, match):
        """The words that match them. That both have closed is no reason
        to go to either."""
        if seed not in self.bag or match not in self.bag:
            return [], []
        ids = self.ids
        ok = lambda x, y: (seed, x) in ids and (match, y) in ids and x not in STATE and y not in STATE  # noqa: E731
        got = self.f.pairs(self.bag[seed], self.bag[match], self.t, self.terms, 2, shown=ok)
        # The match's comments first: they are what a reader of the match wants.
        return [self.f.say(x, y) for x, y in got], [i for x, y in got for i in ids[match, y][:1]] + [i for x, y in got for i in ids[seed, x][:1]]

    def posts(self, seed, match, pairs):
        """What both are asked for and up to two posts both were named under.
        Two different posts are only given when there is nothing else to say:
        side by side their titles seldom explain anything to a reader."""
        q = self.asked
        ids = lambda p, c: [i for i in (q.said.get((match, q.thread[c])), q.said.get((seed, q.thread[p]))) if i]  # noqa: E731
        pairs = [(p, c) for p, c in pairs if ids(p, c)]
        if not pairs:
            return [], []
        words, both = q.shared_words(seed, match), [(p, c) for p, c in pairs if p == c][:2]
        said = ["Both come up when people ask for " + ", ".join(words)] if words else []
        said += [f'Both named under "{self.cut(q.title[p])}"' for p, _ in both]
        shown = both or pairs[:1]
        if not said:
            p, c = shown[0]
            said = [f'One named under "{self.cut(q.title[p])}", the other under "{self.cut(q.title[c])}"']
        return said, [i for p, c in shown for i in ids(p, c)]

    def all(self, seed, matches):
        """{match: (reasons, comment ids)}: the words both are described with,
        then what both are named for. An odd pair of posts is no help beside words."""
        near, out = self.asked.pairs(seed, matches), {}
        for m in matches:
            (a, x), (b, y) = self.words(seed, m), self.posts(seed, m, near[m])
            if a and b and b[0].startswith("One named"):
                b, y = [], []
            out[m] = [*a, *b], list(dict.fromkeys([*x, *y]))
        return out


    def said(self, seed, matches):
        """The same from the words alone."""
        return {m: (a, list(dict.fromkeys(x))) for m in matches for a, x in [self.words(seed, m)]}


NONE = ([], [])


def rows(got, why):
    return [{"seed": s, "rank": r, "match": m, "score": round(v, 4), "reasons": why[s][m][0], "evidence": why[s][m][1]}
            for s, ms in got.items() for r, (m, v) in enumerate(ms, 1)]


def explained(got, spare, explain):
    """Reasons for every answer of both runs, and the product's ten: the best
    that can be explained. The spares below the twelfth are only asked about
    when some above them cannot be."""
    why, product = {}, {}
    for s in sorted(set(got) | set(spare)):
        first = [m for m, _ in got.get(s, [])] + [m for m, _ in spare.get(s, [])[:lab.TOP + 2]]
        why[s] = explain(s, list(dict.fromkeys(first)))
        rest = [m for m, _ in spare.get(s, []) if m not in why[s]]
        if rest and sum(all(why[s].get(m, NONE)) for m, _ in spare[s]) < lab.TOP:
            why[s].update(explain(s, rest))
        product[s] = [(m, v) for m, v in spare.get(s, []) if all(why[s].get(m, NONE))][:lab.TOP]
    return why, product


def answer(sub):
    t = time.time()
    d = pd.read_parquet(signals.WORK / f"pairs_{sub}.parquet", columns=COLUMNS)
    same, people = Same(sub), lab.load("places", sub).set_index("key").people
    test = lambda a, b: a == b or same.either(a, b)  # noqa: E731
    shut = closed.closed(sub)
    shut = set(shut.key[shut.is_closed])
    o, w, count = d[~d["match"].isin(shut)], Why(sub), {}
    for name, score, explain in (("final", combine.lean, w.all), ("simple", combine.simple, w.said)):
        got = combine.choose(d, score(d), test, people)
        why, product = explained(got, combine.choose(o, score(o), test, people, SPARE), explain)
        lab.save_run("combined", name, sub, rows(got, why))
        lab.save_run("combined", "product" if name == "final" else "simple product", sub, rows(product, why))
        count.update({name: sum(map(len, got.values())), f"{name} product": sum(map(len, product.values()))})
    print(json.dumps({"city": sub, "seeds": len(lab.seeds(sub)), **count, "closed": len(shut), "seconds": round(time.time() - t)}), flush=True)


if __name__ == "__main__":
    for sub in sys.argv[1:] or lab.CITIES:
        answer(sub)
