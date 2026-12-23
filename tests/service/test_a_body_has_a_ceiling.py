"""Every route but `/webhook` reads its body before it looks at who sent it; a ceiling
is what keeps that from being a memory DoS (dev @ adf67234: Paddle's webhook, since
removed, and the console and panel POSTs, no cap, uvicorn imposes none)."""
from __future__ import annotations

import asyncio

import pytest

pytest.importorskip("fastapi", reason="the `service` extra is not installed")
from fastapi import Body, FastAPI, Request  # noqa: E402
from fastapi.routing import APIRoute  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from diffox.service.app import create_app, every_route  # noqa: E402
from diffox.service.ceiling import DEFAULT_LIMIT, BodyCeiling  # noqa: E402
from diffox.service.settings import Settings  # noqa: E402
from tests.service import operator_door


def _app(limit=64):
    app = FastAPI()

    @app.post("/echo")
    async def _echo(request: Request):
        return {"n": len(await request.body())}

    @app.post("/webhook")
    async def _hook(request: Request):
        return {"n": len(await request.body())}

    app.add_middleware(BodyCeiling, limit=limit)
    return app


def test_a_declared_length_over_the_ceiling_is_413_before_any_byte_is_read():
    """`TestClient` cannot prove "before any byte is read": httpx is what sits under
    it, and httpx has already consumed whatever body it was handed by the time the app
    runs — a test driven through it can see the response and never see whether the
    fast path actually skipped the body. `tests/service/test_webhook.py`'s own
    `test_a_DECLARED_length_over_the_limit_is_refused_WITHOUT_READING_A_SINGLE_BYTE`
    names the same gap; this mirrors it by driving the app through `_drive_asgi`
    instead, which makes the receive channel observable, and asserting the READ COUNT
    rather than only the response.
    """
    app = _app()

    pulls, sent = _drive_asgi(app, "/echo", {"Content-Length": "65"}, [b"x"])

    start = next(m for m in sent if m["type"] == "http.response.start")
    assert start["status"] == 413
    assert pulls == 0, (
        f"{pulls} chunk(s) were read off the receive channel before the refusal: a "
        "declared length over the ceiling is supposed to be caught by the header "
        "alone, never by buffering the body first")


def test_a_declared_length_AT_the_ceiling_is_not_refused():
    """The positive control for the test above: the fast path must refuse ONLY a
    length that is actually over the ceiling, so a declared length equal to it has to
    reach the route, which reads the whole body back."""
    client = TestClient(_app())
    assert client.post("/echo", content=b"x" * 64).json() == {"n": 64}


def _drive_asgi(app, path, headers, chunks):
    """POST to `path` through the ASGI interface, one pull at a time, counting pulls on
    the receive channel.

    Mirrors `tests/service/test_webhook.py`'s own `_drive_asgi`: `TestClient` is httpx
    underneath, and httpx has already consumed whatever body it was given by the time
    the app runs, so a test driven through it cannot tell a chunked stream from a
    buffered one, or tell whether the app pulled any body bytes at all. Driving the app
    directly makes the receive channel observable.

    The scope carries the same keys `test_webhook.py`'s helper does. A scope built with
    only the handful a hand test reaches for first (`type`, `method`, `path`, `headers`,
    `query_string`, `scheme`, `server`, `client`) is thin enough that Starlette's own
    request/routing machinery can raise a `KeyError` reading `asgi`, `http_version`,
    `raw_path` or `root_path` before the middleware under test ever gets to run.

    Answers `(number of receive pulls, every message `send` received, in order)`.
    """
    pending = list(chunks)
    pulls = []

    async def receive():
        pulls.append(1)
        if pending:
            body = pending.pop(0)
            return {"type": "http.request", "body": body, "more_body": bool(pending)}
        # A real receive channel does not run dry mid-request. Sleeping rather than
        # fabricating an empty message means a middleware that pulls one extra time
        # hangs this test instead of quietly passing on a message nobody sent.
        await asyncio.sleep(3600)

    sent = []

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": "POST", "path": path, "raw_path": path.encode(),
        "query_string": b"", "root_path": "", "scheme": "http",
        "server": ("testserver", 80), "client": ("testclient", 50000),
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
    }
    asyncio.run(app(scope, receive, send))
    return len(pulls), sent


def test_a_CHUNKED_body_is_counted_and_refused_where_it_crosses():
    """`Content-Length` is a fast path and never the gate (`webhook.py` says why).

    No `Content-Length` header is sent, so the only way this can end 413 is the
    over-the-stream counter in `BodyCeiling.__call__`'s `counted()`: one 65-byte chunk
    against a 64-byte limit, with nothing declared up front for the fast path to catch.
    """
    app = _app()

    _, sent = _drive_asgi(app, "/echo", {}, [b"y" * 65])

    start = next(m for m in sent if m["type"] == "http.response.start")
    assert start["status"] == 413


