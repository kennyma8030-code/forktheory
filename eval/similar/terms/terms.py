"""Similar restaurants by shared words: each place is a weighted bag of the
terms people used for it, and two places are alike when the bags overlap.

Every version tried is a named entry in VERSIONS, so an old one can be run
again on seeds added after it, which is what makes a gain mean something.

    python eval/similar/terms/terms.py v1 [FoodNYC ...]
    python eval/similar/terms/terms.py final     (v7b again, with reasons, evidence and the wide list)
"""

import json
import os
import sys
from collections import Counter
from pathlib import Path

for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "2")

import numpy as np
import pandas as pd
import scipy.sparse as sp
from scipy.sparse.linalg import svds

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
import lab  # noqa: E402
from names import Names  # noqa: E402
from words import canon, parts, respell  # noqa: E402

WORK = lab.DATA / "work" / "terms"
WIDE = 50
LIKELY = 0.6            # how well two bags agree before a loose match of names is believed
SHUT = {"closed", "closing", "permanently closed", "temporarily closed", "reopened", "now closed"}
AGREE = 0.15            # and before a place borrows another's words on a loose match
SELLS = 0.25            # how telling a word in a name must be
# Telling when said of a place, but in a name mostly just a name, or its street.
NAMES = set("hot new side square dark club garden ranch dog chicago california texa ny san diego spice pepper european ham".split()) | {"san diego", "new york", "los angeles"}
KNOWN = 40              # people, over all cities, before a term is looked for inside longer ones

BASE = {
    "min_shared": 2,        # terms two places must have in common
    "strong": 2,            # unless their score is at least this (2 is never: a cosine of 1 can round to just over 1)
    "tf": 0,                # how people count: 0 for 1 + log, else this power of the count
    "rare": 1,              # how much a term's rarity counts against how many said it
    "whole_bag": 0,         # how much an answer gains from matching all of the seed, not one trait
    "mute": 0,              # terms less telling than this lose weight in proportion
    "names": False,         # leave out the seed's other names, list each place once
    "lend": False,          # a rare spelling borrows the words of the common one
    "tidy": False,          # one spelling a term
    "kind": 0,              # how much a term's weight follows how telling it is of the kind of place
    "part": 1,              # what a term said only inside a longer one counts for
    "parts": False,         # a term also says the known terms inside it
    "whole": False,         # "food hall" stays one thing
    "status": True,         # words for being shut count like any other
    "called": False,        # the food words in a place's name count as said once
    "soft": 0,              # how much of the score is likeness of the terms' topics, not the terms
}
VERSIONS = {
    "v1": {},
    "v2a": {"from": "v1", "names": True},
    "v2": {"from": "v2a", "lend": True},
    "v3a": {"from": "v2", "tidy": True},
    "v3": {"from": "v3a", "parts": True},
    "v4a": {"from": "v3", "kind": 0.6},
    "v4b": {"from": "v3", "kind": 1},
    "v4c": {"from": "v4b", "part": 0.5},
    "v5a": {"from": "v3", "tf": 0.5},
    "v5b": {"from": "v3", "mute": 0.2},
    "v5c": {"from": "v3", "strong": 0.3},
    "v5d": {"from": "v3", "part": 0.5},
    "v5": {"from": "v5a", "mute": 0.2, "strong": 0.3, "part": 0.5},
    "v6": {"from": "v3", "whole": True},
    "v6a": {"from": "v6", "soft": 0.3},
    "v6b": {"from": "v6", "soft": 0.6},
    "v6c": {"from": "v6b", "tf": 0.5, "part": 0.5, "strong": 0.3},
    "v7a": {"from": "v6b", "status": False, "strong": 0.3},
    "v7b": {"from": "v7a", "called": True},
    "v7c": {"from": "v7b", "soft": 0.8},
    "v8a": {"from": "v7b", "rare": 0.5},
    "v8b": {"from": "v7b", "whole_bag": 0.5},
    "v8c": {"from": "v8a", "tf": 0.5, "part": 0.5},
}


def config(version):
    v = VERSIONS[version]
    return {**(config(v["from"]) if "from" in v else BASE), **{k: x for k, x in v.items() if k != "from"}}


