"""Make it obvious whether the database tests ran.

They skip quietly without a throwaway Postgres (see tests/pgtest.py), and a
green run with half the suite skipped reads like a full pass. So the header
and the final summary both say which it was.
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


def pytest_report_header(config):
    if pgtest.URL:
        return f"database tests: ON against {pgtest.URL}"
    return f"database tests: OFF -- {pgtest.SKIP_REASON}"


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    if not pgtest.URL:
        terminalreporter.write_sep("!", pgtest.SKIP_REASON, yellow=True)
