"""The gate: who may open the site at all, and who is signed in.

Two separate questions, with a cookie each.

The site is closed by a shared password (SITE_PASSWORD), asked for on a page
of its own (app/routers/password.py). A right answer sets the access cookie,
and that cookie alone opens the site.

"Sign in with Google" (app/routers/auth.py) only says who a reader is, so
that their own places can be kept. It never gets anyone past the password,
and signing out of it keeps the site open to them. Anyone who is in may sign
in with any verified address. Signing in writes nothing to the database: a
person gets a row there only when they save a place of their own
(app/mine.py).

ALLOWED_EMAILS=* instead of a password makes the site public, with the same
optional sign-in. It is asked for outright because it is the opposite of a
closed site: a password that happened to be empty must never mean this.

Everything is configured from the environment, and read once at import so a
bad configuration is a crashed deploy rather than an open site:

    GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET   the OAuth client
    SITE_PASSWORD     closes the site; at least 8 characters
    ALLOWED_EMAILS    * alone, for a public site; unset with a password
    SESSION_SECRET    signs both cookies; at least 32 characters
    PUBLIC_URL        the site's public origin, https://example.up.railway.app
    SESSION_DAYS      how long either cookie lasts; optional, 7 by default

With none of these set (SESSION_DAYS aside) the gate is off and the site is
public, which is what local work and the tests want. With some of them set it
does not start: a half-configured gate must never fall open.
"""

import base64
import hashlib
import hmac
import json
import os
import time
import unicodedata
from dataclasses import dataclass
from typing import Mapping, Optional
from urllib.parse import quote, urlsplit

from starlette.datastructures import MutableHeaders
from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse, RedirectResponse

from .routers import admin

REQUIRED = ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "SESSION_SECRET", "PUBLIC_URL")
# Exactly one of the two says which kind of site it is.
MODES = ("SITE_PASSWORD", "ALLOWED_EMAILS")
MIN_SECRET = 32
MIN_PASSWORD = 8
MAX_PASSWORD = 200
# ALLOWED_EMAILS spelled this way means a public site with optional sign-in.
OPEN_TO_ALL = "*"

# The __Host- prefix makes a browser refuse the cookie unless it is Secure,
# has Path=/ and names no Domain, so a sibling subdomain of the host (every
# Railway site shares one) cannot plant a session or a sign-in state here.
SESSION_COOKIE = "__Host-nyceats_session"
PICTURE_MAX = 1024      # characters of a picture's address; Google's are about 100
# That the password was given. Apart from the session, so that signing in or
# out of Google neither opens the site nor closes it.
ACCESS_COOKIE = "__Host-nyceats_access"
# One cookie per sign-in under way, named for its state (state_cookie), so
# two tabs signing in at once do not overwrite each other.
STATE_COOKIE = "__Host-nyceats_signin_"

PASSWORD_PATH = "/password"
# Railway's health check (railway.web.json) carries no cookie and does not
# call the public hostname, so it is open on any host.
HEALTH_PATH = "/healthz"
# The password page is how a visitor gets in, so it is open. This exact path
# and these files and nothing else: the static mount at / resolves dot
# segments, so opening everything under a prefix would open
# /prefix/../index.html, which is the page. A trailing slash is not one of
# them; it is gated like any other path. The sign-in routes are not here:
# signing in is for people who are already in. Google's redirect back to
# /auth/callback is a top-level GET, which a SameSite=Lax cookie goes with.
#
# The terms, privacy and contact pages are open too, with the stylesheet and
# font that only they and the password page use: Google asks for terms and
# privacy links anyone can open, and someone who wants a comment of theirs removed may not
# have the password.
OPEN_PATHS = frozenset({PASSWORD_PATH,
                        "/terms.html", "/privacy.html", "/contact.html", "/pages.css", "/pages.woff2"})

NO_STORE = {"Cache-Control": "no-store"}


class ConfigError(RuntimeError):
    """The gate's variables are set in a way that cannot be honoured."""