def said(sub):
    """One row per term a live mention used: who said it, of which place, in
    which comment. Cached, because parsing the JSON is the slow part."""
    out = WORK / "said" / f"{sub}.parquet"
    if out.exists():
        return pd.read_parquet(out)
    m = lab.load("mentions", sub, ["key", "comment_id", "thread_id", "person", "is_negated", "score", "descriptors", "dishes"])
    m = m[~m.is_negated & m.key.isin(set(lab.seeds(sub).key))]
    parts = []
    for col, field in (("descriptors", "desc"), ("dishes", "dish")):
        d = m[["key", "comment_id", "thread_id", "person", "score", col]].dropna(subset=[col])
        d = d.assign(term=[[t.strip().lower() for t in json.loads(v) or [] if isinstance(t, str) and t.strip()] for v in d[col]])
        parts.append(d.drop(columns=col).explode("term").dropna(subset=["term"]).assign(field=field))
    df = pd.concat(parts, ignore_index=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out, index=False)
    return df


def files(cfg):
    """What tells one version's cached word tables from another's."""
    return ("parts" if cfg["parts"] else "whole") + ("_joined" if cfg["whole"] else "")


def vocabulary(cfg):
    """What the seven cities' people say, pooled: how many people used each
    tidied term, and which rare spellings belong to a common one."""
    out = WORK / ("vocab_joined.parquet" if cfg["whole"] else "vocab.parquet")
    if not out.exists():
        count = Counter()
        for sub in lab.CITIES:
            s = said(sub)
            s = s.assign(term=s.term.map({t: canon(t, cfg["whole"]) for t in s.term.unique()}))
            count.update(s.drop_duplicates(["person", "term"]).term.value_counts().to_dict())
        fix = respell(count)
        pd.DataFrame({"term": count.keys(), "people": count.values()}).assign(fix=lambda d: d.term.map(fix)).to_parquet(out, index=False)
    return pd.read_parquet(out)


def bags(sub, cfg):
    """key, term, people: how many different people used the term for the place."""
    s = said(sub)[["key", "term", "person"]]
    if cfg["tidy"]:
        v = vocabulary(cfg)
        fix = v.dropna(subset=["fix"]).set_index("term").fix.to_dict()
        known = set(v.term[(v.people >= KNOWN) & v.fix.isna()]) if cfg["parts"] else set()
        to = {t: parts(fix.get(c := canon(t, cfg["whole"]), c), known) for t in s.term.unique()}
        s = s.assign(term=s.term.map(to)).explode("term")
        s = s[s.term != ""]
        if not cfg["status"]:
            s = s[~s.term.isin(SHUT)]
        if cfg["called"]:
            s = pd.concat([s, called(sub, cfg, known)])
    b = s.drop_duplicates().groupby(["key", "term"], sort=False).size().rename("people").reset_index()
    if cfg["part"] < 1:
        # Said only inside longer terms: "sports" beside "sports bar" is one
        # thing said once, not two.
        own = s.assign(own=~s.index.duplicated()).groupby(["key", "term"], sort=False).own.any().rename("own").reset_index()
        b = b.merge(own, on=["key", "term"])
        b["share"] = np.where(b.own, 1.0, cfg["part"])
        b = b.drop(columns="own")
    return b


def called(sub, cfg, known):
    """What a place's name says it sells, as one more person's word for it:
    nobody writes that Boba Life has boba. Only words that tell the kind of
    place, so that "house" and "little" stay names."""
    g = telling({**cfg, "called": False}).set_index("term").telling
    sells = {t for t in known if g.get(t, 0) >= SELLS} - NAMES
    keys = list(lab.seeds(sub).key)
    words = [[t for t in parts(canon(k, cfg["whole"]), known | {canon(k, cfg["whole"])}) if t in sells] for k in keys]
    return pd.DataFrame({"key": keys, "term": words, "person": "the name"}).explode("term").dropna(subset=["term"])


