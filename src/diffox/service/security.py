"""What this site says about its own security: the headers every response carries, and
`/.well-known/security.txt`.

MEASURED BEFORE IT WAS WRITTEN. On 2026-10-27 `curl -sI https://diffox.ai/` answered `server:
uvicorn` and `via: 1.1 Caddy` and no security header at all, and `/.well-known/security.txt`
answered 404.

ONE WRITER, AND IT IS THIS PROCESS. The box's Caddyfile is not in this repository, so a header set
there is a setting nobody here can review — `app.py`'s reason for compressing here and not at the
proxy. And not both: two writers of one header send it twice, and the day the two values differ
a browser applies neither — HTML's own rule for `X-Frame-Options: DENY, SAMEORIGIN` is to allow
the frame.

WHAT IS DELIBERATELY ABSENT: a `Content-Security-Policy`, which the plan leaves for last because it
needs every inline script listed before it can be anything but a breakage (the one surface that sends
its own is the new console's files, whose page carries no inline script at all: `console_files.CSP`); and
any reporting endpoint (`Report-To`, `Reporting-Endpoints`, `NEL`, a CSP `report-uri`), because a
browser posting reports about a visitor's page view is collection, and the line drawn for this
site is page views counted and nothing else.
"""
from __future__ import annotations

from starlette.datastructures import MutableHeaders

#: The value `Permissions-Policy` turns off: the device features no page here uses.
#:
#: WHAT IS NOT IN IT IS THE HALF THAT WAS READ FOR. `clipboard-write` is absent because the blog's
#: copy button calls `navigator.clipboard.writeText` (`blog.py`). `payment` and
#: `publickey-credentials-get` were left out for Paddle's checkout frame (Paddle.js v2 asks for
#: `allow="payment"`, and a card's 3-D Secure may ask for a passkey), read on 2026-10-27; that page
#: left with the checkout (cleanup 8c of the own-key program), and turning the two off is a change
#: of its own, measured in Chromium as the names below were. The sign-in is a top-level redirect to GitHub and back (`login.py`) and needs
#: nothing a policy governs.
#:
#: EACH NAME IS ONE CHROMIUM KNOWS. An unrecognised name is a console warning on every page a
#: browser opens — measured with Playwright on Chromium 156, 2026-10-27, against `battery` and a
#: made-up name as the positive control: `ambient-light-sensor` warned, so it is not here.
PERMISSIONS_POLICY = ", ".join(f"{feature}=()" for feature in (
    "accelerometer", "bluetooth", "camera", "display-capture", "geolocation", "gyroscope", "hid",
    "magnetometer", "microphone", "midi", "serial", "usb", "xr-spatial-tracking"))

#: Every header every response carries, each with the reason it is here.
HEADERS: tuple[tuple[str, str], ...] = (
    # A YEAR OF HTTPS-ONLY, FOR THIS HOST ALONE. No `includeSubDomains`: the other names under
    # this domain are not this process's to promise. No `preload`: it needs `includeSubDomains`,
    # and a preload-list entry takes months to leave. A browser ignores the header over plain
    # HTTP, so a local run is not affected.
    ("Strict-Transport-Security", "max-age=31536000"),
    # A file is read as the type it is served as, never as what a browser guesses from its bytes.
    ("X-Content-Type-Options", "nosniff"),
    # Another site learns that a visitor came from this one and never from which address:
    # `/callback?code=…` and `/console/i/<id>` carry things a path should not hand on. It is what
    # current browsers do unasked; declared so an older one does it too.
    ("Referrer-Policy", "strict-origin-when-cross-origin"),
    # No site may draw these pages inside a frame of its own, which is how a button on the console
    # is pressed by a visitor who thinks they are pressing something else. It governs who frames
    # US, and never what a page of ours frames.
    ("X-Frame-Options", "DENY"),
    ("Permissions-Policy", PERMISSIONS_POLICY),
)


class Headers:
    """Pure ASGI: adds `HEADERS` to the start of every HTTP response.

    NOT `BaseHTTPMiddleware`, for `language._Middleware`'s reason: `/webhook` shares this process
    and has ten seconds. `app.create_app` wraps it OUTSIDE the whole stack its application builds,
    `ServerErrorMiddleware` included, so a 500 carries them too.

    A RESPONSE THAT SET ONE ITSELF KEEPS ITS OWN, and the header is not sent twice: a route with a
    narrower answer than the site's is the route's decision, and two different copies of one header
    are the pair the module's docstring says a browser ignores.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def _send(message):
            if message["type"] == "http.response.start":
                message.setdefault("headers", [])
                headers = MutableHeaders(scope=message)
                for name, value in HEADERS:
                    headers.setdefault(name, value)
            await send(message)

        await self.app(scope, receive, _send)


#: Where RFC 9116 says the file is.
SECURITY_TXT_PATH = "/.well-known/security.txt"
#: Who a finding is sent to: a role address. No person's name,
#: here or anywhere on the site (`seo.blog_posting`'s reason).
CONTACT = "mailto:hello@diffox.ai"
#: The day this file stops vouching for itself.
#:
#: A DATE A PERSON WROTE, NEVER ONE WORKED OUT. RFC 9116 makes `Expires` the author's promise that
#: the file is still read: a value computed per request ("a year from now") would renew that promise
#: every day for a file nobody looked at again — the invented date `seo.declare_lastmod` refuses.
#: So it is a constant, and `test_security_txt_EXPIRES_MORE_THAN_SIXTY_DAYS_FROM_NOW_AND_WITHIN_A_YEAR`
#: goes red sixty days before it: that red, on every pull request from then on, is the reminder to
#: read the contact again and move this forward — under a year ahead, as RFC 9116 §2.5.5 recommends.
EXPIRES = "2027-10-01T00:00:00Z"
#: The languages a report may be written in: the site's default and Turkish.
PREFERRED_LANGUAGES = "en, tr"


def security_txt(public_url: str) -> str:
    """The file, as RFC 9116 lays it out: one field per line, the canonical address built from the
    site's own (`Settings.public_url`, which carries no trailing slash)."""
    return "\n".join([
        f"Contact: {CONTACT}",
        f"Expires: {EXPIRES}",
        f"Preferred-Languages: {PREFERRED_LANGUAGES}",
        f"Canonical: {public_url}{SECURITY_TXT_PATH}",
    ]) + "\n"
