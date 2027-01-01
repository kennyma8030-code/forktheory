"""The page that asks for the site password, for the gate in app/auth.py.

A plain form the server writes, because the app's own files are behind the
password it asks for; it borrows the stylesheet and font of the terms page,
which are open. A right answer sets the access cookie and returns the visitor
to where they were going. How often it may be got wrong is app/guesses.py's.

With the gate off, or on a public site, this answers 404.
"""

import hashlib
import hmac
import html
from typing import Annotated, Optional
from urllib.parse import parse_qs, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from .. import auth, guesses, ratelimit

router = APIRouter(include_in_schema=False)

GUESSES = guesses.Guesses()

# The form is a password of at most auth.MAX_PASSWORD characters and a path of
# at most 2000, percent-encoded. Nothing near this much more is a real one, and
# it is read before anyone has been let in.
MAX_BODY = 32 * 1024

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>forktheory</title>
<link rel="stylesheet" href="/pages.css?2">
<script>
var kept = null;
try {{ kept = localStorage.getItem("theme"); }} catch (e) {{}}
if (kept === "day" || (kept !== "night" && matchMedia("(prefers-color-scheme: light)").matches)) document.documentElement.dataset.theme = "day";
</script>
</head>
<body>
<header>
<a class="name" href="/" aria-label="forktheory"><i class="f"></i>ork<span><i class="t"></i>heory</span></a>
<nav aria-label="Pages"><a href="/terms.html">Terms</a><a href="/privacy.html">Privacy</a><a href="/contact.html">Contact</a></nav>
</header>
<main>
<h1>Enter the password</h1>
<p>This site is private for now.</p>
<form class="gate" method="post" action="/password">
<input type="hidden" name="next" value="{next}">
<label for="password">Password</label>
<div>
<input id="password" name="password" type="password" autocomplete="current-password" required autofocus>
<button>Enter</button>
</div>
</form>
<p class="said" role="status">{said}</p>
</main>
</body>
</html>
"""


def gate() -> auth.Config:
    config = auth.CONFIG
    if config is None or config.open:
        raise HTTPException(status_code=404)
    return config


Gate = Annotated[auth.Config, Depends(gate)]


def caller(config: auth.Config, request: Request) -> str:
    """What the guesses are counted by: the caller's address, never stored as
    itself (ratelimit.py keeps nothing about a caller either)."""
    where = ratelimit.address(request).encode("utf-8", "replace")
    return hmac.new(config.secret, b"guesser." + where, hashlib.sha256).hexdigest()[:32]


def target(next_path: Optional[str]) -> str:
    """Where to go once let in. Never back to this page."""
    path = auth.safe_next(next_path)
    return "/" if urlsplit(path).path == auth.PASSWORD_PATH else path


def standing(outcome: guesses.Outcome) -> str:
    if outcome.wait:
        why = "Too many wrong passwords across the site" if outcome.everyone else "Too many wrong passwords"
        return f"{why}. Try again {ratelimit.in_words(outcome.wait)}."
    return f"{outcome.left} {'guess' if outcome.left == 1 else 'guesses'} left before a wait."


def page(status: int, next_path: str, said: str, headers=None) -> HTMLResponse:
    """`next_path` is the one thing here that a visitor wrote, so it is
    escaped into its attribute; the rest is fixed text."""
    return HTMLResponse(PAGE.format(next=html.escape(next_path, quote=True), said=said),
                        status_code=status, headers={**auth.NO_STORE, **(headers or {})})


@router.get(auth.PASSWORD_PATH)
def ask(request: Request, config: Gate, next_path: Annotated[Optional[str], Query(alias="next")] = None):
    there = target(next_path)
    if auth.has_access(config, request.cookies.get(auth.ACCESS_COOKIE)):
        return RedirectResponse(there, status_code=302, headers=auth.NO_STORE)
    return page(200, there, standing(GUESSES.status(caller(config, request))))


def from_here(config: auth.Config, headers) -> bool:
    """Was this form sent from this site's own page? A browser says which page
    a POST came from. One that says neither is not a browser being steered by
    another site, so it is let through to be counted like any other."""
    if headers.get("sec-fetch-site") not in (None, "same-origin", "none"):
        return False
    origin = headers.get("origin")
    if origin is None:
        return True
    try:
        parts = urlsplit(origin)
    except ValueError:
        # An unclosed bracket, say: no page of this site is spelled that way.
        return False
    return parts.scheme == config.scheme and auth.host(parts.netloc, parts.scheme) == config.public_host


async def body(request: Request) -> Optional[bytes]:
    """The request's body, or None once it is longer than the form can be.
    Counted as it arrives: Content-Length is the sender's claim."""
    read = bytearray()
    async for chunk in request.stream():
        read += chunk
        if len(read) > MAX_BODY:
            return None
    return bytes(read)


@router.post(auth.PASSWORD_PATH)
def enter(request: Request, config: Gate, sent: Annotated[Optional[bytes], Depends(body)]):
    if not from_here(config, request.headers):
        return page(403, "/", "That form was sent from another site. Enter the password here.")
    if sent is None:
        return page(413, "/", "That was too long to be the password.")
    form = parse_qs(sent.decode("utf-8", "replace"), keep_blank_values=True)
    there = target(form.get("next", [""])[0])
    given = form.get("password", [""])[0]
    if not given.strip():
        return page(400, there, "Type the password.")

    outcome = GUESSES.attempt(caller(config, request), auth.password_matches(config, given))
    if outcome.wait:
        return page(429, there, standing(outcome), ratelimit.retry_after(outcome.wait))
    if not outcome.ok:
        return page(401, there, "That is not the password. " + standing(outcome))
    # 303, so the browser follows with a GET and a reload does not post again.
    response = RedirectResponse(there, status_code=303, headers=auth.NO_STORE)
    response.set_cookie(auth.ACCESS_COOKIE, auth.sign_access(config),
                        max_age=config.session_seconds, **auth.cookie_attrs())
    return response