def telling(cfg):
    """How much a term says about the kind of place, 0 to 1. Learned from the
    cuisine labels four of the cities have: places called "wine bar" or
    "sichuan" carry few labels, places called "closed", "birthday" or "private
    room" carry the same mix as everywhere. It stands in for a hand list of
    words that do not say what a place is, and it covers all seven cities
    because they share their words."""
    out = WORK / f"telling_{files(cfg)}.parquet"
    if not out.exists():
        rows = []
        for sub in lab.CITIES:
            p = lab.seeds(sub)
            p = p[p.cuisine.notna()]
            if len(p):
                b = bags(sub, cfg).merge(p[["key", "cuisine", "people"]], on="key", suffixes=("", "_all"))
                # A term one person in a hundred used says little about the place.
                b["w"] = np.sqrt(b.people / b.people_all.clip(lower=1)).clip(upper=1)
                rows.append(b[["term", "cuisine", "w"]])
        d = pd.concat(rows)
        base = pd.concat([lab.seeds(sub).cuisine.dropna() for sub in lab.CITIES]).value_counts(normalize=True)
        t = d.groupby(["term", "cuisine"]).w.sum().unstack(fill_value=0)
        t = t.reindex(columns=base.index, fill_value=0)
        n = t.sum(1)
        t, n = t[n >= 1], n[n >= 1]
        # Three places' worth of the usual mix, so a rare term is not taken as telling.
        q = (t + 3 * base).div(n + 3, axis=0)
        kl = (q * np.log(q / base)).sum(axis=1)
        pd.DataFrame({"term": t.index, "n": n.values, "telling": (kl / 2).clip(upper=1).values}).to_parquet(out, index=False)
    return pd.read_parquet(out)


def matrix(b, keys, cfg):
    """Places by terms, weighted and scaled to length one."""
    terms = pd.Index(sorted(b.term.unique()))
    r, c = pd.Index(keys).get_indexer(b.key), terms.get_indexer(b.term)
    df = np.bincount(c, minlength=len(terms))
    n = b.people.to_numpy()
    w = (n ** cfg["tf"] if cfg["tf"] else 1 + np.log(n)) * (np.log(len(keys) / df) ** cfg["rare"])[c]
    if "share" in b:
        w = w * b.share.to_numpy()
    if cfg["kind"]:
        g = telling(cfg).set_index("term").telling
        # A term too rare to judge keeps the middle weight.
        w = w * ((1 - cfg["kind"]) + cfg["kind"] * terms.map(g).to_series().fillna(g.median()).to_numpy())[c]
    if cfg["mute"]:
        # Only the empty words lose weight. How telling the rest are says little
        # about how much they should count: "coffee" is told by many cuisines.
        g = telling(cfg).set_index("term").telling
        w = w * np.minimum(1, terms.map(g).to_series().fillna(1).to_numpy() / cfg["mute"])[c]
    x = sp.csr_matrix((w, (r, c)), shape=(len(keys), len(terms)))
    n = np.sqrt(np.asarray(x.multiply(x).sum(1)).ravel())
    return sp.diags(1 / np.maximum(n, 1e-9)) @ x, terms


def topics(cfg, size=100):
    """Each term as a point in 100 directions, near the terms used of the same
    places: ramen near tonkotsu, wine bar near natural wine. Learned from all
    seven cities at once, since a thin place's words may be rare in its own."""
    out = WORK / f"topics_{files(cfg)}.parquet"
    if not out.exists():
        b = pd.concat([bags(sub, {**cfg, "part": 1}).assign(sub=sub) for sub in lab.CITIES])
        b = b[b.groupby("term").key.transform("size") >= 5]
        place, term = pd.factorize(b["sub"] + "/" + b.key), pd.factorize(b.term)
        df = np.bincount(term[0])
        w = (1 + np.log(b.people.to_numpy())) * np.log(len(place[1]) / df)[term[0]]
        x = sp.csr_matrix((w, (place[0], term[0])))
        x = sp.diags(1 / np.sqrt(np.asarray(x.multiply(x).sum(1)).ravel())) @ x
        _, _, v = svds(x, k=size, random_state=0)
        pd.DataFrame(v.T.astype(np.float32), index=pd.Index(term[1], name="term"), columns=map(str, range(size))).reset_index().to_parquet(out, index=False)
    return pd.read_parquet(out).set_index("term")


def latent(x, terms, cfg):
    """Places as points among the topics, scaled to length one."""
    z = x @ topics(cfg).reindex(terms).fillna(0).to_numpy()
    return z / np.maximum(np.linalg.norm(z, axis=1, keepdims=True), 1e-9)


