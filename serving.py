"""The tables the site reads, built from the scores: serving_<area>.sql.

A request should not scan. What a page needs is worked out ahead, at refresh
time, into small tables in the order they are read, and each part of the site
keeps its own in a file of its own. This module is the contract between those
files, refresh.py and the web process.

A file named serving_<area>.sql

  * may start with a comment line `-- after: other, another`, naming the areas
    whose tables it reads. Without one it reads only the scoring tables.
  * creates what it needs with `create table if not exists` and the like. It
    is applied whole, in one transaction, whenever its text changes and after
    the scoring files were rebuilt, so every statement must be safe to run
    again. A table whose shape changes gets a NEW NAME (and the old one is
    dropped a release later), so the version of the site still running keeps
    the table it knows.
  * creates `serving_<area>(p_city text, p_places text[]) returns bigint`, the
    function that brings its tables up to date for one city and returns how
    many rows it wrote. p_places NULL asks for the whole city. An array names
    the places whose own rows changed (mentions, name, details, summary); it
    can be empty, which means only the scores moved. Every call may find new
    scores for every place of the city, since scores fade with time.

An area whose tables SQL cannot fill has a module beside its file instead of
the function: serving_<area>.py, whose `build(conn, verbose)` is called once,
with nothing else, after a refresh in which any score or place changed, and
finds out for itself what that means for it. It must leave the connection
usable and be safe to stop anywhere.

Each call is its own transaction, so readers see the old rows until the new
ones are all there, and one city's rebuild never holds up another's. After the
last call the version in data_version moves, once: that is what the web
process polls. An area that fails is reported and rebuilt whole on the next
pass; the others, and the scores, carry on.
"""

import glob
import hashlib
import importlib.util
import os
import re
import sys
import time

import db

HERE = os.path.dirname(os.path.abspath(__file__))
SHARED_FILE = "serving.sql"

# What every rebuild runs under. No parallel workers: Railway's Postgres has a
# small /dev/shm, and a rebuild should leave the processors to the visitors.
# Plans are made for the values at hand, so `p_places is null or ...` costs
# nothing when it is null and is an index scan when it is not.
SETTINGS = {"max_parallel_workers_per_gather": "0", "work_mem": "64MB",
            "maintenance_work_mem": "128MB", "plan_cache_mode": "force_custom_plan", "jit": "off"}


class Area:
    """One serving_<area>.sql: its text, what it follows, and its fingerprint."""

    def __init__(self, path):
        self.name = re.fullmatch(r"serving_([a-z0-9_]+)\.sql", os.path.basename(path)).group(1)
        self.path = path
        with open(path, encoding="utf-8") as f:
            self.sql = f.read()
        self.module = path[:-len(".sql")] + ".py"
        self.python = os.path.exists(self.module)
        after = re.search(r"^--\s*after:(.*)$", self.sql, re.M | re.I)
        self.after = [a for a in re.split(r"[,\s]+", after.group(1).strip()) if a] if after else []
        # Of the statements alone: a reworded comment must not send the site
        # back to its slow queries until the next rebuild.
        bare = re.sub(r"\s+", " ", re.sub(r"--[^\n]*", "", self.sql)).strip()
        self.sha = hashlib.sha256(bare.encode("utf-8")).hexdigest()[:16]


def _build_in_python(conn, area, verbose):
    """serving_<area>.py's build(conn, verbose)."""
    name = f"serving_{area.name}"
    module = sys.modules.get(name)
    if module is None or os.path.abspath(module.__file__) != os.path.abspath(area.module):
        spec = importlib.util.spec_from_file_location(name, area.module)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    module.build(conn, verbose)
    conn.commit()


def areas(folder=HERE):
    """Every area, each after the ones it reads."""
    found = {a.name: a for a in map(Area, sorted(glob.glob(os.path.join(folder, "serving_*.sql"))))}
    done, order = set(), []

    def visit(name, path=()):
        if name in done:
            return
        if name in path:
            raise ValueError(f"serving files follow each other in a circle: {' -> '.join(path + (name,))}")
        if name not in found:
            raise ValueError(f"serving_{path[-1]}.sql follows {name!r}, and there is no serving_{name}.sql")
        for before in found[name].after:
            visit(before, path + (name,))
        done.add(name)
        order.append(found[name])

    for name in found:
        visit(name)
    return order


def ready(conn, fetch_all, folder=HERE):
    """The areas whose tables are filled by the very file this process ships.

    fetch_all is app.db.fetch_all, or anything called the same way. A database
    without the bookkeeping has no area ready. The web process asks once per
    version, not per request, and falls back to its plain queries for an area
    that is not in the answer."""
    if not fetch_all(conn, "select 1 as x where to_regclass('serving_files') is not null", ()):
        return set()
    built = {r["area"]: r["built_sha"] for r in fetch_all(conn, "select area, built_sha from serving_files", ())}
    return {a.name for a in areas(folder) if built.get(a.name) == a.sha}


