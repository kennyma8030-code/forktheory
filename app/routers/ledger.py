"""The ledger: what a city's subreddit is talking about over a rolling window.

This is what the React frontend's list is built on. It is a different
question from /api/leaderboard, which ranks on decayed, all-time axes: here
the window is explicit ("the last 30 days") and every count is a plain number
of mentions a reader can check against the comments.
"""

import math
import string
from typing import Annotated, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from .. import brief, geo, hoods, lists, narrow, queries
from ..city import Sub
from ..db import connection, fetch_all, fetch_one, fetch_value
from ..display import display_name
from ..models import (ASPECTS, Algo, Board, CategoryRating, Good, Ledger, LedgerCategory, LedgerFlaw,
                      LedgerItem, LedgerNeed, PriceTier, Rating, RatingBoard, RatingLines)

router = APIRouter()

WINDOWS = (7, 14, 30, 90, 180, 365)


def bucket_days(window):
    """Daily points up to a month, weekly beyond, so a series is 7-53 points."""
    return 1 if window <= 30 else 7


def checked_bucket(window):
    """bucket_days(window), or a 422 when `window` is not one of WINDOWS.
    Every route that takes a window goes through this, so they refuse alike."""
    if window not in WINDOWS:
        raise HTTPException(status_code=422,
                            detail=f"window must be one of {', '.join(map(str, WINDOWS))}")
    return bucket_days(window)


_NOT_BUILT = HTTPException(status_code=503,
                           detail="the rating is not built yet: apply scoring.sql "
                                  "(refresh.py --apply) and try again")


def rating_only(conn, run):
    """run() for a route that exists only to serve the rating, so cannot
    degrade to null: a 503 when the rating views are not built
    (queries.rating_ready), or when a query finds them gone or an older
    build's anyway, which also makes the next request look again."""
    if not queries.rating_ready(conn, fetch_value):
        raise _NOT_BUILT
    try:
        return run()
    except queries.RATING_MISSING:
        conn.rollback()
        queries.forget_rating_ready()
        raise _NOT_BUILT


# A list is read to its last place a page at a time, and the longest one (a
# big city's rated places) runs past ten thousand rows. The cap only refuses
# an offset nobody could have scrolled to.
MAX_OFFSET = 100_000

# The map's visible area, for the city view's list once the reader has
# zoomed in on part of the city. One parameter in the usual bbox order.
BBOX_DOC = ("west,south,east,north in degrees: keep only places pinned inside "
            "this box. They keep the order and numbers they have in the whole "
            "city's list; places with no coordinates are left out. `total` "
            "then counts the box alone")


def checked_box(bbox):
    """`bbox` as four floats, or None for no box; a 422 for a box
    geo.parse_box refuses."""
    if bbox is None:
        return None
    try:
        return list(geo.parse_box(bbox))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None


def checked_needs(need, flaw=()):
    """The needs and flaws, each once: a repeated ?need=value is one filter.
    A 422 for an aspect asked to be both."""
    needs, flaws = list(dict.fromkeys(need)), list(dict.fromkeys(flaw))
    if set(needs) & set(flaws):
        raise HTTPException(status_code=422,
                            detail="an aspect cannot be both a need and a flaw")
    return needs, flaws


def said(text):
    """What was typed without the spaces around it, None where that is nothing."""
    return (text or "").strip() or None


# A neighborhood, for a list and its pins alike.
Hood = Annotated[Optional[str], Query(max_length=80, description=(
    "Keep only places in this neighborhood, a name /api/neighborhoods gives, "
    "case aside. As with bbox they keep the order and numbers they have in "
    "the whole city's list, and `total` counts them alone; with both, a place "
    "must be in both"))]


# What else keeps a list to some of its places, for a list and its pins alike.
Price = Annotated[Optional[PriceTier], Query(description=(
    "Keep only places whose price was looked up and is this"))]
OpenNow = Annotated[bool, Query(description=(
    "Keep only places open at this moment by the city's clock, among those whose "
    "hours were looked up. Their usual week: holidays are not known"))]
Goods = Annotated[list[Good], Query(description=(
    "Keep only places at least two people went to for this; repeatable"))]


