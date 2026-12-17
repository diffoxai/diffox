"""The service's GitHub client: what it sends, what it raises, and what it never says.

THE PACKAGE-WIDE NETWORK REFUSAL IS SATISFIED, NOT WORKED AROUND. `conftest._no_network`
replaces `urllib.request.urlopen` for every test here, and its docstring names the way
through: "a test that genuinely wants a response patches its own seam on top of this
one". These tests patch it to a FAKE — nothing reaches a socket, and the guard still
covers every test that did not ask.
"""
from __future__ import annotations

import email.message
import io
import json
import urllib.error
import urllib.request

import pytest

from diffox.service.github import (
    GitHubError,
    RateLimited,
    TIMEOUT_S,
    request,
)

_PASSWORD = "hunter2"  # invented, kept apart from its URL so no line of the file holds a credential's shape


class _Response(io.BytesIO):
    """What `urlopen` hands back, with the attributes `request` actually touches.

    🔴 `headers` IS ONE OF THEM AND THIS STUB DID NOT HAVE IT. A real
    `http.client.HTTPResponse` always does, so reading `Link` off it broke every test in
    this file at once — caught immediately, unlike the three fixture-versus-reality misses
    the same day that were only found by mutation. `email.message.Message` is what the
    standard library actually returns, so a header the code asks for and the server did
    not send answers `None` here exactly as it would in production.
    """

    def __init__(self, body: bytes, status: int = 200, headers=None):
        super().__init__(body)
        self.status = status
        self.headers = email.message.Message()
        for name, value in (headers or {}).items():
            self.headers[name] = value

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


