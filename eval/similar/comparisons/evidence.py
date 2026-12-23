"""Every piece of evidence that someone weighed one place against another.

One row a piece: the pair (a, b), who said it, where, and what sort of
statement it was. Rows are kept apart by kind so a later step can trust them
differently, and so each kind can be tested alone. Written once a city to the
work folder; ranking reads that and never the comments again.
"""

import sys
from collections import defaultdict
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import lab  # noqa: E402
from names import Resolver, names  # noqa: E402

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


def fold(rows):
    """Order the pair, so A over B and B under A from one comment are one row."""
    rows = [(min(a, b), max(a, b), *rest) for a, b, *rest in rows]
    return pd.DataFrame(rows, columns=COLUMNS).drop_duplicates(["a", "b", "person", "comment_id", "kind"])
