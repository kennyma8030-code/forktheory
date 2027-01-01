"""The places a signed-in person keeps: been to, want to go, and what they
made of each.

These and their collections (app/collection_store.py) are the only rows the
web app writes about a reader (schema.sql, users and user_places). They are
raw, like mentions: nothing rebuilds them, and nothing derived is stored
beside them. They never reach a score. A person's
rating is shown to that person, next to what the subreddit says, and to
nobody else.

Identity is still being decided (entity_alias, alias_overrides), so a row
stores the key it was written under and every read resolves it again. A
place merged into another afterwards takes the row with it. Two rows that
come to name one place read as the newer one, and the next save folds them
together.
"""

import time

from . import queries
from .db import fetch_all, fetch_one, fetch_value, transaction

RATED = ("overall", "taste", "value", "service", "atmosphere", "wait")

# A note is a few lines, not a review; schema.sql holds the same number.
MAX_NOTE = 500

# More than anyone eats at; it only stops one account filling the table.
MAX_PLACES = 5000

# The key a stored row names today: what entity_alias resolves it to, or
# itself where no typed spelling of it is left to resolve.
_RESOLVED = """coalesce((select a.resolved_key from entity_alias a
                         where a.subreddit = p.subreddit and a.entity_key = p.entity_key),
                        p.entity_key)"""


class TooMany(Exception):
    """The account already keeps MAX_PLACES places."""


class NoNotes(Exception):
    """A note was to be kept in a database that has nowhere to put it."""


_note_ready = {"at": None, "ready": False}


def forget_note_ready():
    _note_ready.update(at=None)


def note_ready(conn):
    """Whether user_places has its note column, cached with the rating views'
    TTLs. The column came after the table and schema.sql adds it on the
    poller's boot, which the web app does not wait for: until then a kept
    place reads as having no note, rather than every page of a signed-in
    reader failing."""
    now = time.monotonic()
    at, ready = _note_ready["at"], _note_ready["ready"]
    if at is not None and now - at < queries.RATING_READY_TTL[ready]:
        return ready
    ready = bool(fetch_value(conn, """
        select exists (select 1 from pg_attribute
                       where attrelid = to_regclass('user_places')
                         and attname = 'note' and not attisdropped)
    """, default=False))
    _note_ready.update(at=now, ready=ready)
    return ready


def _note_column(conn):
    return "p.note" if note_ready(conn) else "null::text as note"


def person(conn, email):
    """The person's row, made on the first thing they keep and not when they
    sign in: someone who only reads leaves nothing behind."""
    return fetch_value(conn, """
        insert into users (email) values (%s)
        on conflict (email) do update set email = excluded.email
        returning id
    """, (email,))


def forget_if_empty(conn, uid):
    """Forget a person who keeps nothing any more. A collection counts as
    something kept, or letting go of a last place would take every collection
    with it. Asked of the catalog each time and never from a cache, because a
    wrong answer here deletes what nothing can rebuild."""
    kept = ["user_places"]
    if fetch_value(conn, "select to_regclass('collection_saves') is not null"):
        kept += ["collections", "collection_saves"]
    nothing = " and ".join(f"not exists (select 1 from {t} k where k.user_id = u.id)" for t in kept)
    with conn.cursor() as cur:
        cur.execute(f"delete from users u where u.id = %s and {nothing}", (uid,))


def user_id(conn, email):
    return fetch_value(conn, "select id from users where email = %s", (email,))


