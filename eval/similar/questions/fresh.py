"""Seeds nobody chose, to see how far the score rests on the ones that were.

The hash picks them, evenly over tiers and as evenly as it goes over cities,
from development seeds no round has used. They are scored once, on the baseline
and the final version, after the final version is fixed.
"""

import hashlib
import json

from data import lab
import sets

EACH = 10  # per tier


def draw():
    used = {(s, k) for s, ks in sets.seedset().items() for k in ks}
    out = {}
    for t in ("popular", "known", "thin"):
        lines = []
        for sub in lab.CITIES:
            d = lab.dev_seeds(sub)
            keys = [k for k, p in zip(d.key, d.people) if lab.tier(p) == t and (sub, k) not in used]
            keys.sort(key=lambda k: hashlib.md5(f"questions-fresh:{sub}:{k}".encode()).hexdigest())
            lines += [(i, hashlib.md5(f"{t}:{sub}".encode()).hexdigest(), sub, k) for i, k in enumerate(keys[:3])]
        for _, _, sub, k in sorted(lines)[:EACH]:
            out.setdefault(sub, []).append(k)
    return out


if __name__ == "__main__":
    print(json.dumps(draw(), ensure_ascii=False, indent=1))
