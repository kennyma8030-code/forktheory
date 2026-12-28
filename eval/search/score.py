"""Score a search system on the judged queries, or two against each other.

    python eval/search/score.py run --url http://127.0.0.1:57102 --out runs/today.json
    python eval/search/score.py run --app .              --out runs/mine.json   # in this process, DATABASE_URL set
    python eval/search/score.py run --app . --gold       --out runs/gold.json   # retrieval alone, on fixed readings
    python eval/search/score.py show runs/mine.json [--split dev] [--types] [--worst 15]
    python eval/search/score.py compare runs/today.json runs/mine.json
    python eval/search/score.py read --misses 40        # only how practice.json is read

A run is only what a system answered: {query id: {"keys": [...], "parse": ..., "ms": ...}}.
Scoring reads the judgements beside this file, so an old run is scored again
whenever judgements are added, and nothing has to be asked twice.

What the numbers mean:

- nDCG@10: how good the first ten are and whether the best come first, against
  the best ten places anyone judged for that query. Grades 0 to 3 gain 0, 1, 3
  and 7; a pair judged twice has the mean of its two grades. A query nothing good was found for has no best and is left out.
- P@5: the share of the first five graded 2 or 3. Empty places count as misses.
- clean: the share of queries with a hard constraint where none of the first
  ten breaks it.
- read: the share of queries whose every filter, exclusion, price, hour and
  diet was read as a person would (gold in the query files). A cuisine that a
  system keeps as words to match, or a dish it takes for a cuisine, is right
  too: both ways find it. So is a meal ("lunch") without a filter on hours.
- unjudged: the share of the first ten nobody has graded. They count as 0 in
  nDCG@10, and `cond` is nDCG@10 with them skipped instead: the truth lies
  between, so a system with many of them must be judged before it is compared.

Differences between two systems are taken query by query and their 95%
interval is a bootstrap over queries. Standard library only, so that it runs
wherever the app does.
"""

import argparse
import collections
import json
import math
import os
import random
import re
import statistics
import sys
import time
import unicodedata
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DEPTH = 10


def queries(split=None):
    out = []
    for s in ("dev", "dev2", "heldout"):
        if split in (None, "all", s):
            for q in json.load(open(os.path.join(HERE, f"queries_{s}.json"), encoding="utf-8")):
                q["split"] = s
                out.append(q)
    return out


def judgements():
    """{query id: {entity key: (grade, breaks a hard constraint)}}. The last line for a pair wins."""
    out = collections.defaultdict(dict)
    path = os.path.join(HERE, "judgements.jsonl")
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            if line.strip():
                r = json.loads(line)
                out[r["id"]][r["key"]] = (0 if r.get("v") else r["g"], bool(r.get("v")))
    return out


# --- asking a system ----------------------------------------------------------

def ask_url(base, sub, q, limit, timeout):
    url = f"{base}/api/search/query?" + urllib.parse.urlencode({"subreddit": sub, "q": q, "limit": limit, "mode": "full"})
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.load(r)


def app_system(root, gold):
    sys.path.insert(0, os.path.abspath(root))
    import db
    from app import search, searchpack
    # As the server does it. Without the packs every query falls back to words
    # over the live tables, which takes seconds and scores a third lower.
    searchpack.start(db.connect, wait=90)
    fixed = json.load(open(os.path.join(HERE, "gold_parsed.json"), encoding="utf-8")) if gold else None

    def ask(rec, limit):
        if fixed is None:
            vocab = search.vocabulary(rec["sub"])
            t = time.perf_counter()
            parsed = search.understand(rec["sub"], rec["q"], "fast", vocab)
            read = time.perf_counter() - t
        else:
            g, read = fixed[rec["id"]], None
            fs = lambda xs: [search.Filter(f["kind"], f["label"], frozenset(f["keys"])) for f in xs]
            parsed = search.Parsed(search_text=g["search_text"], include=fs(g["include"]), exclude=fs(g["exclude"]))
            for name in ("terms", "order", "avoid_text"):
                if name in g and hasattr(parsed, name):
                    setattr(parsed, name, g[name])
        out = search.retrieve(rec["sub"], parsed, limit)
        out["parse"] = parsed.as_json()
        out["read_ms"] = None if read is None else round(read * 1000, 2)
        return out
    return ask


