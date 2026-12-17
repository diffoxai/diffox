"""One ceiling on every request body but the webhook's.

`/webhook` streams its body against `MAX_BODY_BYTES`; every other route read the whole
body into memory BEFORE anything looked at who sent it — `/paddle/webhook` before the
signature, the console's POSTs before the session, the panel's before the password. A
1 GB POST from anybody held 1 GB on a 3.8 GB box that also runs Postgres (dev @ adf67234,
by reading the five call sites; uvicorn imposes no ceiling of its own).

A DECLARED LENGTH IS A FAST PATH AND NEVER THE GATE (`webhook.py` says why: chunked
carries none). The gate is the counter over the stream, raised INSIDE `receive` so the
handler's own `await request.body()` is what stops; the request ends 413 as long as no
response has started, and every handler here reads its body before it answers.

THAT LAST CLAUSE IS AN INVARIANT THIS MODULE CANNOT ENFORCE, ONLY LEAN ON: every route
mounted today takes `request: Request` and reads its own body, so FastAPI never builds a
`body_field` for it and never touches the body on the route's behalf. A route that
instead declared a body FastAPI parses FOR you — a Pydantic model, `Form(...)`,
`File(...)`, or a raw `bytes`/`str` parameter — would change that: FastAPI's own
`get_request_handler` (`fastapi/routing.py`) wraps that read in
`except Exception: raise HTTPException(400, "There was an error parsing the body")`, and
`TooLarge` is a plain `Exception`. A chunked oversized body against such a route would be
caught THERE, inside the router, and turned into a generic 400 before it ever reaches
this middleware's own `except TooLarge` below — the declared-length fast path is
unaffected (it runs before `self.app` is ever called), but the streaming counter's 413
would silently become "There was an error parsing the body" instead. Nothing in this
file can see what a future route declares; `test_a_body_has_a_ceiling.py`'s
`test_no_route_lets_fastapi_parse_the_body_for_it` is what watches the real application
for the day this stops being true.
"""
from __future__ import annotations

from typing import Iterable

#: One MiB. A settings form is a few hundred bytes, and a question or a key a few KB at most.
DEFAULT_LIMIT = 1 << 20
_BODY = b"body too large\n"


class TooLarge(Exception):
    """The stream crossed the ceiling."""


class BodyCeiling:
    def __init__(self, app, *, limit: int = DEFAULT_LIMIT,
                 exempt: Iterable[str] = ("/webhook",)) -> None:
        self.app, self.limit, self.exempt = app, int(limit), frozenset(exempt)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("path") in self.exempt:
            await self.app(scope, receive, send)
            return
        declared = dict(scope.get("headers") or ()).get(b"content-length")
        if declared is not None and declared.isdigit() and int(declared) > self.limit:
            await _refuse(send)
            return
        seen = 0
        started = False

        async def counted():
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > self.limit:
                    raise TooLarge()
            return message

        async def watched(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counted, watched)
        except TooLarge:
            if started:
                raise
            await _refuse(send)


async def _refuse(send) -> None:
    await send({"type": "http.response.start", "status": 413,
                "headers": [(b"content-type", b"text/plain; charset=utf-8"),
                            (b"content-length", str(len(_BODY)).encode())]})
    await send({"type": "http.response.body", "body": _BODY})
