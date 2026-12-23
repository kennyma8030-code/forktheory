"""Every piece of evidence that someone weighed one place against another.

One row a piece: the pair (a, b), who said it, where, and what sort of
statement it was. Rows are kept apart by kind so a later step can trust them
differently, and so each kind can be tested alone. Written once a city to the
work folder; ranking reads that and never the comments again.
"""

import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import lab  # noqa: E402
import phrases  # noqa: E402
from names import GENERIC, Resolver, names, normalize  # noqa: E402

WORK = lab.DATA / "work" / "comparisons"
COLUMNS = ["a", "b", "person", "comment_id", "kind", "won"]


def beside(m):
    """{comment_id: [(typed_key, key), ...]} for every comment naming a place."""
    out = defaultdict(list)
    for cid, t, k in zip(m.comment_id, m.typed_key, m.key):
        out[cid].append((t, k))
    return out


def ranked(m, near, resolver, log=None):
    """kind 'ranked': the lists the extraction filled in, a said to beat b.
    `won` keeps the direction for display: the key of the place said to be better."""
    asked = m[m.better_than.notna()]
    for r in asked.itertuples():
        for side in ("better_than", "worse_than"):
            for name in names(getattr(r, side)):
                other, how = resolver.resolve(name, [x for x in near[r.comment_id] if x[1] != r.key])
                if log is not None:
                    log.append((r.comment_id, r.key, name, other, how))
                if other and other != r.key:
                    yield r.key, other, r.person, r.comment_id, "ranked", r.key if side == "better_than" else other


def side_by_side(m, bodies):
    """Places set beside each other in one run of names (phrases.runs)."""
    for cid, g in m[m.typed.notna() & (m.named_in != "context")].groupby("comment_id"):
        g = g.drop_duplicates("key")
        if len(g) > 1 and isinstance(bodies.get(cid), str):
            keys = list(g.key)
            for i, j, kind in phrases.runs(bodies[cid], list(g.typed)):
                yield keys[i], keys[j], g.person.iloc[0], cid, kind, None


def written(m, bodies):
    """Pairs a comment sets against each other in its own words (phrases.py), and
    replies that set a place they name against the one they answer."""
    m = m[m.typed.notna()]
    for cid, g in m.groupby("comment_id"):
        body = bodies.get(cid)
        if not isinstance(body, str):
            continue
        g = g.drop_duplicates("key")
        here, up = g[g.named_in != "context"], g[g.named_in == "context"]
        typed, keys, who = list(here.typed), list(here.key), g.person.iloc[0]
        for i, j, kind in phrases.found(body, typed):
            yield keys[i], keys[j], who, cid, kind, None
        if len(up) == 1 and keys:
            for i, kind in phrases.above(body, typed):
                yield up.key.iloc[0], keys[i], who, cid, kind, None


class Titles:
    """Finds places named in a post's title or text, which extraction only
    records where a comment repeats them. A one-word name can be an ordinary
    word ("Modern"), so it needs a capital, and any name needs the thread's own
    comments to name the place too or to be long enough to be nothing else."""

    ASK = re.compile(r"\b(?:(?:places?|spots?|restaurants?|bars?|something|somewhere|anything|anywhere|any|vibes?|food|shops?|joints?|"
                     r"one|it|cafes?|coffee|pizza|sushi|ramen|burgers?|tacos?|bakery|bakeries|just|more|buffets?|steakhouses?|"
                     r"sandwich(?:es)?|noodles|chicken|bagels?|deli|diner)(?: \w+){0,2} like|similar(?: \w+){0,2} to|comparable to|"
                     r"alternatives? (?:to|for)|replacements? (?:for|of)|substitutes? for|equivalents? (?:of|to)|reminiscent of|closest thing to|"
                     r"version of|dupes? (?:for|of)|same vibes? as)\s+(?:the |a )?", re.I)
    BETTER = re.compile(r"\bbetter than\s+(?:the )?$", re.I)
    AFTER = re.compile(r"^\W*(?:alternatives?|replacements?|dupes?|substitutes?|equivalents?)\b", re.I)
    VERSUS = re.compile(r"^\W*(?:vs\.?|versus|v\.|or)\s+(?:the )?$", re.I)
    BETWEEN = re.compile(r"\b(?:between|choose|choosing|decide|deciding|torn|which|better|prefer)\b", re.I)

    def __init__(self, resolver, common=None):
        self.names = {t: k for t, k in resolver.alias.items()
                      if resolver.people[k] >= 5 and len(t) >= 3 and not set(t.split()) <= GENERIC}
        self.longest = 6
        self.common = common or set()

    def find(self, text, said):
        """[(start, end, key)] left to right, the longest name first at each word."""
        words = [(w.start(), w.end()) for w in re.finditer(r"[^\s/,;:!?()\"\u201c\u201d]+", text)]
        out, i = [], 0
        while i < len(words):
            for n in range(min(self.longest, len(words) - i), 0, -1):
                a, b = words[i][0], words[i + n - 1][1]
                raw = text[a:b].rstrip(".")
                key = self.names.get(normalize(raw))
                if n == 1 and normalize(raw) in self.common:
                    continue
                if key and (key in said or (n >= 2 and len(raw) >= 9)) and (n >= 2 or raw[:1].isupper() or raw[:1].isdigit()):
                    out.append((a, b, key))
                    i += n
                    break
            else:
                i += 1
        return out

    def asked(self, title, text, said):
        """(places it asks for the likes of, [(a, b)] it weighs against each other,
        whether the title does the asking)."""
        likes, against, titled = [], [], False
        for at, part in enumerate([title or ""] + re.split(r"(?<=[.!?\n])\s+", (text or "")[:1500])):
            got = self.find(part, said)
            for n, (a, b, key) in enumerate(got):
                lead = part[max(0, a - 60):a]
                hit = list(self.ASK.finditer(lead))
                if (hit and hit[-1].end() == len(lead)) or self.AFTER.match(part[b:]) or (
                        at == 0 and len(got) == 1 and "?" in part and self.BETTER.search(lead)):
                    likes.append(key)
                    titled |= at == 0
                elif n and got[n - 1][2] in likes and re.fullmatch(r"\W*(?:and|or|,|/|&)?\W*", part[got[n - 1][1]:a]):
                    likes.append(key)      # "places like Lucali or Una Pizza"
                if n and got[n - 1][2] != key:
                    gap = part[got[n - 1][1]:a]
                    if self.VERSUS.match(gap) or (self.BETWEEN.search(part[:got[n - 1][0]]) and re.fullmatch(r"\W*(?:and|or|,|/|&)?\W*", gap)):
                        against.append((got[n - 1][2], key))
        return list(dict.fromkeys(likes)), list(dict.fromkeys(against)), titled


