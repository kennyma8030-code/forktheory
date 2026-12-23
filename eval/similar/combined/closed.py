"""Has a place closed? Decided from what people say, since nothing else knows.

Production never fills places.closed, but each mention carries what its writer
said of the place's state: closed, opened or moved. One such word settles
nothing alone. It may be about Mondays, one branch of six, a rumour, or a
closing since undone. So the people who say closed are weighed against the
people who go on speaking of the place as there to be visited.

    python closed.py                writes work/combined/closed_<city>.parquet
    python closed.py CITY KEY ...   shows the counts for some places
    python closed.py check          scores the rule on the places read by hand

similar.py has the same rule for the site; change the two together.
"""

import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import lab  # noqa: E402

WORK = lab.DATA / "work" / "combined"
SHARE = 0.25    # of those naming it as current since the first report, how many must say closed
ALONE = 50      # one person's word is taken only below this many people
COLUMNS = ["key", "person", "created_utc", "status", "timeframe"]


def counts(m):
    """The people on each side, for one place's mentions."""
    m = m.sort_values("created_utc")
    c = m[m.status == "closed"]
    if c.empty:
        return dict(closed=0, past=0, live=0, here=0, back=0, again=0, people=m.person.nunique())
    said = set(c.person)
    since = m[m.created_utc >= c.created_utc.min()]
    now = (since.status != "closed") & (since.timeframe != "past")
    live = set(since[now].person) - said
    # Speaking of it only as something that was: "I miss their brisket".
    past = set(since[since.timeframe == "past"].person) - said - live
    here = set(since[now & (since.created_utc > c.created_utc.max())].person)
    # Reopened: said after half of the closing reports were in, so that a
    # farewell week's confusion does not count as a return.
    first = c.drop_duplicates("person").created_utc
    back = m[(m.status == "opened") & (m.created_utc > first.iloc[len(first) // 2])]
    again = c[c.created_utc > back.created_utc.max()].person.nunique() if len(back) else 0
    return dict(closed=len(said), past=len(past), live=len(live), here=len(here), back=back.person.nunique(), again=again,
                people=m.person.nunique())


def is_closed(n):
    """Closed when those who say so, with those who speak of it only in the
    past, outnumber the people who came after the last such report and spoke of
    it as open; when they were not a small part of the talk to begin with, as
    they are when one branch of a chain shuts; and when two people or more have
    not since said it is back. Of a place many know, two people must say it."""
    if not n["closed"] or (n["closed"] + n["past"] < 2 and n["people"] >= ALONE):
        return False
    if n["back"] >= 2 and n["back"] > n["again"]:
        return False
    return n["closed"] + n["past"] > n["here"] and n["closed"] >= SHARE * (n["closed"] + n["live"])


def closed(sub):
    """The places of a city that have closed, with their counts."""
    m = lab.load("mentions", sub, COLUMNS)
    m = m[m.key.isin(m.key[m.status == "closed"].unique())]
    d = pd.DataFrame([{"key": k, **counts(g)} for k, g in m.groupby("key")])
    return d.assign(is_closed=[is_closed(r) for r in d.to_dict("records")])


def check():
    """How often the rule is right on what was read by hand: closed_read.jsonl
    as the snapshot stands, and closed_lone.jsonl as a build on that day would
    have found it, when one person had said closed and nobody had spoken since."""
    held, tally = {}, {}
    for name in ("closed_read", "closed_lone"):
        for line in (Path(__file__).parent / f"{name}.jsonl").read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            if r["sub"] not in held:
                held[r["sub"]] = dict(tuple(lab.load("mentions", r["sub"], COLUMNS).groupby("key")))
            m = held[r["sub"]][r["key"]]
            if "until" in r:
                m = m[pd.to_datetime(m.created_utc, utc=True) <= pd.Timestamp(r["until"])]
            if r["closed"] != "cannot tell":
                said = "closed" if is_closed(counts(m)) else "open"
                tally.setdefault(r["set"], []).append((said, said == ("closed" if r["closed"] == "yes" else "open")))
    for name, t in tally.items():
        of = {w: [ok for said, ok in t if said == w] for w in ("closed", "open")}
        print(f"{name}: right on {sum(ok for _, ok in t)} of {len(t)}; "
              + ", ".join(f"{len(v)} called {w}, {sum(v)} rightly" for w, v in of.items()))


if __name__ == "__main__":
    if sys.argv[1:] == ["check"]:
        check()
    elif len(sys.argv) > 2:
        m = lab.load("mentions", sys.argv[1], COLUMNS)
        for k in sys.argv[2:]:
            n = counts(m[m.key == k])
            print(k, "closed" if is_closed(n) else "open", n)
    else:
        for sub in lab.CITIES:
            d = closed(sub)
            d.to_parquet(WORK / f"closed_{sub}.parquet", index=False)
            can = set(lab.candidates(sub).key)
            print(sub, "closed:", int((d.is_closed & d.key.isin(can)).sum()), "of", len(can), "places that may be suggested")
