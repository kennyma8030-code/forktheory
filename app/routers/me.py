"""A signed-in person's own places: been to, want to go, and their rating.

Everything here is about one person and is shown only to them. Who that is
comes from the session cookie the sign-in routes set (app/auth.py); a route
that keeps or changes something answers 401 without one. Reading the site
never needs any of it.

These are the web app's only writes about a reader (app/mine.py). They go
to their own tables and never into a score.
"""

from contextlib import contextmanager
from datetime import date, timedelta
from typing import Annotated, Optional

import psycopg2.errors
from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response

from .. import auth, collection_store, geo, mine, queries
from ..city import Sub
from ..db import fetch_all, get_conn
from ..models import Account, Me, MyPlace, MyPlaceIn, MyRatings
from .ledger import display_name

router = APIRouter(prefix="/api/me", tags=["me"])

EntityKey = Annotated[str, Path(min_length=1, max_length=200,
                                description="Resolved entity key, URL-encoded")]

# The first comment the site holds is from 2013; a visit before the place
# could have been talked about here is a slip of the date picker.
EARLIEST_VISIT = date(2000, 1, 1)


def private(response: Response):
    """Nothing about one person is kept by a browser or anything between."""
    response.headers["Cache-Control"] = "no-store"


def reader(request: Request) -> Optional[str]:
    return auth.signed_in(request.cookies)


def keeper(request: Request) -> str:
    """The signed-in address, for a route that cannot do without one.

    Not the gate's `{"error": "sign in"}`: the page answers that one by
    leaving for the password page at once (frontend/src/lib/signin.ts), and
    here the reader should be asked about Google first.
    """
    email = reader(request)
    if email is None:
        raise HTTPException(status_code=401, detail="sign in to keep track of places",
                            headers=auth.NO_STORE)
    return email


def own_page(request: Request):
    """Refuse a change sent from another site's page.

    The session cookie is SameSite=Lax, which already keeps it off another
    origin's PUT or DELETE. This is the second lock: a browser names the
    page a request came from, and only this site's own is taken.
    """
    origin = request.headers.get("origin")
    config = auth.CONFIG
    if origin and config and origin.rstrip("/") != config.public_url:
        raise HTTPException(status_code=403, detail="this request came from another site")


Reader = Annotated[Optional[str], Depends(reader)]
Keeper = Annotated[str, Depends(keeper)]


@contextmanager
def writing():
    """The local copy of the site runs on a read-only connection (CLAUDE.md),
    where a save is refused by Postgres. Say that, not "database error"."""
    try:
        yield
    except psycopg2.errors.ReadOnlySqlTransaction:
        raise HTTPException(status_code=503,
                            detail="this copy of the site is read-only, so nothing can be saved here")


def _places(conn, email, sub):
    rows = mine.places(conn, email, sub)
    percents = queries.pin_percents(conn, sub, [r["entity_key"] for r in rows if r["on_board"]],
                                    fetch_all)
    out = []
    for r in rows:
        key = r["entity_key"]
        at = geo.locations(sub, key)
        out.append(MyPlace(
            entity_key=key,
            # The board's name while the place is on it; the name it was
            # kept under once it is not.
            name=display_name(r["official_name"], key) if r["on_board"] else r["kept_name"],
            cuisine=r["cuisine"], location=at[0] if at else None, pct=percents.get(key),
            on_board=r["on_board"], status=r["status"], visited_on=r["visited_on"],
            ratings=MyRatings(**{k: r[k] for k in mine.RATED}), note=r["note"],
            created_at=r["created_at"], updated_at=r["updated_at"]))
    return out


@router.get("", response_model=Me, summary="Who is signed in")
def me(email: Reader, request: Request, response: Response):
    """Never touches the database: the session cookie says who, and a person
    who has kept nothing has no row to look up."""
    private(response)
    return Me(sign_in=auth.CONFIG is not None, email=email,
              picture=auth.picture(request.cookies))


@router.get("/account", response_model=Account, summary="When I first kept a place")
def account(email: Keeper, response: Response, conn=Depends(get_conn)):
    """Apart from `me`, which every page asks and which stays off the
    database: only the account page wants this."""
    private(response)
    return Account(since=mine.since(conn, email))


@router.get("/places", response_model=list[MyPlace], summary="The places I keep in one city")
def places(email: Reader, sub: Sub, response: Response, conn=Depends(get_conn)):
    """Empty for someone not signed in, so the page asks the same question
    of everyone and learns nothing from the answer's shape."""
    private(response)
    return _places(conn, email, sub) if email else []


@router.put("/places/{entity_key}", response_model=MyPlace, dependencies=[Depends(own_page)],
            summary="Keep a place: been or want to go, and my rating")
def keep(entity_key: EntityKey, body: MyPlaceIn, email: Keeper, sub: Sub, response: Response,
         conn=Depends(get_conn)):
    """Replaces what was kept for the place. A visit, a rating and a note
    belong to having been; "want to go" drops them."""
    private(response)
    found = queries.search_places(conn, sub, [entity_key], fetch_all)
    if not found:
        raise HTTPException(status_code=404,
                            detail=f"no entity {entity_key!r} on r/{sub}'s leaderboard")
    been = body.status == "been"
    visited = body.visited_on if been else None
    # A day's grace: the reader's today can be the server's tomorrow.
    if visited and not EARLIEST_VISIT <= visited <= date.today() + timedelta(days=1):
        raise HTTPException(status_code=422, detail="visited_on is not a day you could have been")
    ratings = body.ratings.model_dump() if been else {}
    # A note of nothing but spaces is no note.
    note = ((body.note or "").strip() or None) if been else None
    name = display_name(found[0]["official_name"], entity_key)
    with writing():
        try:
            mine.save(conn, email, sub, entity_key, name, body.status, visited, ratings, note)
        except mine.NoNotes:
            raise HTTPException(status_code=503,
                                detail="notes cannot be saved yet; the place can be kept without one")
        except mine.TooMany:
            raise HTTPException(status_code=409,
                                detail=f"an account keeps at most {mine.MAX_PLACES:,} places")
    return next(p for p in _places(conn, email, sub) if p.entity_key == entity_key)


@router.delete("/places/{entity_key}", status_code=204, dependencies=[Depends(own_page)],
               summary="Stop keeping a place")
def unkeep(entity_key: EntityKey, email: Keeper, sub: Sub, conn=Depends(get_conn)):
    """204 whether or not it was kept: either way it is not kept now."""
    with writing():
        mine.remove(conn, email, sub, entity_key)
    return Response(status_code=204, headers=auth.NO_STORE)


@router.get("/export", summary="Everything kept for me, as stored")
def export(email: Keeper, response: Response, conn=Depends(get_conn)):
    private(response)
    since, rows = mine.export(conn, email)
    return {"email": email, "since": since, "places": rows,
            "collections": collection_store.export(conn, email)}


@router.delete("", status_code=204, dependencies=[Depends(own_page)],
               summary="Delete my account and everything kept for it")
def forget(email: Keeper, conn=Depends(get_conn)):
    """Deletes the person's row with every place and collection, whose links
    stop working, and signs them out.
    On a closed site they keep the access the password gave them, and can
    sign in again, to an account with nothing in it."""
    with writing():
        mine.forget(conn, email)
    response = Response(status_code=204, headers=auth.NO_STORE)
    response.delete_cookie(auth.SESSION_COOKIE, **auth.cookie_attrs())
    return response