def kept_to(conn, sub, box, hood, price=None, open_now=False, goods=()):
    """The keys a list is kept to by the map's area, by neighborhood and by
    what else was asked (app/narrow.py), or None for none of them."""
    within = None if box is None else geo.inside(sub, box)
    if hood:
        there = hoods.inside(conn, sub, hood, fetch_all)
        within = there if within is None else within & there

    def rest():
        return narrow.inside(conn, sub, price, open_now, goods, fetch_all, fetch_one, fetch_value)
    # What people go for is read from the rating's own mentions.
    kept = rating_only(conn, rest) if goods else rest()
    if kept is not None:
        within = kept if within is None else within & kept
    return within


NEED_DOC = "Keep only places rated well for this; repeatable"


@router.get("/api/ledger", response_model=Ledger, summary="Ranked over a window")
def ledger(
    request: Request,
    sub: Sub,
    category: LedgerCategory = "top",
    window: Annotated[int, Query(description="Days: 7, 14, 30, 90, 180 or 365")] = 7,
    cuisine: Annotated[Optional[str], Query(max_length=100)] = None,
    borough: Annotated[Optional[str], Query(max_length=40)] = None,
    need: Annotated[list[LedgerNeed], Query(description=NEED_DOC)] = [],
    flaw: Annotated[list[LedgerFlaw], Query(
        description="Keep only places among the worst tenth for this; repeatable")] = [],
    topic: Annotated[Optional[str], Query(max_length=80, description=(
        "A category -- 'omakase', 'tasting menu', 'french'. Only mentions in a "
        "thread titled with it, tagged with it as a descriptor or dish, or of a "
        "place the city files under it, are counted"))] = None,
    algo: Annotated[Algo, Query(description=(
        "v1: scoring.sql. v2: scoring_v2.sql -- top ranks by people x sentiment, "
        "negatives count double, flagged places rank at half, gems excludes "
        "flagged places"))] = "v1",
    bbox: Annotated[Optional[str], Query(max_length=120, description=BBOX_DOC)] = None,
    hood: Hood = None,
    price: Price = None,
    open_now: OpenNow = False,
    good: Goods = [],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=MAX_OFFSET)] = 0,
):
    """Restaurants ranked for one category over the last `window` days.

    * **top** -- most mentions in the window.
    * **gems** -- well liked, but mentioned no more than the median place.
    * **rising** -- at least 5 mentions in the window and more than in the
      window before, by how unusual the rise is:
      (current - previous) / sqrt(previous + 1).

    `need` and `flaw` are opposite filters. A need is a fixed bar ("value at
    least 0.2"); a flaw is relative -- the bottom 10% of scored places for
    that aspect -- because the scores are not symmetric. Food scores cluster
    high (median 0.37, only a handful below zero), so "below zero" would
    leave almost nothing, while nearly every wait score is negative.

    Chains and closed places are left out. Aspect scores are all-time; only
    the counts and series are windowed.
    """
    bucket = checked_bucket(window)
    needs, flaws = checked_needs(need, flaw)
    box, hood, topic, goods = checked_box(bbox), said(hood), said(topic), list(dict.fromkeys(good))
    if algo == "v1":
        held = lists.serve(request, sub, lambda: lists.ledger(
            sub, category, window, bucket, topic, cuisine, borough, needs, flaws, box, hood, price, open_now, goods,
            limit, offset), keep=lasting(box, open_now))
        if held:
            return held
    with connection() as conn:
        within = kept_to(conn, sub, box, hood, price, open_now, goods)
        # A list read past its first page is ranked once and cached for a minute
        # (queries.LEDGER_CACHE), so the pages after it cost only their own rows.
        rows, total = queries.ledger_page(conn, sub, category, window, cuisine, borough,
                                          needs, flaws, limit, fetch_all, fetch_value,
                                          algo=algo, topic=topic, offset=offset, within=within)
        return Ledger(category=category, window_days=window, bucket_days=bucket, algo=algo, topic=topic,
                      cuisine=cuisine, borough=borough, needs=needs, flaws=flaws, bbox=box, hood=hood,
                      price=price, open_now=open_now, goods=goods,
                      total=total, limit=limit, offset=offset,
                      items=_build_items(conn, sub, rows, window, bucket, topic))