@dataclass(frozen=True)
class Config:
    client_id: str
    client_secret: str
    # None on a public site (ALLOWED_EMAILS=*): nobody is turned away.
    password: Optional[str]
    secret: bytes
    public_url: str
    session_seconds: int

    @property
    def open(self) -> bool:
        return self.password is None

    @property
    def redirect_uri(self) -> str:
        return self.public_url + "/auth/callback"

    @property
    def scheme(self) -> str:
        return self.public_url.split("://", 1)[0]

    @property
    def public_host(self) -> str:
        """PUBLIC_URL's host as a Host header spells it, default port dropped."""
        return host(self.public_url.split("://", 1)[1], self.scheme)


def _typed(password: str) -> str:
    """A password as it is compared: without the spaces a paste picks up, and
    with accented letters in one spelling, whichever keyboard typed them."""
    return unicodedata.normalize("NFC", password.strip())


def load(env: Mapping[str, str]) -> Optional[Config]:
    """The gate's configuration, None when it is off, or a ConfigError.

    A blank value counts as unset, so a variable left empty on the service
    cannot stand in for a real one. Off is only ever "none of them": one
    variable present says the owner meant the gate to be on, and starting
    without the rest would open the site to everyone instead.
    """
    values = {name: (env.get(name) or "").strip() for name in REQUIRED + MODES}
    days_raw = (env.get("SESSION_DAYS") or "").strip()
    either = " or ".join(MODES)
    if not any(values.values()):
        if days_raw:
            raise ConfigError("SESSION_DAYS is set but the sign-in gate is not configured; "
                              "set " + ", ".join(REQUIRED) + " and " + either + ", or remove it")
        return None

    password, listed = _typed(values["SITE_PASSWORD"]), values["ALLOWED_EMAILS"]
    # Anything but exactly "*": a list of addresses no longer closes the site,
    # and reading one as "everyone", or ignoring it, would open a site its
    # owner believes is closed to those people.
    if listed and listed != OPEN_TO_ALL:
        raise ConfigError("ALLOWED_EMAILS no longer takes a list of addresses. Remove it and set "
                          "SITE_PASSWORD to close the site, or set it to * for a public site")
    if password and listed:
        raise ConfigError("SITE_PASSWORD closes the site and ALLOWED_EMAILS=* opens it; "
                          "remove one of them")
    missing = [name for name in REQUIRED if not values[name]]
    if not password and not listed:
        missing.append(either)
    if missing:
        raise ConfigError(
            "the sign-in gate is half configured: " + ", ".join(missing) + " is not set. "
            "Set all of " + ", ".join(REQUIRED) + " and one of " + either + ", "
            "or none of them to leave the site public.")

    if len(values["SESSION_SECRET"]) < MIN_SECRET:
        raise ConfigError(f"SESSION_SECRET must be at least {MIN_SECRET} characters; "
                          "`python -c 'import secrets; print(secrets.token_urlsafe(48))'` makes one")
    if password and not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise ConfigError(f"SITE_PASSWORD must be {MIN_PASSWORD} to {MAX_PASSWORD} characters")

    public_url = values["PUBLIC_URL"].rstrip("/")
    try:
        parts = urlsplit(public_url)
        local = parts.hostname in ("localhost", "127.0.0.1")
        well_formed = bool(parts.hostname) and (parts.port is None or parts.port > 0) and not parts.username
    except ValueError:
        # urlsplit refuses some spellings outright (an unclosed bracket, a
        # port that is not a number); that is a bad PUBLIC_URL like any other.
        parts, local, well_formed = None, False, False
    if (not well_formed or parts.scheme not in ("https", "http") or parts.path or parts.query
            or parts.fragment or (parts.scheme == "http" and not local)):
        # The cookies are Secure, so a plain-http origin could never keep one
        # (browsers make an exception for localhost).
        raise ConfigError("PUBLIC_URL must be the site's https origin with no path, "
                          "like https://example.up.railway.app")

    days = 7.0
    if days_raw:
        try:
            days = float(days_raw)
        except ValueError:
            days = 0.0
        if not 0 < days <= 365:
            raise ConfigError("SESSION_DAYS must be a number of days between 0 and 365")

    return Config(client_id=values["GOOGLE_CLIENT_ID"], client_secret=values["GOOGLE_CLIENT_SECRET"],
                  password=password or None, secret=values["SESSION_SECRET"].encode("utf-8"),
                  public_url=public_url, session_seconds=max(1, int(days * 86400)))


