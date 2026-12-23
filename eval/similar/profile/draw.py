"""Draws the fresh check: development seeds picked by hash, so nobody chose them.

    python draw.py

Five a city: one from each tier, and two more from tiers that take turns, so all
three weigh about the same. Seeds any round has used are passed over. It runs once.
"""

import hashlib
import json

import devset
import lab

TIERS = ("popular", "known", "thin")


def order(sub, key):
    return hashlib.sha256(f"profile fresh|{sub}|{key}".encode()).hexdigest()


def draw(places, used, sub, extra):
    """places: {key: people}. extra: the tiers that give a second seed."""
    out = []
    for tier in TIERS:
        keys = sorted((k for k, n in places.items() if lab.tier(n) == tier and k not in used),
                      key=lambda k: order(sub, k))
        out += keys[:2 if tier in extra else 1]
    return out


if __name__ == "__main__":
    sets = devset.load()
    if "fresh" in sets:
        raise SystemExit("already drawn")
    used, fresh = devset.seedset(), {}
    for i, sub in enumerate(lab.CITIES):
        p = lab.dev_seeds(sub)
        extra = {TIERS[i % 3], TIERS[(i + 1) % 3]}
        fresh[sub] = draw(dict(zip(p.key, p.people)), set(used[sub]), sub, extra)
        print(sub, fresh[sub])
    devset.SETS.write_text(json.dumps({**sets, "fresh": fresh}, ensure_ascii=False, indent=1) + "\n",
                           encoding="utf-8", newline="\n")