def lasting(box, open_now):
    """Whether an answer is worth keeping for the next reader (app/ready.py):
    not one for a stretch of map only this reader is looking at, nor one of
    what is open, which a kept answer could get wrong by minutes."""
    return box is None and not open_now


# How far down a list the map's pins reach. The map draws as many of them as
# the view in front of it has room for, so zoomed in on one neighbourhood it
# needs places from far below the list's first page; past this a place has a
# few mentions, and the answer (about 60 bytes a pin) stops being small.
PIN_POOL = 3000


def _pins(conn, sub, placed, category=None):
    """queries.ledger_top or board_top rows as the compact rows the map
    reads: [position, key, name, lat, lng, percent, cuisine], for the places
    with coordinates (app/geo.py), pinned where a ledger row is. percent is
    the place's percent positive, which its pin shows, or null for a place
    with too few voices to show one: for `category` where the list ranks by
    one, as its rows show; cuisine is its cuisine label, which the map picks
    the pin's icon by, or null.

    Cached by the browser no more than the rows are (they say nothing, so
    not at all): the map numbers the pins against the rows it was given with
    them, and pins kept from a minute ago would pair a fresh list with a
    stale order, a retry included."""
    rows = []
    for position, r in placed:
        places = geo.locations(sub, r["entity_key"])
        if places:
            rows.append([position, r["entity_key"],
                         display_name(r["official_name"], r["entity_key"]),
                         places[0]["lat"], places[0]["lng"]])
    keys = [row[1] for row in rows]
    percents = queries.pin_percents(conn, sub, keys, fetch_all, category)
    cuisines = queries.pin_cuisines(conn, sub, keys, fetch_all)
    for row in rows:
        row.append(percents.get(row[1]))
        row.append(cuisines.get(row[1]))
    return JSONResponse(rows)


@router.get("/api/ledger/pins", summary="Where a ledger list's places are")
def ledger_pins(
    request: Request,
    sub: Sub,
    category: LedgerCategory = "top",
    window: Annotated[int, Query(description="Days: 7, 14, 30, 90, 180 or 365")] = 7,
    cuisine: Annotated[Optional[str], Query(max_length=100)] = None,
    borough: Annotated[Optional[str], Query(max_length=40)] = None,
    need: Annotated[list[LedgerNeed], Query()] = [],
    flaw: Annotated[list[LedgerFlaw], Query()] = [],
    topic: Annotated[Optional[str], Query(max_length=80)] = None,
    algo: Annotated[Algo, Query()] = "v1",
    bbox: Annotated[Optional[str], Query(max_length=120, description=BBOX_DOC)] = None,
    hood: Hood = None,
    price: Price = None,
    open_now: OpenNow = False,
    good: Goods = [],
):
    """The first 3,000 places of the list /api/ledger gives for the same
    filters, for the map: the ones with known coordinates, in the list's
    order, as compact rows because the client holds all of them:

        [position, key, name, lat, lng]

    `position` is the place's number in the list, counted over every place,
    pinned or not. The list is read a page at a time, but the map shows
    whichever of its places are in view, so it asks for them all at once.

    With `bbox` or `hood` the list is the one /api/ledger gives for them: its
    places only, numbered within it as its rows are, so the 3,000 are the
    area's and not the city's first that happen to fall in it.
    """
    checked_bucket(window)
    needs, flaws = checked_needs(need, flaw)
    box, hood, topic, goods = checked_box(bbox), said(hood), said(topic), list(dict.fromkeys(good))
    if algo == "v1":
        held = lists.serve(request, sub, lambda: lists.ledger_pins(
            sub, PIN_POOL, category, window, topic, cuisine, borough, needs, flaws, box, hood, price, open_now, goods),
            keep=lasting(box, open_now))
        if held:
            return held
    with connection() as conn:
        within = kept_to(conn, sub, box, hood, price, open_now, goods)
        return _pins(conn, sub, queries.ledger_top(conn, sub, category, window, cuisine, borough,
                                                   needs, flaws, PIN_POOL, fetch_all, fetch_value,
                                                   algo=algo, topic=topic, within=within))


