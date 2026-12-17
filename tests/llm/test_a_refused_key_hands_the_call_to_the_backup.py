# tests/llm/test_a_refused_key_hands_the_call_to_the_backup.py
"""A call the first Anthropic key's organization refuses is sent once more on the backup key,
and the process stays there.

Every call goes out on `ANTHROPIC_API_KEY`; a refusal waiting will not fix — the spend cap, a
balance at zero, a limit somebody set, a key that no longer authenticates, a rate limit that
outlived the SDK's retries — sends the SAME request at once on `ANTHROPIC_API_KEY2`, the key of
another organization with limits of its own, and every later call of the process goes there too.

THE REFUSALS ARE THE SDK'S OWN, BUILT THE WAY IT BUILDS THEM. `_vendor` hands a real-shaped
`httpx.Response` to the SDK's `_make_status_error_from_response`, the method its request path
calls on a non-2xx answer, so the class (402 has none of its own), the status, the parsed body
and its `error.details.error_code` are exactly what a refused request raises. The bodies are
the shapes https://platform.claude.com/docs/en/api/rate-limits and `/api/errors` print.
"""
from __future__ import annotations

import copy
import json
from types import SimpleNamespace

import pytest

anthropic = pytest.importorskip("anthropic")
httpx = pytest.importorskip("httpx")

from diffox.config import Config  # noqa: E402 - after the importorskip
from diffox.llm import client as client_mod  # noqa: E402
from diffox.llm.client import LLMClient, fails_over, refuses_organisation, stream_opened  # noqa: E402
from diffox.llm.envfile import ANTHROPIC_KEYS  # noqa: E402

PRIMARY, BACKUP = ANTHROPIC_KEYS
_REQUEST = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
#: An SDK object for its error builders alone: no request is ever sent through it.
_BUILDER = anthropic.Anthropic(api_key="not-a-real-key")
#: The vendor's text, which no journal line may repeat.
_VENDOR_TEXT = "VENDOR-WORDS-NO-JOURNAL-REPEATS"


def _vendor(status: int, error_type: str, message: str, *, code=None, headers=None):
    """The exception the SDK raises for a request the vendor answered with `status`."""
    error = {"type": error_type, "message": message}
    if code is not None:
        error["details"] = {"error_code": code}
    body = {"type": "error", "error": error, "request_id": "req_018EeWyXxfu5pfWkrYcMdjWG"}
    return _BUILDER._make_status_error_from_response(
        httpx.Response(status, json=body, headers=headers or {}, request=_REQUEST))


def _mid_stream(error_type: str, message: str):
    """An `error` event inside a stream that had opened: `_streaming.py` builds it on the stream's
    own response, which answered 200."""
    body = {"type": "error", "error": {"type": error_type, "message": message}}
    return _BUILDER._make_status_error(f"{body}", body=body, response=httpx.Response(200, request=_REQUEST))


#: Every refusal of the KEY'S ORGANIZATION, by its own words where it has them.
REFUSALS = {
    "spend cap 429": lambda: _vendor(
        429, "rate_limit_error",
        f"You have reached your API usage limits: your organization has crossed its monthly API usage "
        f"threshold. You will regain access on 2026-11-01 at 00:00 UTC. {_VENDOR_TEXT}",
        code="enforced_spend_limit_reached"),
    "rate limit past the retries": lambda: _vendor(
        429, "rate_limit_error", f"Number of request tokens has exceeded your rate limit. {_VENDOR_TEXT}",
        headers={"retry-after": "7"}),
    "a spend limit somebody set": lambda: _vendor(
        400, "invalid_request_error",
        f"You have reached your specified API usage limits. You will regain access on 2026-11-01 at "
        f"00:00 UTC. {_VENDOR_TEXT}"),
    "a workspace's spend limit": lambda: _vendor(
        400, "invalid_request_error",
        f"You have reached your specified workspace API usage limits. {_VENDOR_TEXT}"),
    "the credit balance at zero": lambda: _vendor(
        400, "invalid_request_error",
        f"Your credit balance is too low to access the Anthropic API. {_VENDOR_TEXT}"),
    "billing 402": lambda: _vendor(402, "billing_error", f"There is an issue with your billing. {_VENDOR_TEXT}"),
    "authentication 401": lambda: _vendor(401, "authentication_error", f"invalid x-api-key {_VENDOR_TEXT}"),
    "permission 403": lambda: _vendor(403, "permission_error", f"not allowed {_VENDOR_TEXT}"),
}

