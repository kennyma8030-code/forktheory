"""What the `questions` method reads from the snapshot, once per city.

A place is described by the posts it was recommended under, so everything here
turns mentions into one table of (place, post) links and one table of posts.
Both are cached outside the repo, since the method is rerun many times.
"""

import functools
import json
import re
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lab  # noqa: E402
import names  # noqa: E402

WORK = lab.DATA / "work" / "questions"
VECTORS = lab.DATA / "vectors"


# Titles that ask for a place in another's stead: the best posts there are.
LIKE = re.compile(r"\b(like|similar|alternatives?|equivalent|comparable|besides|instead of|replacements?|substitutes?|other than|vs|versus)\b", re.I)
# Titles that collect places for being bad or gone, which is not a likeness.
SOUR = re.compile(r"\b(worst|overrated|over-?hyped|disappoint\w*|avoid|hate|closed|closing|closes|closures?|shut(s|ting|tered)?|mourn|"
                  r"no longer|out of business|health (code|inspect\w*|department)|food poisoning|lawsuit|evict\w*|layoffs?|scam|"
                  r"(places|restaurants?|spots?) (you|we|i|that you) miss|i miss|bring back|surcharges?|rant)\b", re.I)

# Titles that collect places for having closed. Apart from SOUR, because these
# feed on themselves: places named in one such post are named in the others.
GONE = re.compile(r"\b(clos(ed|ing|es|e|ures?)|shut(s|ting|tered)?|bring back|brought back|back from the dead|bygone|defunct|"
                  r"no longer (with us|open|around|exist\w*)|out of business|(you|we|i|you'll|most) miss(ed)?( the)? most|"
                  r"(places|restaurants?|spots?|bars?) (that )?(you|we|i|y'all) (really )?miss(ed)?|i miss|do you miss|used to (be|have|exist)|"
                  r"rip|r\.i\.p|gone but|long gone|nostalgi\w*|resurrect\w*|last day|in memoriam|farewell|goodbye)\b", re.I)

# "What closes late" and "closest" are not about places that are gone.
CLOSING_TIME = re.compile(r"\bclos(e|es|ed|ing) (late|early|at|on|by|for (the )?(day|night|christmas|thanksgiving)|time|to)\b|closed on\b", re.I)

CHOICE = re.compile(r"\b(or|vs|versus)\b|,.*,", re.I)
ASKS = re.compile(r"\b(best|where|looking for|recommend\w*|recs?|suggest\w*|options?|need|find|any(one|where)?)\b", re.I)


# Said of many places and asked in many posts without saying what is wanted.
PLAIN = set("""food foods restaurant restaurants good great best local locals authentic favorite favorites affordable cheap
nice fun popular classic traditional casual new place spot dinner lunch meal meals eat eats dining to go takeout take out delivery
overrated underrated hidden gem closed market neighborhood spot visitors tourist touristy tourists must try recommendation
sit down reservations reservation walk in walk-ins institution staple american chain""".split())


PLACES = set("""downtown uptown midtown manhattan brooklyn queens bronx square street north south east west side island beach
ranch chinatown convoy""".split())


@functools.lru_cache(1)
def topics():
    """Words people use for a kind of place, a dish or an occasion, taken from
    what comments in all the cities say places are."""
    c = Counter()
    for sub in lab.CITIES:
        m = lab.load("mentions", sub, ["descriptors", "dishes"])
        for col in ("descriptors", "dishes"):
            for v in m[col].dropna():
                if len(v) > 2:
                    c.update({" ".join(names.words(x)) for x in json.loads(v) if isinstance(x, str)})
    return {w for w, n in c.items() if n >= 30 and w and not set(w.split()) <= PLAIN | PLACES}


def locations(sub):
    """Neighborhoods and suburbs, as this city's comments write them."""
    h = lab.load("mentions", sub, ["neighborhood_hint"]).neighborhood_hint.dropna()
    n = Counter(" ".join(names.words(x)) for x in h)
    return {w for w, k in n.items() if k >= 8 and len(w) > 1} - topics() - PLAIN