# Read at import, so a half-configured gate stops `uvicorn app.main:app`
# before it serves a single request. Tests swap this for a Config of their
# own, which is why everything below reads it at call time.
CONFIG: Optional[Config] = load(os.environ)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _signature(config: Config, payload: str) -> str:
    # The label keeps this signature from ever being valid for some other
    # value signed with the same secret later.
    return _b64(hmac.new(config.secret, b"session." + payload.encode("ascii"), hashlib.sha256).digest())


def google_picture(url) -> Optional[str]:
    """The address of a Google account's picture, or None for anything else.

    The page puts it in an <img>, so it is only ever taken from the host
    Google keeps these on. A very long one is dropped, because it travels in
    a cookie on every request and a browser refuses a cookie over 4 KB, which
    would lose the sign-in for the sake of the picture.
    """
    if not isinstance(url, str) or len(url) > PICTURE_MAX:
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
    except ValueError:
        return None
    return url if parts.scheme == "https" and host.endswith(".googleusercontent.com") else None


def sign_session(config: Config, email: str, now: Optional[float] = None,
                 picture: Optional[str] = None) -> str:
    """The session cookie's value: who signed in and until when, and an HMAC
    over both. It is readable by its holder, which is fine: it says nothing
    they do not know. What they cannot do is change it.

    The picture's address rides along here because signing in writes nothing
    to the database, so there is nowhere else to keep it."""
    expires = int((time.time() if now is None else now) + config.session_seconds)
    data = {"email": email.lower(), "exp": expires}
    if picture:
        data["picture"] = picture
    payload = _b64(json.dumps(data, separators=(",", ":")).encode("utf-8"))
    return payload + "." + _signature(config, payload)


def _session(config: Config, value: Optional[str], now: Optional[float] = None) -> Optional[dict]:
    """What a session cookie says, or None.

    None for anything that is not exactly a value sign_session made with
    this secret and that has not run out.
    """
    if not value or value.count(".") != 1:
        return None
    payload, signature = value.split(".")
    try:
        good = hmac.compare_digest(signature.encode("utf-8"),
                                   _signature(config, payload).encode("utf-8"))
    except (UnicodeEncodeError, ValueError):
        return None
    if not good:
        return None
    try:
        data = json.loads(_unb64(payload))
        email, expires = data["email"], data["exp"]
    except (ValueError, KeyError, TypeError):
        return None
    if not isinstance(email, str) or isinstance(expires, bool) or not isinstance(expires, (int, float)):
        return None
    if expires <= (time.time() if now is None else now):
        return None
    return data


def read_session(config: Config, value: Optional[str], now: Optional[float] = None) -> Optional[str]:
    """The email a session cookie vouches for, or None."""
    data = _session(config, value, now)
    return data["email"] if data else None


def signed_in(cookies: Mapping[str, str]) -> Optional[str]:
    """The address this request is signed in as, or None.

    For the routes that keep something for a person (app/routers/me.py). It
    says who, and nothing about whether they may open the site, which is the
    gate's question. With no sign-in configured nobody is ever signed in.
    """
    config = CONFIG
    if config is None:
        return None
    return read_session(config, cookies.get(SESSION_COOKIE))


def picture(cookies: Mapping[str, str]) -> Optional[str]:
    """The address of the signed-in person's Google picture, or None: nobody
    is signed in, or they did so before the site asked Google for it."""
    config = CONFIG
    data = _session(config, cookies.get(SESSION_COOKIE)) if config else None
    return google_picture(data.get("picture")) if data else None