def _run(conn, sql, params=(), settings=SETTINGS):
    """One statement in a transaction of its own under SETTINGS. First value, or None."""
    with conn.cursor() as cur:
        for k, v in settings.items():
            cur.execute("select set_config(%s, %s, true)", (k, v))
        cur.execute(sql, params)
        row = cur.fetchone() if cur.description else None
    conn.commit()
    return row[0] if row else None


def _failed(conn, area, what, e):
    conn.rollback()
    note = f"{type(e).__name__}: {str(e).strip()[:300]}"
    print(f"ERROR: serving_{area.name}.sql {what}: {note}", file=sys.stderr, flush=True)
    try:
        _run(conn, """insert into serving_files (area, sha, stale, error) values (%s, '', true, %s)
                      on conflict (area) do update set stale = true, error = excluded.error""", (area.name, note))
    except Exception:
        conn.rollback()


def apply_shared(conn, waits=db.LOCK_RETRY_WAITS):
    """serving.sql: the bookkeeping, the version and serving_merge, which the
    scoring functions use too."""
    with open(os.path.join(HERE, SHARED_FILE), encoding="utf-8") as f:
        shared = f.read()
    if not db._read(conn, "select to_regprocedure('serving_merge(regclass,regclass,text,text[])') is not null "
                          "and obj_description(to_regclass('serving_files')) = %s", (_sha(shared),))[0][0]:
        def run_shared(cur):
            cur.execute(shared)
            cur.execute("comment on table serving_files is %s", (_sha(shared),))
        db.with_lock_retry(conn, f"apply {SHARED_FILE}", run_shared, waits)


def apply(conn, verbose=True, force=False, folder=HERE, waits=db.LOCK_RETRY_WAITS):
    """Run the files whose text changed, or all of them with force (after the
    scoring files were rebuilt, which takes anything built on them along).
    Never raises for one area's file: the site has its plain queries. Returns
    the names applied."""
    apply_shared(conn, waits)
    known = dict(db._read(conn, "select area, sha from serving_files", ()))
    applied = []
    for area in areas(folder):
        if not force and known.get(area.name) == area.sha:
            continue

        def run(cur, area=area):
            cur.execute(area.sql)
            # Forced, the scores under it are new ones: whole again as well.
            cur.execute("""insert into serving_files (area, sha) values (%s, %s)
                           on conflict (area) do update set sha = excluded.sha, applied_at = now(), error = null,
                             stale = serving_files.stale or %s or serving_files.sha <> excluded.sha""",
                        (area.name, area.sha, force))
        try:
            db.with_lock_retry(conn, f"apply serving_{area.name}.sql", run, waits)
        except Exception as e:
            _failed(conn, area, "not applied", e)
            continue
        applied.append(area.name)
        if verbose:
            print(f"  applied serving_{area.name}.sql", flush=True)
    return applied


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def cities(conn):
    """Every city that has scores, or had serving rows built."""
    return [r[0] for r in db._read(conn, "select distinct subreddit from momentum_windows order by 1", ())]


def rebuild(conn, changes=None, only=None, verbose=True, folder=HERE, pause=0.0):
    """Bring the serving tables up to date, then move the version.

    changes: {city: list of its changed places, or None for all of it}. None,
    or an area marked stale, is every city whole. only: just these areas.
    pause: seconds to wait between two calls, for the visitors. Returns the
    names of the areas that failed."""
    state = {r[0]: r[1:] for r in db._read(conn, "select area, sha, stale from serving_files", ())}
    failed, every = [], None
    for area in areas(folder):
        if only and area.name not in only:
            continue
        sha, stale = state.get(area.name, (None, True))
        if sha != area.sha:
            continue                    # not applied: apply() has said why
        whole = changes is None or stale
        if whole and every is None:
            every = cities(conn)
        todo = [(c, None) for c in every] if whole else sorted(changes.items())
        began, wrote = time.time(), 0
        if area.python and not todo:
            continue
        try:
            if area.python:
                _build_in_python(conn, area, verbose)
            for city, places in [] if area.python else todo:
                wrote += _run(conn, f"select serving_{area.name}(%s, %s::text[])",
                              (city, None if places is None else sorted(places))) or 0
                if pause:
                    time.sleep(pause)
            if whole:
                _run(conn, """update serving_files set built_sha = sha, stale = false, built_at = now(),
                                     seconds = %s, error = null where area = %s""", (time.time() - began, area.name))
            else:
                _run(conn, "update serving_files set built_at = now(), seconds = %s where area = %s",
                     (time.time() - began, area.name))
        except Exception as e:
            _failed(conn, area, "not rebuilt", e)
            failed.append(area.name)
            continue
        if verbose and not area.python:
            print(f"  serving_{area.name}: {wrote:,} row(s) over {len(todo)} "
                  f"cit{'y' if len(todo) == 1 else 'ies'} ({time.time() - began:.1f}s)", flush=True)
    if changes is None or every is not None:
        bump(conn, cities(conn))
    elif changes:
        bump(conn, list(changes))
    return failed


def bump(conn, names):
    """Say that these cities' answers changed: their versions and ''."""
    _run(conn, """insert into data_version (subreddit) select unnest(%s::text[] || '{""}')
                  on conflict (subreddit) do update set version = data_version.version + 1, changed_at = now()""",
         (sorted(names),))