@pytest.fixture()
def sent(monkeypatch):
    """Capture the `Request` and answer it. Returns the list of captured requests."""
    captured: list = []

    def _fake(req, timeout=None):
        captured.append((req, timeout))
        return _Response(json.dumps({"ok": True}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", _fake)
    return captured


def test_the_token_travels_in_an_Authorization_header_and_the_version_is_pinned(sent):
    request("GET", "/repos/o/r/pulls/1", token="ghs_secret")
    req, timeout = sent[0]
    assert req.get_header("Authorization") == "Bearer ghs_secret"
    assert req.get_header("X-github-api-version")
    assert timeout == TIMEOUT_S, "no timeout means a hung socket holds a claim forever"


def test_a_body_makes_it_a_JSON_POST_and_no_body_sends_none(sent):
    request("POST", "/app/installations/9/access_tokens", token="t", body={"a": 1})
    req, _ = sent[0]
    assert req.get_method() == "POST"
    assert json.loads(req.data) == {"a": 1}
    assert req.get_header("Content-type") == "application/json"

    sent.clear()
    request("POST", "/app/installations/9/access_tokens", token="t")
    req, _ = sent[0]
    assert req.data is None
    assert req.get_header("Content-type") is None


def test_a_full_URL_is_REFUSED_so_a_payload_cannot_redirect_the_client(sent):
    """`repository.full_name` is interpolated into paths by callers. A `path` that could
    be an absolute URL would let a webhook payload point this client at another host —
    which is why `identity.target_of` also refuses a `full_name` that is not `owner/name`.
    """
    with pytest.raises(GitHubError):
        request("GET", "https://evil.invalid/x", token="t")
    assert sent == []


def test_an_empty_response_is_an_empty_dict_and_not_None(monkeypatch):
    monkeypatch.setattr(
        urllib.request, "urlopen", lambda req, timeout=None: _Response(b"", status=204)
    )
    assert request("DELETE", "/x", token="t") == (204, {})


def _raises(monkeypatch, error):
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda req, timeout=None: (_ for _ in ()).throw(error),
    )


def test_a_failure_carries_the_status_and_the_PATH_but_never_the_body(monkeypatch):
    """A response body can echo the request, and every request here carries an
    `Authorization` header."""
    body = b'{"message": "Bad credentials", "echo": "Bearer ghs_secret"}'
    _raises(
        monkeypatch,
        urllib.error.HTTPError("https://api.github.com/x", 401, "Unauthorized", {}, io.BytesIO(body)),
    )
    with pytest.raises(GitHubError) as caught:
        request("GET", "/repos/o/r", token="ghs_secret")
    message = str(caught.value)
    assert caught.value.status == 401
    assert "/repos/o/r" in message
    assert "ghs_secret" not in message
    assert "Bad credentials" not in message


@pytest.mark.parametrize(
    "status, headers, expected_wait",
    [
        (429, {"Retry-After": "42"}, 42),
        (403, {"X-RateLimit-Remaining": "0"}, None),
        (403, {"Retry-After": "not a number", "X-RateLimit-Remaining": "0"}, None),
        # A spent primary budget: `Remaining: 0` and a reset in the past reads as a 0 s wait.
        (403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1"}, 0),
        # 429 is a rate refusal by definition, whatever the headers say.
        (429, {"X-RateLimit-Remaining": "4999", "X-RateLimit-Reset": "1"}, 0),
    ],
)
def test_a_rate_refusal_is_its_own_error_carrying_WHEN_to_come_back(
    monkeypatch, status, headers, expected_wait
):
    """🔴 AND IT IS NOT WAITED OUT HERE. `queue.claim_next` states the transaction IS the
    claim, so a sleep inside a request holds a row lock and a PostgreSQL snapshot for the
    length of the wait. The caller settles the delivery and it is claimed again later."""
    _raises(
        monkeypatch,
        urllib.error.HTTPError("https://api.github.com/x", status, "no", headers, io.BytesIO(b"{}")),
    )
    with pytest.raises(RateLimited) as caught:
        request("GET", "/repos/o/r", token="t")
    assert caught.value.status == status
    assert caught.value.retry_after_s == expected_wait


def test_a_secondary_limit_named_only_in_the_body_is_still_a_rate_refusal(monkeypatch):
    """GitHub's third documented shape: a 403 with neither `Retry-After` nor
    `Remaining: 0` — "otherwise, wait at least one minute" — and the limit named only in
    the body. Read as an ordinary failure, `merged.check_pull_request` records a permanent
    `unreadable` verdict on every finding in the file for a sixty-second throttle."""
    _raises(
        monkeypatch,
        urllib.error.HTTPError(
            "https://api.github.com/x", 403, "no",
            {"X-RateLimit-Remaining": "4800", "X-RateLimit-Reset": "1"},
            io.BytesIO(b'{"message": "You have exceeded a secondary rate limit. Please wait"}')),
    )
    with pytest.raises(RateLimited) as caught:
        request("GET", "/repos/o/r", token="t")
    assert caught.value.retry_after_s == 0


@pytest.mark.parametrize(
    "headers",
    [
        {},
        # 🔴 THE SHAPE GITHUB ACTUALLY SENDS. Every authenticated REST answer carries the
        # three `X-RateLimit-*` headers, a plain 403 included — "This API returns blobs up
        # to 1 MB", "Resource not accessible by integration". The `{}` case above is a
        # fixture GitHub never produces, and it stayed green while `_retry_after` read the
        # reset epoch as evidence of a limit and classified EVERY 403 as `RateLimited`:
        # `merged.check_pull_request` re-raises that one class, so a >1 MB file failed the
        # merge-check job five times and never recorded `unreadable`.
        {"X-RateLimit-Limit": "5000", "X-RateLimit-Remaining": "4999",
         "X-RateLimit-Reset": "4102444800"},
    ],
)
def test_a_403_that_is_NOT_about_rate_stays_an_ordinary_failure(monkeypatch, headers):
    """A 403 is also what an uninstalled App gets. Treating every 403 as a rate limit
    would have the worker wait out a permission problem forever."""
    _raises(
        monkeypatch,
        urllib.error.HTTPError("https://api.github.com/x", 403, "no", headers, io.BytesIO(b"{}")),
    )
    with pytest.raises(GitHubError) as caught:
        request("GET", "/repos/o/r", token="t")
    assert not isinstance(caught.value, RateLimited)


def test_a_request_that_never_reached_a_server_names_the_CLASS_not_the_reason(monkeypatch):
    """`str(URLError)` names the host and can carry a proxy URL."""
    _raises(monkeypatch, urllib.error.URLError(OSError("connect to proxy://user:pw@h failed")))
    with pytest.raises(GitHubError) as caught:
        request("GET", "/repos/o/r", token="t")
    message = str(caught.value)
    assert "OSError" in message
    assert "proxy" not in message
    assert caught.value.status is None


def test_unreadable_JSON_is_a_failure_and_not_an_empty_answer(monkeypatch):
    monkeypatch.setattr(
        urllib.request, "urlopen", lambda req, timeout=None: _Response(b"{not json")
    )
    with pytest.raises(GitHubError):
        request("GET", "/x", token="t")


def test_a_query_string_is_SENT_but_never_quoted_in_a_message(monkeypatch):
    """🔴 `/repos/o/r?access_token=...` PASSES the path check, and every error message
    interpolates what it was asked for. A query is legitimate (`?per_page=100`), so it
    travels — it just never appears in an exception."""
    sent = []

    def _fake(req, timeout=None):
        sent.append(req.full_url)
        raise urllib.error.HTTPError(req.full_url, 500, "no", {}, io.BytesIO(b"{}"))

    monkeypatch.setattr(urllib.request, "urlopen", _fake)
    with pytest.raises(GitHubError) as caught:
        request("GET", "/repos/o/r/issues?access_token=hunter2&per_page=100", token="t")
    message = str(caught.value)
    assert "/repos/o/r/issues" in message
    assert "hunter2" not in message
    assert "access_token" not in message
    # ...and the query DID travel, so this is sanitising the message and not the request.
    assert "per_page=100" in sent[0]


def test_a_rejected_URL_is_not_echoed_back(sent):
    """Refusing a full URL and then printing it is the leak the refusal exists to
    prevent — a URL is exactly the shape that carries credentials in userinfo."""
    with pytest.raises(GitHubError) as caught:
        request("GET", f"https://user:{_PASSWORD}@evil.invalid/x", token="t")
    message = str(caught.value)
    assert "hunter2" not in message
    assert "evil.invalid" not in message
    assert sent == []


# ------------------------------------------------------------------ the Link cursor
#
# 🔴 SOME ENDPOINTS HAVE NO OTHER PAGINATION. `/app/hook/deliveries` refuses `page`
# outright — measured against GitHub on 2026-08-26, `?per_page=100` answers 200 and
# `?per_page=100&page=1` answers 422 — and offers the next page's cursor in `Link`.
# Without it reaching the caller, that endpoint cannot be paged at all, which is why the
# lost-delivery scan had never listed anything since the day it shipped.


def test_the_next_cursor_reaches_the_caller(sent, monkeypatch):
    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda req, timeout=None: _Response(
            b'[{"id": 1}]',
            headers={"Link": '<https://api.github.com/app/hook/deliveries'
                             '?per_page=100&cursor=v1_abc>; rel="next"'},
        ),
    )
    _status, body = request("GET", "/app/hook/deliveries", token="jwt")
    assert body["items"] == [{"id": 1}]
    assert body["next_cursor"] == "v1_abc"


def test_a_LAST_page_offers_no_cursor(monkeypatch):
    """A listing that stops handing one out is the end, and `None` must not become a
    string that sends the walk round again."""
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda req, timeout=None: _Response(b'[{"id": 1}]'))
    _status, body = request("GET", "/app/hook/deliveries", token="jwt")
    assert "next_cursor" not in body