def password_matches(config: Config, given: str) -> bool:
    """Is this the site password? Compared as digests, so the time taken says
    nothing about how much of it, or how long it, was right."""
    if config.password is None:
        return False
    a, b = (hashlib.sha256(_typed(p).encode("utf-8", "surrogatepass")).digest()
            for p in (given, config.password))
    return hmac.compare_digest(a, b)


def _access_signature(config: Config, payload: str) -> str:
    # The key is made from the password as well as the secret, so changing
    # either one turns every cookie already handed out into nothing. Without
    # the secret the cookie cannot be used to test guesses at the password.
    key = hmac.new(config.secret, b"access-key." + config.password.encode("utf-8", "surrogatepass"),
                   hashlib.sha256).digest()
    return _b64(hmac.new(key, b"access." + payload.encode("ascii"), hashlib.sha256).digest())


def sign_access(config: Config, now: Optional[float] = None) -> str:
    """The access cookie's value: until when, and an HMAC over that."""
    payload = str(int((time.time() if now is None else now) + config.session_seconds))
    return payload + "." + _access_signature(config, payload)


def has_access(config: Config, value: Optional[str], now: Optional[float] = None) -> bool:
    """Is this an access cookie made with today's password and secret, and
    not yet run out?"""
    if config.password is None or not value or value.count(".") != 1:
        return False
    payload, signature = value.split(".")
    if not (payload.isascii() and payload.isdigit() and len(payload) < 20 and signature.isascii()):
        return False
    if not hmac.compare_digest(signature, _access_signature(config, payload)):
        return False
    return int(payload) > (time.time() if now is None else now)


def safe_next(target: Optional[str]) -> str:
    """Where to land after signing in: a path on this site, or `/`.

    `next` arrives in a link anyone can write, so anything that a browser
    could read as another site is dropped: `//host` and `/\\host` are both
    "that host, this scheme", and browsers delete tabs and newlines from a
    URL before reading it, which turns `/<tab>/host` into the first of
    those.
    """
    if not target or len(target) > 2000:
        return "/"
    if not target.startswith("/") or target.startswith("//") or "\\" in target:
        return "/"
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in target):
        return "/"
    try:
        parts = urlsplit(target)
    except ValueError:
        return "/"
    if parts.scheme or parts.netloc:
        return "/"
    return target


def host(netloc: str, scheme: str) -> str:
    netloc = netloc.strip().lower()
    default = ":443" if scheme == "https" else ":80"
    return netloc[:-len(default)] if netloc.endswith(default) else netloc


def on_public_host(config: Config, headers) -> bool:
    """Did this request come in under PUBLIC_URL's hostname?

    A sign-in can only finish there: Google returns to PUBLIC_URL, and the
    cookies set on any other hostname of the site are not sent to it. This
    is a convenience and not a defence, so a proxy's X-Forwarded-Host is
    believed as readily as Host. A client that forges either only spares
    itself the redirect to the right host, and if a proxy ever rewrote Host
    the forwarded one is what keeps that redirect from looping forever.
    """
    seen = [headers.get("host"), (headers.get("x-forwarded-host") or "").split(",")[0]]
    return any(host(h, config.scheme) == config.public_host for h in seen if h)


def state_cookie(state: str) -> str:
    """The name of the cookie that holds one sign-in attempt. A digest, so
    whatever arrives as `state` in a callback makes a legal cookie name."""
    return STATE_COOKIE + hashlib.sha256(state.encode("utf-8")).hexdigest()[:16]


def cookie_attrs() -> dict:
    """What the cookies share. Lax, not Strict: the browser has to send the
    cookie on the redirect back from Google and on a link followed from
    elsewhere, and neither is sent under Strict."""
    return {"path": "/", "httponly": True, "secure": True, "samesite": "lax"}


def _is_api(path: str) -> bool:
    return path == "/api" or path.startswith("/api/") or path == "/openapi.json"