def found(title, terms, longest=4):
    """The terms in a title, longest first, each word used once."""
    w, out, i = names.words(title), [], 0
    while i < len(w):
        for n in range(min(longest, len(w) - i), 0, -1):
            t = " ".join(w[i:i + n])
            hit = t if t in terms else t[:-1] if t.endswith("s") and t[:-1] in terms else None
            if hit:
                out.append(hit)
                i += n
                break
        else:
            i += 1
    return out


def in_title(name, title):
    """Does the title name this place? A name made only of general words
    ("pizza", "thai food") is in many titles without being meant."""
    w = names.words(name)
    return len("".join(w)) > 2 and not set(w) <= names.GENERIC and f" {' '.join(w)} " in f" {' '.join(names.words(title))} "


def good_mention(m):
    """A mention that recommends the place, or at least does not warn off it.
    A place named only to say "skip it" is not an answer to the post."""
    low = m.overall_level.fillna(0) < 0
    return ~(m.is_negated | m.avoid | low)


def build(sub):
    """links: one row per place and post, with how many people named it there and
    how many of them recommended it. posts: one row per post any place was named
    under, with how many places and people it drew."""
    m = lab.load("mentions", sub, ["key", "thread_id", "comment_id", "person", "is_negated", "avoid", "overall_level",
                                   "opinion", "prompted", "is_firsthand", "score"])
    m["ok"] = good_mention(m)
    m["praise"] = m.ok & ((m.opinion == "endorse") | (m.overall_level.fillna(0) > 0))
    people = lambda flag: m[flag].groupby(["key", "thread_id"]).person.nunique()
    links = pd.DataFrame({"any": people(slice(None)), "ok": people(m.ok), "praise": people(m.praise)}).fillna(0).astype(int)
    links["prompted"] = m.groupby(["key", "thread_id"]).prompted.mean() > 0.5
    links = links.reset_index()
    t = lab.load("threads", sub)
    posts = m.groupby("thread_id").agg(places=("key", "nunique"), people=("person", "nunique")).reset_index()
    posts = posts.merge(t, on="thread_id", how="left")
    posts["prompted_share"] = posts.thread_id.map(links.groupby("thread_id").prompted.mean())
    posts["title"], posts["selftext"] = posts.title.fillna(""), posts.selftext.fillna("")
    title = posts.set_index("thread_id").title
    links["titled"] = [in_title(k, title[t]) for k, t in zip(links.key, links.thread_id)]
    posts["named"] = posts.thread_id.map(links.groupby("thread_id").titled.sum()).astype(int)
    posts["like"], posts["sour"] = posts.title.str.contains(LIKE), posts.title.str.contains(SOUR)
    posts["choice"], posts["asks"] = posts.title.str.contains(CHOICE), posts.title.str.contains(ASKS)
    where, what = locations(sub), topics()
    posts["where"] = [", ".join(found(t, where)) for t in posts.title]
    posts["what"] = [", ".join(found(t, what)) for t in posts.title]
    return links, posts


def get(sub):
    d = WORK / sub
    if not (d / "posts.parquet").exists():
        d.mkdir(parents=True, exist_ok=True)
        links, posts = build(sub)
        links.to_parquet(d / "links.parquet", index=False)
        posts.to_parquet(d / "posts.parquet", index=False)
    return pd.read_parquet(d / "links.parquet"), pd.read_parquet(d / "posts.parquet")


def vectors(sub, thread_ids):
    """(vectors, found) for these posts from the shared folder, or None while the
    city has no finished vectors. Rows keep the order asked for; a post with no
    vector is all zeros, so it resembles nothing."""
    d = VECTORS / sub / "threads"
    if not (d / "manifest.json").exists():
        return None
    ids = np.load(d / "threads_ids.npy")
    vecs = np.load(d / "threads.npy", mmap_mode="r")
    want = np.array(thread_ids, dtype=ids.dtype if ids.dtype.kind == "S" else str)
    at = np.minimum(np.searchsorted(ids, want), len(ids) - 1)
    found = ids[at] == want
    out = np.zeros((len(want), vecs.shape[1]), np.float32)
    out[found] = vecs[at[found]]
    return out, found
