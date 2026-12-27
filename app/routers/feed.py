"""The live feed: every post and comment of one subreddit, newest first, as it arrives.

Restaurant pages show the comments behind one place; this is the whole
subreddit in time order, which is what the poller's ~30-minute runs feed.
"""

from datetime import datetime
from typing import Annotated, Optional

from fastapi import APIRouter, HTTPException, Query, Request

from .. import feeds, lists, pagecache
from ..city import Sub
from ..db import connection
from ..models import Feed
from .ledger import said

router = APIRouter()


def parse_cursor(cursor):
    """A cursor is "<created_utc ISO>|<id>", as handed out on each item."""
    try:
        when, item_id = cursor.rsplit("|", 1)
        return datetime.fromisoformat(when), item_id
    except ValueError:
        raise HTTPException(status_code=422, detail=f"bad cursor {cursor!r}")


@router.get("/api/feed", response_model=Feed, summary="Every post and comment, newest first")
def feed(
    request: Request,
    sub: Sub,
    q: Annotated[Optional[str], Query(max_length=100,
        description="Only posts and comments whose text contains this")] = None,
    places_only: Annotated[bool, Query(
        description="Only comments that mention a restaurant (leaves out posts)")] = False,
    before: Annotated[Optional[str], Query(max_length=120,
        description="An item's cursor: items older than it (the next page)")] = None,
    after: Annotated[Optional[str], Query(max_length=120,
        description="An item's cursor: items newer than it (what arrived since)")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 30,
):
    """Posts and comments newest first, comments with the restaurants they mention.

    Pages by cursor, not offset: new items land at the top while someone
    reads, and an offset would then repeat the ones they have already seen.
    `permalink` is null for a comment since deleted from Reddit, as on the
    restaurant endpoints.
    """
    if before and after:
        raise HTTPException(status_code=422, detail="pass before or after, not both")
    q = said(q)
    before, after = (parse_cursor(c) if c else None for c in (before, after))
    if q is None and places_only and not (before or after) and limit == feeds.FIRST:
        held = lists.STORE.feed(sub)
        if held:
            return held.response(request.headers)

    def read(conn):
        return feeds.read(conn, sub, q, places_only, before, after, limit)
    # The pages below the first are the same for everyone who scrolls that far.
    # Kept with the places' pages and not with the lists, because they too show
    # comments, and those are dropped when one is found deleted.
    if q is None and before:
        return pagecache.serve(request, ("feed", sub, before, places_only, limit), read)
    with connection() as conn:
        return read(conn)