#: Every failure the backup cannot help with: the request's own fault, or the vendor's shared house.
NOT_REFUSALS = {
    "a bad request 400": lambda: _vendor(
        400, "invalid_request_error",
        "This model does not support assistant message prefill. The conversation must end with a user message."),
    "not found 404": lambda: _vendor(404, "not_found_error", "The requested resource could not be found."),
    "too large 413": lambda: _vendor(413, "request_too_large", "Request exceeds the maximum allowed number of bytes."),
    "api error 500": lambda: _vendor(500, "api_error", "An unexpected error has occurred internal to Anthropic's systems."),
    "timeout 504": lambda: _vendor(504, "timeout_error", "The request timed out while processing."),
    "overloaded 529": lambda: _vendor(529, "overloaded_error", "Overloaded"),
    "a rate limit inside an open stream": lambda: _mid_stream("rate_limit_error", "rate limited mid-stream"),
    "a connection that never answered": lambda: anthropic.APIConnectionError(request=_REQUEST),
    "a timeout": lambda: anthropic.APITimeoutError(request=_REQUEST),
    "a bug of ours": lambda: RuntimeError("not the vendor's at all"),
}


class _Stream:
    """`error` raises where the SDK sends the request (`__enter__`); `lost` after the stream
    opened, where the SDK reads it (`get_final_message`)."""

    def __init__(self, response=None, error=None, lost=None):
        self._response, self._error, self._lost = response, error, lost

    def __enter__(self):
        if self._error is not None:
            raise self._error
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        if self._lost is not None:
            raise self._lost
        return self._response


class _Seat:
    """`anthropic.Anthropic` as far as `LLMClient._send` reaches, on one key: each request is kept as
    it was sent, and answered in the seat's own name — or refused with the next error of `refuse`,
    raised where the SDK raises it. A request carrying tools is answered with a call to the final
    tool."""

    def __init__(self, name: str, *refuse, max_retries: int = client_mod.MAX_RETRIES) -> None:
        # THE SDK'S OWN `max_retries`, which `LLMClient` reads to know whether an ordinary 429 was waited out: the
        # engine's client's by default, and `0` for the reader seat's (`fails_over`'s `retried`).
        self.name, self.refuse, self.max_retries = name, list(refuse), max_retries
        self.text = json.dumps({"answered_by": name, "comments": []})
        self.requests: list = []
        self.messages = self

    def stream(self, **kwargs):
        self.requests.append(copy.deepcopy(kwargs))
        if self.refuse:
            error = self.refuse.pop(0)
            # AN ERROR CARRYING A 200 IS ONE AN OPEN STREAM SENT (`_mid_stream`): the SDK raises it
            # while reading the stream, after the request was accepted, and not where it sends it.
            if getattr(error, "status_code", None) == 200:
                return _Stream(lost=error)
            return _Stream(error=error)
        if "tools" in kwargs:
            content = [SimpleNamespace(type="tool_use", name="decide", id="t1",
                                       input={"answered_by": self.name})]
            stop = "tool_use"
        else:
            content = [SimpleNamespace(type="text", text=self.text)]
            stop = "end_turn"
        return _Stream(SimpleNamespace(
            model=kwargs["model"], stop_reason=stop, content=content,
            usage=SimpleNamespace(input_tokens=100, output_tokens=10,
                                  cache_creation_input_tokens=0, cache_read_input_tokens=0)))


def _pair(*refuse):
    """A first key that refuses with `refuse`, a backup that answers, and a client on both."""
    first, backup = _Seat("first", *refuse), _Seat("backup")
    return first, backup, LLMClient(Config(), client=first, backup=backup)


def _ask(llm):
    return llm.complete_structured(system="s", user="u", schema={"type": "object"},
                                   model="claude-sonnet-5-5")


