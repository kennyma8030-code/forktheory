"""Draw the seeds of the last check by hash, so nobody chose them: one for each
city and tier, then nine more from the next in line. Run once, before labelling."""

import hashlib
import json

import work  # first, it sets the path to lab
import lab

LAST = "r10"


def main():
    used, first, second = work.seedset(LAST), [], []
    for sub in lab.CITIES:
        p = lab.dev_seeds(sub)
        p = p[~p.key.isin(used[sub])]
        for t in ("popular", "known", "thin"):
            h = sorted((hashlib.sha256(f"fans-fresh|{sub}|{k}".encode()).hexdigest(), sub, k) for k in p.key[p.people.map(lab.tier) == t])
            first.append(h[0])
            second.append(h[1])
    out = {sub: [] for sub in lab.CITIES}
    for _, sub, k in first + sorted(second)[:9]:
        out[sub].append(k)
    (work.HERE / "fresh.json").write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
