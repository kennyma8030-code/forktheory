"""Make it obvious whether the database tests ran.

They skip quietly without a throwaway Postgres (see tests/pgtest.py), and a
green run with half the suite skipped reads like a full pass. So the header
and the final summary both say which it was. CI sets REQUIRE_DB_TESTS=1,
which turns the quiet skip into a failed run: nobody reads the header of a
green check.
"""

import json
import os
import sys
from collections import defaultdict

import pytest

# A rebuild rests between two cities to leave the disk to the visitors
# (refresh.PAUSE). Nobody visits here, and it was most of the suite's time.
os.environ.setdefault("REFRESH_PAUSE_SECONDS", "0")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pgtest  # noqa: E402

# Where Ask's model calls go when a test has not pointed them at
# tests/fake_anthropic.py: a closed local port, so a test that reaches the
# model by mistake fails on a refused connection instead of calling the
# real, paid API with whatever key it holds.
NOWHERE = "http://127.0.0.1:9"


@pytest.fixture(autouse=True)
def _ask_never_reaches_the_real_api(monkeypatch):
    from app.ask import loop
    monkeypatch.setattr(loop, "BASE_URL", NOWHERE)


def pytest_configure(config):
    if os.environ.get("REQUIRE_DB_TESTS") != "1":
        return
    if not pgtest.URL:
        raise pytest.UsageError("REQUIRE_DB_TESTS=1 but TEST_DATABASE_URL is not set")
    pgtest.guard(pgtest.URL)
    conn = pgtest.connect()
    try:
        if not pgtest.has_pgvector(conn):
            raise pytest.UsageError("REQUIRE_DB_TESTS=1 but the test server has no pgvector")
    finally:
        conn.close()


def _class(item):
    return item.nodeid.rpartition("::")[0]


def pytest_collection_modifyitems(config, items):
    """SHARD=2/8 runs the second of eight parts, which CI does on a machine each.

    A class stays whole, because many fill their database once for all their
    cases. The longest classes are dealt first, each to the part with the least
    to do, and also run first, so that none is left to finish alone. The
    seconds in tests/seconds.json only decide who runs what: a class that is
    not in there is guessed at, and no test can be left out by a stale one.
    """
    shard = os.environ.get("SHARD")
    if not shard:
        return
    part, parts = (int(n) for n in shard.split("/"))
    if not 1 <= part <= parts:
        raise pytest.UsageError(f"SHARD={shard} names no part")
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "seconds.json"), encoding="utf-8") as f:
        seconds = json.load(f)
    classes = defaultdict(list)
    for item in items:
        classes[_class(item)].append(item)
    cost = {c: seconds.get(c, 0.05 * len(its)) for c, its in classes.items()}
    load, mine = [0.0] * parts, []
    for c in sorted(classes, key=lambda c: (-cost[c], c)):
        least = load.index(min(load))
        load[least] += cost[c]
        if least == part - 1:
            mine += classes[c]
    kept = set(mine)
    config.hook.pytest_deselected(items=[i for i in items if i not in kept])
    items[:] = mine


def pytest_report_header(config):
    if pgtest.URL:
        return f"database tests: ON against {pgtest.URL}"
    return f"database tests: OFF -- {pgtest.SKIP_REASON}"


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    if not pgtest.URL:
        terminalreporter.write_sep("!", pgtest.SKIP_REASON, yellow=True)
