"""Read what was said about a place, and which posts it came up under, before labelling it.

    python read.py CITY "place key" [how many]
"""

import sys

import data
from data import lab


def main():
    sub, key, n = sys.argv[1], sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 6
    m = lab.load("mentions", sub, ["key", "comment_id", "thread_id"])
    m = m[m.key == key]
    c = lab.load("comments", sub, ["comment_id", "body"]).set_index("comment_id").body
    p = data.get(sub)[1].set_index("thread_id")
    for cid, t in m.drop_duplicates("comment_id")[["comment_id", "thread_id"]].head(n).itertuples(index=False):
        print(f"[{p.title[t][:90]} | {p.places[t]} places] {' '.join(c.get(cid, '').split())[:260]}")


if __name__ == "__main__":
    main()
