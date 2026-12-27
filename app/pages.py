"""The built React app's files, served from memory and already compressed.

The files change only with a deploy, so everything about sending one is worked
out once: the build leaves a brotli and a gzip copy beside each file worth
packing (frontend/vite.config.ts), at a level far too slow to run on a request
and a fifth smaller than what a request could afford. Starlette's StaticFiles
sent them plain, for the gzip middleware to pack again for every visitor, and
said nothing about keeping them, so a returning reader asked after each one.

How long a browser keeps each:

  * assets/ for good. Vite puts a hash of the content in the name, so a file
    that changes is another file.
  * The page itself for a day, so that a returning reader sees it without
    waiting for a trip to the server: a fifth of a second, or a whole one on
    a phone's connection. It is the same for everyone and holds nothing about
    who reads it; behind the password the gate marks it private. Each opening
    asks after it once it is up (frontend/index.html), so a deploy is seen on
    the opening after next at the latest. Until then the old page
    runs on the old files, which came with it and are kept for good, and one
    that finds a file gone loads itself afresh. Browsers honour
    stale-while-revalidate for a page's parts but not for the page (tried in
    Chrome), or it would say this by itself.
  * The rest (the icon, the terms) for an hour.
"""

import gzip
import hashlib
import mimetypes
import os
import time

from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.responses import Response

from .wire import MIN_SIZE, accepts, matches

FOREVER = "public, max-age=31536000, immutable"
PAGE = "max-age=86400"
BRIEFLY = "public, max-age=3600"
# The packed copies the build leaves beside a file, best first.
PACKED = {"br": ".br", "gzip": ".gz"}
# Windows takes a few types from its registry, which can say anything.
TYPES = {".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css", ".html": "text/html",
         ".svg": "image/svg+xml", ".woff2": "font/woff2", ".json": "application/json", ".txt": "text/plain"}
# Already compressed, so packing them again gains nothing.
DENSE = ("font/", "image/png", "image/jpeg", "image/webp", "image/avif", "video/")


def _type(path):
    return (TYPES.get(os.path.splitext(path)[1].lower())
            or mimetypes.guess_type(path)[0] or "application/octet-stream")


class _File:
    """One file: its headers, and its bytes in each form it is sent in. The
    plain bytes of a file that has a packed form are left on the disk, since
    every browser asks for the packed one."""

    def __init__(self, path, url):
        self.path = path
        self.type = _type(path)
        with open(path, "rb") as f:
            plain = f.read()
        # Weak, because the packed and the plain file share it.
        self.etag = f'W/"{hashlib.blake2b(plain, digest_size=16).hexdigest()}"'
        self.packed = {}
        for coding, suffix in PACKED.items():
            if os.path.isfile(path + suffix):
                with open(path + suffix, "rb") as f:
                    self.packed[coding] = f.read()
        if not self.packed and len(plain) >= MIN_SIZE and not self.type.startswith(DENSE):
            # A build made without them (an older one, a test's).
            self.packed["gzip"] = gzip.compress(plain, compresslevel=9, mtime=0)
        self.plain = None if self.packed else plain
        self.keep = FOREVER if url.startswith("/assets/") else PAGE if url == "/index.html" else BRIEFLY

    def read(self):
        if self.plain is not None:
            return self.plain
        with open(self.path, "rb") as f:
            return f.read()


class Pages:
    """An ASGI app over a directory, as StaticFiles(html=True) is: a
    directory's address is its index.html, and anything not there is a 404.

    The files are listed once, at the boot, and a request is looked up among
    them by its whole path. No path a client writes ever reaches the disk, so
    none can climb out of the directory or spell its way round the sign-in
    gate (app/auth.py OPEN_PATHS)."""

    def __init__(self, directory):
        self._files = {}
        for folder, _, names in os.walk(directory):
            for name in names:
                path = os.path.join(folder, name)
                if any(name.endswith(s) and os.path.isfile(path[:-len(s)]) for s in PACKED.values()):
                    continue        # a copy of the file beside it
                url = "/" + os.path.relpath(path, directory).replace(os.sep, "/")
                self._files[url] = _File(path, url)

    def find(self, path):
        return self._files.get(path + "index.html" if path.endswith("/") else path)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            raise RuntimeError("the page's files are only served over http")
        # Under a mount the path is still the whole one, less any root_path.
        path = scope["path"].removeprefix(scope.get("root_path", "")) or "/"
        if scope["method"] not in ("GET", "HEAD"):
            raise HTTPException(status_code=405)
        found = self.find(path)
        if found is None:
            raise HTTPException(status_code=404)
        await self._answer(found, Headers(scope=scope), scope["method"])(scope, receive, send)

    @staticmethod
    def _answer(found, asked, method):
        headers = {"ETag": found.etag, "Cache-Control": found.keep}
        if found.keep == PAGE:
            # What time it is here, for a device whose clock is off
            # (frontend/src/lib/keep.ts). A page cannot read its own Date.
            headers["Server-Timing"] = f"clock;dur={int(time.time())}"
        if found.packed:
            headers["Vary"] = "Accept-Encoding"
        if matches(asked.get("if-none-match"), found.etag):
            return Response(status_code=304, headers=headers)
        want = asked.get("accept-encoding")
        coding = next((c for c in PACKED if c in found.packed and accepts(want, c)), None)
        if coding:
            headers["Content-Encoding"] = coding
        body = found.packed[coding] if coding else found.read()
        headers["Content-Length"] = str(len(body))
        return Response(b"" if method == "HEAD" else body, headers=headers, media_type=found.type)
