"""Read what people wrote: a place's comments, or the comments behind a pair.

    look.py place CITY KEY        look.py pair CITY A B
"""

import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import lab  # noqa: E402
from evidence import WORK  # noqa: E402

if __name__ == "__main__":
    what, sub, *keys = sys.argv[1:]
    if set(keys) & lab.reserved(sub):
        sys.exit("a held-out seed: not to be looked at")
    c = lab.load("comments", sub).set_index("comment_id").body
    if what == "place":
        m = lab.load("mentions", sub, ["key", "comment_id"])
        ids = m[m.key == keys[0]].comment_id.unique()[:14]
        for i in ids:
            print(i, "|", " ".join(c.get(i, "").split())[:350])
    else:
        a, b = sorted(keys)
        for f in sorted(WORK.glob(f"*_{sub}.parquet")):
            e = pd.read_parquet(f)
            if "a" in e:
                for r in e[(e.a == a) & (e.b == b)].itertuples():
                    print(f.stem, r.kind, r.comment_id, "|", " ".join(c.get(r.comment_id, "").split())[:500])