def top(x, terms, keys, is_cand, cfg, n):
    """The n nearest candidates of every place: {seed: [(match, score), ...]}."""
    y, names_ = x[is_cand], np.array(keys, dtype=object)[is_cand]
    z = latent(x, terms, cfg) if cfg["soft"] else None
    has, has_y = (x != 0).astype(np.float32), (y != 0).astype(np.float32).T.tocsr()
    out = {}
    for i in range(0, len(keys), 1000):
        s = (x[i:i + 1000] @ y.T).toarray()
        if cfg["whole_bag"]:
            # Of the seed's bag, the part the other place has too: a rooftop
            # hotel shares one trait with a vegan cafe on a roof.
            s = s * (x[i:i + 1000].power(2) @ has_y).toarray() ** cfg["whole_bag"]
        s[((has[i:i + 1000] @ has_y).toarray() < cfg["min_shared"]) & (s < cfg["strong"])] = 0
        if z is not None:
            # A shared word is still needed, so that every answer has a reason.
            s = np.where(s > 0, (1 - cfg["soft"]) * s + cfg["soft"] * np.maximum(z[i:i + 1000] @ z[is_cand].T, 0), 0)
        for j, row in enumerate(s):
            best = np.argsort(-row, kind="stable")[:n + 1]
            out[keys[i + j]] = [(names_[t], float(row[t])) for t in best if row[t] > 0 and names_[t] != keys[i + j]][:n]
    return out


def apart(seed, found, names, same, people, n):
    """The list without the seed's own other names, and with each other place
    once, under the name most people used."""
    kept = []
    for m, v in found:
        if m in same[seed] or (v >= LIKELY and names.likely(seed, m)):
            continue
        twin = next((i for i, (k, _) in enumerate(kept) if k in same[m]), None)
        if twin is None:
            kept.append((m, v))
        elif people[m] > people[kept[twin][0]]:
            kept[twin] = (m, kept[twin][1])
        if len(kept) == n:
            break
    return kept


def lend(b, near, names, same, people):
    """Give a place the words said of it under a better known name. A key three
    people typed wrong says little; the right spelling says plenty."""
    give, has_words = {}, set(b.key)
    for k, found in near.items():
        # Another name for the place, unless their words disagree: "stanleys
        # grill" is a Greek diner and "stanleys" sells fried chicken.
        twins = [m for m, v in found if m in same[k] and people[m] > people[k] and (v >= AGREE or names.one_name(k, m))]
        if not twins:
            # Its bag matched nothing, so there is only the name to go by.
            twins = [m for m in same[k] if people[m] > people[k] and (
                names.one_name(k, m) or (k not in has_words and len(k) >= 8 and names.spelled_alike(k, m)))]
        if twins:
            give[k] = max(twins, key=lambda m: people[m])
    extra = b.merge(pd.DataFrame({"to": give.keys(), "key": give.values()}), on="key").drop(columns="key").rename(columns={"to": "key"})
    how = {"people": "sum", "share": "max"}
    both = pd.concat([b, extra[b.columns]]).groupby(["key", "term"], sort=False)
    return both.agg({c: how[c] for c in b.columns if c in how}).reset_index(), give


def rank(sub, cfg, wide=WIDE):
    """Up to `wide` matches a seed, and the parts needed to say why."""
    places = lab.seeds(sub)
    keys, people = list(places.key), dict(zip(places.key, places.people))
    cands = set(lab.candidates(sub).key)
    is_cand = np.array([k in cands for k in keys])
    b, twin = bags(sub, cfg), {}
    x, terms = matrix(b, keys, cfg)
    found = top(x, terms, keys, is_cand, cfg, wide + 30)
    if cfg["names"]:
        names = city_names(sub, keys)
        same = names.others(keys, [k for k in keys if k in cands])
        if cfg["lend"]:
            b, twin = lend(b, found, names, same, people)
            x, terms = matrix(b, keys, cfg)
            found = top(x, terms, keys, is_cand, cfg, wide + 30)
        found = {s: apart(s, f, names, same, people, wide) for s, f in found.items()}
    return {s: f[:wide] for s, f in found.items()}, x, terms, keys, twin


def reasons(weights, n=3):
    """The terms that did most for an answer, from {term: what it added}. Of
    two that share their words only one is told, the longer unless it did much
    less: "wine bar" and not also "bar", "diner" and not one person's "late
    night diner"."""
    took = []
    for t in sorted(weights, key=weights.get, reverse=True):
        near = [u for u in took if set(t.split()) <= set(u.split()) or set(u.split()) <= set(t.split())]
        if not near:
            if len(took) < n:
                took.append(t)
        elif len(near) == 1 and len(t.split()) > len(near[0].split()) and weights[t] >= weights[near[0]] / 2:
            took[took.index(near[0])] = t
    return took


