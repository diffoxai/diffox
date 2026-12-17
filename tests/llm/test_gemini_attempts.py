# tests/llm/test_gemini_attempts.py
"""Which failures `GeminiClient._call` tries again, and which it may not.

🔴 `_RETRYABLE` HAS THE GATEWAY CLIENT'S SHAPE AND THEREFORE ITS DEFECT. It is a tuple
of markers matched against `str(exc)` — `"503"`, `"UNAVAILABLE"`, `"429"`,
`"RESOURCE_EXHAUSTED"` — and `google-genai` 2.16.0 sends through `httpx.Client.send`
without catching anything, so a broken connection arrives here as a bare
`httpx.RemoteProtocolError` / `ConnectError` whose text contains none of those markers.
The private-mode path is the one that runs on this client, and there a dropped
connection killed the stage on attempt 0 while a 503 BODY was tried twice more.

WHAT `APIConnectionError` IS AND IS NOT. The run records hold eleven rows reading
`APIConnectionError: Connection error.`, all from one Sonnet arm — the Anthropic SDK's
type, not this vendor's. `google.genai.errors` in the installed 2.16.0 exports
`APIError`, `ClientError`, `ServerError`, `UnknownApiResponseError` and no connection
type at all, so there is nothing to match by name: the transport is httpx and the
exception that escapes is httpx's own. That is what these tests raise.
"""
from __future__ import annotations

import httpx
import pytest

from diffox.config import Config
from diffox.llm.gemini import GeminiClient

_KEY = "unit-test-key"   # no network is touched; every call below is faked


class _Answers:
    """Stands in for `client._client.models`, which is where genai's httpx lives."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = 0

    def generate_content(self, **_kw):
        self.calls += 1
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class _Response:
    """The shape `_call` reads off a success: usage metadata and one candidate."""

    usage_metadata = None
    candidates = ()


def _client(script, *, retries=2):
    client = GeminiClient(Config(finder_model="gemini-3.7-flash"), api_key=_KEY,
                          retries=retries, backoff=0.0)
    client._client = type("_Fake", (), {"models": _Answers(script)})()
    return client


def _request():
    return httpx.Request("POST", "https://generativelanguage.googleapis.com/")


def test_a_reset_connection_is_retried(monkeypatch):
    """The same condition `openrouter.transport_blip` names, on the private-mode seat."""
    client = _client([
        httpx.RemoteProtocolError(
            "peer closed connection without sending complete message body",
            request=_request()),
        _Response(),
    ])

    client._call("system", "user", None, None)

    assert [row["outcome"] for row in client.usage] == ["retried", "ok"]


def test_a_read_timeout_is_NOT_retried_and_raises(monkeypatch):
    """The negative control, for the gateway client's reason: a read timeout has already
    spent the wall clock a retry would need, so retrying converts one dead stage into a
    dead review."""
    client = _client([httpx.ReadTimeout("timed out", request=_request())], retries=2)

    with pytest.raises(httpx.ReadTimeout):
        client._call("system", "user", None, None)

    assert [row["outcome"] for row in client.usage] == ["failed"]


@pytest.mark.parametrize("exc_name,message", [
    # A gateway that times out upstream really does put a marker in the text — `503
    # UNAVAILABLE` beside `timed out` is one string, not two — so this is the reachable
    # case rather than a contrived one.
    ("ReadTimeout", "503 UNAVAILABLE: upstream timed out"),
    ("ReadTimeout", "429 RESOURCE_EXHAUSTED: timed out waiting for quota"),
    # AND THE WORDINGS THAT MATCH NO MARKER, because the name promises the message does
    # not matter: a body that tried only the matching half would leave the other half
    # certified by nobody.
    ("ReadTimeout", "timed out"),
    ("ConnectTimeout", "timed out"),
    ("PoolTimeout", "timeout waiting for a connection"),
])
def test_a_TYPED_TIMEOUT_is_not_retried_however_its_MESSAGE_reads(exc_name, message):
    """The gateway client's hole, in this client's vocabulary.

    Both clients decided retry as `any(marker in text) or transport_blip(exc)`, so
    `transport_blip` refusing a `TimeoutException` decided nothing whenever the message
    happened to carry a marker. Here the markers are status codes and a gateway that
    times out upstream really does put one in the text — `503 UNAVAILABLE` beside
    `timed out` is one string, not two — so the timeout took the retry branch on the
    private-mode seat too. The exclusion has to gate both classifiers.
    """
    exc_type = getattr(httpx, exc_name)
    client = _client([exc_type(message, request=_request()), _Response()], retries=2)

    with pytest.raises(exc_type):
        client._call("system", "user", None, None)

    assert [row["outcome"] for row in client.usage] == ["failed"], (
        "a read timeout has already spent the wall clock a retry would need; a marker in "
        "the vendor's message does not change that"
    )


def test_a_503_still_classifies_by_text(monkeypatch):
    """Positive control: the marker list keeps working and keeps its `_reason` label, so
    the new branch widened the RULE and not the list."""
    client = _client([
        RuntimeError("503 UNAVAILABLE: the model is overloaded"),
        _Response(),
    ])

    client._call("system", "user", None, None)

    assert [row["outcome"] for row in client.usage] == ["retried", "ok"]
    assert client.usage[0]["reason"] == "503"


def test_a_transport_failure_is_labelled_by_its_type_and_carries_no_provider_text():
    """`_reason` is what reaches `lens_failures` and the operator console, and this
    client refuses to record provider prose there on purpose (`gemini.py:367-373`). A
    transport failure has no marker, so it must fall through to the TYPE label — and the
    connection's own message must not travel with it."""
    client = _client([httpx.ConnectError("[Errno 61] Connection refused to 10.0.0.1",
                                         request=_request()),
                      _Response()])

    client._call("system", "user", None, None)

    assert client.usage[0]["reason"] == "type:ConnectError"
    assert "10.0.0.1" not in str(client.usage[0]), (
        "the provider's message may not ride into the ledger on a retried row either")