def _journal(capsys) -> list:
    return [line for line in capsys.readouterr().err.splitlines() if line.strip()]


class _OpenedThenRefused(_Seat):
    """A seat whose stream OPENS and is then refused, with whatever status: the request was accepted."""

    def stream(self, **kwargs):
        self.requests.append(copy.deepcopy(kwargs))
        return _Stream(lost=self.refuse.pop(0))


# --- which failures hand the call over -----------------------------------------------------

@pytest.mark.parametrize("refusal", REFUSALS.values(), ids=REFUSALS.keys())
def test_each_refusal_of_the_first_keys_organization_is_sent_again_on_the_backup(refusal, capsys):
    error = refusal()
    first, backup, llm = _pair(error)

    answer = _ask(llm)

    assert answer["answered_by"] == "backup"
    assert first.requests == backup.requests, "THE SAME REQUEST, once more, on the other key"
    assert len(backup.requests) == 1
    refused, answered = llm.usage
    assert (refused["key_name"], refused["outcome"], refused["reason"]) == (PRIMARY, "error", type(error).__name__)
    assert refused["cost"] == 0.0, "a refused request generated nothing and was billed nothing"
    assert (answered["key_name"], answered["outcome"]) == (BACKUP, "ok")
    assert answered["cost"] is not None and answered["cost"] > 0
    [line] = _journal(capsys)
    assert type(error).__name__ in line and f"HTTP {error.status_code}" in line


@pytest.mark.parametrize("failure", NOT_REFUSALS.values(), ids=NOT_REFUSALS.keys())
def test_a_failure_the_backup_cannot_help_with_is_raised_from_the_first_key(failure, capsys):
    """A bad request is bad on both keys, and the vendor's own overload is the backup's too: the
    first key's error is the caller's, as it was before there was a backup."""
    error = failure()
    first, backup, llm = _pair(error)

    with pytest.raises(type(error)) as raised:
        _ask(llm)

    assert raised.value is error
    assert len(first.requests) == 1, "FLOOR: the call was made"
    assert backup.requests == [], "the backup was asked about a call it cannot help with"
    assert [row["key_name"] for row in llm.usage] == [PRIMARY]
    assert _journal(capsys) == []
    assert client_mod._KEYS.on_backup is False


def test_a_client_that_does_not_retry_raises_an_ordinary_429_and_fails_over_only_from_the_spend_cap(capsys):
    """THE READER SEAT'S CASE: it runs with `max_retries=0`, so an ordinary 429 has not been waited out — it is a busy
    second, and failing over on it would move the whole process to the backup's organization, and keep it there. It is
    raised as it always was. The spend cap's 429, which waiting does not fix, still fails over from it; the engine's
    client, which retries, fails over on both (`test_each_refusal_of_the_first_keys_organization_is_sent_again_on_the_backup`)."""
    ordinary = REFUSALS["rate limit past the retries"]()
    first, backup = _Seat("first", ordinary, max_retries=0), _Seat("backup")
    with pytest.raises(type(ordinary)):
        _ask(LLMClient(Config(), client=first, backup=backup))
    assert backup.requests == [] and _journal(capsys) == [], "nothing was sent again and the process did not move"

    capped = REFUSALS["spend cap 429"]()
    first, backup = _Seat("first", capped, max_retries=0), _Seat("backup")
    assert _ask(LLMClient(Config(), client=first, backup=backup))["answered_by"] == "backup", "POSITIVE CONTROL"


def test_a_refusal_raised_after_the_stream_opened_is_never_sent_again(capsys):
    """THE REQUEST WAS ACCEPTED: an error raised once the stream opened may follow a generation the vendor billed, so the
    same request is not sent again whatever its status says — the spend cap's here. Said in the code (`client._OPENED`),
    and not left to the 200 an open stream's error happens to carry. The positive control is the same error raised where
    the SDK sends the request: `test_each_refusal_of_the_first_keys_organization_is_sent_again_on_the_backup`."""
    error = REFUSALS["spend cap 429"]()
    first, backup = _OpenedThenRefused("first", error), _Seat("backup")
    with pytest.raises(type(error)):
        _ask(LLMClient(Config(), client=first, backup=backup))
    assert len(first.requests) == 1 and backup.requests == [] and _journal(capsys) == []


