"""One restaurant: its summary, its evidence, its picture.

`entity_key` is a path parameter and contains spaces ("katzs delicatessen",
"joe s pizza"), so callers URL-encode it. It is deliberately not slugified:
a slug would be a second name-to-identity mapping to keep in sync, which is
the exact problem entity_alias exists to solve.

A key names a place only within a city, so every route here takes
`?subreddit=` (app/city.py); without it the key is r/FoodNYC's.
"""

import os
import threading
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Response

from .. import geo, hoods, images, queries
from ..city import Sub
from ..db import connection, fetch_all, fetch_one, fetch_value, get_conn
from ..models import (CATEGORY_VOICE_FILTERS, Algo, AspectDetail, ImageOut, Mention,
                      MentionQuery, MentionSort, MomentumWindow, Page, RatingCategory,
                      PlaceSummary, ResearchedDetails, RestaurantDetail, LeaderboardRow,
                      SimilarEvidence, SimilarPlace, SortOrder, Spelling, VoiceFilter)
from .admin import require_token
from .ledger import build_rating, display_name, rating_only

router = APIRouter(prefix="/api/restaurants")

EntityKey = Annotated[str, Path(min_length=1, max_length=200,
                                description="Resolved entity key, URL-encoded")]


Order = Annotated[SortOrder, Query(description=(
    "For the extraction sorts (overall, taste, value, service, atmosphere, "
    "wait, price): desc is the highest level first, asc the lowest. Comments "
    "that said nothing about it come last either way"))]
FindIn = Annotated[Optional[str], Query(
    max_length=200,
    description="Only comments containing every word of this, case aside; "
                "a \"quoted phrase\" is matched whole")]
WithExtraction = Annotated[bool, Query(description=(
    "Add `extraction` to each mention: the row as the v6 extractor filled "
    "it, null for a row an older prompt wrote"))]


def _extraction_or_503(run):
    """run(), or a 503 when it needs the v6 extraction and this database has
    none: an old or local copy, where the columns to sort on do not exist."""
    try:
        return run()
    except queries.NoExtraction:
        raise HTTPException(status_code=503,
                            detail="this database has no v6 extraction to sort by or show")


def _require_entity(conn, sub, entity_key, algo="v1"):
    row = queries.board_row(conn, sub, entity_key, fetch_one, algo)
    if row is None:
        # Distinguish "no such entity" from "an entity with no mentions": the
        # board only holds entities that have at least one weighted mention,
        # so a miss here really is unknown.
        raise HTTPException(status_code=404,
                            detail=f"no entity {entity_key!r} on r/{sub}'s leaderboard")
    return row


@router.get("/{entity_key}", response_model=RestaurantDetail,
            summary="Everything about one restaurant")
def detail(entity_key: EntityKey, sub: Sub, algo: Algo = "v1",
           workings: Annotated[bool, Query(description=(
               "Whether to give `aspects`, `momentum` and `spellings`; "
               "empty lists without"))] = True,
           conn=Depends(get_conn)):
    """One round trip for a detail page.

    Includes the workings, not just the numbers: per-aspect raw_mean against
    the city_mean it was shrunk toward, every momentum window rather than only
    the one that fired, and which typed spellings merged into this identity
    and by what method. A score that cannot be interrogated is an assertion.

    The site's own panel leaves the workings out: a city_mean is taken over
    every mention in the city, which is tens of seconds on a database that has
    not been read for a while, and the panel shows none of them.
    """
    summary = _require_entity(conn, sub, entity_key, algo)
    official = queries.official_record(conn, sub, entity_key, fetch_one) or {}
    # Null rather than a 500 when the rating views are not built (ratings_for).
    ratings = queries.ratings_for(conn, sub, [entity_key], fetch_all, fetch_value)
    found = queries.place_summary(conn, sub, entity_key, fetch_one, fetch_value)
    looked_up = queries.researched_details(conn, sub, entity_key, fetch_all, fetch_value)
    return RestaurantDetail(
        entity_key=entity_key,
        place_summary=PlaceSummary(**found) if found else None,
        researched=ResearchedDetails(**looked_up) if looked_up else None,
        summary=LeaderboardRow(**summary),
        rating=build_rating(ratings.get(entity_key)),
        aspects=[AspectDetail(**a) for a in
                 queries.aspect_detail(conn, sub, entity_key, fetch_all, algo)] if workings else [],
        momentum=[MomentumWindow(**m) for m in
                  queries.momentum_windows(conn, sub, entity_key, fetch_all)] if workings else [],
        spellings=[Spelling(**s) for s in
                   queries.spellings(conn, sub, entity_key, fetch_all)] if workings else [],
        addresses=official.get("addresses"),
        locations=geo.locations(sub, entity_key),
        top_dishes=queries.top_dishes(conn, sub, entity_key, fetch_all),
        top_descriptors=queries.top_descriptors(conn, sub, entity_key, fetch_all),
        neighborhoods=queries.neighborhoods(conn, sub, entity_key, fetch_all),
    )