@router.get("/api/ledger/entity", response_model=LedgerItem,
            summary="One restaurant as a ledger row")
def ledger_entity(
    request: Request,
    sub: Sub,
    key: Annotated[str, Query(min_length=1, max_length=200, description="Resolved entity key")],
    window: Annotated[int, Query(description="Days: 7, 14, 30, 90, 180 or 365")] = 7,
    algo: Algo = "v1",
    topic: Annotated[Optional[str], Query(max_length=80, description=(
        "As on /api/ledger: count only mentions under this topic, so the row "
        "matches the one the list shows"))] = None,
):
    """The row /api/ledger would return for this restaurant, whether or not it
    ranks. Search lands on places far off any list, and the detail view needs
    the same windowed counts and series either way.

    Unlike the ranked list this does not drop chains or closed places: someone
    who searched for one asked for it by name.
    """
    bucket = checked_bucket(window)
    topic = said(topic)
    missing = HTTPException(status_code=404, detail=f"no entity {key!r} on r/{sub}'s leaderboard")
    if algo == "v1":
        # Not kept: a place in a hundred thousand, and a fraction of a
        # millisecond to work out.
        held = lists.serve(request, sub, lambda: lists.ledger_entity(sub, key, window, bucket, topic), keep=False)
        if held:
            return held
        if held is False:
            raise missing
    with connection() as conn:
        rows = queries.ledger_one(conn, sub, key, window, fetch_all, algo, topic)
        if not rows:
            raise missing
        return _build_items(conn, sub, rows, window, bucket, topic)[0]


@router.get("/api/names", summary="Every searchable name")
def names(
    request: Request,
    sub: Sub,
    min_mentions: Annotated[int, Query(ge=1, le=1000)] = 2,
    v: Annotated[Optional[int], Query(ge=0, le=99, description="The row format the caller was written for")] = None,
):
    """Every restaurant of one city with at least `min_mentions`, for matching in the browser.

    Sent whole rather than queried per keystroke: at this size one download
    beats a round trip per letter, and the client ranks without waiting on the
    network. Rows are compact arrays, because the client holds all of them:

        [key, name, cuisine, borough, mentions, aliases, flags, percent, neighborhood]

    * `name` is null when it is just the key in title case (most of them).
    * `aliases` are the other spellings people typed that resolve here, so
      "katz" finds Katz's Delicatessen; null when there are none.
    * `flags` is a bitmask: 1 chain, 2 closed.
    * `percent` is the percent positive, 0 to 100, null for a place with too
      few voices to show one.
    * `neighborhood` is the one `hood` filters by, null where none is known.

    The default floor of 2 drops ~13k names typed exactly once -- mostly
    one-off spellings -- and halves the payload. The list only changes when
    the scoring views refresh (~30 min), so a short cache is safe. Because
    browsers keep it, the client asks for `?v=<format>`: change the row shape
    and bump that, or a cached copy of the old shape gets parsed as the new.
    """
    held = lists.serve(request, sub, lambda: lists.names(sub, min_mentions))
    if held:
        return held
    with connection() as conn:
        percents = queries.pin_percents(conn, sub, None, fetch_all)
        known = hoods.lookup(conn, sub, fetch_all)
        found = queries.all_names(conn, sub, min_mentions, fetch_all)
    rows = []
    for r in found:
        name = display_name(r["official_name"], r["entity_key"])
        rows.append([r["entity_key"],
                     None if name == string.capwords(r["entity_key"]) else name,
                     r["cuisine"], r["borough"], r["raw_mentions"] or 0,
                     r["aliases"] or None,
                     (1 if r["is_chain"] else 0) | (2 if r["closed"] else 0),
                     percents.get(r["entity_key"]), known.get(r["entity_key"])])
    return JSONResponse(rows, headers={"Cache-Control": "public, max-age=300"})


