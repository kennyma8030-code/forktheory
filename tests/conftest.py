"""Make it obvious whether the database tests ran.

They skip quietly without a throwaway Postgres (see tests/pgtest.py), and a
green run with half the suite skipped reads like a full pass. So the header
and the final summary both say which it was. CI sets REQUIRE_DB_TESTS=1,
which turns the quiet skip into a failed run: nobody reads the header of a
green check.
"""

import os
import sys

import pytest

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


def pytest_report_header(config):
    if pgtest.URL:
        return f"database tests: ON against {pgtest.URL}"
    return f"database tests: OFF -- {pgtest.SKIP_REASON}"


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    if not pgtest.URL:
        terminalreporter.write_sep("!", pgtest.SKIP_REASON, yellow=True)
