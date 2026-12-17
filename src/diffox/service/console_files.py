"""The console's files, served at `/console` (the new console, 2026-12-09; the console, 2026-12-10).

The new console is a browser application kept in another repository. Its build reaches this package as ONE archive,
`console_app.zip`, which the deploy fetches before it builds the wheel (the commit
the console pin names). This module serves that archive and decides nothing else: the console reads its data
from `/api/v1` with a sign-in of its own, so these files are the same for everybody and hold nobody's data.

IT WAS ON TRIAL AT `/console-next`, BESIDE THE CONSOLE THIS SERVER DREW ITSELF, AND TOOK THAT ONE'S ADDRESS. Its build
is made for the address it is served at, so the two moved together (the console pin); the old console's addresses
are answered by `console_moved`, each with the screen that took its place.

A WHEEL WITHOUT THE ARCHIVE SERVES NO BUILD AT ALL. A checkout, CI's wheel and a release that pins no console have
none, and `/console` is then an address like any unknown one: the site's 404. The console this server drew itself
used to stand in, and that way back went with it (2026-12-11): a rollback is a release tag, whose wheel carries its
own console. An archive that is there and unreadable is said on stderr when the application is built (`packaged`).

THE ARCHIVE IS READ ONCE, WHEN THE APPLICATION IS BUILT, AND SERVED FROM MEMORY. The deploy reinstalls the package
in place while the old process still answers: a process that read the page from disk per request would hand out the
NEW page naming the new build's files while holding the old ones. One snapshot is one build, until the restart.

WHAT A PATH ANSWERS, the whole rule:
- a file of the build is that file. Under `assets/` the name carries its content's hash, so it is kept for a year;
  everything else is revalidated on every use (`no-cache`), the page first of all, because the page is what names
  the hashed files;
- a path that names no file and looks like a file (under `assets/`, or a last segment with a dot) is a plain 404,
  never the page: a browser that asked for a script must not be handed HTML with a 200;
- any other path is the page. The console routes in the browser (`/console/a/21/home`), and its routes carry no
  dot in their last segment.

A NAME IS LOOKED UP, NEVER OPENED: the archive's names are a dictionary's keys, read by `read` under the same rule the
fetch wrote them with, so no request can name anything outside the build.

THE PAGE RUNS UNDER A CONTENT SECURITY POLICY (`CSP`), the first one this server sends: scripts, styles and fonts from
this origin's files alone, requests to this origin alone. The build carries no script written into its page (the
console's own CI refuses one), which is what lets `script-src 'self'` stand without a hash or a nonce.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import sys
import zipfile
from importlib import resources
from typing import NamedTuple, Optional

from fastapi import FastAPI
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

#: Where the console is served. Its build is made for this address.
PREFIX = "/console"
#: Why a sign-in ended without one, as the console's door words it (its `reason`, which it reads from a list of its own):
#: the person declined at GitHub, GitHub did not complete, or the link is no longer good.
SIGN_IN_REASONS = ("declined", "unavailable", "not_started")


def sign_in_door(reason: str) -> str:
    """The console's door, saying why the sign-in ended: where a sign-in this server cannot finish sends the person,
    from its own sign-in (`login`'s `/callback`) and from the API's (`api_auth`'s callback) alike."""
    if reason not in SIGN_IN_REASONS:
        raise ValueError(f"no such reason for the door: {reason!r}")
    return f"{PREFIX}/sign-in?reason={reason}"


#: The door for a return this server cannot answer at all.
SIGN_IN_NOT_STARTED = sign_in_door("not_started")
#: The archive's name in this package (`pyproject.toml`'s `package-data`, and the fetch script's output).
ARCHIVE = "console_app.zip"
PAGE, BUILD = "index.html", "build.json"
#: The folder whose files carry their content's hash in their names.
HASHED = "assets/"

#: The policy every answer under the prefix carries. `connect-src 'self'` is the API on this origin; a console that
#: talks to another server's API is another policy, written the day one does.
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
       "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
#: A year, for a file whose name changes when its content does.
FOREVER = "public, max-age=31536000, immutable"
#: Kept, and asked about on every use: the page, and the build's other files with a fixed name.
REVALIDATE = "no-cache"

_TYPES = {
    "html": "text/html; charset=utf-8", "js": "text/javascript; charset=utf-8", "css": "text/css; charset=utf-8",
    "json": "application/json", "woff2": "font/woff2", "svg": "image/svg+xml", "png": "image/png",
    "webp": "image/webp", "ico": "image/x-icon", "txt": "text/plain; charset=utf-8", "map": "application/json",
}
#: A file of the build as a request names it: the fetch script's own rule, the one the archive was written by.
_NAME = re.compile(r"[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*")


class Build(NamedTuple):
    """One build of the console, in memory: its files by name, the commit of the console's source it was built from
    (`build.json`), and the archive's sha256, which is what the deploy's log printed for it."""
    files: dict
    source: Optional[str]
    digest: str


def read(archive: bytes) -> Build:
    """The build an archive holds. An archive that is no build raises `ValueError`: no page, or a name that is not a
    plain path under the build."""
    with zipfile.ZipFile(io.BytesIO(archive)) as packed:
        files = {entry.filename: packed.read(entry) for entry in packed.infolist() if not entry.is_dir()}
    odd = sorted(name for name in files if _NAME.fullmatch(name) is None or ".." in name.split("/"))
    if odd or PAGE not in files:
        raise ValueError(f"not a console build: {'names ' + repr(odd) if odd else 'no ' + PAGE}")
    try:
        source = json.loads(files[BUILD])["source"] if BUILD in files else None
    except (ValueError, KeyError, TypeError):
        source = None
    return Build(files, source if isinstance(source, str) else None, hashlib.sha256(archive).hexdigest())


def _archive_file():
    """Where the archive is in this installation: beside this module, in the package."""
    return resources.files("diffox.service").joinpath(ARCHIVE)


def packaged() -> Optional[Build]:
    """The build this installation carries, or `None` where it carries none. AN ARCHIVE THAT IS THERE AND IS NO BUILD IS
    SAID, on the service's own error stream, and is then no console: a damaged file must not stop reviews.

    IT DOES NOT PASS FOR A RELEASE THAT PINNED NOTHING, and the one who hears is the deploy: its last step asks the
    box for the pinned build's page and `build.json` and compares them with the archive it built, so a console
    that is carried and not served turns the deploy red while the reviews go on, rather than the server refusing
    to start."""
    found = _archive_file()
    if not found.is_file():
        return None
    try:
        return read(found.read_bytes())
    # ANY FAILURE TO READ IT, AND NOT A LIST OF KINDS. This is the one place where a file this process did not write
    # decides whether the service starts, and the list that stood here was three kinds long: a damaged compressed
    # stream raises `zlib.error`, which is none of them, so the application would have failed to build and taken
    # the webhook and the API down with a console that is on trial. Whatever goes wrong
    # in here is the same fact, an archive that is no build, and has the same answer.
    except Exception as broken:  # noqa: BLE001 - see above: the kinds are not the point
        print(f"console_files: {ARCHIVE} is present and unreadable, the new console is not served: "
              f"{type(broken).__name__}: {broken}", file=sys.stderr)
        return None


def _looks_like_a_file(name: str) -> bool:
    """Whether a path that names no file of the build was asking for one: the assets folder itself or anything under
    it, or a last segment with a dot."""
    return (name + "/").startswith(HASHED) or "." in name.rsplit("/", 1)[-1]


def answer(build: Build, path: str, if_none_match: Optional[str] = None) -> Response:
    """What a path under the prefix answers (the module's rule). `path` is what follows the prefix."""
    name = path.strip("/")
    headers = {"Content-Security-Policy": CSP, "X-Robots-Tag": "noindex"}
    if name not in build.files:
        if _looks_like_a_file(name):
            return Response(status_code=404, headers={**headers, "Cache-Control": "no-store"})
        name = PAGE
    body = build.files[name]
    etag = '"' + hashlib.sha256(body).hexdigest()[:32] + '"'
    headers.update({"ETag": etag, "Cache-Control": FOREVER if name.startswith(HASHED) else REVALIDATE})
    if if_none_match is not None and etag in (value.strip() for value in if_none_match.split(",")):
        return Response(status_code=304, headers=headers)
    kind = _TYPES.get(name.rsplit(".", 1)[-1].lower(), "application/octet-stream")
    return Response(body, media_type=kind, headers=headers)


def mount_console_files(app: FastAPI, build: Optional[Build]) -> bool:
    """Serve `build` under `PREFIX`, GET and HEAD alone; nothing at all for `None`. Whether it was mounted."""
    if build is None:
        return False

    def _serve(request: Request) -> Response:
        return answer(build, request.path_params.get("path", ""), request.headers.get("if-none-match"))

    files = Starlette(routes=[Route("/{path:path}", _serve, methods=["GET", "HEAD"])])
    # THE PREFIX ITSELF IS THE PAGE, NOT A REDIRECT TO ITS SLASH: a mount answers its bare path with a redirect to an
    # absolute address built from what this process sees of the request, which behind the box's proxy is not the
    # address the person typed.
    app.add_route(PREFIX, _serve, methods=["GET", "HEAD"], include_in_schema=False)
    app.mount(PREFIX, files)
    return True
