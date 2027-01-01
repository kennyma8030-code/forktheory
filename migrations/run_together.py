"""Run several migration files as one transaction: all of them happen or none.

Each file has a begin and a commit of its own, for running it alone, so handing
several to psql commits after the first even with -1. Here those two lines are
left out of every file and one commit follows the last, so the poller, which
refreshes by itself, never sees some of the files without the others. An error
in any of them leaves nothing behind.

    python migrations/run_together.py migrations/first.sql migrations/second.sql

It writes to DATABASE_URL, which is production. Before the commit it prints
what the merges and the copied summaries now count, to hold against what was
expected.
"""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

COUNTS = (
    ("overrides (city, review 2026-12, 2026-12b, 2026-12c, all)",
     """select subreddit, count(*) filter (where note like 'review 2026-12:%'),
               count(*) filter (where note like 'review 2026-12b:%'),
               count(*) filter (where note like 'review 2026-12c:%'), count(*)
        from alias_overrides group by 1 order by 1"""),
    ("hidden names", "select subreddit, count(*) from excluded_entities group by 1 order by 1"),
    ("summaries copied (city, all, into a row that held none)",
     """select subreddit, count(*), count(*) filter (where usage ? 'replaced')
        from place_summaries where usage ->> 'copied_from' is not null group by 1 order by 1"""),
)


def body(path):
    """The file without its own begin and commit. A file that does not have
    exactly one of each is not one this can take apart, so it is refused."""
    with open(path, encoding="utf-8") as f:
        sql = f.read()
    for word in ("begin", "commit"):
        sql, n = re.subn(rf"^{word};[ \t]*$", "", sql, flags=re.M)
        if n != 1:
            raise ValueError(f"{path}: {n} lines say '{word};', and there must be one")
    return sql


def run(conn, paths, log=print):
    """Every file is read before the first is run."""
    files = [(os.path.basename(p), body(p)) for p in paths]
    try:
        with conn.cursor() as cur:
            for name, sql in files:
                cur.execute(sql)
                log(f"ran, not committed: {name}")
            for notice in conn.notices:
                log(notice.rstrip())
            for title, sql in COUNTS:
                cur.execute(sql)
                log(title, *cur.fetchall(), sep="\n  ")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    log("committed")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    import db

    conn = db.connect()
    print("database:", conn.info.host, conn.info.dbname)
    run(conn, sys.argv[1:])