def shared(x, terms, keys, found):
    """{(seed, match): [term, ...]}: why each answer was given."""
    at, out = {k: i for i, k in enumerate(keys)}, {}
    for s, ms in found.items():
        for m, _ in ms:
            both = x[at[s]].multiply(x[at[m]]).tocsr()
            out[s, m] = reasons(dict(zip(terms[both.indices], both.data)))
    return out


def spoken(sub, cfg, need):
    """Where each needed (place, term) was said, best liked comments first, and
    the way people mostly write the term: "fries", where the bag has "frie"."""
    v = vocabulary(cfg)
    fix, known = v.dropna(subset=["fix"]).set_index("term").fix.to_dict(), set(v.term[(v.people >= KNOWN) & v.fix.isna()])
    s = said(sub)[["key", "term", "comment_id", "score"]].rename(columns={"term": "raw"})
    wanted, rows = {t for _, t in need}, []
    for raw, n in s.raw.value_counts().items():
        whole = fix.get(c := canon(raw, cfg["whole"]), c)
        rows += [(raw, t, n if t == whole else 0) for t in set(parts(whole, known)) if t in wanted]
    r = pd.DataFrame(rows, columns=["raw", "term", "n"])
    # Written with no word the term does not have, where people do: "cheese", not "cheese shop".
    r["extra"] = r.raw.str.split().str.len() > r.term.str.replace("_", " ").str.split().str.len()
    write = r[r.n > 0].sort_values(["extra", "n"], ascending=[True, False]).drop_duplicates("term").set_index("term").raw.to_dict()
    s = s.merge(r[["raw", "term"]], on="raw").merge(pd.DataFrame(list(need), columns=["key", "term"]), on=["key", "term"])
    c = lab.load("comments", sub, ["comment_id", "gone"])
    s = s[~s.comment_id.isin(c.comment_id[c.gone])]
    s = s.sort_values("score", ascending=False, kind="stable").drop_duplicates(["key", "term", "comment_id"])
    ids = s.groupby(["key", "term"], sort=False).comment_id.agg(lambda g: list(g[:2])).to_dict()
    return ids, write


def final(version="v7b", cities=lab.CITIES):
    """The answers for every seed as "final", with why, and the wider list."""
    cfg = config(version)
    for sub in cities:
        found, x, terms, keys, twin = rank(sub, cfg)
        why = shared(x, terms, keys, {s: f[:lab.TOP] for s, f in found.items()})
        need = {(k, t) for (s, m), ts in why.items() for t in ts for k in (s, m, twin.get(s), twin.get(m)) if k}
        ids, write = spoken(sub, cfg, need)

        def proof(k, t):
            # Words borrowed from the right spelling were said there.
            return ids.get((k, t)) or ids.get((twin.get(k), t)) or []
        rows = [{"seed": s, "rank": r, "match": m, "score": v,
                 "reasons": [write.get(t, t.replace("_", " ")) for t in why[s, m]],
                 "evidence": list(dict.fromkeys(i for t in why[s, m] for k in (s, m) for i in proof(k, t)))}
                for s, f in found.items() for r, (m, v) in enumerate(f[:lab.TOP], 1)]
        out = lab.save_run("terms", "final", sub, rows)
        wide = out.parent / "wide" / out.name
        wide.parent.mkdir(exist_ok=True)
        pd.DataFrame([(s, r, m, v) for s, f in found.items() for r, (m, v) in enumerate(f, 1)],
                     columns=["seed", "rank", "match", "score"]).to_parquet(wide, index=False)
        print("final", sub, len(found), "seeds", sum(bool(f) for f in found.values()), "answered", flush=True)


def city_names(sub, keys):
    h = lab.load("mentions", sub, ["neighborhood_hint"]).neighborhood_hint.dropna().str.lower().value_counts()
    return Names(keys, h[h >= 20].index)


def run(version, cities=lab.CITIES):
    cfg = config(version)
    for sub in cities:
        got, *_ = rank(sub, cfg)
        rows = [{"seed": s, "rank": r, "match": m, "score": v, "reasons": [], "evidence": []}
                for s, ms in got.items() for r, (m, v) in enumerate(ms[:lab.TOP], 1)]
        lab.save_run("terms", version, sub, rows)
        print(version, sub, len(got), "seeds", sum(len(m) >= 3 for m in got.values()), "with 3+", flush=True)


if __name__ == "__main__":
    (final if sys.argv[1] == "final" else run)(*(["v7b"] if sys.argv[1] == "final" else [sys.argv[1]]), sys.argv[2:] or lab.CITIES)
