"""Has a place closed? Decided from what people say, since nothing else knows.

Production never fills places.closed, but each mention carries what its writer
said of the place's state: closed, opened or moved. One such word settles
nothing alone. It may be about Mondays, one branch of six, a rumour, or a
closing since undone. So the people who say closed are weighed against the
people who go on speaking of the place as there to be visited.

    python closed.py                writes work/combined/closed_<city>.parquet
    python closed.py CITY KEY ...   shows the counts for some places
"""

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import lab  # noqa: E402

WORK = lab.DATA / "work" / "combined"
SHARE = 0.25    # of those naming it as current since the first report, how many must say closed
COLUMNS = ["key", "person", "created_utc", "status", "timeframe"]


def counts(m):
    """The people on each side, for one place's mentions."""
    m = m.sort_values("created_utc")
    c = m[m.status == "closed"]
    if c.empty:
        return dict(closed=0, past=0, live=0, here=0, back=0, again=0)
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
    return dict(closed=len(said), past=len(past), live=len(live), here=len(here), back=back.person.nunique(), again=again)


def is_closed(n):
    """Closed when those who say so, with those who speak of it only in the
    past, outnumber the people who came after the last such report and spoke of
    it as open; when they were not a small part of the talk to begin with, as
    they are when one branch of a chain shuts; and when two people or more have
    not since said it is back."""
    if not n["closed"]:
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


if __name__ == "__main__":
    if len(sys.argv) > 2:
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
