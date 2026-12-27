"""Build and refresh the scoring layer.

Until this existed, scoring.sql and resolve.sql were applied by hand. That is
why production has no scoring views at all and why mention_weights sat at
13,328 rows against 13,651 in mentions -- the numbers on the board were a
snapshot of whenever someone last remembered.

Two jobs, deliberately separate:

  apply    re-run the view definitions. Safe any time: every statement is
           create-or-replace or guarded, so it is how a fresh database gets
           a scoring layer and how a changed scoring.sql reaches an old one.
           A file whose views already carry its hash is skipped, so a boot
           with nothing changed rebuilds nothing.
  refresh  recompute the three materialized views from current data.

Order is not optional. mention_weights reads entity_alias, and the momentum
views read mention_weights, so refreshing out of order silently scores new
mentions against yesterday's identities.

    python refresh.py            -> refresh the materialized views
    python refresh.py --apply    -> re-run the SQL that changed, then refresh
    python refresh.py --apply --force  -> re-run all of it, then refresh
"""

import argparse
import hashlib
import os
import re
import sys
import time

import db
import serving

HERE = os.path.dirname(os.path.abspath(__file__))

# Applied in order: resolve.sql's view reads restaurants, scoring.sql's views
# read each other, and scoring_v2.sql reads scoring.sql's -- which drop with
# CASCADE and take v2 along, so v2 must be re-applied after them every time.
SQL_FILES = ("scoring.sql", "scoring_v2.sql", "resolve.sql")

# Ask mode's views read the scoring views and go with them in the CASCADE,
# so they are rebuilt after them -- but not with them. They are an optional
# feature on a schema the owner creates by hand (ask_role_schema.sql), so
# apply_ask_views runs only where schema `ask` exists, in a transaction of
# its own after the scoring files have committed, and a failure there is
# logged without failing the boot or undoing the scoring rebuild.
ASK_VIEWS_FILE = "ask_views_schema.sql"
ASK_SCHEMA = "ask"
# Lock waits for the ask views: shorter than the scoring files' retries, as
# nothing else waits on them.
ASK_LOCK_WAITS = (5, 15)

# (name, can_refresh_concurrently). CONCURRENTLY needs a unique index and
# keeps the view readable while it rebuilds; momentum_windows has no unique
# key to give it one, and it is small, so it takes the lock.
#
# entity_leaderboard comes after everything it reads, so refreshing it first
# would serve the API a board built from the previous run's identities and
# weights. entity_leaderboard_v2 reads it, so it is the one that is last.
# The rating reads mention_weights through rating_mentions, the three voice
# views read rating_mentions, and entity_rating and entity_category_rating
# read the voices, so they follow it in that order.
VIEWS = (("entity_alias", True),
         ("mention_weights", True),
         ("rating_mentions", True),
         ("place_voices", True),
         ("place_recommenders", True),
         ("place_category_voices", True),
         ("entity_rating", True),
         ("entity_category_rating", True),
         ("mention_v2", True),
         ("momentum_windows", False),
         ("mention_resolution", True),
         ("entity_leaderboard", True),
         ("entity_leaderboard_v2", True))


# A name may be schema-qualified (ask_views_schema.sql's are `ask.x`).
_CREATES = re.compile(r"\bcreate\s+(?:or\s+replace\s+)?(?:materialized\s+)?view\s+"
                      r"(?:if\s+not\s+exists\s+)?((?:[a-z_][a-z0-9_]*\.)?[a-z_][a-z0-9_]*)", re.I)

# A name from created_views as to_regclass should look it up: an unqualified
# one in the current schema only, where the file created it, so a same-named
# relation elsewhere on the search path never answers for it.
_QUALIFIED = "case when position('.' in v) > 0 then v else current_schema() || '.' || v end"


def created_views(sql):
    """Every view and materialized view a file creates, in order, each as
    written: `name`, or `schema.name`."""
    names = _CREATES.findall(re.sub(r"--[^\n]*", "", sql))
    return list(dict.fromkeys(n.lower() for n in names))