def _private(value: Optional[str]) -> str:
    """A Cache-Control that keeps a gated answer out of shared caches.

    Three routes say `public, max-age=...` so browsers reuse the answer. A
    cache between the visitor and the app that honoured `public` would hand
    the same answer to someone who never signed in.
    """
    parts = [p.strip() for p in (value or "").split(",") if p.strip()]
    lowered = [p.lower() for p in parts]
    if "no-store" in lowered or "private" in lowered:
        return ", ".join(parts)
    return ", ".join(["private"] + [p for p in parts if p.lower() != "public"])


class SignInGate:
    """Stands in front of every route and lets through only a browser that
    has given the site password, or the admin token.

    This is the one piece of the app that is not a sync `def` (app/main.py).
    A middleware runs on the event loop whatever it is written as, and
    BaseHTTPMiddleware would add a task and a stream per request for nothing.
    It is safe here because the check is arithmetic on a cookie: no database,
    no network, nothing that blocks. Keep it that way; anything slower
    belongs in a route.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        config = CONFIG
        # A public site (ALLOWED_EMAILS=*) turns nobody away: signing in there
        # is something a route asks for, not the gate.
        if config is None or config.open or scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        # The path the router will match, which the server has already
        # percent-decoded: /auth/%2e%2e/x arrives here as /auth/../x. It is
        # compared whole, never by prefix, so no spelling of another path
        # can pass for an open one.
        path = scope["path"]
        if path == HEALTH_PATH:
            await self.app(scope, receive, send)
            return

        conn = HTTPConnection(scope)
        # Scripts that hold the admin token (the alias queue, the image
        # refresh) have no browser to sign in with, and may call any
        # hostname the service answers on. The routes they call still check
        # the token themselves (app/routers/admin.py).
        if admin.token_matches(conn.headers.get("x-admin-token")):
            await self.app(scope, receive, _send_private(send))
            return

        target = self._target(scope)
        if not on_public_host(config, conn.headers):
            # Only ever to PUBLIC_URL, never to anything the request named.
            await self._refuse(scope, receive, send, config.public_url + PASSWORD_PATH,
                               config.public_url + target)
            return

        if path in OPEN_PATHS:
            await self.app(scope, receive, send)
            return

        if has_access(config, conn.cookies.get(ACCESS_COOKIE)):
            await self.app(scope, receive, _send_private(send))
            return

        await self._refuse(scope, receive, send, PASSWORD_PATH,
                           PASSWORD_PATH + "?next=" + quote(safe_next(target), safe=""))

    @staticmethod
    def _target(scope) -> str:
        """The path and query as the client spelled them."""
        raw = scope.get("raw_path")
        target = raw.decode("latin-1") if raw else quote(scope["path"])
        if not target.startswith("/"):
            # Not a path (`OPTIONS *`, say). It is appended to PUBLIC_URL for
            # a visitor on the wrong host, and `https://site` + `@other.host`
            # would be a link to the other host.
            target = "/"
        if scope.get("query_string"):
            target += "?" + scope["query_string"].decode("latin-1")
        return target

    @staticmethod
    async def _refuse(scope, receive, send, login: str, location: str):
        """Turn a request away: JSON for the API, a redirect for a page.

        Which one is only a matter of what the caller can use, so an odd
        spelling that lands on the wrong side of it gets the other refusal,
        not a way in.
        """
        if scope["type"] == "websocket":
            # There are no websocket routes; this only makes sure adding one
            # later does not open a way around the gate.
            await send({"type": "websocket.close", "code": 1008})
            return

        if _is_api(scope["path"]):
            # JSON, not a redirect: fetch() would follow a 302 and hand the
            # page some HTML where it expected an answer.
            response = JSONResponse({"error": "sign in", "login": login},
                                    status_code=401, headers=NO_STORE)
        else:
            response = RedirectResponse(location, status_code=302, headers=NO_STORE)
        await response(scope, receive, send)


def _send_private(send):
    async def wrapped(message):
        if message["type"] == "http.response.start":
            headers = MutableHeaders(scope=message)
            headers["cache-control"] = _private(headers.get("cache-control"))
        await send(message)
    return wrapped
