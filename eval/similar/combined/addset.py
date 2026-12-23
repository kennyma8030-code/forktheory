"""Adds a named set of seeds to sets.json, once: python addset.py NAME '{"FoodNYC": ["joon"], ...}'"""

import json
import sys

from sheets import SETS, sets


def main(name, seeds):
    d = json.loads(SETS.read_text(encoding="utf-8"))
    if name in d:
        raise SystemExit(f"{name} is there already; a set is not redrawn")
    d[name] = seeds
    SETS.write_text("{\n" + ",\n".join(f' "{k}": {{\n' + ",\n".join(f'  "{c}": {json.dumps(s, ensure_ascii=False)}' for c, s in v.items()) + "\n }"
                                       for k, v in d.items()) + "\n}\n", encoding="utf-8", newline="\n")
    print({k: sum(map(len, v.values())) for k, v in d.items()}, sum(map(len, sets().values())))


if __name__ == "__main__":
    main(sys.argv[1], json.loads(sys.argv[2]))