def test_only_rel_next_is_followed(monkeypatch):
    """A `Link` header carries `prev`, `first` and `last` too, and taking the wrong one
    walks backwards forever."""
    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda req, timeout=None: _Response(
            b"[]",
            headers={"Link": '<https://api.github.com/x?cursor=BACKWARDS>; rel="prev", '
                             '<https://api.github.com/x?cursor=FORWARDS>; rel="next"'},
        ),
    )
    _status, body = request("GET", "/app/hook/deliveries", token="jwt")
    assert body["next_cursor"] == "FORWARDS"


def test_a_body_that_ALREADY_names_a_cursor_is_not_overwritten(monkeypatch):
    """The key is reserved, not commandeered: an endpoint whose own JSON carries
    `next_cursor` keeps its answer."""
    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda req, timeout=None: _Response(
            b'{"next_cursor": "from-the-body"}',
            headers={"Link": '<https://api.github.com/x?cursor=from-the-header>; '
                             'rel="next"'},
        ),
    )
    _status, body = request("GET", "/x", token="jwt")
    assert body["next_cursor"] == "from-the-body"


def test_the_cursor_is_taken_and_never_the_URL():
    """🔴 FOLLOWING A URL A SERVER HANDED BACK IS HOW A PAGINATING CLIENT ENDS UP ASKING A
    HOST NOBODY CHOSE. `request` refuses anything that is not a path for the same reason,
    so only the cursor crosses back."""
    from diffox.service.github import next_link

    assert next_link('<https://evil.invalid/steal?cursor=v1_x>; rel="next"') == "v1_x"
    assert next_link('<https://api.github.com/x>; rel="next"') is None
    assert next_link(None) is None
    assert next_link('<https://api.github.com/x?cursor=v1_y>; rel="last"') is None