def test_a_body_that_crosses_the_ceiling_on_a_LATER_chunk_is_refused():
    """The counter must ACCUMULATE across pulls, not just measure the latest one: two
    40-byte chunks against a 64-byte limit are each under it alone (40 < 64) and only
    413 together (80 > 64), so this can only pass if `counted()`'s `seen` carries the
    first chunk's length into the second.

    `_drive_asgi`'s `receive()` sets `more_body` from what is left in `pending`, so two
    chunks in gives the shape a real stream takes: the first message answers
    `more_body=True`, the second `more_body=False`. The single-chunk test above crosses
    the ceiling in one pull and would still pass a `seen = len(...)` that forgot every
    chunk but the last — this is the one that would not.
    """
    app = _app()

    _, sent = _drive_asgi(app, "/echo", {}, [b"y" * 40, b"y" * 40])

    start = next(m for m in sent if m["type"] == "http.response.start")
    assert start["status"] == 413


def test_the_webhook_is_exempt_because_it_carries_its_own_ceiling():
    client = TestClient(_app())
    assert client.post("/webhook", content=b"x" * 65).json() == {"n": 65}


def test_the_default_is_one_mebibyte():
    assert DEFAULT_LIMIT == 1 << 20


# ----------------------------------------------------------------- via create_app itself
#
# The tests above build a bare `FastAPI()` and mount `BodyCeiling` by hand — they are the
# middleware's own tests. What proves the ceiling is actually wired into the
# service is `create_app` itself, so these two build the real application the way
# `tests/service/test_webhook.py`'s `_client`/`_settings`/`_factory` helpers do (a
# `Settings` object built by hand, `our_bot_id`/`our_mention` supplied so `create_app`
# never has to ask GitHub) and drive it with `TestClient`.


def _settings(**over) -> Settings:
    base = dict(
        # Never opened: the request in both tests below is refused, or answered,
        # before any route touches a database — see each test's docstring.
        database_url="postgresql://unused/unused",
        webhook_secret="not-a-real-secret",
        app_id="1",
    )
    base.update(over)
    return Settings(**base)


def test_the_ceiling_refuses_AHEAD_OF_a_mounted_non_webhook_route():
    """A body one byte over `DEFAULT_LIMIT` is 413 on an operator's POST — through the
    real application `create_app` builds, not the middleware's own bare `FastAPI()`,
    and with an operator named so the route is real.

    🔴 A ROUTE NOTHING MOUNTED PROVES NOTHING: a 413 on a path nothing ever mounted is
    the SAME pre-routing refusal a request to `/no/such/path` would get. The first
    version of this test made that mistake with Paddle's webhook, and the route it
    later stood on left with the checkout (cleanup 8c of the own-key program). The
    panel is mounted here (`operator_door.SETTINGS`), so `/admin/i/1/status` is a real, mounted,
    non-webhook route that reads its form before it asks who sent it, and the name says
    what a single request against one route can actually prove — not "every route".
    """
    app = create_app(_settings(**operator_door.SETTINGS), our_bot_id=909_090, our_mention="@testbot")
    client = TestClient(app)
    assert any(getattr(r, "path", "") == "/admin/i/{installation_id}/status" for r in app.routes), "the route is mounted"

    response = client.post("/admin/i/1/status", content=b"x" * (DEFAULT_LIMIT + 1))

    assert response.status_code == 413
    assert response.text == "body too large\n"

    # POSITIVE CONTROL: a body under the ceiling must reach the route's OWN checks
    # instead of being eaten by the middleware. `!= 413` ALONE ALSO PASSES A ROUTE
    # THAT CRASHED 500, which is not "reached the route", it is a different failure
    # hiding behind the same boolean (the sibling test below pins the same two-part
    # shape for `/webhook`) — so the exact code the route gives for an unsigned small
    # body is what proves the request actually got there: the redirect to the sign-in, because it brought no session.
    under = client.post("/admin/i/1/status", content=b"{}", follow_redirects=False)
    assert (under.status_code, under.headers.get("location")) == (302, "/login")


