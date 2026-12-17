"""The one question Ayarlar's key card asks before it stores a key (`service/own_key.py`, 2026-11-25).

What goes out is the key and nothing of ours: no installation, no login, no operator credential, and only to Anthropic,
whatever the front door's environment says. What comes back is one of three answers and, for the journal, a class and a
status: never Anthropic's own words, which may quote what they were sent.

No test here reaches the network: every call goes through `httpx.MockTransport`.
"""
from __future__ import annotations

import logging

import httpx
import pytest

from diffox.service import own_key

#: The shape of a key and not one: nobody was issued it.
KEY = "sk-ant-test-" + "Kq7z" * 10
#: What the front door's environment could hold that must never ride beside a customer's key.
OPERATOR = {"ANTHROPIC_API_KEY": "sk-ant-operator-" + "Op3r" * 8, "ANTHROPIC_AUTH_TOKEN": "operator-bearer-" + "T0k" * 8,
            "ANTHROPIC_BASE_URL": "https://elsewhere.example",
            "ANTHROPIC_CUSTOM_HEADERS": "x-operator-secret: " + "Cu5t" * 8}
_LISTED = {"data": [], "has_more": False, "first_id": None, "last_id": None}


def _client(answer) -> tuple[httpx.Client, list[httpx.Request]]:
    """A client whose every request is recorded and answered by `answer(request)`."""
    sent: list[httpx.Request] = []

    def _handle(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return answer(request)
    return httpx.Client(transport=httpx.MockTransport(_handle)), sent


def test_the_question_carries_the_key_to_anthropic_and_nothing_else(monkeypatch):
    """ONE GET OF THE MODELS LIST, TO ANTHROPIC, WITH THE KEY AS `x-api-key` — under an environment holding the operator's key, a
    bearer token and another base address, none of which may go out or redirect it."""
    for name, value in OPERATOR.items():
        monkeypatch.setenv(name, value)
    client, sent = _client(lambda request: httpx.Response(200, json=_LISTED))
    assert own_key.confirm(KEY, http_client=client) == own_key.Answer(own_key.LIVE, "200")
    assert len(sent) == 1, "one question, no retry"
    request = sent[0]
    assert (request.method, str(request.url)) == ("GET", "https://api.anthropic.com/v1/models?limit=1")
    assert request.headers["x-api-key"] == KEY and request.content == b""
    assert "authorization" not in request.headers and "cookie" not in request.headers
    # THE KEY IS IN ONE HEADER, and nothing the environment held is in any: a search with its positive control.
    carried = {name: value for name, value in request.headers.items() if KEY in value}
    assert carried == {"x-api-key": KEY}, carried
    everything = str(request.url) + " ".join(f"{k}: {v}" for k, v in request.headers.items())
    assert KEY in everything, "positive control: the search reads what was sent"
    for value in OPERATOR.values():
        assert value not in everything, value


@pytest.mark.parametrize("status, outcome", [
    (401, own_key.REFUSED), (403, own_key.REFUSED),
    (429, own_key.UNREACHABLE), (500, own_key.UNREACHABLE), (529, own_key.UNREACHABLE), (404, own_key.UNREACHABLE),
    (400, own_key.UNREACHABLE)])
def test_an_answer_is_one_of_three_and_says_nothing_anthropic_wrote(status, outcome):
    """A KEY ANTHROPIC DOES NOT KNOW OR REFUSES IS `REFUSED`; every other status is `UNREACHABLE` — try again, not "this key is
    wrong". `why` is a class and the status: an error body that quotes the key reaches no journal."""
    body = {"type": "error", "error": {"type": "x", "message": f"the key {KEY} said hello"}}
    client, sent = _client(lambda request: httpx.Response(status, json=body))
    answer = own_key.confirm(KEY, http_client=client)
    assert answer.outcome == outcome and len(sent) == 1, (answer, len(sent))
    assert answer.why.endswith(str(status)) and KEY not in answer.why and "hello" not in answer.why, answer.why


@pytest.mark.parametrize("failure", [httpx.ConnectError, httpx.ReadTimeout, httpx.ConnectTimeout])
def test_no_connection_and_no_answer_in_time_are_unreachable(failure):
    def _fail(request):
        raise failure(f"nothing for {KEY}", request=request)
    client, sent = _client(_fail)
    answer = own_key.confirm(KEY, http_client=client)
    assert answer.outcome == own_key.UNREACHABLE and len(sent) == 1, answer
    assert KEY not in answer.why and answer.why == failure.__name__, answer.why


def test_the_sdk_writes_no_log_line_with_the_key_in_it(caplog):
    """EVERY LOGGER AT DEBUG, a refused key and a live one: the SDK and httpx write their lines, and none carries the key.
    THE POSITIVE CONTROL is that they did write lines, so the search read something."""
    caplog.set_level(logging.DEBUG)
    for status in (200, 401):
        client, _sent = _client(lambda request, status=status: httpx.Response(status, json=_LISTED))
        own_key.confirm(KEY, http_client=client)
    lines = [record.getMessage() for record in caplog.records]
    assert any(record.name.startswith(("anthropic", "httpx")) for record in caplog.records), \
        "positive control: the SDK's own loggers wrote at DEBUG"
    assert not [line for line in lines if KEY in line], [line for line in lines if KEY in line]


def test_the_check_reaches_anthropic_as_a_review_does_and_follows_no_redirect():
    """THE CLIENT THE CONSOLE SENDS THE CHECK WITH: it follows no redirect, so no answer can send a
    customer's key on, and it reads the proxy and certificate variables as the SDK's own client does for every review's
    call (`trust_env`), so a box that reaches Anthropic through a proxy can save a key that works for its reviews. What the
    environment must NOT add — a header beside the key — is held by the first test above, which plants one."""
    import anthropic

    built = own_key._client()
    sdk = anthropic.Anthropic(api_key="sk-ant-test-" + "x" * 40)
    try:
        assert built.follow_redirects is False
        assert built.trust_env is sdk._client.trust_env is True, "the check takes the path a review's call takes"
    finally:
        built.close()
        sdk.close()
