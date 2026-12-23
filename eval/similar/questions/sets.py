"""The development seeds, by the round that added them. Never remove one."""

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
FILE = HERE / "sets.json"


def rounds():
    return json.loads(FILE.read_text(encoding="utf-8"))


def seedset(*names):
    """{city: [seed, ...]} for the named rounds, or for all of them."""
    out = {}
    for name, cities in rounds().items():
        if not names or name in names:
            for sub, seeds in cities.items():
                out.setdefault(sub, []).extend(seeds)
    return out