@router.get("/{entity_key}/mentions", response_model=Page[Mention],
            summary="The comments behind the score")
def mentions(
    entity_key: EntityKey,
    sub: Sub,
    aspect: Annotated[Optional[str], Query(
        description="Only mentions that scored this aspect")] = None,
    negated: Annotated[Optional[bool], Query(
        description="Only avoid-instructions, or only not")] = None,
    firsthand: Annotated[Optional[bool], Query(
        description="Only people who actually went")] = None,
    include_deleted: Annotated[bool, Query(
        description="Include comments since deleted from Reddit "
                    "(their permalink is always null)")] = True,
    q: FindIn = None,
    sort: MentionSort = "recent",
    order: Order = "desc",
    extraction: WithExtraction = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    conn=Depends(get_conn),
):
    """The click-through SPEC.md calls non-negotiable.

    Returns evidence for every spelling that merged into this entity, not just
    the resolved one. `permalink` is null wherever the comment has been
    deleted from Reddit -- enforced here rather than left to the client,
    because a promise the API does not keep is not a promise.
    """
    if aspect is not None and aspect not in ("food", "value", "service",
                                             "atmosphere", "wait"):
        raise HTTPException(status_code=422, detail=f"unknown aspect {aspect!r}")

    _require_entity(conn, sub, entity_key)
    q = MentionQuery(aspect=aspect, negated=negated, firsthand=firsthand,
                     include_deleted=include_deleted, q=q, sort=sort, order=order,
                     extraction=extraction, limit=limit, offset=offset)
    rows, total = _extraction_or_503(lambda: queries.mentions_page(
        conn, sub, entity_key, q, fetch_all, fetch_value))
    return Page(items=rows, total=total, limit=limit, offset=offset)


@router.get("/{entity_key}/voices", response_model=Page[Mention],
            summary="The comments behind the rating")
def voices(
    entity_key: EntityKey,
    sub: Sub,
    voice: Annotated[VoiceFilter, Query(description=(
        "pos, neg, neutral: latest stated opinions. opinions: pos and neg "
        "together. superlative: pos at the top level. recommenders: latest "
        "word a stated pos, or a bare recommendation from someone whose latest "
        "stated opinion is not a knock, the volume. endorse: those "
        "recommenders whose latest word is a bare recommendation. all: every "
        "person, by their latest word"))] = "all",
    category: Annotated[Optional[RatingCategory], Query(description=(
        "A category's voices instead of the overall ones; voice must then be "
        "pos, neg, neutral, opinions or all"))] = None,
    q: FindIn = None,
    sort: MentionSort = "recent",
    order: Order = "desc",
    extraction: WithExtraction = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    conn=Depends(get_conn),
):
    """Exactly the mentions the rating counted, one per person, so `total` is
    the number on the card: voice=pos is the card's pos, voice=opinions its
    pos + neg. Each carries `voice` and `level`. `permalink` is null wherever
    the comment has been deleted from Reddit. 503 until scoring.sql has built
    the rating. With `q`, the ones among them that say it, and `total` is how
    many do.
    """
    if category is not None and voice not in CATEGORY_VOICE_FILTERS:
        raise HTTPException(status_code=422,
                            detail=f"voice {voice!r} does not apply to a category")
    _require_entity(conn, sub, entity_key)
    rows, total = _extraction_or_503(lambda: rating_only(conn, lambda: queries.voices_page(
        conn, sub, entity_key, voice, category, sort, limit, offset, fetch_all, fetch_value,
        order=order, extraction=extraction, q=q)))
    return Page(items=rows, total=total, limit=limit, offset=offset)


@router.get("/{entity_key}/standout-negatives", response_model=list[Mention],
            summary="The comments behind a v2 flag")
def standout_negatives(
    entity_key: EntityKey,
    sub: Sub,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
    conn=Depends(get_conn),
):
    """Recent, firsthand, strongly negative comments, most upvoted first.

    These are what entity_leaderboard_v2.flagged counts, so a flag is never
    shown without the evidence for it. Returned whatever the flag says: a
    place with one bad night is not flagged, but you may still want to read it.
    """
    _require_entity(conn, sub, entity_key)
    return queries.standout_negatives(conn, sub, entity_key, limit, fetch_all)


@router.get("/{entity_key}/similar", response_model=list[SimilarPlace],
            summary="Places people describe the same way")
def similar(entity_key: EntityKey, sub: Sub, conn=Depends(get_conn)):
    """Up to ten, best first, worked out ahead of time by similar.py. Ordered
    by how alike the two are described and by nothing else: the score beside
    each is only shown. Empty for a place fewer than three people named, or
    one nothing could be matched to with a reason."""
    _require_entity(conn, sub, entity_key)
    rows = queries.similar_places(conn, sub, entity_key, fetch_all, fetch_value)
    keys = [r["entity_key"] for r in rows]
    if not keys:
        return []
    near = hoods.names(conn, sub, keys, fetch_all)
    percents = queries.pin_percents(conn, sub, keys, fetch_all)
    return [SimilarPlace(
        entity_key=r["entity_key"],
        name=display_name(r["official_name"], r["entity_key"]),
        cuisine=r["cuisine"],
        area=near.get(r["entity_key"]) or (r["boroughs"] or [None])[0],
        location=next(iter(geo.locations(sub, r["entity_key"])), None),
        pct=percents.get(r["entity_key"]),
        reasons=r["reasons"],
    ) for r in rows]


