"""Draw the held-out seeds, once: 5 popular, 4 known and 3 thin places a city.

    python eval/similar/holdout.py

By hash, not by hand, so nobody's favourites are in it; refuses to redraw,
because a test set that can be redrawn is one that can be shopped for.
"""

import hashlib
import json

import lab

TAKE = {"popular": 5, "known": 4, "thin": 3}


def main():
    out = lab.SEALED / "holdout.json"
    if out.exists():
        raise SystemExit(f"{out} exists; the held-out set is drawn once")
    drawn = {}
    for sub in lab.CITIES:
        s = lab.seeds(sub)
        s = s.assign(tier=s.people.map(lab.tier), h=[hashlib.md5(f"holdout-1:{sub}:{k}".encode()).hexdigest() for k in s.key])
        drawn[sub] = [k for t, n in TAKE.items() for k in s[s.tier == t].sort_values("h").key[:n]]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(drawn, indent=1, ensure_ascii=False), encoding="utf-8")
    print({k: len(v) for k, v in drawn.items()})


if __name__ == "__main__":
    main()