def test_the_predicate_names_the_two_sets_and_nothing_else():
    """The two parametrisations above, asked of the predicate itself — the one place the decision
    lives — so a set that moved is named here and not only by a client's behaviour. ASKED BOTH WAYS:
    of a client that retried and of one that did not, where the ordinary 429 is the one refusal
    whose answer changes; and asked with neither, which is refused."""
    assert all(fails_over(make(), retried=True) for make in REFUSALS.values())
    assert not any(fails_over(make(), retried=True) for make in NOT_REFUSALS.values())
    unretried = {name for name, make in REFUSALS.items() if not fails_over(make(), retried=False)}
    assert unretried == {"rate limit past the retries"}, unretried
    assert not any(fails_over(make(), retried=False) for make in NOT_REFUSALS.values())
    with pytest.raises(TypeError):
        fails_over(REFUSALS["spend cap 429"]())  # type: ignore[call-arg]


# --- the switch ----------------------------------------------------------------------------

def test_the_switch_is_sticky_for_the_client_and_for_the_whole_process(capsys):
    """THE PROCESS STAYS ON THE SECOND KEY. The same client asks the backup first from now on,
    and so does a client built afterwards — the reader seat builds one per stage — whose first
    key is never asked at all. One journal line for the one switch."""
    first, backup, llm = _pair(REFUSALS["spend cap 429"]())
    _ask(llm)
    assert client_mod._KEYS.on_backup is True

    _ask(llm)
    later_first, later_backup = _Seat("first"), _Seat("backup")
    later = LLMClient(Config(), client=later_first, backup=later_backup)
    _ask(later)

    assert len(first.requests) == 1, "the client asked the refusing organization again"
    assert len(backup.requests) == 2
    assert later_first.requests == [], "a later client of the process started on the first key"
    assert len(later_backup.requests) == 1
    assert [row["key_name"] for row in later.usage] == [BACKUP]
    assert len(_journal(capsys)) == 1


def test_a_client_with_no_backup_stays_on_its_own_key_whatever_the_process_chose():
    """A switched process moves only the clients that HAVE a backup: one built without is asked on
    its first key, as before there was one."""
    _, _, llm = _pair(REFUSALS["spend cap 429"]())
    _ask(llm)
    assert client_mod._KEYS.on_backup is True, "POSITIVE CONTROL: the process switched"

    alone = _Seat("first")
    _ask(LLMClient(Config(), client=alone))

    assert len(alone.requests) == 1


def test_one_line_names_the_class_the_status_and_the_code_and_never_the_vendors_words(capsys):
    first, backup, llm = _pair(REFUSALS["spend cap 429"]())

    _ask(llm)

    [line] = _journal(capsys)
    for part in ("RateLimitError", "HTTP 429", "enforced_spend_limit_reached", PRIMARY, BACKUP):
        assert part in line, (part, line)
    assert _VENDOR_TEXT not in line and "regain access" not in line, line


def test_a_refusal_without_a_code_names_none():
    """A code is printed when the vendor sent one; a refusal without one is not given a guess."""
    assert client_mod._refusal(REFUSALS["authentication 401"]()) == "AuthenticationError, HTTP 401"
    assert client_mod._refusal(REFUSALS["spend cap 429"]()) == \
        "RateLimitError, HTTP 429, enforced_spend_limit_reached", "POSITIVE CONTROL: a code is printed"