def common_words(texts, floor=0.35):
    """Words people write in lower case at least this often, so a capital in a
    post's title says nothing about them."""
    low, all_ = Counter(), Counter()
    for t in texts:
        for w in re.findall(r"[A-Za-z][A-Za-z'\u2019]+", t):
            k = normalize(w)
            all_[k] += 1
            low[k] += w[0].islower()
    return {w for w, n in all_.items() if n >= 5 and low[w] / n >= floor}


def posts(m, threads, titles):
    """Two sorts of post. "Bagels like Absolute?": each answer someone gives for
    it is a pair ('asked'). "Keens or Luger?": the poster weighed them, and so
    did everyone who answered with either ('versus')."""
    by = dict(tuple(m[~m.is_negated].groupby("thread_id")))
    for t in threads.itertuples():
        g = by.get(t.thread_id)
        said = set(g.key) if g is not None else set()
        text = f"{t.title if isinstance(t.title, str) else ''}"
        likes, against, titled = titles.asked(text, t.selftext if isinstance(t.selftext, str) else "", said)
        for a, b in against:
            yield a, b, "post " + t.thread_id, None, "versus", None
            if g is not None:
                for r in g[g.key.isin([a, b])].drop_duplicates("person").itertuples():
                    yield a, b, r.person, r.comment_id, "chose", r.key
        # A long list answers the city, not the question.
        if likes and g is not None and len(likes) <= 3:
            size = Counter(g.comment_id)
            for r in g.drop_duplicates(["person", "key"]).itertuples():
                if r.comment_id == r.chain_id and size[r.comment_id] <= 4 and r.opinion != "none":
                    for a in likes:
                        if a != r.key and r.key not in likes:
                            yield a, r.key, r.person, r.comment_id, "asked" if titled else "asked in text", None


def fold(rows):
    """Order the pair, so A over B and B under A from one comment are one row."""
    rows = [(min(a, b), max(a, b), *rest) for a, b, *rest in rows]
    return pd.DataFrame(rows, columns=COLUMNS).drop_duplicates(["a", "b", "person", "comment_id", "kind"])


def build(sub, parts=("ranked", "written", "runs", "posts")):
    """One city's evidence, saved in parts so a change to one reader does not
    mean running the others again."""
    m = lab.load("mentions", sub, ["key", "typed", "typed_key", "comment_id", "thread_id", "chain_id", "person", "named_in",
                                   "is_negated", "opinion", "better_than", "worse_than"])
    resolver = Resolver(sub)
    if "ranked" in parts:
        fold(ranked(m, beside(m), resolver)).to_parquet(WORK / f"part_ranked_{sub}.parquet", index=False)
    c = lab.load("comments", sub, ["comment_id", "body"])
    named = m.groupby("comment_id").key.nunique()
    some = c[c.comment_id.isin(named[named >= 2].index)]
    if "runs" in parts:
        fold(side_by_side(m, dict(zip(some.comment_id, some.body)))).to_parquet(WORK / f"part_runs_{sub}.parquet", index=False)
    if "written" in parts:
        fold(written(m, dict(zip(some.comment_id, some.body)))).to_parquet(WORK / f"part_written_{sub}.parquet", index=False)
    if "posts" in parts:
        t = lab.load("threads", sub)
        titles = Titles(resolver, common_words([*c.body.dropna().iloc[:60000], *t.selftext.dropna()]))
        fold(posts(m, t, titles)).to_parquet(WORK / f"part_posts_{sub}.parquet", index=False)
    return combine(sub)


def combine(sub):
    """The ranked lists first, so where a comment gives both, the extraction's
    reading is the one kept over a pattern's."""
    df = pd.concat([pd.read_parquet(WORK / f"part_{p}_{sub}.parquet") for p in ("ranked", "written", "posts", "runs")])
    df = df[df.a != df.b].drop_duplicates(["a", "b", "person", "comment_id"])
    df.to_parquet(WORK / f"evidence_{sub}.parquet", index=False)
    return df


if __name__ == "__main__":
    WORK.mkdir(parents=True, exist_ok=True)
    only = tuple(a[2:] for a in sys.argv[1:] if a.startswith("--"))
    for sub in [a for a in sys.argv[1:] if not a.startswith("--")] or lab.CITIES:
        print(sub, dict(Counter((build(sub, only) if only else build(sub)).kind)), flush=True)