def run(a):
    ask = None if a.url else app_system(a.app, a.gold)
    out, qs = {}, queries(a.split)
    extra = [json.loads(line) for line in open(a.extra, encoding="utf-8")] if a.extra else []
    for i, rec in enumerate(qs + extra):
        t = time.perf_counter()
        try:
            r = ask_url(a.url, rec["sub"], rec["q"], a.limit, a.timeout) if a.url else ask(rec, a.limit)
            out[rec["id"]] = {"keys": [x["entity_key"] for x in r["items"]], "parse": r.get("parse"),
                              "semantic": r.get("semantic"), "read_ms": r.get("read_ms")}
        except Exception as e:
            out[rec["id"]] = {"keys": [], "error": f"{type(e).__name__}: {str(e)[:120]}"}
        out[rec["id"]]["ms"] = round((time.perf_counter() - t) * 1000, 1)
        if a.verbose and (i + 1) % 20 == 0:
            print(i + 1, "of", len(qs) + len(extra), file=sys.stderr, flush=True)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    json.dump(out, open(a.out, "w", encoding="utf-8"), ensure_ascii=False)
    bad = sum("error" in r for r in out.values())
    ms = sorted(r["ms"] for r in out.values())
    print(f"{len(out)} queries, {bad} failed, median {ms[len(ms) // 2]:.0f} ms, slowest {ms[-1]:.0f} ms -> {a.out}")


# --- scoring one query --------------------------------------------------------

def fold(text):
    s = re.sub(r"['’‘]", "", (text or "").lower())
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s).split())


# One meaning under several labels: what the gold calls it and what a vocabulary might.
SAME = {}
for row in ("burgers|hamburgers|burger", "barbecue|bbq|barbeque", "bakery|bakeries|bakery products desserts|desserts|dessert",
            "coffee|coffee tea|cafe|coffee shop", "bagels|bagels pretzels|bagel", "ice cream|frozen desserts",
            "jewish|jewish kosher|jewish deli|deli", "persian|iranian", "steakhouse|steak|steakhouses",
            "asian|asian asian fusion|asian fusion", "hot dogs|hotdogs|hot dog", "cajun|creole cajun|creole|cajun creole",
            "bar|bars", "sandwiches|sandwich", "soul food|southern", "chicken|fried chicken"):
    names = row.split("|")
    SAME.update({n: names[0] for n in names})


def same(text):
    f = fold(text)
    return SAME.get(f, f)


def reading(parse):
    """A system's parse as the sets the gold is compared on."""
    got = collections.defaultdict(set)
    if not parse:
        return got
    for side, prefix in (("include", ""), ("exclude", "not_")):
        for f in parse.get(side) or []:
            got[prefix + f["type"]].add(same(f["value"]))
    if parse.get("similar"):
        got["similar"].add(parse["similar"])
    return got


# One area under several names. No two cities clash.
AREAS = {}
for row in ("river north|rino", "kearny mesa|convoy", "domain|the domain", "theater district|times square|midtown theater district",
            "gaslamp quarter|gaslamp", "federal boulevard|federal|on federal|south federal", "beaches|the beaches",
            "san fernando valley|the valley|in the valley|valley", "east austin|east side", "college street|college|college st|little italy",
            "highlands|the highlands|highland", "bedford stuyvesant|bed stuy", "downtown|downtown los angeles|dtla|downtown la", "tennyson|tennyson street",
            "devon|devon avenue", "queen west|queen w", "king west|king w", "campus|university of texas|ut campus|west campus", "westside|west side", "pacific beach|pb", "ocean beach|ob", "financial district|fidi", "east end|the east end"):
    names = row.split("|")
    AREAS.update({n: names[0] for n in names})
# A narrower cuisine a system may read where the gold says the wider one and
# keeps the rest as words ("korean" and "barbecue").
WIDER = {"korean bbq": "korean", "sichuan": "chinese", "cantonese": "chinese", "shanghainese": "chinese", "south indian": "indian", "north indian": "indian",
         "tamil": "south indian", "oaxacan": "mexican", "tex mex": "mexican"}
HOURS_THAT_FILTER = re.compile(r"now|late|midnight|24|\d|monday|tuesday|wednesday|thursday|friday|saturday|sunday")