@router.get("/api/boards", response_model=Board, summary="Ranked by the rating")
def boards(
    request: Request,
    sub: Sub,
    board: Annotated[RatingBoard, Query(description=(
        "top (Highest rated): every place with a stated opinion, by lb. popular: by recommenders, among places with "
        "lb at or above the median. gems: hidden gems by lb. taste, value, "
        "service, atmosphere, wait: by that category's lb"))] = "top",
    window: Annotated[int, Query(description=(
        "Days the mention counts and series cover: 7, 14, 30, 90, 180 or 365. "
        "The ranking itself is over the rating's own window"))] = 30,
    cuisine: Annotated[Optional[str], Query(max_length=100)] = None,
    borough: Annotated[Optional[str], Query(max_length=40)] = None,
    rated: Annotated[bool, Query(description=(
        "Only places with enough opinions to show a percentage (rating.rankable). "
        "`total` then counts those alone"))] = False,
    need: Annotated[list[LedgerNeed], Query(description=NEED_DOC)] = [],
    bbox: Annotated[Optional[str], Query(max_length=120, description=BBOX_DOC)] = None,
    hood: Hood = None,
    price: Price = None,
    open_now: OpenNow = False,
    good: Goods = [],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=MAX_OFFSET)] = 0,
):
    """Restaurants ranked by one value of the rating (scoring.sql, section 8).

    The rating takes each person's latest stated opinion in its window: pos
    and neg make % positive and its Wilson lower bound (`lb`). A bare
    recommendation never changes it; it counts toward `recommenders`, the
    volume, with each person's latest word. Every item carries `rating`;
    `lines` says what busy, the median and the gem line were at this
    rebuild. Overhyped / mixed is a badge, not a board. Chains and closed
    places are left out, as on the ledger. 503 until scoring.sql has built
    the rating.
    """
    bucket = checked_bucket(window)
    needs, _ = checked_needs(need)
    box, hood, goods = checked_box(bbox), said(hood), list(dict.fromkeys(good))
    held = lists.serve(request, sub, lambda: lists.boards(
        sub, board, window, bucket, cuisine, borough, rated, needs, box, hood, price, open_now, goods,
        limit, offset), keep=lasting(box, open_now))
    if held:
        return held

    with connection() as conn:
        within = kept_to(conn, sub, box, hood, price, open_now, goods)

        def run():
            # Every rating read inside the guard, the page's ratings included, so
            # a view that vanishes mid-request is a 503, never a board of nulls.
            rows, total = queries.board_items(conn, sub, board, window, cuisine, borough,
                                              limit, offset, fetch_all, fetch_value, rated=rated,
                                              within=within, needs=needs)
            ratings = queries.ratings_for(conn, sub, [r["entity_key"] for r in rows],
                                          fetch_all, fetch_value, strict=True)
            return rows, total, queries.rating_lines(conn, sub, fetch_one), ratings
        rows, total, lines, ratings = rating_only(conn, run)
        return Board(board=board, window_days=window, bucket_days=bucket,
                     cuisine=cuisine, borough=borough, needs=needs, bbox=box, hood=hood,
                     price=price, open_now=open_now, goods=goods,
                     lines=RatingLines(**lines),
                     total=total, limit=limit, offset=offset,
                     items=_build_items(conn, sub, rows, window, bucket, ratings=ratings))


@router.get("/api/boards/pins", summary="Where a rating board's places are")
def board_pins(
    request: Request,
    sub: Sub,
    board: Annotated[RatingBoard, Query()] = "top",
    cuisine: Annotated[Optional[str], Query(max_length=100)] = None,
    borough: Annotated[Optional[str], Query(max_length=40)] = None,
    need: Annotated[list[LedgerNeed], Query()] = [],
    bbox: Annotated[Optional[str], Query(max_length=120, description=BBOX_DOC)] = None,
    hood: Hood = None,
    price: Price = None,
    open_now: OpenNow = False,
    good: Goods = [],
):
    """The first 3,000 places of the board /api/boards gives for the same
    filters, for the map, as /api/ledger/pins gives a ledger list's:

        [position, key, name, lat, lng, percent, cuisine]

    With `bbox` or `hood`, their places, numbered within them, as /api/ledger/pins.
    503 until scoring.sql has built the rating, as the board is.
    """
    needs, _ = checked_needs(need)
    box, hood, goods = checked_box(bbox), said(hood), list(dict.fromkeys(good))
    held = lists.serve(request, sub, lambda: lists.board_pins(
        sub, PIN_POOL, board, cuisine, borough, needs, box, hood, price, open_now, goods),
        keep=lasting(box, open_now))
    if held:
        return held
    with connection() as conn:
        within = kept_to(conn, sub, box, hood, price, open_now, goods)
        placed = rating_only(conn, lambda: queries.board_top(conn, sub, board, cuisine, borough,
                                                             PIN_POOL, fetch_all, fetch_value,
                                                             within=within, needs=needs))
        return _pins(conn, sub, placed, board if board in queries.RATING_CATEGORIES else None)