def test_a_backup_that_refuses_before_it_ever_answered_sends_the_process_back_for_good(capsys):
    """THE BACKUP'S ORGANIZATION CAN BE OUT TOO — on 2026-10-23 it sat at its spend cap until
    2026-11-01. Staying on it would hold a long-lived worker on a dead key until a restart because
    the first key once ran short; so its refusal is raised, the process goes back to the first key,
    and the backup is not asked again."""
    primary_refusal = REFUSALS["rate limit past the retries"]()
    backup_refusal = REFUSALS["spend cap 429"]()
    first = _Seat("first", primary_refusal)
    backup = _Seat("backup", backup_refusal)
    llm = LLMClient(Config(), client=first, backup=backup)

    with pytest.raises(anthropic.RateLimitError) as raised:
        _ask(llm)

    assert raised.value is backup_refusal, "the backup's error is the caller's"
    assert raised.value.__context__ is primary_refusal, "and the first key's refusal stays on it"
    assert client_mod._KEYS.on_backup is False and client_mod._KEYS.given_up is True
    switched, back = _journal(capsys)
    assert BACKUP in back and PRIMARY in back and "enforced_spend_limit_reached" in back
    # FROM NOW ON THE FIRST KEY ALONE: a refusal there is raised and the backup stays unasked.
    first.refuse.append(REFUSALS["rate limit past the retries"]())
    with pytest.raises(anthropic.RateLimitError):
        _ask(llm)
    assert len(backup.requests) == 1, "a given-up backup was asked again"
    assert len(first.requests) == 2
    assert _journal(capsys) == []
    assert _ask(llm)["answered_by"] == "first", "POSITIVE CONTROL: the first key still answers"


def test_a_backup_that_has_answered_keeps_the_process_whatever_it_answers_later(capsys):
    """Once the backup has served a call, a refusal from it is the caller's like any error, and the
    process stays on the backup."""
    first, backup, llm = _pair(REFUSALS["spend cap 429"]())
    _ask(llm)
    backup.refuse.append(REFUSALS["rate limit past the retries"]())

    with pytest.raises(anthropic.RateLimitError):
        _ask(llm)

    assert client_mod._KEYS.on_backup is True
    assert _ask(llm)["answered_by"] == "backup"
    assert len(first.requests) == 1
    assert len(_journal(capsys)) == 1, "only the switch was journalled"


def test_a_backup_failing_for_another_reason_raises_it_and_keeps_the_switch():
    """A 529 on the backup says nothing about its organization: the error is raised, and the
    process stays on the backup it switched to."""
    first, backup, llm = _pair(REFUSALS["the credit balance at zero"]())
    overloaded = NOT_REFUSALS["overloaded 529"]()
    backup.refuse.append(overloaded)

    with pytest.raises(anthropic.APIStatusError) as raised:
        _ask(llm)

    assert raised.value is overloaded
    assert client_mod._KEYS.on_backup is True and client_mod._KEYS.given_up is False
    assert _ask(llm)["answered_by"] == "backup"
    assert len(first.requests) == 1


# --- every path a call takes ---------------------------------------------------------------

def _structured(llm):
    return llm.complete_structured(system="s", user="u", schema={"type": "object"},
                                   model="claude-sonnet-5-5")["answered_by"]


def _text(llm):
    return json.loads(llm.complete_text(system="s", user="u", model="claude-sonnet-5-5"))["answered_by"]


def _tools(llm):
    run = llm.run_tools(system="s", user="u", tools=[{"name": "decide", "input_schema": {"type": "object"}}],
                        final_tool="decide", run_tool=lambda name, args: "", model="claude-sonnet-5-5")
    return run.verdict["answered_by"]


#: `look_twice` and `second_look` were two paths more until the lite and ultra-lean pipelines that called them were deleted
#: on 2026-11-23, and the methods with them.
PATHS = {"structured": _structured, "text": _text, "tools": _tools}


@pytest.mark.parametrize("path", PATHS.values(), ids=PATHS.keys())
def test_every_call_path_fails_over(path):
    """Every request `LLMClient` makes goes through `_create`, so each path is asked once: the
    first request refused on the first key is answered on the backup, unchanged."""
    first, backup, llm = _pair(REFUSALS["spend cap 429"]())

    assert path(llm) == "backup"

    assert len(first.requests) == 1
    assert backup.requests[0] == first.requests[0]


@pytest.mark.parametrize("path", PATHS.values(), ids=PATHS.keys())
def test_every_call_path_answers_on_the_first_key_when_nothing_refuses(path):
    """CONTROL for the test above: the same paths, nothing refused, and the backup never asked."""
    first, backup, llm = _pair()

    assert path(llm) == "first"

    assert backup.requests == [] and first.requests