def read_right(q, parse):
    """{field: right?} for one query, for the fields a filter can carry."""
    g, got = q["gold"], reading(parse)
    text = f" {fold(parse.get('search_text'))} "
    area = lambda xs: {AREAS.get(fold(x), fold(x)) for x in xs}
    out = {"area": area(got["area"]) == area(g.get("area") or []), "not_area": area(got["not_area"]) == area(g.get("not_area") or [])}
    meaning = {same(w) for m in g.get("meaning") or [] for w in [m, *m.split()]}
    want, have = {same(x) for x in g.get("cuisine") or []}, got["cuisine"]
    read = set(have)
    have = have | {WIDER[c] for c in have if c in WIDER}
    # A dish kept as words ("dim sum") says its cuisine by itself.
    dish = any(f" {fold(m)} " in text for m in g.get("meaning") or [])
    out["cuisine"] = (all(c in have or f" {c}" in text or WIDER.get(c) in have or dish for c in want)
                      and all(c in want or c in meaning or c in WIDER and WIDER[c] in want for c in read))
    out["not_cuisine"] = {same(x) for x in g.get("not_cuisine") or []} <= got["not_cuisine"] | got["not_tag"]
    inside = lambda a, b: set(fold(a).split()) <= set(fold(b).split())
    names = lambda k, shown: any(inside(k, x) or inside(x, k) for x in shown)
    out["place"] = names(g["place"], got["restaurant"]) if g.get("place") else not got["restaurant"]
    out["similar"] = names(g["similar_to"], got["similar"]) if g.get("similar_to") else not got["similar"]
    out["not_place"] = len(got["not_restaurant"]) >= len(g.get("not_place") or [])
    out["price"] = bool(got["price"] | got["not_price"]) == bool(g.get("price"))
    hours = g.get("hours") or []
    if HOURS_THAT_FILTER.search(fold(" ".join([hours] if isinstance(hours, str) else hours))):
        out["hours"] = bool(got["hours"] | got["not_hours"])
    out["diet"] = bool(got["diet"]) == bool(g.get("diet"))
    return out


def dcg(grades):
    return sum((2 ** g - 1) / math.log2(i + 2) for i, g in enumerate(grades))


def score(q, answer, judged):
    keys, mine = answer["keys"][:DEPTH], judged.get(q["id"], {})
    out = {"n": len(keys), "error": "error" in answer}
    target = q["gold"].get("place")
    if q["type"] == "name" and target:
        at = keys.index(target) + 1 if target in keys else 0
        out.update(rr=1 / at if at else 0.0, first=float(at == 1))
    if mine:
        best = sorted((g for g, _ in mine.values()), reverse=True)[:DEPTH]
        got = [mine[k][0] if k in mine else None for k in keys]
        if best and best[0] >= 2:
            out["ndcg"] = dcg([g or 0 for g in got]) / dcg(best)
            out["cond"] = dcg([g for g in got if g is not None]) / dcg(best)
            # Over the good places there are, so a query with three good answers can be perfect.
            good = sum(g >= 2 for g, _ in mine.values())
            out["p5"] = sum((g or 0) >= 2 for g in got[:5]) / min(5, good)
        out["unjudged"] = sum(g is None for g in got) / len(keys) if keys else 0.0
        if q.get("must"):
            out["clean"] = float(bool(keys) and not any(k in mine and mine[k][1] for k in keys))
            # Of the places shown and judged, how many break a hard wish: one
            # bad row in ten is not the same as ten.
            seen = [mine[k][1] for k in keys if k in mine]
            out["breach"] = sum(seen) / len(seen) if seen else None
    if answer.get("parse"):
        r = read_right(q, answer["parse"])
        out["read"] = float(all(r.values()))
        out["misread"] = [f for f, ok in r.items() if not ok]
    return out


METRICS = ("ndcg", "cond", "p5", "clean", "breach", "read", "first", "rr", "unjudged")


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def table(rows, by):
    groups = collections.defaultdict(list)
    for q, s in rows:
        groups[by(q)].append(s)
    print(f"{'':14}{'n':>5}" + "".join(f"{m:>10}" for m in METRICS))
    for name in sorted(groups, key=str):
        cells = [mean([s.get(m) for s in groups[name]]) for m in METRICS]
        print(f"{str(name):14}{len(groups[name]):>5}" + "".join(f"{'' if c is None else format(c, '.3f'):>10}" for c in cells))


def show(a):
    answers, judged = json.load(open(a.run, encoding="utf-8")), judgements()
    rows = [(q, score(q, answers[q["id"]], judged)) for q in queries(a.split) if q["id"] in answers]
    table(rows, lambda q: q["split"])
    if a.types:
        print()
        table(rows, lambda q: q["type"])
        print()
        table(rows, lambda q: q["sub"])
    if a.worst:
        # Only ever the dev half: whoever tunes must not read the other.
        print("\nworst of the dev half")
        dev = sorted((r for r in rows if r[0]["split"] == "dev" and r[1].get("ndcg") is not None), key=lambda r: r[1]["ndcg"])
        for q, s in dev[:a.worst]:
            grades = [judged[q["id"]].get(k, ("?",))[0] for k in answers[q["id"]]["keys"][:DEPTH]]
            print(f"{s['ndcg']:.2f} {q['id']} [{q['type']}] {q['q']}\n     {grades} misread {s.get('misread')} "
                  f"{json.dumps(answers[q['id']].get('parse'), ensure_ascii=False)[:300]}")


