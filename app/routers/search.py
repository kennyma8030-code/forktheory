"""Search: the vocabulary the browser matches against, and the query itself.

The work is in app/search.py. Neither route takes a connection through
get_conn: most of a search needs none, and one that waits on a model must
hold none while it does.
"""

import threading
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import Field

from .. import ratelimit, search
from ..city import Sub
from ..models import Mention, SearchResponse

router = APIRouter()

# How many searches are in at once, at work or waiting their turn. Each holds
# one of the threads every page is answered on (app/main.py THREADS), and most
# of them are only waiting: so many that the last has a few seconds to go, and
# few enough that there are always threads left for the lists and the places.
# One more is told so at once, as a refusal the page sits out and tries again
# (frontend/src/lib/patience.ts), rather than left to wait unseen.
AT_ONCE = 60
_IN = threading.BoundedSemaphore(AT_ONCE)
AGAIN = 2


@router.get("/api/search/vocabulary", summary="Words search understands without a model")
def vocabulary(sub: Sub):
    """One city's cuisines, areas, dishes and descriptors as `[label, n]`
    rows, most used first, for matching in the browser as /api/names is.

    `n` is places for a cuisine or an area (they filter) and mentions for a
    dish or a descriptor (they are searched for by meaning). Changes only
    when the scoring views refresh, so a short cache is safe. One made
    without the scans of the mentions (search._load) is nobody's to keep: the
    whole one is seconds behind it.
    """
    v = search.vocabulary(sub)
    return JSONResponse(v.compact(), headers={"Cache-Control": "no-store" if v.partial else "public, max-age=300"})


@router.get("/api/search/query", response_model=SearchResponse, summary="Search by meaning")
def query(
    request: Request,
    sub: Sub,
    q: Annotated[str, Query(min_length=1, max_length=200)],
    mode: Annotated[Literal["fast", "full"], Query(description=(
        "fast: understood from the vocabulary alone, never waits on a model; "
        "`needs_model` says when full would read it better. full: a model reads "
        "what the vocabulary could not (kept after the first time)"))] = "full",
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
):
    """Places for a typed query, each with the people count it is ranked by
    and the comments behind it.

    Cuisines, areas and named restaurants in the query filter; whatever is
    left is matched against the meaning of comments, and places rank by how
    many different people wrote a matching one (`ranked_by:
    matching_people`). With nothing left to match, the rank is everyone who
    brought the place up (`people`). Comments that knock a place never count
    toward it. `parse` shows how the query was read.

    Where the text cannot be matched by meaning (`semantic: text`) its words
    are matched in thread titles, dishes and descriptors instead, and
    `matched` says which words and how many of them a counted comment uses. A
    `mode=fast` answer with `needs_model` is provisional and is not logged;
    the `mode=full` request that follows it is the search.
    """
    if not q.strip():
        raise HTTPException(status_code=422, detail="q is empty")
    who, _ = ratelimit.caller(request)
    wait = search.REQUESTS.take(who)
    if wait:
        raise HTTPException(status_code=429, headers=ratelimit.retry_after(wait),
                            detail="Too many searches in a short time. "
                                   f"Try again {ratelimit.in_words(wait)}.")
    if not _IN.acquire(blocking=False):
        raise HTTPException(status_code=429, headers=ratelimit.retry_after(AGAIN),
                            detail="Many people are searching just now. "
                                   f"Try again {ratelimit.in_words(AGAIN)}.")
    try:
        found = search.run(sub, q.strip(), mode, limit, who)
    finally:
        _IN.release()
    # Checked against the shape it is promised in and written out in one go:
    # FastAPI's own way takes three times as long over sixty comments.
    out = SearchResponse.model_validate(found)
    return Response(out.model_dump_json(), media_type="application/json")


@router.get("/api/search/comments", response_model=list[Mention],
            summary="The rest of the comments a search result counts")
def comments(
    sub: Sub,
    # No longer than a bigint: a longer number is no comment's, and the
    # database refuses it as an error.
    ids: Annotated[list[Annotated[int, Field(ge=0, lt=1 << 63)]], Query(min_length=1, max_length=50, description=(
        "mention ids from a result's `mention_ids`, at most 50 a request"))],
):
    """A result shows its first few comments and names more of them in
    `mention_ids` (all of them, unless it is a text match: see
    /api/search/matched); this returns the others, in the order asked for,
    so the count a place is ranked by can be read in full. A deleted comment
    comes back without its permalink, as everywhere."""
    return search.comments(sub, ids)


@router.get("/api/search/matched", response_model=list[Mention],
            summary="The comments of a text match past the ones it named")
def matched(
    sub: Sub,
    key: Annotated[str, Query(min_length=1, max_length=200, description="a result's `entity_key`")],
    words: Annotated[list[str], Query(min_length=1, max_length=search.TEXT_WORDS_MAX, description=(
        "the answer's `matched.words`"))],
    need: Annotated[int, Query(ge=1, le=search.TEXT_WORDS_MAX, description="the answer's `matched.need`")],
    offset: Annotated[int, Query(ge=0, le=100000, description=(
        "how many of the place's comments to pass over: at first, the length of its `mention_ids`"))],
    limit: Annotated[int, Query(ge=1, le=50)] = 50,
):
    """A text match counts every comment that uses its words but names only
    the first of them in `mention_ids`, since a common word is in thousands.
    This reads on from there, a page at a time and in the same order, so the
    count still opens in full. Each word is at most 200 characters, as a
    query is; a longer one is refused."""
    if any(len(w) > 200 for w in words):
        raise HTTPException(status_code=422, detail="a word is too long")
    return search.matched_comments(sub, key, words, need, offset, limit)