def marker(name, sql):
    """The comment each view a file creates carries once that file is applied.

    Kept on the object itself rather than in a table of its own, so whatever
    rebuilds a view some other way -- an older worker's boot, a file run by
    hand, a CASCADE from the file before -- drops the marker with it, and the
    next apply notices and rebuilds.
    """
    return f"nyceats {name} sha256:{hashlib.sha256(sql.encode('utf-8')).hexdigest()[:16]}"


def _current(conn, name, sql):
    """Whether every view this file creates exists and carries its marker."""
    views = created_views(sql)
    found = dict(db._read(conn, f"""
        select v, obj_description(to_regclass({_QUALIFIED}), 'pg_class')
        from unnest(%s::text[]) as v
    """, (views,)))
    return all(found.get(v) == marker(name, sql) for v in views)


def apply_sql(conn, verbose=True, force=False, waits=db.LOCK_RETRY_WAITS):
    """Re-run the view definitions that changed. Idempotent. Returns the files run.

    Every poller boot calls this. Rebuilding everything each time held the
    board's views dropped for over two minutes on production-sized data, so
    a file is skipped when every view it creates carries its current hash.
    From the first file that is not current on, every later file is re-run
    too: they read its views, which its re-run drops with CASCADE.

    The files that do run go in ONE transaction, so a view dropped in one
    file and recreated in the next is never missing as far as a reader can
    tell: no read fails with "relation does not exist". Reads queue for the
    commit instead -- about half a minute at production size -- and the web
    app's statement timeout (10 s) turns most of that wait into 503s, so a
    changed scoring file is a deploy to make at a quiet hour. Lock waits are
    capped (db.LOCK_TIMEOUT) and the whole transaction retried, so a long
    refresh elsewhere delays a boot instead of freezing the board behind a
    DDL lock queued on it.
    """
    files = []
    for name in SQL_FILES:
        with open(os.path.join(HERE, name), encoding="utf-8") as f:
            files.append((name, f.read()))
    start = 0 if force else next(
        (i for i, (name, sql) in enumerate(files) if not _current(conn, name, sql)), len(files))
    todo = files[start:]
    if not todo:
        if verbose:
            print(f"  scoring SQL unchanged ({', '.join(SQL_FILES)}); nothing rebuilt", flush=True)
        serving.apply(conn, verbose)
        apply_ask_views(conn, verbose)
        return []

    def run(cur):
        for name, sql in todo:
            began = time.time()
            cur.execute(sql)
            _write_markers(cur, name, sql)
            if verbose:
                print(f"  applied {name} ({time.time() - began:.1f}s)", flush=True)

    began = time.time()
    db.with_lock_retry(conn, "apply scoring SQL", run, waits)
    if verbose:
        print(f"  committed {len(todo)} scoring file(s) ({time.time() - began:.1f}s)", flush=True)
    serving.apply(conn, verbose, force=True)
    apply_ask_views(conn, verbose)
    return [name for name, _ in todo]


def _write_markers(cur, name, sql):
    cur.execute(f"""select v, c.relkind from unnest(%s::text[]) as v
                    join pg_class c on c.oid = to_regclass({_QUALIFIED})""",
                (created_views(sql),))
    for view, kind in cur.fetchall():
        what = "materialized view" if kind == "m" else "view"
        cur.execute(f"comment on {what} {view} is %s", (marker(name, sql),))


