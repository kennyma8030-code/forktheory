"""Build the scores and keep them up to date.

Two jobs:

  apply    build whatever a changed SQL file defines, beside the live tables,
           and swap the two in one short transaction. A file whose tables
           already carry its hash is skipped, so a boot with nothing changed
           builds nothing. Readers have the old tables until the swap, and it
           waits for them, not they for it.
  refresh  bring the tables up to date with what changed since: the mentions,
           names and lists that changes.sql noted, a city at a time. A city
           nothing happened in is left alone, but for once a day: scores fade
           with time (DECAY_HOURS).

Order is not optional. The board reads the weights, which read the names, so
SQL_FILES is the order everything is built in, and refresh_city the order one
city is brought up to date in. The tables the site reads beside the scores
(serving_<area>.sql, see serving.py) follow each city, and the version the web
process polls moves last.

    python refresh.py            -> take in what changed
    python refresh.py --apply    -> build the files that changed first
    python refresh.py --full     -> build everything again from the raw tables
    python refresh.py --serving [AREA ...]  -> only the serving tables
"""

import argparse
import contextlib
import hashlib
import os
import re
import sys
import time

import db
import serving
from app.locks import REFRESH_LOCK_KEY, unlock

HERE = os.path.dirname(os.path.abspath(__file__))

# Built and filled in this order. Only the first reads the raw tables, so a
# change to how something is scored rebuilds from mention_weights: from the
# first changed file on, every later one is built again.
SQL_FILES = ("scoring_mentions.sql", "resolve.sql", "scoring.sql", "scoring_v2.sql")
# What notes the changes (triggers on the raw tables). Never swapped: it holds
# work still to be done.
CHANGES_FILE = "changes.sql"
# Where new tables are built, out of every reader's sight.
NEXT = "scoring_next"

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

# The scoring tables a healthy database has, for the health check.
TABLES = ("entity_alias", "mention_weights", "mention_resolution", "momentum_windows", "entity_leaderboard",
          "place_voices", "place_recommenders", "place_category_voices", "entity_rating", "entity_category_rating",
          "entity_leaderboard_v2")

# A city nothing was said about is scored again this often, for the decay.
# In a day a score moves by about as much as one more comment would move it.
DECAY_HOURS = float(os.environ.get("REFRESH_DECAY_HOURS", "24"))
# Seconds between two cities, so the visitors' reads get the disk in between.
PAUSE = float(os.environ.get("REFRESH_PAUSE_SECONDS", "2"))
# Past this many changes, building from the raw tables is cheaper than looking
# each one up: a mention, its comment, thread and state are a page each, from
# all over the disk.
MANY = 60_000


# How the swap waits for its moment: it gives up after half a second in the
# queue for a table, before the readers queued behind it notice (and before
# Postgres looks for a deadlock, whose victim could be one of them), and tries
# again for twenty minutes. A build is too much work to throw away over one
# slow page, so this is far more patient than db.LOCK_RETRY_WAITS.
SWAP_LOCK_TIMEOUT = "500ms"
SWAP_WAITS = (4,) * 300

KINDS = {"r": "table", "v": "view", "m": "materialized view"}      # pg_class.relkind

# A name may be schema-qualified (ask_views_schema.sql's are `ask.x`).
_CREATES = re.compile(r"\bcreate\s+(?:or\s+replace\s+)?(?:materialized\s+view|view|table)\s+"
                      r"(?:if\s+not\s+exists\s+)?((?:[a-z_][a-z0-9_]*\.)?[a-z_][a-z0-9_]*)", re.I)

# A name from created_views as to_regclass should look it up: an unqualified
# one in the current schema only, where the file created it, so a same-named
# relation elsewhere on the search path never answers for it.
_QUALIFIED = "case when position('.' in v) > 0 then v else current_schema() || '.' || v end"


def created_views(sql):
    """Every table and view a file creates, in order, each as written: `name`,
    or `schema.name`. Not the temporary tables inside its functions."""
    names = _CREATES.findall(re.sub(r"--[^\n]*", "", sql))
    return list(dict.fromkeys(n.lower() for n in names))


def created_tables(sql):
    """The tables alone, of what a file creates."""
    return re.findall(r"^create table (\w+)", sql, re.M)


def marker(name, sql):
    """The comment each table and view a file creates carries once it is built.

    Kept on the object itself rather than in a table of its own, so whatever
    replaces it some other way -- an older worker's boot, a file run by hand,
    a CASCADE -- drops the marker with it, and the next apply notices.
    """
    return f"nyceats {name} sha256:{hashlib.sha256(sql.encode('utf-8')).hexdigest()[:16]}"


