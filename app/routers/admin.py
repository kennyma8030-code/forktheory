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

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException
from typing import Annotated, Optional

import db as pipeline_db

from .. import locks, queries
from ..city import Sub
from ..db import fetch_all, fetch_one, fetch_value, get_conn
from ..models import AliasIn, AliasOut, JobAccepted, Page, UnresolvedRow

router = APIRouter(prefix="/api/admin")

ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN")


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


def _run_refresh(conn):
    """Runs after the response, on the connection that already holds the lock.

    Its own connection, not a pooled one: a refresh can take minutes and
    must not hold a slot the request path needs.
    """
    try:
        import refresh
        refresh.refresh_views(conn, verbose=True)
    except Exception as e:
        print(f"[admin] refresh failed: {type(e).__name__}: {e}", flush=True)
    finally:
        try:
            locks.unlock(conn)
        except Exception:
            pass              # closing the session releases it anyway
        conn.close()


@router.post("/refresh", response_model=JobAccepted, status_code=202,
             dependencies=[Depends(require_token)],
             summary="Bring the scores up to date")
def refresh_views(background: BackgroundTasks):
    """Take in what changed since the last refresh: new mentions, a merge or
    an exclusion just decided, a list loaded. refresh.py finds out what that
    is and owns the order it is done in.

    One refresh at a time, whoever runs it. The advisory lock (app/locks.py)
    is taken here, before answering, so `started` says whether this call is
    the one running.
    """
    conn = pipeline_db.connect()
    try:
        taken = locks.try_lock(conn)
    except Exception:
        conn.close()
        raise
    if not taken:
        conn.close()
        return JobAccepted(job="refresh", started=False,
                           detail="a refresh is already running")
    background.add_task(_run_refresh, conn)
    return JobAccepted(job="refresh", started=True,
                       detail="running in the background; poll /healthz")
