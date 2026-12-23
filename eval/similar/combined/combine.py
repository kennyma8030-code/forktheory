"""Every way of combining the five methods that was tried, one function each.

A version turns the table of pairs (signals.py) into one score a pair. Then the
same rules for all: best first, never the seed under another name, and each
place once. Old versions stay runnable, because a round scores all of them again
on the enlarged set.

    python combine.py v1 v2 ...     answers this method's own sets, and saves the runs
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import signals  # noqa: E402  first: it caps the thread counts before numpy loads
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import lab  # noqa: E402
from names import Same  # noqa: E402

HERE = Path(__file__).resolve().parent


def features(d):
    """The signals on scales a straight line can use. A method that found nothing
    gives zero, which the weights then treat as no news."""
    return pd.DataFrame({
        "profile": d.p_all.clip(0, 1), "words": np.sqrt(d.t_words.clip(0)), "topics": d.t_topic.clip(0),
        "together": np.log1p(3 * d.f_together_worth.fillna(0)), "questions": d.q_score.fillna(0).clip(0, 1.2),
        "compared": np.log1p(d.c_people.fillna(0)),
        # Known for one thing beside a seed known for many: a cookie shop for a cafe.
        "narrow": (d.m_one - d.s_one).clip(0, 1).fillna(0)}, index=d.index)


def rrf(d, methods=signals.METHODS, k=60):
    """Reciprocal rank fusion, the usual plain way to join ranked lists."""
    return sum((1 / (k + d[f"{signals.SHORT[m]}_rank"])).fillna(0) for m in methods)


def chance(d, name):
    """How likely a pair is to be good, by a weighing fitted on the five
    methods' own labels (fit.py), never on this folder's."""
    w = json.loads((HERE / "weights.json").read_text(encoding="utf-8"))[name]
    f = features(d)
    z = w["start"] + sum(v * f[k] for k, v in w["weights"].items())
    return 1 / (1 + np.exp(-z))


def vouched(d):
    """Somebody put the two together: in one thread narrow enough to mean it, in
    a comparison, or in answer to much the same posts."""
    return (d.f_together_worth.fillna(0) >= 0.35) | d.c_people.notna() | (d.q_score.fillna(0) >= 0.6)


def profile_first(d, sure=0.6, least=0.3):
    """Profile ranks. Below `sure` it is right too seldom, so there a pair that
    people themselves put together goes before one nobody did."""
    p = d.p_all
    return p + np.where(p >= sure, 2.0, np.where((p >= least) & vouched(d), 1.0, 0.0))


def backed(d, step=0.1):
    """Profile ranks, and each of two other methods can lift a match one step:
    terms when the two share a tenth of their words, questions when they answer
    much the same posts."""
    return d.p_all + step * ((d.t_words >= 0.1).astype(int) + (d.q_score.fillna(0) >= 0.6))


def veto(d):
    """Profile ranks, and a match that neither of the two backs goes last."""
    return d.p_all + 2.0 * ((d.t_words >= 0.1) | (d.q_score.fillna(0) >= 0.6))


def points(d):
    """The fitted weighing on profile's own scale and rounded: profile's score,
    up to 0.4 more for shared words, up to 0.17 for the same questions, and up
    to 0.15 less for a match known for one thing."""
    f = features(d)
    return f.profile + 0.4 * f.words + 0.14 * f.questions - 0.15 * f.narrow


def only(d, methods, score):
    """The score where one of these methods put the pair in its first fifty, and
    nothing elsewhere: a method that is dropped takes its candidates with it."""
    return score.where(d[[f"{signals.SHORT[m]}_rank" for m in methods]].notna().any(axis=1))


KEPT = ("profile", "terms", "questions")


def trio(d):
    return only(d, KEPT, points(d))


def lean(d):
    """The same without terms: profile ranks, and the same questions or a match
    known for one thing move it a little. Two methods to run instead of three."""
    f = features(d)
    return only(d, ("profile", "questions"), f.profile + 0.14 * f.questions - 0.15 * f.narrow)


def simple(d):
    """Profile alone, with the one markdown: no second method to run."""
    f = features(d)
    return only(d, ("profile",), f.profile - 0.15 * f.narrow)


VERSIONS = {
    "rrf": rrf,
    "blend": lambda d: chance(d, "blend"),
    "profile first": profile_first,
    # Round 2: topics put a Thai place beside a Lao one. And each method left out.
    **{k: (lambda d, k=k: chance(d, k)) for k in ("no topics", "no profile", "no terms", "no fans", "no questions", "with comparisons")},
    # Round 3: fewer signals, and a name test that does not lose "banh" to Banh Anh Em
    # (terms or profile then; fans was added back after round 5).
    "four": lambda d: chance(d, "no topics"),
    "three": lambda d: chance(d, "three"),
    "two": lambda d: chance(d, "two"),
    # Round 4: a place known for one thing is a poor stand-in for one known for many.
    "broad": lambda d: chance(d, "broad"),
    # Round 5: simpler designs, given a second and better chance.
    "backed": backed,
    "veto": veto,
    "points": points,
    # Round 6: the methods left out for good, their candidates included.
    "trio": trio,
    **{f"trio less {m}": (lambda d, m=m: only(d, [k for k in KEPT if k != m], chance(d, f"trio less {m}"))) for m in KEPT},
    **{f"trio plus {m}": (lambda d, m=m: only(d, [*KEPT, m], chance(d, f"trio plus {m}"))) for m in ("fans", "comparisons")},
    # Settled before the fresh seeds were drawn: "trio" and "lean" go to them,
    # with "backed". If lean is within noise of trio on the fresh seeds and on
    # all seeds together, lean is the answer, being one method less to run.
    "lean": lean,
    # Asked after the fresh seeds were scored, and so only a check: does the
    # gain need questions at all, or do the name test and the markdown carry it?
    "lean less questions": simple,
    "lean less narrow": lambda d: only(d, ("profile", "questions"), features(d).profile + 0.14 * features(d).questions),
    # Profile as it is, under this folder's name test: what the blend must beat
    # if the gain is to be the blend's and not the name test's.
    "profile alone": lambda d: d.p_all,
}
ANY_VOTE = {"rrf", "blend", "profile first", "no topics", "no profile", "no terms", "no fans", "no questions", "with comparisons"}


def choose(d, score, same, people, n=lab.TOP, floor=None):
    """{seed: [(match, score), ...]}: the best n of each seed, each place once,
    under the name most people use."""
    d = d.assign(s=score)
    d = d[d.s.notna() & (d.s > (0 if floor is None else floor))].sort_values(["seed", "s", "m_people", "match"], ascending=[True, False, False, True])
    out = {}
    for seed, g in d.groupby("seed", sort=False):
        kept = []
        for m, v in zip(g["match"], g.s):
            if same(seed, m):
                continue
            twin = next((i for i, (k, _) in enumerate(kept) if same(k, m)), None)
            if twin is None:
                if len(kept) == n:
                    break
                kept.append((m, float(v)))
            elif people[m] > people[kept[twin][0]] and not same(seed, m):
                kept[twin] = (m, kept[twin][1])
        out[seed] = kept
    return out


_held = {}


def city(sub, seeds, any_vote=False):
    """The pairs of these seeds and the test for names, read once a run."""
    if sub not in _held:
        _held[sub] = {"same": Same(sub), "people": lab.load("places", sub).set_index("key").people, "d": {}}
    c = _held[sub]
    key = tuple(sorted(seeds))
    if key not in c["d"]:
        c["d"][key] = pd.read_parquet(signals.WORK / f"pairs_{sub}.parquet", filters=[("seed", "in", list(key))])
    test = (lambda a, b: a == b or c["same"](a, b, 1)) if any_vote else (lambda a, b: a == b or c["same"].either(a, b))
    return c["d"][key], test, c["people"]


def run(version, seedset, method="combined"):
    for sub, seeds in seedset.items():
        d, same, people = city(sub, seeds, version in ANY_VOTE)
        got = choose(d, VERSIONS[version](d), same, people)
        lab.save_run(method, version, sub, [{"seed": s, "rank": r, "match": m, "score": v, "reasons": [], "evidence": []}
                                            for s, ms in got.items() for r, (m, v) in enumerate(ms, 1)])


if __name__ == "__main__":
    from sheets import sets
    for v in sys.argv[1:] or VERSIONS:
        run(v, sets())
        print("answered", v, flush=True)