def read_practice(a):
    """How the practice queries are read: no search is run and no place graded,
    so a change to the reader shows here in seconds."""
    sys.path.insert(0, os.path.abspath(a.app))
    from app import search
    fields, whole, missed = collections.defaultdict(list), [], []
    for q in json.load(open(os.path.join(HERE, "practice.json"), encoding="utf-8")):
        right = read_right(q, search.understand(q["sub"], q["q"], "fast", search.vocabulary(q["sub"])).as_json())
        for k, ok in right.items():
            fields[k].append(ok)
        whole.append(all(right.values()))
        if not whole[-1]:
            missed.append((q, [k for k, ok in right.items() if not ok]))
    print(f"every field right {statistics.mean(whole):.3f} of {len(whole)}; " + ", ".join(f"{k} {statistics.mean(v):.3f}" for k, v in fields.items()))
    for q, bad in missed[:a.misses]:
        print(q["id"], q["sub"], bad, q["q"])


def interval(diffs, rounds=5000):
    rng = random.Random(7)
    n = len(diffs)
    means = sorted(sum(rng.choices(diffs, k=n)) / n for _ in range(rounds))
    return means[int(rounds * .025)], means[int(rounds * .975)]


def compare(a):
    one, two, judged = json.load(open(a.a, encoding="utf-8")), json.load(open(a.b, encoding="utf-8")), judgements()
    qs = [q for q in queries(a.split) if q["id"] in one and q["id"] in two]
    print(f"second minus first, paired; 95% interval by bootstrap over queries\n"
          f"{'':24}{'metric':8}{'n':>5}{'first':>8}{'second':>8}{'diff':>8}   interval         better/worse")
    groups = [("all", lambda q: True), ("dev", lambda q: q["split"] == "dev"), ("heldout", lambda q: q["split"] == "heldout")]
    groups += [(f"heldout {t}", lambda q, t=t: q["split"] == "heldout" and q["type"] == t) for t in sorted({q["type"] for q in qs})]
    groups += [(f"heldout {t}", lambda q, t=t: q["split"] == "heldout" and q["sub"] == t) for t in sorted({q["sub"] for q in qs})]
    for name, keep in groups:
        for m in ("ndcg", "p5", "clean", "read", "first") if name in ("all", "dev", "heldout") else ("ndcg",) if not name.endswith(" name") else ("first",):
            pairs = [(score(q, one[q["id"]], judged).get(m), score(q, two[q["id"]], judged).get(m)) for q in qs if keep(q)]
            pairs = [(x, y) for x, y in pairs if x is not None and y is not None]
            if len(pairs) < 2:
                continue
            d = [y - x for x, y in pairs]
            lo, hi = interval(d)
            print(f"{name:24}{m:8}{len(d):>5}{statistics.mean(x for x, _ in pairs):>8.3f}{statistics.mean(y for _, y in pairs):>8.3f}"
                  f"{statistics.mean(d):>+8.3f}   [{lo:+.3f}, {hi:+.3f}]   {sum(x > 1e-9 for x in d)}/{sum(x < -1e-9 for x in d)}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="cmd", required=True)
    r = s.add_parser("run")
    r.add_argument("--url")
    r.add_argument("--app", default=os.path.join(HERE, "..", ".."))
    r.add_argument("--gold", action="store_true")
    r.add_argument("--out", required=True)
    r.add_argument("--split", default="all")
    r.add_argument("--limit", type=int, default=20)
    r.add_argument("--timeout", type=float, default=300)
    r.add_argument("--extra", help="more records to ask, one JSON object a line with id, sub and q")
    r.add_argument("--verbose", action="store_true")
    w = s.add_parser("show")
    w.add_argument("run")
    w.add_argument("--split", default="all")
    w.add_argument("--types", action="store_true")
    w.add_argument("--worst", type=int, default=0)
    c = s.add_parser("compare")
    c.add_argument("a")
    c.add_argument("b")
    c.add_argument("--split", default="all")
    d = s.add_parser("read")
    d.add_argument("--app", default=os.path.join(HERE, "..", ".."))
    d.add_argument("--misses", type=int, default=0)
    a = p.parse_args()
    {"read": read_practice, "run": run, "show": show, "compare": compare}[a.cmd](a)


if __name__ == "__main__":
    main()
