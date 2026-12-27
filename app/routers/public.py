"""The read endpoints: board, search, facets, corpus stats, health."""

import logging
import threading
import time

from typing import Annotated, Literal, Optional

import psycopg2
from fastapi import APIRouter, Depends, Query, Request

import subreddits

from .. import hoods, lists, queries, searchpack
from ..city import Sub
from ..db import PoolTimeout, connection, fetch_all, fetch_one, fetch_value, get_conn
from ..models import (Algo, City, Facets, Health, HoodGroup, LeaderboardQuery, LeaderboardRow,
                      Page, SearchHit, SortKey, Stats)
from ..rankcache import RankCache
from .ledger import rating_only

router = APIRouter()
log = logging.getLogger("uvicorn.error")


def leaderboard_query(
    search: Annotated[Optional[str], Query(max_length=100,
        description="Substring of the typed name or the city's official name")] = None,
    cuisine: Annotated[Optional[str], Query(max_length=100)] = None,
    borough: Annotated[Optional[str], Query(max_length=40)] = None,
    status: Annotated[Optional[Literal["exact", "fuzzy", "unlisted", "unverified"]],
        Query(description="How confidently the name matched the city's list")] = None,
    descriptor: Annotated[Optional[str], Query(max_length=80,
        description="A commenter's own word, e.g. 'hole in the wall', 'cash only'")] = None,
    topic: Annotated[Optional[str], Query(max_length=80,
        description="A category: 'omakase', 'tasting menu', 'french'. Matches "
                    "thread titles, descriptors, dishes and cuisine")] = None,
    algo: Annotated[Algo, Query(
        description="v1: decayed attention (scoring.sql). v2: recent people, "
                    "negatives weighted 2x, standout-negative flag (scoring_v2.sql)")] = "v1",
    hide_chains: bool = True,
    include_closed: bool = False,
    rising: Annotated[bool, Query(description="Only entities whose momentum fired")] = False,
    min_mentions: Annotated[Optional[int], Query(ge=0, le=100_000)] = None,
    min_authors: Annotated[Optional[int], Query(ge=0, le=100_000)] = None,
    min_food: Annotated[Optional[float], Query(ge=-1, le=1)] = None,
    min_value: Annotated[Optional[float], Query(ge=-1, le=1)] = None,
    min_service: Annotated[Optional[float], Query(ge=-1, le=1)] = None,
    min_atmosphere: Annotated[Optional[float], Query(ge=-1, le=1)] = None,
    min_wait: Annotated[Optional[float], Query(ge=-1, le=1)] = None,
    sort: Annotated[Optional[SortKey], Query(
        description="Defaults to volume under v1 and rank under v2")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> LeaderboardQuery:
    """Query params as one validated object.

    Written out rather than taken as a Pydantic model dependency so the
    parameter names, bounds and descriptions land in /docs, and so this works
    on any FastAPI version.
    """
    return LeaderboardQuery(
        search=search, cuisine=cuisine, borough=borough, status=status,
        descriptor=descriptor, topic=topic, algo=algo, hide_chains=hide_chains,
        include_closed=include_closed, rising=rising,
        min_mentions=min_mentions, min_authors=min_authors,
        min_food=min_food, min_value=min_value, min_service=min_service,
        min_atmosphere=min_atmosphere, min_wait=min_wait,
        sort=sort, limit=limit, offset=offset)


@router.get("/api/leaderboard", response_model=Page[LeaderboardRow],
            summary="Ranked entities")
def leaderboard(sub: Sub, f: Annotated[LeaderboardQuery, Depends(leaderboard_query)],
                conn=Depends(get_conn)):
    """One city's restaurants ranked by one axis, filtered by the rest.

    Note what this measures: how the subreddit *talks about* a place, not how good
    it is. Only the aspect columns carry an opinion; the others measure
    attention. There is no composite score and no stored rank -- position
    exists only relative to the filters you sent.

    The filters select rows; they do not recompute the scores. volume_share is
    normalised against the whole subreddit and aspect scores are shrunk toward
    a citywide mean, so a food score of 0.42 means 0.42 against all of its
    city, not 0.42 among the rows you filtered to.
    """
    rows, total = queries.leaderboard_page(conn, sub, f, fetch_all, fetch_value)
    return Page(items=rows, total=total, limit=f.limit, offset=f.offset)


@router.get("/api/search", response_model=list[SearchHit], summary="Typeahead")
def search(sub: Sub,
           q: Annotated[str, Query(min_length=1, max_length=100)],
           limit: Annotated[int, Query(ge=1, le=25)] = 10,
           conn=Depends(get_conn)):
    """Name lookup only. Deliberately touches no scoring view, so it stays
    fast enough to run on every keystroke."""
    return queries.search(conn, sub, q, limit, fetch_all)


# Each city's last facets answer and the facets_version it was computed at,
# by subreddit. Per process, which is fine: each worker pays the scan once
# per refresh and city.
_facets_cache = {}
_facets_lock = threading.Lock()
# A refresh that only re-resolved identities (an alias edit) can move the
# cuisine counts without moving facets_version, so nothing is kept longer
# than this either.
FACETS_MAX_AGE = 1800


# The places=true answer, apart from the full one and its lock: it takes
# milliseconds, and must not wait for a scan it has no use for.
_PLACE_FACETS_CACHE = RankCache(FACETS_MAX_AGE, 16, queries.LEDGER_CACHE_WAIT)


def _cached_facets(sub, version):
    c = _facets_cache.get(sub)
    if (c is not None and c["version"] == version
            and time.monotonic() - c["at"] <= FACETS_MAX_AGE):
        return c["value"]
    return None


@router.get("/api/facets", response_model=Facets, summary="Filter values")
def facets(request: Request, sub: Sub, places: Annotated[bool, Query(
        description="Only cuisines and boroughs; statuses and descriptors come back empty")] = False):
    """Values for one city's filter controls, drawn from what is actually present.

    `descriptors` is the commenters' own open vocabulary -- the prompt asks
    for their words, not a fixed list -- so this reports what the model
    produced rather than what we expected.

    Counting it scans every mention, and every page load asks, so the answer
    is kept until the scoring layer next takes in new mentions. The lock
    makes a burst after a refresh do the scan once rather than once each;
    a request that finds the answer current never waits on it.

    Connections are taken here rather than through get_conn, so a request
    queued on the lock holds none: a burst waiting on one scan must not
    drain the pool for every other page.

    `places` is for a page that shows only the cuisines and the boroughs.
    Those are counted over the city's places in milliseconds, while the scans
    behind the other two take longer than the statement timeout when the
    database's disk cache is cold, which would leave the page with no filters
    at all. So it never runs them, and never queues behind a request that is.
    """
    if places:
        held = lists.serve(request, sub, lambda: lists.facets(sub))
        if held:
            return held
        with connection() as conn:
            def compute():
                return Facets(**queries.place_facets(conn, sub, fetch_all), statuses=[], descriptors=[])
            key = (queries.facets_version(conn, fetch_value), sub)
            return _PLACE_FACETS_CACHE.get(key, compute, on_timeout=compute)
    with connection() as conn:
        hit = _cached_facets(sub, queries.facets_version(conn, fetch_value))
    if hit is not None:
        return hit
    with _facets_lock:
        with connection() as conn:
            # Read again under the lock: the request ahead may have just
            # computed it, or a refresh may have moved the version since.
            version = queries.facets_version(conn, fetch_value)
            hit = _cached_facets(sub, version)
            if hit is None:
                hit = Facets(**queries.facets(conn, sub, fetch_all))
                _facets_cache[sub] = {"version": version, "at": time.monotonic(), "value": hit}
        return hit


# Each city's neighborhood filter, by facets_version and subreddit, kept as
# long as its facets are: the same evidence moves both.
_HOODS_CACHE = RankCache(FACETS_MAX_AGE, 16, queries.LEDGER_CACHE_WAIT)


@router.get("/api/neighborhoods", response_model=list[HoodGroup],
            summary="Neighborhoods to filter by")
def neighborhoods(request: Request, sub: Sub):
    """The values `hood` takes on the lists, grouped by the part of the city
    each is in: a borough in New York. Areas and their neighborhoods come
    with the most places first. `n` counts the places of the Highest rated
    board, so it is the `total` of that board filtered to the neighborhood.

    One with fewer than three places is left out. A city whose parts mostly
    hold a single neighborhood comes as one group with `area` "", and a city
    nobody has worked the neighborhoods out for is an empty list. 503 until
    scoring.sql has built the rating, as the board is.
    """
    held = lists.serve(request, sub, lambda: lists.neighborhoods(sub))
    if held:
        return held
    with connection() as conn:
        def compute():
            return hoods.grouped(sub, queries.board_areas(conn, sub, fetch_all),
                                 hoods.lookup(conn, sub, fetch_all))
        key = (queries.facets_version(conn, fetch_value), sub)
        return rating_only(conn, lambda: _HOODS_CACHE.get(key, compute, on_timeout=compute))


@router.get("/api/stats", response_model=Stats, summary="Corpus counters")
def stats(sub: Sub, conn=Depends(get_conn)):
    return Stats(**queries.stats(conn, sub, fetch_one))


@router.get("/api/cities", response_model=list[City], summary="The cities with a board")
def cities(request: Request):
    """Every subreddit that has a board, r/FoodNYC first, then by size.

    A city is collected long before it is scored, and has a board only once
    its comments have been extracted, so this is read from the board itself
    and not from the list of subreddits collected. Pass `subreddit` to any
    other route as `?subreddit=`.
    """
    held = lists.serve(request, None, lists.cities)
    if held:
        return held
    with connection() as conn:
        rows = {r["subreddit"]: r["places"] for r in queries.cities(conn, fetch_all)}
        means = queries.city_averages(conn, fetch_all)
    known = [s for s in subreddits.SUBREDDITS if s in rows]
    known.sort(key=lambda s: (s != subreddits.HOME, -rows[s]))
    averages: dict[str, dict[str, float]] = {}
    for r in means:
        if r["mean"] is not None:
            averages.setdefault(r["subreddit"], {})[r["category"]] = round(float(r["mean"]) * 100, 1)
    return [City(subreddit=s, name=subreddits.city(s).name, short=subreddits.city(s).short,
                 home=s == subreddits.HOME, places=rows[s], averages=averages.get(s, {})) for s in known]


HEALTH_WAIT = 1.8
_asking = threading.Lock()


def _board():
    with connection() as conn:
        views = queries.view_health(conn, fetch_all)
        return views, (fetch_value(conn, "select count(*) from entity_leaderboard", (), default=0)
                       if views.get("entity_leaderboard", False) else None)


def _within(seconds, ask):
    """ask(), or None where it takes longer or cannot. On a thread of its own,
    one at a time: the next who asks while one hangs has the same answer."""
    if not _asking.acquire(timeout=seconds / 2):
        return None
    came = []

    def run():
        try:
            came.append(ask())
        except (psycopg2.Error, PoolTimeout) as e:
            log.warning("healthz: %s: %s", type(e).__name__, str(e).strip()[:200])
        finally:
            _asking.release()

    asking = threading.Thread(target=run, name="healthz", daemon=True)
    asking.start()
    asking.join(seconds / 2)
    return came[0] if came else None


@router.get("/healthz", response_model=Health, summary="Liveness and readiness")
def healthz():
    """Readiness, not just liveness.

    A populated materialized view is the difference between an empty
    leaderboard and a broken one, so the check reports which views exist and
    hold data rather than only whether Postgres answered.

    Once the lists are held in memory this answers from what their keeper
    last saw (app/lists.py), a minute ago at the most, and asks the database
    nothing: whoever watches this asks often, and counting the board each
    time read all of it. `database` is then whether it answered when it was
    last looked at, a few seconds ago.

    Before that it does ask, and says that nothing came where nothing does
    within HEALTH_WAIT: whoever watches the site has to be told of a database
    that hangs, not hang with it.
    """
    search = searchpack.trouble()
    held = lists.health()
    if held is not None:
        if search:
            held.status, held.detail = "degraded", "; ".join([*([held.detail] if held.detail else []), *search])
        return held
    views, rows = _within(HEALTH_WAIT, _board) or (None, None)
    if views is None:
        return Health(status="degraded", database=False, views_populated={}, leaderboard_rows=None,
                      detail="; ".join(["the database does not answer", *search]))
    ready = views.get("entity_leaderboard", False)
    return Health(
        status="ok" if ready and not search else "degraded",
        database=True,
        views_populated=views,
        leaderboard_rows=rows,
        detail="; ".join([*([] if ready else ["entity_leaderboard is missing or unpopulated -- "
                                              "run python refresh.py --apply"]), *search]) or None,
    )