def apply_ask_views(conn, verbose=True, force=False, waits=ASK_LOCK_WAITS):
    """Rebuild Ask mode's views when they are missing or out of date, and
    only where schema `ask` exists. Returns True when it rebuilt them.

    Never raises: the views serve an optional feature, and a boot must not
    fail, nor a scoring rebuild roll back, over them. Any failure is rolled
    back and written to stderr as an ERROR line, and the sql tool says it is
    unavailable until the next boot puts them back."""
    try:
        exists = db._read(conn, "select to_regnamespace(%s) is not null", (ASK_SCHEMA,))[0][0]
        conn.rollback()
        if not exists:
            if verbose:
                print(f"  ask views skipped: schema {ASK_SCHEMA} does not exist "
                      "(apply ask_role_schema.sql by hand to turn them on)", flush=True)
            return False
        with open(os.path.join(HERE, ASK_VIEWS_FILE), encoding="utf-8") as f:
            sql = f.read()
        if not force and _current(conn, ASK_VIEWS_FILE, sql):
            conn.rollback()
            return False
        began = time.time()

        def run(cur):
            cur.execute(sql)
            _write_markers(cur, ASK_VIEWS_FILE, sql)

        db.with_lock_retry(conn, "apply ask views", run, waits)
        if verbose:
            print(f"  applied {ASK_VIEWS_FILE} ({time.time() - began:.1f}s)", flush=True)
        return True
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        print(f"ERROR: {ASK_VIEWS_FILE} not applied, Ask's sql tool stays unavailable: "
              f"{type(e).__name__}: {str(e).strip()[:300]}", file=sys.stderr, flush=True)
        return False


def refresh_views(conn, verbose=True):
    """Recompute the materialized views, in dependency order."""
    for name, concurrent in VIEWS:
        began = time.time()
        with conn.cursor() as cur:
            # A view that has never been populated cannot refresh CONCURRENTLY.
            cur.execute("select ispopulated from pg_matviews where matviewname = %s",
                        (name,))
            row = cur.fetchone()
            if row is None:
                if verbose:
                    print(f"  {name}: missing -- run --apply first", flush=True)
                continue
            how = "concurrently " if concurrent and row[0] else ""
            cur.execute(f"refresh materialized view {how}{name}")
        conn.commit()
        if verbose:
            print(f"  refreshed {name} ({time.time() - began:.1f}s)", flush=True)
    serving.apply(conn, verbose)
    serving.rebuild(conn, verbose=verbose)


def run(conn, apply_first=False, verbose=True, force=False):
    """What extract.py calls when a run finishes and the numbers have moved."""
    if apply_first:
        apply_sql(conn, verbose, force=force)
    refresh_views(conn, verbose)


def run_serving(conn, only=None, verbose=True):
    """Apply and rebuild the serving tables alone, from the scores as they are."""
    serving.apply(conn, verbose)
    return serving.rebuild(conn, only=only, verbose=verbose)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true",
                    help="re-run whichever scoring files changed before refreshing")
    ap.add_argument("--force", action="store_true",
                    help="with --apply: re-run every scoring file, changed or not")
    ap.add_argument("--serving", nargs="*", metavar="AREA",
                    help="only the serving tables (serving_<area>.sql; all, or the areas named): "
                         "apply their files and rebuild them from the scores as they are")
    args = ap.parse_args()

    conn = db.connect()
    began = time.time()
    if args.serving is not None:
        sys.exit(1 if run_serving(conn, args.serving or None) else 0)
    run(conn, apply_first=args.apply, force=args.force)

    with conn.cursor() as cur:
        # live_mentions, not mentions: with two extractions side by side the
        # weights only ever cover the one the board reads.
        cur.execute("""select (select count(*) from live_mentions),
                              (select count(*) from mention_weights),
                              (select count(*) from entity_alias),
                              (select count(distinct resolved_key) from entity_alias),
                              (select count(*) from entity_leaderboard)""")
        m, w, a, r, lb = cur.fetchone()
    print(f"\nmentions {m:,} -> weights {w:,}"
          f"{'  <- STALE' if m != w else ''}")
    print(f"{a:,} typed names -> {r:,} restaurants ({a - r:,} merged)")
    print(f"leaderboard: {lb:,} rows   ({time.time() - began:.1f}s total)")


if __name__ == "__main__":
    main()
