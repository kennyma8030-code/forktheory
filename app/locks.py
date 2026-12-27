"""The Postgres advisory lock that serialises refreshes of the scores.

A threading.Lock only stops two refreshes in one process, and production
runs two uvicorn workers, a poller and a daily extraction. refresh.py takes
this lock around every refresh and rebuild, whoever asked, and waits for it.
/api/admin/refresh takes it first, without waiting, so that it can answer
whether its refresh is the one running; the lock counts per session, so
refresh.py taking it again on the same connection is fine.

Kept free of app imports so the pipeline scripts can take it.
"""

# The ASCII bytes "nycRefsh": 0x6E796352_65667368 = 7960503021893743464.
# Keep this value stable: it is shared by every process that refreshes, and
# two processes holding different keys would each think they ran alone.
REFRESH_LOCK_KEY = 0x6E796352_65667368


def try_lock(conn, key=REFRESH_LOCK_KEY):
    """Take a session-level advisory lock without waiting. True if taken.

    Session-level, not transaction-level, because a refresh commits after
    every city and must keep the lock across all of them.
    """
    with conn.cursor() as cur:
        cur.execute("select pg_try_advisory_lock(%s)", (key,))
        ok = cur.fetchone()[0]
    if not conn.autocommit:
        conn.commit()
    return ok


def unlock(conn, key=REFRESH_LOCK_KEY):
    if not conn.autocommit:
        conn.rollback()       # a failed statement may have left the transaction aborted
    with conn.cursor() as cur:
        cur.execute("select pg_advisory_unlock(%s)", (key,))
    if not conn.autocommit:
        conn.commit()
