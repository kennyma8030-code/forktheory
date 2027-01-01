"""Collections: restaurants a person puts together under a name, and sends on.

The rows behind app/routers/collections.py (schema.sql, collections,
collection_places and collection_saves). Like the places a person keeps
(app/mine.py) they are raw, are resolved again on every read, and never reach
a score.

What is different is who reads them. A collection's id is random and is also
its link, so anyone it was sent to can open it without signing in. Nothing
here hands out whose it is.
"""

import time

from psycopg2.extras import execute_values

from . import mine, queries
from .db import fetch_all, fetch_value, transaction

# More than anyone makes; they only stop one account filling the tables.
# The places in one are held to the model's own number (models.CollectionIn).
MAX_COLLECTIONS = 200
MAX_SAVED = 500

# The key a stored row names today (app/mine.py).
_RESOLVED = """coalesce((select a.resolved_key from entity_alias a
                         where a.subreddit = c.subreddit and a.entity_key = p.entity_key),
                        p.entity_key)"""


class NotTheirs(Exception):
    """There is no such collection, or it is somebody else's."""


class TooMany(Exception):
    """The account already has as many as one may."""


_ready = {"at": None, "ready": False}


def forget_ready():
    _ready.update(at=None)


def ready(conn):
    """Whether the tables are there, cached like mine.note_ready and for the
    same reason: schema.sql makes them on the poller's boot, which the web
    app does not wait for. Until then a reader has no collections."""
    now = time.monotonic()
    at, known = _ready["at"], _ready["ready"]
    if at is not None and now - at < queries.RATING_READY_TTL[known]:
        return known
    # The last of the three to be made.
    known = bool(fetch_value(conn, "select to_regclass('collection_saves') is not null"))
    _ready.update(at=now, ready=known)
    return known


_HEAD = "c.id, c.subreddit, c.name, c.about, c.created_at"


def listed(conn, email):
    """What a person's page shows: their own collections and the ones of
    others that they saved, the latest made or saved first."""
    return fetch_all(conn, f"""
        select {_HEAD}, c.user_id = u.id as own, s.user_id is not null as saved
        from users u
        cross join lateral (select id from collections where user_id = u.id
                            union
                            select collection_id from collection_saves where user_id = u.id) k
        join collections c on c.id = k.id
        left join collection_saves s on s.user_id = u.id and s.collection_id = c.id
        where u.email = %s
        order by coalesce(s.saved_at, c.created_at) desc, c.id
    """, (email,))


def one(conn, collection_id, email):
    """One of them by its link, for whoever asks. `email` is None for a
    reader who is not signed in."""
    rows = fetch_all(conn, f"""
        select {_HEAD}, coalesce(c.user_id = u.id, false) as own, s.user_id is not null as saved
        from collections c
        left join users u on u.email = %s
        left join collection_saves s on s.user_id = u.id and s.collection_id = c.id
        where c.id = %s
    """, (email, collection_id))
    return rows[0] if rows else None


def places(conn, ids):
    """{collection id: its restaurants in order}, each under the key it
    resolves to today. Two that have since been merged read as the earlier."""
    if not ids:
        return {}
    rows = fetch_all(conn, f"""
        select distinct on (c.id, r.key)
               c.id, r.key as entity_key, p.name as kept_name, p.note, p.position,
               l.entity_key is not null as on_board, l.official_name, l.cuisine
        from collections c
        join collection_places p on p.collection_id = c.id
        cross join lateral (select {_RESOLVED} as key) r
        left join entity_leaderboard l on l.subreddit = c.subreddit and l.entity_key = r.key
        where c.id = any(%s)
        order by c.id, r.key, p.position
    """, (list(ids),))
    out = {}
    for r in sorted(rows, key=lambda r: r["position"]):
        out.setdefault(r["id"], []).append(r)
    return out


def save(conn, email, collection_id, sub, name, about, kept):
    """Write a collection whole. `kept` is its restaurants in order, as
    (entity_key, name, note). Makes it where there is none by that id, which
    is also how a deletion is taken back with the link still good."""
    with transaction(conn):
        uid = mine.person(conn, email)
        others = fetch_value(conn, "select count(*) from collections where user_id = %s and id <> %s",
                             (uid, collection_id))
        if others >= MAX_COLLECTIONS:
            raise TooMany()
        # The condition is what keeps one person out of another's.
        if fetch_value(conn, """
            insert into collections as c (id, user_id, subreddit, name, about)
            values (%s, %s, %s, %s, %s)
            on conflict (id) do update
              set subreddit = excluded.subreddit, name = excluded.name,
                  about = excluded.about, updated_at = now()
              where c.user_id = excluded.user_id
            returning id
        """, (collection_id, uid, sub, name, about)) is None:
            raise NotTheirs()
        with conn.cursor() as cur:
            cur.execute("delete from collection_places where collection_id = %s", (collection_id,))
            if kept:
                execute_values(cur, """
                    insert into collection_places (collection_id, entity_key, name, note, position) values %s
                """, [(collection_id, key, called, note, n) for n, (key, called, note) in enumerate(kept)])


def delete(conn, email, collection_id):
    """Delete one of the person's own, for everyone who has its link."""
    with transaction(conn):
        uid = mine.user_id(conn, email)
        if uid is None:
            return
        with conn.cursor() as cur:
            cur.execute("delete from collections where id = %s and user_id = %s", (collection_id, uid))
        mine.forget_if_empty(conn, uid)


def keep(conn, email, collection_id):
    """Keep somebody else's among the person's own."""
    with transaction(conn):
        owner = fetch_value(conn, "select user_id from collections where id = %s for share", (collection_id,))
        if owner is None:
            raise NotTheirs()
        uid = mine.person(conn, email)
        # It is on their page already.
        if owner == uid:
            return
        if fetch_value(conn, "select count(*) from collection_saves where user_id = %s", (uid,)) >= MAX_SAVED:
            raise TooMany()
        with conn.cursor() as cur:
            cur.execute("""
                insert into collection_saves (user_id, collection_id) values (%s, %s)
                on conflict do nothing
            """, (uid, collection_id))


def unkeep(conn, email, collection_id):
    with transaction(conn):
        uid = mine.user_id(conn, email)
        if uid is None:
            return
        with conn.cursor() as cur:
            cur.execute("delete from collection_saves where user_id = %s and collection_id = %s", (uid, collection_id))
        mine.forget_if_empty(conn, uid)


def export(conn, email):
    """The person's own collections as stored, for app/routers/me.py export."""
    if not ready(conn):
        return []
    return fetch_all(conn, """
        select c.id, c.subreddit, c.name, c.about, c.created_at, c.updated_at,
               coalesce((select json_agg(json_build_object('entity_key', p.entity_key, 'name', p.name, 'note', p.note)
                                         order by p.position)
                         from collection_places p where p.collection_id = c.id), '[]'::json) as places
        from collections c join users u on u.id = c.user_id
        where u.email = %s
        order by c.created_at desc
    """, (email,))
