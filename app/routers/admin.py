"""Write endpoints: the identity correction queue, and a refresh trigger.

This router exists because nothing in the codebase could write to
`alias_overrides`. schema.sql creates it, scoring.sql reads it, and until now
the only way to put a row in it was psql by hand -- so the "somewhere real for
corrections to live" the schema comment promises did not actually exist.

Guarded by a shared secret in the X-Admin-Token header. If ADMIN_TOKEN is
unset the whole router answers 503 rather than running unauthenticated:
defaulting an editable surface to open is how a personal project becomes
someone else's.
"""

import hmac
import os

from fastapi import APIRouter, Depends, Header, HTTPException
from typing import Annotated, Optional

from .. import locks, queries
from ..city import Sub
from ..db import fetch_all, fetch_one, fetch_value, get_conn
from ..models import AliasIn, AliasOut, JobAccepted, Page, UnresolvedRow

router = APIRouter(prefix="/api/admin")

ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN")
# A refresh asked for this many seconds ago and not begun is not about to.
UNHEARD = 300


def token_matches(value: Optional[str]) -> bool:
    """Is this the admin token? Never when none is configured.

    compare_digest rather than ==, so the time the answer takes does not say
    how many leading characters of a guess were right. Both sides are
    encoded first because compare_digest refuses a str that is not ASCII,
    and a header can carry one.
    """
    if not ADMIN_TOKEN or value is None:
        return False
    return hmac.compare_digest(value.encode("utf-8"), ADMIN_TOKEN.encode("utf-8"))


def require_token(x_admin_token: Annotated[Optional[str], Header()] = None):
    if not ADMIN_TOKEN:
        raise HTTPException(
            status_code=503,
            detail="admin endpoints are disabled (ADMIN_TOKEN is not set)")
    if not token_matches(x_admin_token):
        raise HTTPException(status_code=401, detail="bad or missing X-Admin-Token")


@router.get("/unresolved", response_model=Page[UnresolvedRow],
            dependencies=[Depends(require_token)],
            summary="Identity decisions waiting on a person")
def unresolved(sub: Sub, limit: int = 50, offset: int = 0, conn=Depends(get_conn)):
    """Names a threshold guessed at, worst-first.

    Ordered by mention count because a wrong merge on a place with 200
    mentions misfiles 200 pieces of evidence and one on a place with 3
    misfiles 3. Fuzzy matches are included on purpose -- those are precisely
    the ones word_similarity decided without a human.
    """
    rows, total = queries.unresolved(conn, sub, limit, offset, fetch_all, fetch_value)
    return Page(items=rows, total=total, limit=limit, offset=offset)


@router.get("/aliases", response_model=Page[AliasOut],
            dependencies=[Depends(require_token)],
            summary="Decisions already made")
def list_aliases(sub: Sub, limit: int = 100, offset: int = 0, conn=Depends(get_conn)):
    rows, total = queries.list_aliases(conn, sub, limit, offset, fetch_all, fetch_value)
    return Page(items=rows, total=total, limit=limit, offset=offset)


@router.post("/aliases", response_model=AliasOut, status_code=201,
             dependencies=[Depends(require_token)],
             summary="Merge two spellings, or pin one apart")
def upsert_alias(body: AliasIn, sub: Sub, conn=Depends(get_conn)):
    """Record a human decision about identity, for one city: the same two
    spellings may be one place in New York and two in Chicago.

    Set resolved_key equal to entity_key to mean "never merge this one".
    That is not a no-op: word_similarity scores "cote" against "cote wine bar"
    at a confident 1.00 and is simply wrong, and no threshold separates that
    from "katzs" against "katzs delicatessen", which is right for the same
    reason. Only a person can tell them apart, and this is where they say so.

    The override wins outright over both the exact and the fuzzy match
    (scoring_mentions.sql, alias_rows). It takes effect on the next refresh,
    within half an hour, not immediately.
    """
    row = queries.upsert_alias(conn, sub, body.entity_key.strip(),
                               body.resolved_key.strip(), body.note, fetch_one)
    return AliasOut(**row)


@router.delete("/aliases/{entity_key}", status_code=204,
               dependencies=[Depends(require_token)],
               summary="Undo a decision")
def delete_alias(entity_key: str, sub: Sub, conn=Depends(get_conn)):
    if queries.delete_alias(conn, sub, entity_key, fetch_value) is None:
        raise HTTPException(status_code=404,
                            detail=f"no override for {entity_key!r} in r/{sub}")
    return None


@router.post("/refresh", response_model=JobAccepted, status_code=202,
             dependencies=[Depends(require_token)],
             summary="Bring the scores up to date")
def refresh_views(conn=Depends(get_conn)):
    """Take in what changed since the last refresh: new mentions, a merge or
    an exclusion just decided, a list loaded. refresh.py finds out what that
    is and owns the order it is done in.

    Never done here: a refresh holds a city's mentions in memory and tripled
    this process, which is allowed no more than it needs to serve. It leaves
    word (refresh_request in schema.sql), and the poller, which does every
    other refresh too, looks for it twice a minute.

    `started` is true when this call is why one will run. What it is to take
    in needs no word of its own: the edits note themselves (changes.sql).
    """
    if fetch_value(conn, "select to_regclass('refresh_request') is null"):
        # A poller from before it. It takes the same in at its next pass.
        return JobAccepted(job="refresh", started=False,
                           detail="the poller does not take requests yet; its next pass, "
                                  "within half an hour, takes in every change")
    waiting = queries.ask_for_refresh(conn, fetch_value)
    if waiting is not None and waiting > UNHEARD:
        return JobAccepted(job="refresh", started=False,
                           detail=f"asked for {waiting / 60:.0f} minutes ago and not begun: the poller "
                                  "is busy with something long, or not running")
    if locks.held(conn):
        return JobAccepted(job="refresh", started=False,
                           detail="a refresh is already running; another follows it, for what it missed")
    return JobAccepted(job="refresh", started=True,
                       detail="asked for; the poller begins within a minute, or after what it is doing")
