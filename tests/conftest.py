"""Make it obvious whether the database tests ran.

They skip quietly without a throwaway Postgres (see tests/pgtest.py), and a
green run with half the suite skipped reads like a full pass. So the header
and the final summary both say which it was. CI sets REQUIRE_DB_TESTS=1,
which turns the quiet skip into a failed run: nobody reads the header of a
green check.
"""

import functools
import json
import os
import subprocess
import sys
import time

import psycopg2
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


def pytest_collection_finish(session):
    """CI's servers start and Bun arrives while the tests are read, so they are
    waited for only here. Where the tests run in several processes each asks
    for its own server."""
    if os.environ.get("REQUIRE_DB_TESTS") != "1":
        return
    end = time.monotonic() + 60
    while True:
        try:
            conn = pgtest.connect()
            break
        except psycopg2.OperationalError as e:
            if time.monotonic() > end:
                raise pytest.UsageError(f"REQUIRE_DB_TESTS=1 but the test server does not answer: {e}")
            time.sleep(0.1)
    try:
        if not pgtest.has_pgvector(conn):
            raise pytest.UsageError("REQUIRE_DB_TESTS=1 but the test server has no pgvector")
    finally:
        conn.close()
    bun = os.environ.get("BUN")
    if bun and any(i.path.name == "test_pipeline_alerts.py" for i in session.items):
        while not _runs(bun):
            if time.monotonic() > end:
                raise pytest.UsageError(f"BUN={bun} does not run")
            time.sleep(0.2)


def _runs(program):
    try:
        return subprocess.run([program, "--version"], capture_output=True).returncode == 0
    except OSError:
        return False


# SHARD=2/8 runs the second of eight parts, which CI does on a machine each.
#
# What is dealt out is every test file, and by itself every class that
# seconds.json lists under its file: the long ones. A class is never split,
# because many fill their database once for all their cases. The longest go
# first, each to the part with the least to do. The files come from the folder
# and the seconds only decide who runs what, so a new test cannot be left out:
# a file that is not listed is guessed at, and a class that is not listed goes
# with its file.
HERE = os.path.dirname(os.path.abspath(__file__))


@functools.cache
def _shard():
    """({file or class: seconds}, those of this part), or None without SHARD."""
    if not os.environ.get("SHARD"):
        return None
    part, parts = (int(n) for n in os.environ["SHARD"].split("/"))
    if not 1 <= part <= parts:
        raise pytest.UsageError(f"SHARD={os.environ['SHARD']} names no part")
    with open(os.path.join(HERE, "seconds.json"), encoding="utf-8") as f:
        listed = json.load(f)
    files = {n for n in os.listdir(HERE) if n.startswith("test_") and n.endswith(".py")}
    cost = dict.fromkeys(files, 2.0) | {k: s for k, s in listed.items() if k.partition("::")[0] in files}
    load, mine = [0.0] * parts, set()
    for unit in sorted(cost, key=lambda u: (-cost[u], u)):
        least = load.index(min(load))
        load[least] += cost[unit]
        if least == part - 1:
            mine.add(unit)
    return cost, mine


def pytest_ignore_collect(collection_path):
    """Files of which this part runs nothing are not even read."""
    if _shard() and collection_path.name.startswith("test_") and collection_path.suffix == ".py":
        return True if collection_path.name not in {u.partition("::")[0] for u in _shard()[1]} else None


def pytest_collection_modifyitems(config, items):
    if not _shard():
        return
    cost, mine = _shard()

    def unit(item):
        long = "::".join([item.path.name, *item.nodeid.split("::")[1:2]])
        return long if long in cost else item.path.name
    kept = [i for i in items if unit(i) in mine]
    config.hook.pytest_deselected(items=[i for i in items if unit(i) not in mine])
    # The long classes first, so that none is left to finish alone.
    items[:] = sorted(kept, key=lambda i: -cost[unit(i)] if "::" in unit(i) else 0)


def pytest_report_header(config):
    if pgtest.URL:
        return f"database tests: ON against {pgtest.URL}"
    return f"database tests: OFF -- {pgtest.SKIP_REASON}"


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    if not pgtest.URL:
        terminalreporter.write_sep("!", pgtest.SKIP_REASON, yellow=True)