def places(conn, email, sub):
    """One city's kept places, newest change first, each under the key it
    resolves to today and with what the board knows about it now."""
    rows = fetch_all(conn, f"""
        select distinct on (r.key)
               r.key as entity_key, p.name as kept_name, p.status, p.visited_on,
               p.overall, p.taste, p.value, p.service, p.atmosphere, p.wait,
               {_note_column(conn)}, p.created_at, p.updated_at,
               l.entity_key is not null as on_board, l.official_name, l.cuisine
        from user_places p
        join users u on u.id = p.user_id
        cross join lateral (select {_RESOLVED} as key) r
        left join entity_leaderboard l on l.subreddit = p.subreddit and l.entity_key = r.key
        where u.email = %s and p.subreddit = %s
        order by r.key, p.updated_at desc
    """, (email, sub))
    return sorted(rows, key=lambda r: r["updated_at"], reverse=True)


def save(conn, email, sub, entity_key, name, status, visited_on, ratings, note=None):
    """Keep one place as given, replacing whatever was kept for it.

    Rows kept under a spelling that has since been merged into this place are
    dropped in the same transaction, so the place has one row again.

    A database without the note column (note_ready) keeps everything else,
    and refuses a note (NoNotes) rather than drop what someone wrote.
    """
    levels = [ratings.get(k) for k in RATED]
    notes = note_ready(conn)
    if note is not None and not notes:
        raise NoNotes()
    with transaction(conn):
        uid = person(conn, email)
        kept = fetch_value(conn, """
            select count(*) from user_places
            where user_id = %s and not (subreddit = %s and entity_key = %s)
        """, (uid, sub, entity_key))
        if kept >= MAX_PLACES:
            raise TooMany()
        with conn.cursor() as cur:
            cur.execute(f"""
                delete from user_places p
                where p.user_id = %s and p.subreddit = %s and p.entity_key <> %s
                  and {_RESOLVED} = %s
            """, (uid, sub, entity_key, entity_key))
            cur.execute(f"""
                insert into user_places (user_id, subreddit, entity_key, name, status, visited_on,
                                         overall, taste, value, service, atmosphere, wait
                                         {", note" if notes else ""})
                values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s {", %s" if notes else ""})
                on conflict (user_id, subreddit, entity_key) do update
                  set name = excluded.name, status = excluded.status,
                      visited_on = excluded.visited_on, overall = excluded.overall,
                      taste = excluded.taste, value = excluded.value,
                      service = excluded.service, atmosphere = excluded.atmosphere,
                      wait = excluded.wait, {"note = excluded.note," if notes else ""}
                      updated_at = now()
            """, (uid, sub, entity_key, name, status, visited_on, *levels, *([note] if notes else [])))


def remove(conn, email, sub, entity_key):
    """Stop keeping a place, under every spelling of it. A person with
    nothing left kept is forgotten too. Returns whether anything was kept."""
    with transaction(conn):
        uid = user_id(conn, email)
        if uid is None:
            return False
        with conn.cursor() as cur:
            cur.execute(f"""
                delete from user_places p
                where p.user_id = %s and p.subreddit = %s and {_RESOLVED} = %s
            """, (uid, sub, entity_key))
            gone = cur.rowcount
        forget_if_empty(conn, uid)
    return gone > 0


def forget(conn, email):
    """Delete the person and, through the foreign keys, every place they kept
    and every collection they made."""
    with conn.cursor() as cur:
        cur.execute("delete from users where email = %s", (email,))
        return cur.rowcount > 0


def since(conn, email):
    """When the person first kept something, which is when their row was made.
    None for someone who keeps nothing: they have no row."""
    return fetch_value(conn, "select created_at from users where email = %s", (email,))


def export(conn, email):
    """Everything kept for this person, as stored, every city together."""
    since = fetch_one(conn, "select created_at from users where email = %s", (email,))
    rows = fetch_all(conn, f"""
        select p.subreddit, p.entity_key, p.name, p.status, p.visited_on,
               p.overall, p.taste, p.value, p.service, p.atmosphere, p.wait, {_note_column(conn)},
               p.created_at, p.updated_at
        from user_places p join users u on u.id = p.user_id
        where u.email = %s
        order by p.subreddit, p.updated_at desc
    """, (email,))
    return (since or {}).get("created_at"), rows