# --- no backup is the client as it was -----------------------------------------------------

def test_an_unset_backup_raises_the_refusal_as_it_always_did(capsys):
    """THE CONDITION: with no second key everything is as before. The refusal is raised,
    nobody else is asked, nothing is journalled, and the process does not move."""
    error = REFUSALS["spend cap 429"]()
    first = _Seat("first", error)
    llm = LLMClient(Config(), client=first)

    with pytest.raises(anthropic.RateLimitError) as raised:
        _ask(llm)

    assert raised.value is error
    assert len(first.requests) == 1 and len(llm.usage) == 1
    assert _journal(capsys) == []
    assert client_mod._KEYS.on_backup is False


@pytest.mark.parametrize("value", [None, "", "   "])
def test_a_client_built_from_the_environment_has_no_backup_without_the_variable(monkeypatch, value):
    """The engine's client reads the backup where the SDK reads the first key. Absent or blank is
    none — a blank exported name passes a presence check and fails at the vendor."""
    monkeypatch.setenv(PRIMARY, "sk-ant-not-a-real-key")
    if value is None:
        monkeypatch.delenv(BACKUP, raising=False)
    else:
        monkeypatch.setenv(BACKUP, value)

    assert LLMClient(Config())._backup is None


def test_a_client_built_from_the_environment_reads_the_backup_there(monkeypatch):
    """POSITIVE CONTROL for the test above, and the engine's half of the road: `engine_env` writes
    the variable, and this is where the subprocess's client picks it up — on the client's own
    bounds, not the reader seat's."""
    monkeypatch.setenv(PRIMARY, "sk-ant-not-a-real-key")
    monkeypatch.setenv(BACKUP, "sk-ant-not-a-real-backup")

    llm = LLMClient(Config())

    assert isinstance(llm._backup, anthropic.Anthropic)
    handed = llm._backup.api_key == "sk-ant-not-a-real-backup"
    assert handed, "the backup client holds a key other than the variable's"
    # AND THE FIRST KEY STAYS THE SDK'S OWN READ: the backup is a second client, not a replacement.
    first = llm._client.api_key == "sk-ant-not-a-real-key"
    assert first, "the first client holds a key other than the first variable's"
    assert llm._backup.max_retries == llm._client.max_retries == client_mod.MAX_RETRIES
    assert llm._backup.timeout == llm._client.timeout


def test_a_client_handed_its_sdk_does_not_read_a_backup_from_the_environment(monkeypatch):
    """A caller that hands in its own SDK names its own keys (`handler._mechanical_client`): the
    environment does not add one behind its back."""
    monkeypatch.setenv(BACKUP, "sk-ant-not-a-real-backup")

    assert LLMClient(Config(), client=_Seat("first"))._backup is None


# --- no key in any line ----------------------------------------------------------------------

def test_no_key_and_no_vendor_text_reaches_the_journal(monkeypatch, capsys):
    """REAL SDK OBJECTS HOLDING REAL-SHAPED KEYS, built from the environment as the engine's are,
    through a switch and a give-up — the two lines this code writes. Neither key's value, nor the
    vendor's words, is in either."""
    first_key, backup_key = "sk-ant-api03-FIRST-SECRET-0001", "sk-ant-api03-BACKUP-SECRET-0002"
    monkeypatch.setenv(PRIMARY, first_key)
    monkeypatch.setenv(BACKUP, backup_key)
    llm = LLMClient(Config())
    # A KEY IS NEVER COMPARED INSIDE AN `assert`: a failure prints both sides.
    in_play = llm._client.api_key == first_key and llm._backup.api_key == backup_key
    assert in_play, "POSITIVE CONTROL: the keys are in play"
    llm._client.messages = _Seat("first", REFUSALS["the credit balance at zero"]())
    llm._backup.messages = _Seat("backup", REFUSALS["spend cap 429"]())

    with pytest.raises(anthropic.RateLimitError):
        _ask(llm)

    lines = _journal(capsys)
    assert len(lines) == 2, "FLOOR: the switch and the give-up were both journalled"
    leaked = [n for n, line in enumerate(lines) if first_key in line or backup_key in line or "SECRET" in line]
    assert leaked == [], "a key's value reached the journal"
    for line in lines:
        assert _VENDOR_TEXT not in line and "credit balance" not in line.lower(), line


