"""One page of the live feed, read from the database.

Apart from its route (routers/feed.py) because the keeper of the lists reads
pages too: the first one of every city is held in memory, and read again when
a comment has come in or changed (app/lists.py).
"""

from . import geo, hoods, queries
from .db import fetch_all
from .display import display_name
from .models import Feed, FeedItem, FeedPlace

# How many the site asks for at a time (frontend/src/api/client.ts, feed).
FIRST = 30


def read(conn, sub, q, places_only, before, after, limit):
    rows = queries.feed_items(conn, sub, q, places_only, before, after, limit, fetch_all)
    keys = list({p["key"] for r in rows for p in r["places"]})
    cuisines = queries.pin_cuisines(conn, sub, keys, fetch_all)
    percents = queries.pin_percents(conn, sub, keys, fetch_all)
    near = hoods.lookup(conn, sub, fetch_all) if keys else {}

    def place(p):
        key = p["key"]
        return FeedPlace(key=key, name=display_name(p["official_name"], key), cuisine=cuisines.get(key),
                         neighborhood=near.get(key), pct=percents.get(key),
                         location=next(iter(geo.locations(sub, key)), None))
    return Feed(items=[
        FeedItem(
            kind=r["kind"],
            id=r["id"],
            cursor=f"{r['created_utc'].isoformat()}|{r['id']}",
            author=r["author"],
            score=r["score"],
            created_utc=r["created_utc"],
            body=r["body"],
            permalink=r["permalink"],
            was_deleted_later=r["was_deleted_later"],
            title=r["title"],
            num_comments=r["num_comments"],
            places=[place(p) for p in r["places"]],
        )
        for r in rows
    ])