# What a place with category voices and no overall one reports overall.
_NO_OVERALL = {**dict.fromkeys(queries.RATING_COUNTS, 0),
               **dict.fromkeys(queries.RATING_FLAGS, False),
               **dict.fromkeys(queries.RATING_VALUES)}


def build_rating(entry):
    """A Rating from one queries.ratings_for entry, or None for no entry (no
    rating, or the rating views not built). A place can have category voices
    and no overall one (someone remarked only on the wait), and a category
    board still has to show the number it ranked on, so then the overall
    counts are zeros."""
    if entry is None:
        return None
    row = entry["overall"]
    overall = _NO_OVERALL if row is None else {k: row[k] for k in queries.RATING_COLUMNS}
    return Rating(
        window_days=entry["window_days"],
        **overall,
        # Kept for compatibility: the same people as pct_pos, so 1 - pct_pos.
        neg_share=None if overall["pct_pos"] is None else 1 - overall["pct_pos"],
        categories={c["category"]: CategoryRating(
            **{k: c[k] for k in queries.CATEGORY_RATING_COLUMNS})
            for c in entry["categories"]},
    )


def _build_items(conn, sub, rows, window, bucket, topic=None, ratings=None):
    """Ledger rows -> LedgerItems: windowed series, neighborhood, brief and the
    rating added (null when the rating views are not built). `ratings` is a
    ratings_for result the caller already read under its own guard."""
    keys = [r["entity_key"] for r in rows]

    n = math.ceil(window / bucket)
    series = {k: ([0] * n, [0] * n) for k in keys}
    for s in queries.ledger_series(conn, sub, keys, window, bucket, fetch_all, topic):
        # Clamped because the oldest bucket of a window that is not a whole
        # number of weeks is short, floating-point age can land on n, and a
        # mention stamped slightly in the future has a negative age.
        idx = max(0, min(s["idx"], n - 1))
        cur, prev = series[s["entity_key"]]
        # Buckets count back from now; the series runs oldest first.
        (cur if s["is_current"] else prev)[n - 1 - idx] += s["n"]
    near = hoods.names(conn, sub, keys, fetch_all)
    prices = queries.price_tiers(conn, sub, keys, fetch_all, fetch_value)
    summaries = queries.summaries_for(conn, sub, keys, fetch_all, fetch_value)
    if ratings is None:
        ratings = queries.ratings_for(conn, sub, keys, fetch_all, fetch_value)

    items = []
    for r in rows:
        cur, prev = r["current"], r["previous"]
        places = geo.locations(sub, r["entity_key"])
        items.append(LedgerItem(
            entity_key=r["entity_key"],
            name=display_name(r["official_name"], r["entity_key"]),
            cuisine=r["cuisine"],
            borough=(r["boroughs"] or [None])[0],
            boroughs=r["boroughs"],
            neighborhood=near.get(r["entity_key"]),
            brief=brief.cut(summaries.get(r["entity_key"])),
            price_tier=prices.get(r["entity_key"]),
            current=cur,
            previous=prev,
            change_pct=round((cur - prev) / prev * 100) if prev else None,
            series=series[r["entity_key"]][0],
            previous_series=series[r["entity_key"]][1],
            total_mentions=r["raw_mentions"] or 0,
            distinct_authors=r["distinct_authors"],
            aspects={a: r[a] for a in ASPECTS},
            sentiment=r["sentiment"],
            people=r.get("people"),
            flagged=r.get("flagged"),
            strong_neg_people=r.get("strong_neg_people"),
            strong_neg_share=r.get("strong_neg_share"),
            rating=build_rating(ratings.get(r["entity_key"])),
            location=places[0] if places else None,
            location_count=len(places),
        ))
    return items