# --- which key paid ---------------------------------------------------------------------------

def test_the_usage_report_counts_the_calls_on_each_key():
    """`llm_calls` has no column for the key, so the run's answer travels in the usage report the
    service stores whole: the refused attempt on the first key and the answer on the backup."""
    from diffox.harness import cli
    from diffox.models import AuditManifest, ReviewOutput

    out = ReviewOutput(findings=[], summary="s", risk_score=0.0,
                       manifest=AuditManifest(manifest_version="3", review_id="r", funnel={}))
    _, _, llm = _pair(REFUSALS["spend cap 429"]())
    _ask(llm)
    _ask(llm)

    report = cli.usage_report(out, llm, Config(), seconds=1.0, lang=None)

    assert report["anthropic_keys"] == {PRIMARY: 1, BACKUP: 2}


def test_a_run_with_no_anthropic_call_names_no_key():
    """`None`, not `{}`: no Anthropic seat ran, which is not a count of zero on each key."""
    from diffox.harness import cli
    from diffox.models import AuditManifest, ReviewOutput

    out = ReviewOutput(findings=[], summary="s", risk_score=0.0,
                       manifest=AuditManifest(manifest_version="3", review_id="r", funnel={}))
    gateway_only = SimpleNamespace(usage=[{"stage": "lens", "cost": 0.1, "provider": "openrouter"}],
                                   dollars=lambda: 0.1)

    assert cli.usage_report(out, gateway_only, Config(), seconds=1.0, lang=None)["anthropic_keys"] is None


# --- the two predicates a caller that WAITS asks (the diary's summary job) ----------------------------------

def test_refuses_organisation_is_what_fails_over_decides_for_an_error_that_did_not_open_a_stream():
    """One derivation, pinned on the whole table: a caller whose client does not retry asks `refuses_organisation` and gets the
    answer `fails_over(exc, retried=True)` gives, so the two cannot drift into two lists of what refuses an organisation."""
    table = {**{f"refusal: {name}": make for name, make in REFUSALS.items()},
             **{f"not a refusal: {name}": make for name, make in NOT_REFUSALS.items()}}
    answers = {}
    for name, make in table.items():
        exc = make()
        answers[name] = refuses_organisation(exc)
        assert answers[name] == fails_over(exc, retried=True), name
    assert all(v for k, v in answers.items() if k.startswith("refusal: ")), "positive control: every refusal is one"
    assert not any(v for k, v in answers.items() if k.startswith("not a refusal: ")), "and no other failure is"
    assert len(answers) == len(REFUSALS) + len(NOT_REFUSALS)


def test_an_ordinary_429_refuses_the_organisation_whether_or_not_the_client_retried():
    """`fails_over` waits for `retried` before it moves a client to the backup on a throttle; `refuses_organisation` has no such
    question because its caller never retried, and a 429 is the organisation's at once."""
    throttle = REFUSALS["rate limit past the retries"]()
    assert refuses_organisation(throttle) and not fails_over(throttle, retried=False) and fails_over(throttle, retried=True)


def test_stream_opened_reads_the_marker_the_client_sets_and_nothing_else():
    exc = anthropic.APIConnectionError(request=_REQUEST)
    assert stream_opened(exc) is False
    setattr(exc, client_mod._OPENED, True)
    assert stream_opened(exc) is True
    assert stream_opened(RuntimeError("not the vendor's")) is False


def test_a_refusal_that_arrived_after_the_stream_opened_still_refuses_the_organisation_and_never_fails_over():
    """The two predicates answer different questions: whether the organisation's answer was a refusal, and whether sending the
    request again could pay twice. The second is `fails_over`'s, and `stream_opened` is how a caller asks it too."""
    exc = REFUSALS["billing 402"]()
    setattr(exc, client_mod._OPENED, True)
    assert refuses_organisation(exc) and stream_opened(exc) and not fails_over(exc, retried=True)