@router.get("/{entity_key}/similar/{match_key}", response_model=SimilarEvidence,
            summary="The comments behind one of them")
def similar_evidence(entity_key: EntityKey, match_key: EntityKey, sub: Sub, conn=Depends(get_conn)):
    """What was said of each place that put the two together. Read only when
    someone asks why, since a card's words are enough for most."""
    found = queries.similar_evidence(conn, sub, entity_key, match_key, fetch_all, fetch_value)
    if found is None:
        raise HTTPException(status_code=404, detail=f"{match_key!r} is not matched to {entity_key!r}")
    return found


# Resolution is up to a minute of outbound HTTP to Wikidata and Commons. Each
# one holds a Starlette worker thread, and the threadpool is shared with every
# other request, so only a few run at once per process; the rest are told
# "error" (not cached) and fall back to the monogram until a later load.
RESOLVE_CONCURRENCY = int(os.environ.get("IMAGE_RESOLVE_CONCURRENCY", "2"))
RESOLVE_WAIT = float(os.environ.get("IMAGE_RESOLVE_WAIT", "2"))
_resolving = threading.BoundedSemaphore(RESOLVE_CONCURRENCY)


def _image_out(row):
    return ImageOut(**{k: v for k, v in row.items() if k != "locked"})


@router.get("/{entity_key}/image", response_model=ImageOut,
            summary="A picture of the place, if one exists")
def image(
    entity_key: EntityKey,
    sub: Sub,
    refresh: Annotated[bool, Query(
        description="Re-run the provider chain, ignoring the cached result. "
                    "Needs X-Admin-Token: it writes, and costs upstream calls")] = False,
    x_admin_token: Annotated[Optional[str], Header()] = None,
):
    """Lazily resolved, then cached in Postgres forever.

    Cached in a table rather than in memory because uvicorn runs one process
    per worker: an in-process cache would be resolved once per worker and
    answer differently depending on which one took the request.

    A miss is cached as deliberately as a hit, so a restaurant with no picture
    anywhere costs one lookup rather than one per page load. An upstream
    FAILURE is not: status 'error' means we could not find out, and the next
    request tries again. Callers that get 'none' or 'error' should fall back
    to /monogram.svg.

    No pooled connection is held while the providers are called: one short
    checkout reads the cache, another stores the result. Holding one across
    a minute of someone else's API would starve the pool for every other
    page on the site.
    """
    if refresh:
        # Anyone could otherwise make the site overwrite cached pictures and
        # spend its upstream rate limit, one request per restaurant.
        require_token(x_admin_token)

    with connection() as conn:
        cached = images.get_cached(conn, sub, entity_key, fetch_one)
        if cached and (cached["locked"] or not refresh):
            return _image_out(cached)
        row = _require_entity(conn, sub, entity_key)

    if not _resolving.acquire(timeout=RESOLVE_WAIT):
        return ImageOut(entity_key=entity_key, **dict(images.MISS, status="error"))
    try:
        resolved, cacheable = images.resolve(
            entity_key, row.get("official_name") or entity_key, sub)
    finally:
        _resolving.release()
    if not cacheable:
        # Leave whatever was there alone and say so, rather than recording a
        # bad minute as a permanent fact about this restaurant.
        return ImageOut(entity_key=entity_key, **{k: v for k, v in resolved.items()
                                                  if k != "entity_key"})

    with connection() as conn:
        stored = images.store(conn, sub, entity_key, resolved, fetch_one)
        if stored is None:
            # store() skips locked rows, which returns nothing. Read back the
            # row that stands: it may have been locked since the first read.
            stored = images.get_cached(conn, sub, entity_key, fetch_one)
    final = stored or dict(resolved, entity_key=entity_key, fetched_at=None, locked=False)
    return _image_out(final)


@router.get("/{entity_key}/monogram.svg", response_class=Response,
            summary="Deterministic initials tile")
def monogram(entity_key: EntityKey, sub: Sub, conn=Depends(get_conn)):
    """The fallback when no photo exists.

    Not a stock food photo: a stranger's bowl of ramen under a real
    restaurant's name is a false claim about that restaurant. This says "no
    picture" honestly, costs no network call, and is stable -- the same place
    gets the same colour on every worker and every load.
    """
    row = queries.board_row(conn, sub, entity_key, fetch_one) or {}
    svg = images.monogram_svg(entity_key, row.get("official_name"))
    return Response(content=svg, media_type="image/svg+xml",
                    headers={"Cache-Control": "public, max-age=86400"})
