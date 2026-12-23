"""The ground every similarity method is tested on: the snapshot, who may be
asked about, who may be suggested, and the shape a method's answers take.

These rules are shared so that two methods' numbers can be compared. A method
that quietly allowed smaller places, or skipped the seeds it finds hard, would
look better without being better.
"""

import json
import os
from pathlib import Path

import pandas as pd

DATA = Path(os.environ.get("SIMILAR_DATA", "C:/Users/km/foodnyc-data/similar"))
SNAP, RUNS, SEALED = DATA / "snapshot", DATA / "runs", DATA / "sealed"
CITIES = ("FoodNYC", "FoodLosAngeles", "chicagofood", "FoodToronto", "denverfood", "austinfood", "FoodSanDiego")

SEED_PEOPLE = 3         # a place three people named gets suggestions
MATCH_PEOPLE = 10       # only a place ten people named is ever suggested
TOP = 10                # answers kept per seed; the first five are judged
TIERS = (("popular", 50, None), ("known", 10, 49), ("thin", 3, 9))


def load(name, sub, columns=None):
    """One snapshot table for one city: places, mentions, comments, threads or alias."""
    return pd.read_parquet(SNAP / sub / f"{name}.parquet", columns=columns)


def tier(people):
    return next((n for n, lo, hi in TIERS if people >= lo and (hi is None or people <= hi)), None)


def seeds(sub):
    """Every place a method must try to answer for. Includes the held-out ones."""
    p = load("places", sub)
    return p[(p.people >= SEED_PEOPLE) & ~p.closed].reset_index(drop=True)


def candidates(sub):
    """Every place a method may suggest."""
    p = load("places", sub)
    return p[(p.people >= MATCH_PEOPLE) & ~p.closed].reset_index(drop=True)


def reserved(sub):
    """The held-out seeds. Never put these in a development set, never look at
    what a method answers for them: they are judged once, at the end."""
    return set(json.loads((SEALED / "holdout.json").read_text(encoding="utf-8"))[sub])


def dev_seeds(sub):
    """The seeds a development set may be drawn from."""
    s = seeds(sub)
    return s[~s.key.isin(reserved(sub))].reset_index(drop=True)


def save_run(method, version, sub, rows):
    """Store a method's answers. rows: dicts of seed, rank (from 1), match,
    score, and reasons (a list of short strings a reader could be shown) and
    evidence (comment ids behind them), both possibly empty."""
    df = pd.DataFrame(rows, columns=["seed", "rank", "match", "score", "reasons", "evidence"])
    ok_seed, ok_match = set(seeds(sub).key), set(candidates(sub).key)
    if not set(df.seed) <= ok_seed:
        raise ValueError("answers for places that are not seeds")
    if not set(df["match"]) <= ok_match:
        raise ValueError("suggests places that may not be suggested")
    if (df.seed == df["match"]).any() or df.duplicated(["seed", "match"]).any() or df.duplicated(["seed", "rank"]).any():
        raise ValueError("a seed suggested to itself, or a repeated match or rank")
    if len(df) and not df["rank"].between(1, TOP).all():
        raise ValueError(f"ranks run from 1 to {TOP}")
    out = RUNS / method / version / f"{sub}.parquet"
    out.parent.mkdir(parents=True, exist_ok=True)
    df["reasons"] = df["reasons"].map(lambda x: json.dumps(list(x or []), ensure_ascii=False))
    df["evidence"] = df["evidence"].map(lambda x: json.dumps(list(x or [])))
    df.to_parquet(out, index=False)
    return out


def load_run(method, version, sub):
    return pd.read_parquet(RUNS / method / version / f"{sub}.parquet")