def test_a_CHUNKED_body_over_the_ceiling_is_the_server_s_413_on_the_api_too():
    """The API's application has a 500 handler of its own, INSIDE `BodyCeiling`: a refusal it answered would be a 500
    sent before the ceiling could say 413 (`api._on_crash`). Chunked, so only the stream counter can refuse it, against
    a real POST route of the API's (`/api/v1/auth/token`, mounted by the sign-in's secrets)."""
    app = create_app(_settings(github_client_id="Iv1.client", github_client_secret="cs", session_secret="s" * 32),
                     our_bot_id=909_090, our_mention="@testbot")
    half = b"{" + b" " * (DEFAULT_LIMIT // 2)

    _, sent = _drive_asgi(app, "/api/v1/auth/token", {"content-type": "application/json"}, [half, half])

    start = next(m for m in sent if m["type"] == "http.response.start")
    assert start["status"] == 413, start["status"]
    # POSITIVE CONTROL: the same route, a body under the ceiling, reaches the route's own check.
    _, under = _drive_asgi(app, "/api/v1/auth/token", {"content-type": "application/json"}, [b"[]"])
    assert next(m for m in under if m["type"] == "http.response.start")["status"] == 400


def test_the_webhook_keeps_its_own_larger_ceiling_under_create_app():
    """The same oversized body against `/webhook` is never 413 under `create_app`:
    `BodyCeiling`'s own `exempt` default leaves the route's 25 MB counter
    (`webhook.MAX_BODY_BYTES`) as the only gate, and a body over the 1 MiB default but
    far under 25 MB sails past it to the route's own checks — which answer 401, because
    this request carries no valid `X-Hub-Signature-256`.

    THE ASSERTION IS TWO-PART on purpose: `!= 413` alone would also pass a route that
    crashed 500, which is not "exempt", it is a different failure hiding behind the same
    boolean. Pinning the exact code the webhook route gives for an unsigned body is what
    tells the two apart.
    """
    app = create_app(_settings(), our_bot_id=909_090, our_mention="@testbot")
    client = TestClient(app)

    response = client.post(
        "/webhook",
        content=b"x" * (DEFAULT_LIMIT + 1),
        headers={"X-GitHub-Delivery": "d-ceiling-1", "X-GitHub-Event": "pull_request"},
    )

    assert response.status_code != 413
    assert response.status_code == 401


def test_no_route_lets_fastapi_parse_the_body_for_it():
    """The 413 contract rests on an invariant `ceiling.py`'s own module docstring now
    names and cannot enforce itself: every route here takes `request: Request` and
    reads its own body, so FastAPI never builds a `body_field` for it.

    A ROUTE THAT DECLARED ONE WOULD BREAK IT SILENTLY. FastAPI's own
    `get_request_handler` (`fastapi/routing.py`) reads the body itself for any route
    with a `body_field` — a Pydantic model, `Form(...)`, `File(...)`, or a raw
    `bytes`/`str` parameter — and wraps that read in
    `except Exception: raise HTTPException(400, ...)`. `TooLarge` is a plain
    `Exception`, so a chunked oversized body against such a route would be caught
    THERE, inside the router, and turned into a generic 400 — never reaching
    `BodyCeiling`'s own `except TooLarge`. The declared-length fast path would still
    work (it never calls into the route at all), but the streaming counter's refusal
    would quietly stop being 413.

    So this walks the REAL application and asserts the invariant holds today, since
    nothing in `ceiling.py` can see what a future route declares.

    🔴 AND IT WALKS WHAT IS MOUNTED (`app.every_route`), with the sign-in configured so the API's POSTs exist. It read
    `app.routes` alone until the console's API arrived as a mounted application, and the API's first draft declared
    `Body(None)` on two routes while this stayed green.
    """
    app = create_app(_settings(github_client_id="Iv1.client", github_client_secret="cs", session_secret="s" * 32),
                     our_bot_id=909_090, our_mention="@testbot")
    api_routes = [r for r in every_route(app.routes) if isinstance(r, APIRoute)]
    assert api_routes, "no APIRoute at all: this assertion would pass for the wrong reason"
    assert {"/auth/token", "/auth/revoke"} <= {r.path for r in api_routes}, "the API's own table was not read"
    for route in api_routes:
        assert route.body_field is None, (
            f"{route.path!r} has FastAPI parse its own body ({route.body_field!r}); "
            "see ceiling.py's module docstring for what that does to the 413 contract"
        )

    # POSITIVE CONTROL: the loop above must be able to fail. A bare `bytes` parameter is
    # NOT enough on its own — measured directly against this FastAPI version, it leaves
    # `body_field` at `None`, same as a route with no body parameter at all, which would
    # have made this control pass for the wrong reason. `= Body(...)` is what actually
    # asks FastAPI to parse the body, and it is what gives `body_field` a real value.
    control = FastAPI()

    @control.post("/has-a-body-field")
    async def _takes_a_body(payload: bytes = Body(...)):
        return {"n": len(payload)}

    [control_route] = [r for r in control.routes if isinstance(r, APIRoute)]
    assert control_route.body_field is not None, (
        "the positive control itself has no body_field, so the loop above proves nothing"
    )