def _current(conn, name, sql):
    """Whether everything this file creates exists and carries its marker."""
    views = created_views(sql)
    found = dict(db._read(conn, f"""
        select v, obj_description(to_regclass({_QUALIFIED}), 'pg_class')
        from unnest(%s::text[]) as v
    """, (views,)))
    return all(found.get(v) == marker(name, sql) for v in views)


def _file(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        return f.read()


def _do(conn, *statements, settings=serving.SETTINGS, now=None):
    """Statements as one transaction, each a string or (string, params), under
    the settings every rebuild runs with. The first value the last returns."""
    row = None
    with conn.cursor() as cur:
        for k, v in settings.items():
            cur.execute("select set_config(%s, %s, true)", (k, v))
        if now is not None:
            cur.execute("select set_config('nyceats.now', %s, true)", (str(now),))
        for st in statements:
            cur.execute(*((st,) if isinstance(st, str) else st))
            row = cur.fetchone() if cur.description else None
    conn.commit()
    return row[0] if row else None


@contextlib.contextmanager
def _only_one(conn, wait=True):
    """Hold the refresh lock (app/locks.py), yielding whether we have it: two
    refreshes would do the same work twice and wait for each other's rows."""
    got = db._read(conn, "select pg_try_advisory_lock(%s)", (REFRESH_LOCK_KEY,))[0][0]
    if not got and wait:
        db._read(conn, "select pg_advisory_lock(%s)", (REFRESH_LOCK_KEY,))
        got = True
    try:
        yield got
    finally:
        if got and not conn.closed:
            unlock(conn)


def scoring_files(conn):
    """[(name, text)] of SQL_FILES. The first reads the mentions through
    live_mentions, which the schema defines: its definition is part of the text,
    so that a boot that replaced it builds the scores again."""
    view = db._read(conn, "select md5(pg_get_viewdef(to_regclass('live_mentions')))", ())[0][0]
    return [(name, _file(name) + (f"\n-- live_mentions {view}\n" if name == SQL_FILES[0] else ""))
            for name in SQL_FILES]


def apply_changes(conn, waits=db.LOCK_RETRY_WAITS):
    """Put the triggers of changes.sql in place, when its text changed or a
    table that has none yet has appeared. Takes a short lock on the raw tables
    that holds up their writers, never a reader. True if it ran."""
    sql = _file(CHANGES_FILE)
    done = db._read(conn, """
        select obj_description(to_regclass('score_changes'), 'pg_class') = %s
           and not exists (select 1 from unnest(%s::text[]) t
                           where to_regclass(t) is not null
                             and not exists (select 1 from pg_trigger g join pg_proc f on f.oid = g.tgfoid
                                             where g.tgrelid = to_regclass(t) and f.proname like 'note\\_%%'))
    """, (marker(CHANGES_FILE, sql), sorted(set(re.findall(r"call watch_table\('(\w+)'", sql)))))[0][0]
    if done:
        return False

    def run(cur):
        cur.execute(sql)
        cur.execute("comment on table score_changes is %s", (marker(CHANGES_FILE, sql),))
    db.with_lock_retry(conn, f"apply {CHANGES_FILE}", run, waits)
    return True


def apply_sql(conn, verbose=True, force=False, waits=db.LOCK_RETRY_WAITS):
    """Build what the changed SQL files define. Idempotent. Returns the files run.

    Every poller boot calls this. A file is skipped when everything it creates
    carries its current hash. From the first file that is not current on,
    every later file is built again too: they read its tables.

    The new tables are built and filled in a schema of their own while the
    site goes on reading the old ones, a city at a time, and then take their
    names in ONE transaction of a few milliseconds: no read fails with
    "relation does not exist" and none waits for a rebuild. Lock waits are
    capped (db.LOCK_TIMEOUT) and the swap retried, so a long read elsewhere
    delays it instead of freezing the board behind a DDL lock queued on it.
    What changes in the raw tables meanwhile is noted, and the next refresh
    takes it in.
    """
    apply_changes(conn, waits)
    serving.apply_shared(conn, waits)
    files = scoring_files(conn)
    start = 0 if force else next(
        (i for i, (name, sql) in enumerate(files) if not _current(conn, name, sql)), len(files))
    todo = files[start:]
    if not todo:
        if verbose:
            print(f"  scoring SQL unchanged ({', '.join(SQL_FILES)}); nothing rebuilt", flush=True)
        apply_ask_views(conn, verbose)
        if serving.apply(conn, verbose):
            serving.rebuild(conn, {}, verbose=verbose, pause=PAUSE)
        return []
    began = time.time()
    with _only_one(conn):
        _build(conn, todo, verbose, waits)
    if verbose:
        print(f"  committed {len(todo)} scoring file(s) ({time.time() - began:.1f}s)", flush=True)
    apply_ask_views(conn, verbose)
    # The swap took along what the serving files had built on the old tables.
    serving.apply(conn, verbose, force=True, waits=waits)
    serving.rebuild(conn, verbose=verbose, pause=PAUSE)
    return [name for name, _ in todo]


def _build(conn, todo, verbose, waits):
    """The build beside the live tables, and the swap (apply_sql)."""
    names = [name for name, _ in todo]
    # Noted before we start reading: these the build sees, later ones stay.
    _do(conn, "drop table if exists pg_temp.seen_changes",
        "create temp table seen_changes as select id from score_changes")

    def say(what, began):
        if verbose:
            print(f"  {what} ({time.time() - began:.1f}s)", flush=True)
    _do(conn, f"drop schema if exists {NEXT} cascade", f"create schema {NEXT}")
    path = db._read(conn, "select current_setting('search_path')", ())[0][0]
    home = db._read(conn, "select current_schema()", ())[0][0]
    try:
        _do(conn, ("select set_config('search_path', %s, false)", (f"{NEXT}, {path}",)))
        for name, sql in todo:
            began = time.time()

            def run(cur, name=name, sql=sql):
                cur.execute(sql)
                _write_markers(cur, name, sql)
            db.with_lock_retry(conn, f"build {name}", run, waits)
            if name == "scoring_mentions.sql":
                # Whole tables in order, joined in memory a part at a time: the
                # planner would rather look a million comments up one by one,
                # which is every page of them many times over from a cold disk.
                _do(conn, "drop table if exists pg_temp.all_said",
                    "create temp table all_said as select * from mention_base(null, null)", "analyze all_said",
                    settings={**serving.SETTINGS, "enable_nestloop": "off", "work_mem": "32MB"})
                say("read the mentions", began)
                for (city,) in db._read(conn, "select distinct subreddit from all_said order by 1", ()):
                    _do(conn, ("select build_mentions(%s)", (city,)))
                _do(conn, "drop table all_said")
            for city in _cities(conn):
                if name == "resolve.sql":
                    _do(conn, ("select resolve_names(%s, null)", (city,)))
                elif name == "scoring.sql":
                    _do(conn, ("select score_voices(%s, null)", (city,)), ("select score_ratings(%s)", (city,)),
                        ("select score_board(%s)", (city,)), now=_now(conn))
                elif name == "scoring_v2.sql":
                    # At the clock the rest of the city was scored by.
                    now = db._read(conn, "select as_of from scoring_clock where subreddit = %s", (city,))
                    _do(conn, ("select score_board_v2(%s)", (city,)), now=now[0][0] if now else None)
            # The next file joins these, and a table never analyzed is planned
            # for as if it were empty: minutes of nested loops for New York.
            _do(conn, *(f"analyze {t}" for t in created_tables(sql)))
            say(f"built {name}", began)
        _do(conn, ("select set_config('search_path', %s, false)", (path,)))
        _vacuum(conn, [r[0] for r in db._read(conn, """
            select format('%%I.%%I', nspname, relname) from pg_class c join pg_namespace n on n.oid = relnamespace
            where nspname = %s and relkind = 'r'""", (NEXT,))], "(analyze)")
        # `waits` shorter than the usual is a caller in a hurry (a test).
        db.with_lock_retry(conn, "swap in the new scoring tables", lambda cur: _swap(cur, names, home),
                           SWAP_WAITS if waits == db.LOCK_RETRY_WAITS else waits, log=_now_and_then())
        _do(conn, f"drop schema {NEXT} cascade",
            "delete from score_changes c using seen_changes s where s.id = c.id", "drop table seen_changes")
    except BaseException:
        with contextlib.suppress(Exception):
            conn.rollback()
            _do(conn, ("select set_config('search_path', %s, false)", (path,)),
                f"drop schema if exists {NEXT} cascade")
        raise


def _now_and_then(every=15):
    """A log for something tried again and again: the first line and every 15th."""
    seen = []

    def log(line):
        seen.append(line)
        if len(seen) % every == 1:
            print(f"  {line.replace(db.LOCK_TIMEOUT, SWAP_LOCK_TIMEOUT)}", flush=True)
    return log


def _swap(cur, names, home):
    """Everything in NEXT takes the place of what has its name, or was made by
    the same files before, in `home`."""
    cur.execute("select set_config('lock_timeout', %s, true)", (SWAP_LOCK_TIMEOUT,))
    cur.execute("""select c.relkind, c.relname from pg_class c
                   where c.relnamespace = to_regnamespace(%s) and c.relkind in ('r', 'v', 'm')
                     and (exists (select 1 from pg_class n where n.relnamespace = to_regnamespace(%s) and n.relname = c.relname)
                          or split_part(obj_description(c.oid, 'pg_class'), ' ', 1) = 'nyceats'
                             and split_part(obj_description(c.oid, 'pg_class'), ' ', 2) = any(%s))""",
                (home, NEXT, names))
    for kind, rel in cur.fetchall():
        # Asked again: a CASCADE before this one may have taken it.
        cur.execute("select 1 from pg_class where relnamespace = to_regnamespace(%s) and relname = %s", (home, rel))
        if cur.fetchone():
            cur.execute(f"drop {KINDS[kind]} {home}.{rel} cascade")
    cur.execute("""select o.oid::regprocedure::text from pg_proc o
                   where o.pronamespace = to_regnamespace(%s)
                     and o.proname in (select proname from pg_proc where pronamespace = to_regnamespace(%s))""",
                (home, NEXT))
    for (fn,) in cur.fetchall():
        cur.execute(f"drop function if exists {fn} cascade")
    cur.execute("select relkind, relname from pg_class where relnamespace = to_regnamespace(%s) "
                "and relkind in ('r', 'v')", (NEXT,))
    for kind, rel in cur.fetchall():
        cur.execute(f"alter {KINDS[kind]} {NEXT}.{rel} set schema {home}")
    cur.execute("select oid::regprocedure::text from pg_proc where pronamespace = to_regnamespace(%s)", (NEXT,))
    for (fn,) in cur.fetchall():
        cur.execute(f"alter function {fn} set schema {home}")
    # The drops may have taken views or functions of the serving files along,
    # which are then applied again, by whoever comes next if we stop here.
    cur.execute("select to_regclass('serving_files') is not null")
    if cur.fetchone()[0]:
        cur.execute("update serving_files set sha = ''")


def _now(conn):
    """The clock a city is scored by. Its own function so a test can hold it."""
    return db._read(conn, "select now()", ())[0][0]


def _vacuum(conn, tables, analyze=""):
    """Clear the rows a rebuild replaced, so the next one fills their space and
    a table stays one size, and note its pages as all visible, which is what
    lets an index answer alone. Needs a connection outside a transaction."""
    conn.commit()
    was, conn.autocommit = conn.autocommit, True
    try:
        with conn.cursor() as cur:
            for t in tables:
                cur.execute(f"vacuum {analyze} {t}")
    finally:
        conn.autocommit = was


def _cities(conn):
    """Every city with a live mention, stepping through the index by name."""
    return [r[0] for r in db._read(conn, """
        with recursive city(name) as (
          (select subreddit from entity_alias order by subreddit limit 1)
          union all
          select (select a.subreddit from entity_alias a where a.subreddit > city.name order by a.subreddit limit 1)
          from city where city.name is not null)
        select name from city where name is not null order by 1""", ())]


def _write_markers(cur, name, sql):
    cur.execute(f"""select v, c.relkind from unnest(%s::text[]) as v
                    join pg_class c on c.oid = to_regclass({_QUALIFIED})""",
                (created_views(sql),))
    for view, kind in cur.fetchall():
        cur.execute(f"comment on {KINDS[kind]} {view} is %s", (marker(name, sql),))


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


def refresh_views(conn, verbose=True, wait=True, pause=None, decay_hours=None):
    """Bring the scores up to date with everything noted since the last time.

    Returns the cities scored again, [] when there was nothing to do, None
    when another refresh is running and wait is False. What costs a city its
    turn: a mention added, changed or removed, a name decided, its list loaded,
    or decay_hours gone by. New votes alone wait for the next of those, a day
    at most: they move a weight a little and arrive all day long. News about a
    place that is not its score (a summary, a comment deleted from Reddit)
    goes straight to the serving tables.
    """
    if not db._read(conn, "select to_regclass('scoring_clock') is not null and to_regclass('score_changes') is not null",
                    ())[0][0]:
        if verbose:
            print("  the scoring tables are missing -- run --apply first", flush=True)
        return []
    pause = PAUSE if pause is None else pause
    decay_hours = DECAY_HOURS if decay_hours is None else decay_hours
    with _only_one(conn, wait) as got:
        if not got:
            if verbose:
                print("  another refresh is running; it, or the next one, takes this in", flush=True)
            return None
        serving.apply(conn, verbose)
        noted = Noted(conn)
        if noted.everything:
            apply_sql(conn, verbose, force=True)
            serving.rebuild(conn, {}, verbose=verbose)
            return _cities(conn)
        if noted.deleted:
            _do(conn, ("select mark_deleted(%s)", (sorted(noted.deleted),)))
        due = {r[0] for r in db._read(conn, """
            select subreddit from scoring_clock where as_of <= now() - make_interval(secs => %s)""",
                                      (decay_hours * 3600,))}
        scored = sorted(noted.urgent) + sorted(due - noted.urgent)
        for n, city in enumerate(scored):
            if n:
                time.sleep(pause)
            refresh_city(conn, city, noted, verbose, pause)
        others = [c for c in noted.news_rows if c not in scored]
        # With nothing to tell, this still picks up a serving file that is new,
        # a city that failed last time, and scores that someone else moved.
        serving.rebuild(conn, {c: sorted(noted.news[c]) for c in others if noted.news.get(c)}, verbose=verbose)
        noted.forget(conn, noted.moot + [i for c in others for i in noted.news_rows[c]])
        return scored


class Noted:
    """The rows of score_changes as of now, by what they ask for and of which city."""

    def __init__(self, conn):
        # Counted first: a backfill leaves a million of them.
        self.everything = db._read(conn, """
            select coalesce(bool_or(kind = 'all'), false)
                or count(distinct key) filter (where kind in ('mention', 'item')) > %s from score_changes""", (MANY,))[0][0]
        rows = [] if self.everything else db._read(
            conn, "select id, kind, subreddit, key from score_changes order by id", ())
        mentions = {int(r[3]) for r in rows if r[1] == "mention"}
        self.urgent = set()     # cities to score again now
        self.ids = {}           # {city: mention ids to weigh again}
        self.names = {}         # {city: typed names to decide again; None for all}
        self.places = {}        # {city: places whose voices to pick again; None for all}
        self.news = {}          # {city: places with news for the serving tables alone}
        self.rows = {}          # {city: the rows this is, but for the news}
        self.news_rows = {}     # {city: the rows the news is}
        self.deleted = set()    # mentions whose comment was deleted from Reddit
        self.moot = []          # rows about nothing that is left
        if not rows:
            return
        comments = sorted({r[3] for r in rows if r[1] in ("item", "score", "gone")})
        # Where each mention is, or was when it was last weighed.
        at = {}                 # {mention id: {(city, place or None)}}
        of = {}                 # {comment id: its mention ids}
        for c, m in db._read(conn, "select comment_id, id from mentions where comment_id = any(%s)", (comments,)):
            of.setdefault(c, set()).add(m)
        ids = sorted(mentions.union(*of.values()))
        for m, city, place in db._read(conn, """
                select mention_id, subreddit, entity_key from mention_weights where mention_id = any(%(ids)s)
                union all
                select m.id, c.subreddit, null from mentions m join comments c on c.id = m.comment_id
                where m.id = any(%(ids)s)""", {"ids": ids}):
            at.setdefault(m, set()).add((city, place))
        for i, kind, city, key in rows:
            if kind in ("mention", "item", "score", "gone"):
                found = {(m, c, p) for m in ({int(key)} if kind == "mention" else of.get(key, ())) for c, p in at.get(m, ())}
                if not found:
                    self.moot.append(i)
                for m, c, p in found:
                    (self.news_rows if kind == "gone" else self.rows).setdefault(c, set()).add(i)
                    if kind == "gone":
                        self.deleted.add(m)
                        if p is not None:
                            self.news.setdefault(c, set()).add(p)
                        continue
                    self.ids.setdefault(c, set()).add(m)
                    if kind != "score":
                        self.urgent.add(c)
                continue
            if kind == "detail":
                self.news.setdefault(city, set()).add(key)
                self.news_rows.setdefault(city, set()).add(i)
                continue
            self.rows.setdefault(city, set()).add(i)
            into = self.names if kind in ("name", "names") else self.places
            if key is None:
                into[city] = None
            elif into.get(city, ()) is not None:
                into.setdefault(city, set()).add(key)
            self.urgent.add(city)

    @staticmethod
    def forget(conn, ids):
        if ids:
            _do(conn, ("delete from score_changes where id = any(%s)", (sorted(ids),)))


def refresh_city(conn, city, noted, verbose=True, pause=0.0):
    """Bring one city up to date: its mentions, its scores, its serving tables.

    Three steps, each committed when done, so the visitors see the first ones
    early and no lock is held for long. What the first leaves for the others,
    the places it touched, is written down in the same transaction, and the
    rows asking for the work are deleted with it: stop anywhere, and the next
    refresh carries on from there.
    """
    began = time.time()
    # Whose serving tables are of this time needs only what is noted since.
    before = serving.clocks(conn).get(city)
    rows, news = set(noted.rows.get(city, ())), noted.news.get(city, set())
    places = noted.places.get(city, set())
    ids, names = noted.ids.get(city, set()), noted.names.get(city, set())
    if ids or names is None or names:
        with conn.cursor() as cur:
            for k, v in serving.SETTINGS.items():
                cur.execute("select set_config(%s, %s, true)", (k, v))
            cur.execute("select change_mentions(%s, %s::bigint[], %s::text[])",
                        (city, sorted(ids), None if names is None else sorted(names)))
            touched = cur.fetchone()[0]
            cur.execute("select resolve_names(%s, %s::text[])", (city, None if names is None else touched))
            # A list loaded whole can change any place's cuisine or areas.
            places = None if names is None or places is None else places | set(touched)
            cur.execute("delete from score_changes where id = any(%s)", (sorted(rows),))
            cur.execute("""insert into score_changes (kind, subreddit, key)
                           select 'place', %s, k from unnest(%s::text[]) k returning id""",
                        (city, [None] if places is None else sorted(places)))
            rows = {r[0] for r in cur.fetchall()}
        conn.commit()
    some = None if places is None else sorted(places)
    _do(conn, ("select score_voices(%s, %s::text[])", (city, some)), ("select score_ratings(%s)", (city,)),
        ("select score_board(%s)", (city,)), ("select score_board_v2(%s)", (city,)), now=_now(conn))
    _vacuum(conn, ("entity_leaderboard", "entity_leaderboard_v2", "entity_rating"))
    if verbose:
        print(f"  scored r/{city}: {'all' if some is None else len(some)} place(s) changed "
              f"({time.time() - began:.1f}s)", flush=True)
    serving.rebuild(conn, {city: None if some is None else sorted(places | news)}, verbose=verbose,
                    since={city: before}, pause=pause)
    noted.forget(conn, rows | noted.news_rows.get(city, set()))


def run(conn, apply_first=False, verbose=True, force=False):
    """What extract.py calls when a run finishes and the numbers have moved."""
    if apply_first or force:
        apply_sql(conn, verbose, force=force)
    refresh_views(conn, verbose)


def run_serving(conn, only=None, verbose=True):
    """Apply and rebuild the serving tables alone, from the scores as they are."""
    serving.apply(conn, verbose)
    return serving.rebuild(conn, only=only, verbose=verbose)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true",
                    help="build whichever scoring files changed before refreshing")
    ap.add_argument("--full", "--force", action="store_true", dest="full",
                    help="build every scoring table again from the raw tables, beside the live ones")
    ap.add_argument("--serving", nargs="*", metavar="AREA",
                    help="only the serving tables (serving_<area>.sql; all, or the areas named): "
                         "apply their files and rebuild them from the scores as they are")
    args = ap.parse_args()

    conn = db.connect()
    began = time.time()
    if args.serving is not None:
        sys.exit(1 if run_serving(conn, args.serving or None) else 0)
    run(conn, apply_first=args.apply, force=args.full)

    a, r, lb, left = db._read(conn, """select (select count(*) from entity_alias),
                                              (select count(distinct (subreddit, resolved_key)) from entity_alias),
                                              (select count(*) from entity_leaderboard),
                                              (select count(*) from score_changes)""", ())[0]
    print(f"\n{a:,} typed names -> {r:,} restaurants ({a - r:,} merged)")
    print(f"leaderboard: {lb:,} rows; {left:,} change(s) waiting   ({time.time() - began:.1f}s total)")


if __name__ == "__main__":
    main()
