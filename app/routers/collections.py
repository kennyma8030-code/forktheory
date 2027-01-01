"""Collections: a person's own, and anybody's by its link.

Making, changing and keeping one takes signing in, and only its owner can
change one. Reading one takes nothing but its id, which is random and is the
link itself (app/collection_store.py), so a collection can be sent to somebody
who has never been here. The answer never says whose it is.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Response

from .. import auth, collection_store, geo, hoods, queries
from ..city import Sub
from ..db import fetch_all, get_conn
from ..models import Collection, CollectionIn, CollectionPlace
from .ledger import display_name
from .me import Keeper, Reader, own_page, private, writing

router = APIRouter(prefix="/api", tags=["collections"])

Id = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{22}$", description="The collection's id, which is its link")]

GONE = "this collection is not here"


def _whole(conn, heads):
    """Collections with their restaurants, each as the board has it now."""
    held = collection_store.places(conn, [h["id"] for h in heads])
    # What is known of a place is known by city, so each city is asked once.
    keys = {}
    for h in heads:
        keys.setdefault(h["subreddit"], set()).update(p["entity_key"] for p in held.get(h["id"], ()) if p["on_board"])
    percents = {sub: queries.pin_percents(conn, sub, list(ks), fetch_all) for sub, ks in keys.items()}
    areas = {sub: hoods.names(conn, sub, list(ks), fetch_all) if ks else {} for sub, ks in keys.items()}

    def place(sub, p):
        key = p["entity_key"]
        at = geo.locations(sub, key)
        return CollectionPlace(
            entity_key=key, name=display_name(p["official_name"], key) if p["on_board"] else p["kept_name"],
            cuisine=p["cuisine"], neighborhood=areas[sub].get(key), location=at[0] if at else None,
            pct=percents[sub].get(key), on_board=p["on_board"], note=p["note"])

    return [Collection(**h, places=[place(h["subreddit"], p) for p in held.get(h["id"], ())]) for h in heads]


def _one(conn, collection_id, email):
    head = collection_store.one(conn, collection_id, email) if collection_store.ready(conn) else None
    if head is None:
        raise HTTPException(status_code=404, detail=GONE, headers=auth.NO_STORE)
    return _whole(conn, [head])[0]


def _line(text):
    """One line of plain words: no breaks, and nothing Postgres cannot hold."""
    return " ".join("".join(ch if ch.isprintable() else " " for ch in text).split())


def _able(conn):
    if not collection_store.ready(conn):
        raise HTTPException(status_code=503, detail="collections cannot be saved yet")


@router.get("/me/collections", response_model=list[Collection], summary="The collections I made or saved")
def mine_all(email: Reader, response: Response, conn=Depends(get_conn)):
    """Every city together. Empty for someone not signed in, like the places."""
    private(response)
    if not email or not collection_store.ready(conn):
        return []
    return _whole(conn, collection_store.listed(conn, email))


@router.get("/collections/{collection_id}", response_model=Collection, summary="A collection, by its link")
def read(collection_id: Id, email: Reader, response: Response, conn=Depends(get_conn)):
    private(response)
    return _one(conn, collection_id, email)


@router.put("/me/collections/{collection_id}", response_model=Collection, dependencies=[Depends(own_page)],
            summary="Make a collection, or change one of mine")
def save(collection_id: Id, body: CollectionIn, email: Keeper, sub: Sub, response: Response,
         conn=Depends(get_conn)):
    """Replaces it whole. The page picks the id of a new one, so that sending
    it twice makes one collection. A restaurant that is neither on the board
    nor in the collection already is left out, and the answer shows it is."""
    private(response)
    _able(conn)
    notes = {}
    for p in body.places:
        notes.setdefault(p.entity_key, _line(p.note))
    known = {r["entity_key"]: display_name(r["official_name"], r["entity_key"])
             for r in queries.search_places(conn, sub, list(notes), fetch_all)}
    if notes.keys() - known.keys():
        # One the board has since let go of keeps the name it was put there under.
        for p in collection_store.places(conn, [collection_id]).get(collection_id, ()):
            known.setdefault(p["entity_key"], p["kept_name"])
    kept = [(key, known[key], note) for key, note in notes.items() if key in known]
    with writing():
        try:
            collection_store.save(conn, email, collection_id, sub, _line(body.name), _line(body.about), kept)
        except collection_store.NotTheirs:
            raise HTTPException(status_code=404, detail=GONE)
        except collection_store.TooMany:
            raise HTTPException(status_code=409,
                                detail=f"an account has at most {collection_store.MAX_COLLECTIONS} collections")
    return _one(conn, collection_id, email)


@router.delete("/me/collections/{collection_id}", status_code=204, dependencies=[Depends(own_page)],
               summary="Delete one of my collections")
def delete(collection_id: Id, email: Keeper, conn=Depends(get_conn)):
    """204 whether or not there was one: either way there is none now."""
    _able(conn)
    with writing():
        collection_store.delete(conn, email, collection_id)
    return Response(status_code=204, headers=auth.NO_STORE)


@router.put("/me/collections/{collection_id}/saved", response_model=Collection, dependencies=[Depends(own_page)],
            summary="Keep somebody's collection among mine")
def keep(collection_id: Id, email: Keeper, response: Response, conn=Depends(get_conn)):
    private(response)
    _able(conn)
    with writing():
        try:
            collection_store.keep(conn, email, collection_id)
        except collection_store.NotTheirs:
            raise HTTPException(status_code=404, detail=GONE)
        except collection_store.TooMany:
            raise HTTPException(status_code=409,
                                detail=f"an account saves at most {collection_store.MAX_SAVED} collections")
    return _one(conn, collection_id, email)


@router.delete("/me/collections/{collection_id}/saved", status_code=204, dependencies=[Depends(own_page)],
               summary="Stop keeping somebody's collection")
def unkeep(collection_id: Id, email: Keeper, conn=Depends(get_conn)):
    _able(conn)
    with writing():
        collection_store.unkeep(conn, email, collection_id)
    return Response(status_code=204, headers=auth.NO_STORE)
