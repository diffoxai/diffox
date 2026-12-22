from __future__ import annotations

import json
import re
import sys
import threading
import time
from typing import TYPE_CHECKING, Callable, NamedTuple, Optional

from diffox.config import Config
from diffox.llm.call_stage import current_label, current_stage
from diffox.llm.envfile import ANTHROPIC_KEYS, environ_key

if TYPE_CHECKING:  # pragma: no cover - typing only
    # `anthropic` is imported lazily at call time so the package stays importable
    # (and unit-testable against a fake client) without the SDK installed. The
    # annotation below still needs the name to resolve for a type checker, and
    # without this block it resolves to nothing — a linter reads it as an
    # undefined name and a reader cannot tell whether the lazy import is
    # deliberate.
    import anthropic

# Only these models accept adaptive thinking + output_config.effort.
# claude-haiku-4-5 rejects both, so we omit them there.
#
# 🔴 AN ID MISSING HERE IS SENT WITH NO THINKING AND NO EFFORT, SILENTLY. The 5.5 pair
# was absent, so a `claude-sonnet-5-5` seat at medium and at high would have been one
# arm; the corpus arms that measured it on 2026-09-30 had to widen this set themselves.
_EFFORT_MODELS = frozenset({
    "claude-haiku-5-5",
    "claude-opus-4-8",
    "claude-opus-5",
    "claude-opus-5-5",
    "claude-sonnet-5",
    "claude-sonnet-5-5",
    "claude-sonnet-5-6",
})

#: The SDK's own retry budget, for the statuses it retries (408, 409, 429 and every 5xx,
#: 529 "Overloaded" among them). Its default of 2 lost a whole lens on 2026-09-30: a
#: Sonnet 5.5 fold call was refused on all three attempts and the review went on a finder
#: short. The SDK backs off 0.5, 1, 2, 4, 8, 8 s (less up to a quarter of jitter), so six
#: retries wait out about twenty seconds of overload, unless the vendor names its own wait.
MAX_RETRIES = 6

#: What this client writes in a ledger row's `provider` column: the vendor itself, since nothing
#: routes its calls. The hosted service calls this client's rows Anthropic's share by this word,
#: so the writer and the reader take it from here.
ANTHROPIC_PROVIDER = "anthropic"

_PRIMARY, _BACKUP = ANTHROPIC_KEYS

#: The stop reason of a billed 200 whose output never matched the schema it was held to (`strict`, `output_config.format`),
#: which the 5.6 models answer with. Its content is to be discarded: a tool call in it can be cut short, and read as a
#: decision it would be a review with comments missing and nothing said. Sending the same request again can succeed.
SCHEMA_FAILED = "schema_enforcement_failed"

#: The statuses that refuse the KEY'S ORGANIZATION whatever the request says: 401
#: `authentication_error`, 402 `billing_error`, 403 `permission_error`, and 429
#: `rate_limit_error` — the monthly spend cap, or a rate limit that outlived the SDK's own
#: retries (`MAX_RETRIES`). Limits and caps are the organization's and shared by every key
#: in it (https://platform.claude.com/docs/en/api/rate-limits), and the backup is another
#: organization's key with buckets of its own.
_ORGANIZATION_REFUSES = frozenset({401, 402, 403, 429})

#: What makes a 400 an organization's limit and not a bad request, matched lower-cased:
#: "You have reached your specified (workspace) API usage limits", a spend limit somebody
#: set, and "credit balance is too low", the balance at zero (the answer the live key gave
#: when it ran dry on 2026-10-15). 🔴 A MESSAGE MATCH, BECAUSE NOTHING ELSE TELLS THEM
#: APART: both are `invalid_request_error` 400s, the same status and type as a request
#: that is malformed — which must NOT fail over, being as bad on either key — and the
#: vendor gives them no `error_code`. The shortest fragment each wording keeps is matched,
#: so a reworded sentence around it still counts.
_LIMIT_400 = ("api usage limits", "credit balance")

#: The shape of a code a journal line may repeat (`enforced_spend_limit_reached`).
_ERROR_CODE = re.compile(r"[a-z0-9_]{1,64}")

#: The spend cap's own code on its 429 (`error.details.error_code`): the one 429 that waiting does not fix until the month
#: turns, so the one that fails over whether or not the client retried it (`fails_over`'s `retried`).
_SPEND_CAP = "enforced_spend_limit_reached"

#: The attribute `LLMClient._send` marks an error with when it was raised AFTER the stream opened — the request was accepted
#: and may have been generated and billed, so sending it again would pay twice. Marked on the error itself, which is the
#: one object per call, so two threads on one client cannot read each other's.
_OPENED = "_diffox_stream_opened"


def fails_over(exc: BaseException, *, retried: bool) -> bool:
    """Whether `exc` says the KEY'S ORGANIZATION cannot serve this call, so the backup key's
    organization might — the one predicate the failover asks (`LLMClient._create`).

    The rule: a reason waiting will not fix. Getting it wrong costs both ways, as the judgment
    seat's `hands_over` listed for its own two transports: too narrow and a call dies with a
    working key in hand; too wide and a bad request is paid for twice and the error the operator
    reads is the backup's. So these do NOT fail over: an ordinary 400 (a bad request is bad on
    both keys), 404, 413, every 5xx and 529 overloaded (the vendor's shared infrastructure; the
    SDK retries those), an error inside a stream that opened (it carries the stream's own 200),
    and any failure that is not a vendor's answer at all — a timeout, a lost connection, a bug
    of ours.

    AN ORDINARY RATE LIMIT ONLY ONCE THE CLIENT HAS WAITED IT OUT (`retried`). A 429 that is not the spend cap is a
    throttle of seconds, and the SDK's retries are the waiting: past them, the organization is out of budget for now and
    the backup's has its own. A client that does not retry — the reader seat, `max_retries=0` — would otherwise move the
    whole process to the backup's organization on one busy second, and the process stays there. So its ordinary 429 is
    raised as it always was, and only the spend cap's (`_SPEND_CAP`) fails over from it. And AN ERROR RAISED AFTER THE
    STREAM OPENED never fails over, whatever its status (`_OPENED`): the request was accepted, and sending it again could
    pay for it twice — said here, and not left to the status an open stream's error happens to carry. `retried` HAS NO
    DEFAULT: either one would answer for a caller that never said whether its client waited, so a caller that forgets is
    a `TypeError` in its own tests and not a quiet failover.

    `False`, never an `ImportError`, without the SDK installed: nothing raised then was the
    SDK's, and this module stays importable without it."""
    try:
        from anthropic import APIStatusError  # noqa: PLC0415 - lazily, like the client
    except ImportError:
        return False
    if not isinstance(exc, APIStatusError) or getattr(exc, _OPENED, False):
        return False
    if exc.status_code == 429:
        return retried or _error_code(exc) == _SPEND_CAP
    if exc.status_code in _ORGANIZATION_REFUSES:
        return True
    if exc.status_code != 400:
        return False
    message = _error_field(exc, "message")
    return isinstance(message, str) and any(part in message.lower() for part in _LIMIT_400)


def stream_opened(exc: BaseException) -> bool:
    """Whether `exc` was raised AFTER the stream opened: the vendor accepted the request, so the call may have been generated and
    billed, and sending it again would pay twice. The marker `_send` sets (`_OPENED`), read in one place."""
    return bool(getattr(exc, _OPENED, False))


def refuses_organisation(exc: BaseException) -> bool:
    """Whether `exc` is an answer that refuses the KEY'S ORGANIZATION whatever the request says: 401, 402, 403 and 429, and the two
    400s that carry a limit's wording (`_LIMIT_400`: a spend limit somebody set, a credit balance at zero). It is what
    `fails_over(exc, retried=True)` decides for an error that did not open a stream, said once so a caller that waits instead of
    failing over (the diary's summary job, whose client does not retry) asks the same question and keeps no list of its own.
    `False`, never an `ImportError`, without the SDK installed. It does not read `stream_opened`: whether an opened error is worth
    waiting for is the caller's decision, `fails_over` having made its own."""
    try:
        from anthropic import APIStatusError  # noqa: PLC0415 - lazily, like the client
    except ImportError:
        return False
    if not isinstance(exc, APIStatusError):
        return False
    if exc.status_code in _ORGANIZATION_REFUSES:
        return True
    if exc.status_code != 400:
        return False
    message = _error_field(exc, "message")
    return isinstance(message, str) and any(part in message.lower() for part in _LIMIT_400)


#: THE TWO WAYS A VENDOR REFUSES THE KEY ITSELF, AS A READER ACTS ON THEM (2026-11-25, step 4 of the own-key program): the
#: key is not accepted (`refused`: 401 `authentication_error`, 403 `permission_error`) — check it, or save another; or its
#: organisation has nothing left to spend (`no_credit`: 402 `billing_error`, and the two 400s whose wording is a spent
#: balance or a spend limit, `_LIMIT_400`, and the spend cap's 429, `_SPEND_CAP`) — add credit. The engine exits with one
#: code for each (`harness/cli.KEY_REFUSAL_EXITS`) and the hosted worker says it on the pull request of a review that ran
#: on the account's own key.
KEY_REFUSED, KEY_NO_CREDIT = "refused", "no_credit"
KEY_REFUSALS = (KEY_REFUSED, KEY_NO_CREDIT)


def key_refusal(exc: BaseException) -> Optional[str]:
    """`KEY_REFUSED` or `KEY_NO_CREDIT` when `exc` — or an error it was raised from or during (`__cause__`, `__context__`)
    — is the vendor refusing the key itself (`KEY_REFUSALS` says which statuses), else `None`: an ordinary rate limit that
    outlived the retries, a 5xx, a bad request, a lost connection, anything that is not the vendor's answer about the key.

    BY `refuses_organisation`'S OWN PREDICATES, never a second list of statuses: what fails over to the operator's backup and
    what is said to a customer about their key are one set, split in two by what the reader can do. An ordinary 429 is in
    `refuses_organisation` only for a client that waited it out, and here it is never the key's: waiting is what fixes it.
    AN ERROR RAISED AFTER THE STREAM OPENED is not a refusal of the key either (`stream_opened`): the vendor accepted the
    request. `None`, never an `ImportError`, without the SDK."""
    seen: set = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        said = _key_refusal_of(exc)
        if said is not None:
            return said
        exc = exc.__cause__ or exc.__context__
    return None


def _key_refusal_of(exc: BaseException) -> Optional[str]:
    """`key_refusal` for one error, its chain not followed. An error of ANOTHER VENDOR'S client says it itself, in
    `diffox_key_refusal` (`openai_platform.OpenAIError`): that client decides by its vendor's statuses and codes, and this
    reads the answer, so one predicate still names the refusal whichever vendor made it."""
    said = getattr(exc, "diffox_key_refusal", None)
    if said in KEY_REFUSALS:
        return None if stream_opened(exc) else said
    if stream_opened(exc) or not refuses_organisation(exc):
        return None
    status = exc.status_code  # `refuses_organisation` answered for an `APIStatusError`, which carries one
    if status in (401, 403):
        return KEY_REFUSED
    if status == 429:
        return KEY_NO_CREDIT if _error_code(exc) == _SPEND_CAP else None
    return KEY_NO_CREDIT


def _error_field(exc, name: str):
    """`error.<name>` from the vendor's JSON body, or `None` when the body has no such field."""
    body = getattr(exc, "body", None)
    error = body.get("error") if isinstance(body, dict) else None
    return error.get(name) if isinstance(error, dict) else None


def _error_code(exc) -> Optional[str]:
    """`error.details.error_code` — `enforced_spend_limit_reached` on the spend cap's 429 — or
    `None` when the body names none, or names one that is not shaped like a code."""
    details = _error_field(exc, "details")
    code = details.get("error_code") if isinstance(details, dict) else None
    return code if isinstance(code, str) and _ERROR_CODE.fullmatch(code) else None


def _refusal(exc) -> str:
    """`RateLimitError, HTTP 429, enforced_spend_limit_reached`: what a journal line says of a
    refusal. THE CLASS, THE STATUS AND THE CODE, NEVER THE MESSAGE: the SDK's `str(exc)` is the
    whole body, the vendor's text, which this codebase journals nowhere
    (`handler._change_sentence`'s convention). No key is in any of the three."""
    code = _error_code(exc)
    return ", ".join([type(exc).__name__, f"HTTP {exc.status_code}", *([code] if code else [])])


class _KeyChoice:
    """Which of `ANTHROPIC_KEYS` this PROCESS sends its calls on: one object (`_KEYS`), shared
    by every `LLMClient` in the process, because the rule is the process's — from the
    first refusal on, the process stays on the second key. The reader seat builds a client
    per stage (`handler._mechanical_client`), so a choice held per client would ask a
    refusing organization again on every stage, and journal each one.

    THREE STATES, AND THEY ONLY MOVE FORWARD: the first key with the backup armed; the
    backup; the first key again, the backup given up on. The third is a backup that refused
    before it ever answered — its organization cannot serve either (on 2026-10-23 it sat at
    its spend cap until 2026-11-01). Staying on it would hold a long-lived worker on a dead
    key until a restart because the first key once ran out of rate-limit budget past the SDK's
    retries (an ordinary 429 moves nothing on a client that does not retry, `fails_over`'s
    `retried`); going back and forth would ask a dead organization once per call. So the process goes back once and does not ask
    again. A backup that HAS answered keeps the process, whatever it answers later.

    ONE JOURNAL LINE PER MOVE, written under the lock, so a wave of calls refused together
    reads as one switch (the wave it was written for was the lens engine's parallel lens
    calls, deleted on 2026-11-24)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        """A process's first state. The suite runs many processes' worth of tests in one, so
        `tests/conftest.py` calls this after every test."""
        with self._lock:
            self.on_backup = False
            self.given_up = False
            self.answered = False

    def switch(self, exc: BaseException) -> bool:
        """Whether a call the first key's organization refused goes to the backup. The first
        caller moves the process and journals it; a later one finds it moved."""
        with self._lock:
            if self.given_up:
                return False
            if not self.on_backup:
                self.on_backup = True
                print(f"diffox: {_PRIMARY}'s organization refused a call ({_refusal(exc)}); "
                      f"it is sent again on {_BACKUP}, the backup key, and this process "
                      f"stays on {_BACKUP}", file=sys.stderr)
            return True

    def backup_refused(self, exc: BaseException, *, retried: bool) -> None:
        """A call on the backup failed. Its organization refusing it (`fails_over`) before the
        backup ever answered sends the process back to the first key, for good."""
        if not fails_over(exc, retried=retried):
            return
        with self._lock:
            if not self.on_backup or self.answered:
                return
            self.on_backup, self.given_up = False, True
            print(f"diffox: {_BACKUP}'s organization refused the call too ({_refusal(exc)}) "
                  f"before it answered any; this process goes back to {_PRIMARY} and does "
                  f"not ask {_BACKUP} again", file=sys.stderr)

    def backup_answered(self) -> None:
        with self._lock:
            self.answered = True


_KEYS = _KeyChoice()


def _retries(sdk) -> bool:
    """Whether `sdk` retries a rate limit before it raises — the SDK's own `max_retries`, read off the client the call went
    out on (`fails_over`'s `retried`). A client that names none is taken as one that does not: the narrower answer, which
    raises an ordinary 429 rather than moving the process."""
    return (getattr(sdk, "max_retries", 0) or 0) > 0


class AnthropicRate(NamedTuple):
    """One model's list prices, $ per million tokens.

    ALL FOUR RATES PER MODEL, not input and output with fixed cache multipliers: the
    vendor bills a cache hit at 0.10x input on most models, 0.05x on Claude Opus 5.5 and
    0.025x on Claude Fable 5.1 and Mythos 5.1, so no multiplier holds across rows.
    `cache_write` is the 5-minute write, the only one this client sends
    (`cache_control: ephemeral`).
    """

    input: float
    cache_write: float
    cache_read: float
    output: float

    def cost(self, *, uncached: int, cache_write: int, cache_read: int,
             output: int) -> float:
        """One call's dollars at these rates — the one formula, for `call_cost`."""
        return (uncached * self.input + cache_write * self.cache_write
                + cache_read * self.cache_read + output * self.output) / 1e6


#: Read 2026-10-08 from https://platform.claude.com/docs/en/about-claude/pricing.md, the
#: vendor's own table (Sonnet 5.5's cache read fell from $0.20 to $0.10 that week, and every
#: pull request's audit went red until this row followed). Opus was priced at three times its
#: real rate for a year because nothing compared the constant to the vendor, and Sonnet 5
#: read 1.5x high after a scheduled increase was cancelled. A dated snapshot id is priced by
#: its base model's row.
PRICE_BY_MODEL: dict[str, AnthropicRate] = {
    "claude-sonnet-5-6": AnthropicRate(2.0, 2.5, 0.1, 10.0),  # read 2026-12-22, same page
    "claude-sonnet-5-5": AnthropicRate(2.0, 2.5, 0.1, 10.0),
    "claude-opus-5-5": AnthropicRate(4.0, 5.0, 0.2, 20.0),
    "claude-sonnet-5": AnthropicRate(2.0, 2.5, 0.2, 10.0),
    "claude-opus-5": AnthropicRate(5.0, 6.25, 0.5, 25.0),
    "claude-opus-4-8": AnthropicRate(5.0, 6.25, 0.5, 25.0),
    "claude-opus-4-5": AnthropicRate(5.0, 6.25, 0.5, 25.0),
    "claude-opus-4-5-20251101": AnthropicRate(5.0, 6.25, 0.5, 25.0),
    "claude-haiku-4-5": AnthropicRate(1.0, 1.25, 0.1, 5.0),
    "claude-haiku-5-5": AnthropicRate(0.10, 0.125, 0.01, 0.50),
}

#: A model the vendor prices BY PROMPT LENGTH: (threshold, the rate every token of a longer
#: request pays). Read 2026-10-15 from the same page: "A request's prompt length counts all of
#: its input tokens, including cache reads and cache writes. Each request is priced on its own:
#: a request over the threshold pays the higher prices" — output included. A table of its own
#: and not two more fields on `AnthropicRate`: an earlier research harness, outside the
#: package, zipped every row's four rates, and a fifth field would have broken the one place
#: that over-reported on purpose.
LONG_PROMPT_RATE: dict[str, tuple[int, AnthropicRate]] = {
    "claude-haiku-5-5": (100_000, AnthropicRate(0.50, 0.625, 0.05, 2.50)),
}


def call_cost(model: str, *, uncached: int, cache_write: int, cache_read: int,
              output: int) -> Optional[float]:
    """What one call cost in dollars, or `None` when `model` has no row.

    `None` AND NOT A GUESS. The research harness bills an unknown model at the top tier
    so that it over-reports; a customer's price is derived from this figure, and a guess
    in either direction is a wrong bill. `RoutingClient.dollars()` carries the `None`
    through, and the service prices such a review at the floor.
    """
    if model not in PRICE_BY_MODEL:
        return None
    rate = PRICE_BY_MODEL[model]
    tier = LONG_PROMPT_RATE.get(model)
    if tier is not None and uncached + cache_write + cache_read > tier[0]:
        rate = tier[1]
    return rate.cost(uncached=uncached, cache_write=cache_write,
                     cache_read=cache_read, output=output)


_ABSENT = object()


def _billed_parts(usage) -> Optional[tuple[int, int, int, int]]:
    """(uncached, cache write, cache read, output) as the vendor reported them, or `None`
    when it did not report all four — UNMEASURED, because an unmeasured call priced at
    zero would read as a free one.

    The SDK's `Usage` always carries the four, `input_tokens` and `output_tokens` as
    required ints. The two cache counts are `Optional` and `None` when the response
    omits them, which a request that used no cache does: that `None` is a zero. An
    attribute that is not there at all is a different fact — nothing reported it — and
    only a stand-in client, or an SDK older than caching, has one missing.
    """
    if usage is None:
        return None
    uncached = getattr(usage, "input_tokens", None)
    output = getattr(usage, "output_tokens", None)
    cache_write = getattr(usage, "cache_creation_input_tokens", _ABSENT)
    cache_read = getattr(usage, "cache_read_input_tokens", _ABSENT)
    if uncached is None or output is None or cache_write is _ABSENT or cache_read is _ABSENT:
        return None
    return uncached, cache_write or 0, cache_read or 0, output


class ToolRun(NamedTuple):
    """What `LLMClient.run_tools` came back with.

    `verdict` is the final tool's input, and `None` when the model never called it — a reply
    with no tool, a refusal, a reply cut at `max_tokens` (a tool block in a cut reply may carry
    a truncated input, so it is never read as a decision), a second reply in a row that failed its
    schema (`SCHEMA_FAILED`), or the turn cap. `seen` is every
    tool result handed back to the model, in order, `{tool, input, output}`; `calls` counts the
    tool requests, the refused ones over the budget included; `stop` is the last stop reason,
    or `"turn_limit"`.
    """

    verdict: Optional[dict]
    seen: list
    calls: int
    stop: Optional[str]


class TruncatedResponse(RuntimeError):
    """The model ran out of output budget before finishing its answer.

    `max_tokens` is shared between reasoning and the answer, and `thinking:
    adaptive` at effort=high uses a lot of it. Measured on the first real finder
    calls: reasoning consumed 8.7k-16k tokens and one call hit the 16000 cap. That
    produces two different crashes from one cause, and neither says what happened:

    * the cap lands during thinking -> no text block at all -> `next(...)` raised
      StopIteration, which inside a generator expression is especially opaque;
    * the cap lands mid-JSON -> a truncated text block -> json.loads raised
      JSONDecodeError with a column number and no hint that the response was cut.

    Neither is reachable with a fake client, which is why 829 tests never saw it.
    Named so callers can tell "the model was interrupted" apart from "the model
    answered badly" — the first is retryable with a larger budget, the second is not.
    """


class LLMClient:
    #: Can one call's cache write be READ by a sibling that differs only after the
    #: prefix? True here: `_build_system` puts `cache_prefix` first in the system
    #: turn under a single `cache_control: ephemeral` breakpoint, and Anthropic's
    #: prefix caching serves everything ahead of the first varying byte.
    #:
    #: A property of the VENDOR'S CACHING MECHANISM rather than of a review, which is
    #: why it lives on the client and not in `Config`; `GeminiClient` answers False and
    #: `RoutingClient.prefix_cache_is_shared` asks the seat. Its reader was the lens
    #: engine's ensemble (`hunt/ensemble.run_ensemble`, deleted on 2026-11-24), which
    #: serialised its first lens call to turn N cache writes into one; no stage the look
    #: runs asks it. It stays with the other clients' answers to the same question, which
    #: are kept for the providers a later program brings back.
    prefix_cache_is_shared = True

    def __init__(self, config: Config, client: Optional["anthropic.Anthropic"] = None, *,
                 backup: Optional["anthropic.Anthropic"] = None, api_key: Optional[str] = None) -> None:
        self.config = config  # PUBLIC: `_base_kwargs` and the stages that hold the client read its models from here

        if client is not None and api_key is not None:
            raise ValueError("a client is built on the SDK it is handed or on the key it is handed, not both")
        if client is None:
            import anthropic

            # 180s hard cap per stream so a hung socket cannot freeze an eval
            # worker overnight (graph A/B left a zombie child after join timeout).
            # ONE SET OF BOUNDS FOR BOTH KEYS: the backup answers the same calls.
            bounds = dict(timeout=180.0, max_retries=MAX_RETRIES)
            if api_key is not None:
                # 🔴 A KEY HANDED IN IS THE ONLY KEY, AND THE ENVIRONMENT IS NOT READ FOR A SECOND ONE. It is
                # somebody's own (a customer's, stored for their installation), and the backup in this process's
                # environment is the operator's: behind a customer's key it would answer, on the operator's bill,
                # every call that customer's organization refuses, and the switch that moves a process to its
                # backup is one object for everybody in it (`_KeyChoice`). A client with no backup never asks
                # that object anything. `backup=` handed in beside a key is the caller's own word and is kept.
                client = anthropic.Anthropic(api_key=api_key, **bounds)
            else:
                client = anthropic.Anthropic(**bounds)
                # THE BACKUP IS READ WHERE THE SDK READS THE FIRST KEY: from the environment,
                # which the hosted service writes for the engine's subprocess. Only for
                # a client built here — a caller that hands in its own SDK names its own keys
                # (`handler._mechanical_client`). Blank is absent, as everywhere a key is read, and asked
                # of `environ_key`, the one reading `load_env` asks too.
                key = environ_key(_BACKUP)
                if backup is None and key:
                    backup = anthropic.Anthropic(api_key=key, **bounds)
        self._client = client
        #: The SDK on the backup key, or `None` — and `None` is the client as it was before
        #: there was a backup: a refused call is raised and nobody else is asked (`_create`).
        self._backup = backup
        #: One row per call, successful or not — see `_row`. PUBLIC for the same reason
        #: every client's is: `RoutingClient.usage_rows()` and `dollars()` read it.
        self.usage: list[dict] = []

    @staticmethod
    def _build_system(system: str, cache_prefix: Optional[str]):
        if cache_prefix is None:
            return system
        # Shared-prefix cache: stable prefix marked ephemeral, volatile suffix after.
        return [
            {
                "type": "text",
                "text": cache_prefix,
                "cache_control": {"type": "ephemeral"},
            },
            {"type": "text", "text": system},
        ]

    @staticmethod
    def _build_user(user: str, cache_user: bool):
        """The user turn, optionally marked as a cache breakpoint.

        A SECOND, INDEPENDENT breakpoint from `cache_prefix`, which marks a stable block
        prepended to the SYSTEM prompt. This one marks the USER turn, for a caller whose
        repeated block is the question rather than the instructions. Its caller was the
        lens engine's K2 skeptic (deleted on 2026-11-24); the parameter stays because
        every client takes it (`RoutingClient.complete` hands it to whichever seat it
        picks, the gateway and Gemini clients included), and `False` sends the turn as it
        always was.
        """
        if not cache_user:
            return user
        return [{
            "type": "text",
            "text": user,
            "cache_control": {"type": "ephemeral"},
        }]

    def _base_kwargs(self, system, user, model, effort, cache_prefix, *,
                     cache_user: bool = False, think: bool = True,
                     max_tokens: Optional[int] = None):
        model = model or self.config.finder_model
        if max_tokens is None:
            max_tokens = getattr(self.config, "max_tokens", 32000)
        # NO STAGE HAS A CEILING OF ITS OWN SINCE 2026-11-25 (step 8 of the one-engine removal): `K2_MAX_TOKENS` capped
        # the lens engine's K2 skeptic calls, read here from the stage `k2_adversarial` declared, and no stage the look
        # runs declares that one; the engine was deleted on 2026-11-24.
        kwargs = {
            "model": model,
            "max_tokens": max_tokens,
            "system": self._build_system(system, cache_prefix),
            "messages": [{"role": "user", "content": self._build_user(user, cache_user)}],
        }
        # 🔴 `think=False` IS `thinking: {"type": "disabled"}`, NOT AN ABSENT KEY. An absent `thinking` key is
        # the model's own default, and on Haiku 5.5 that default thinks: measured on one translation prompt
        # (2026-11-03), 1777 output tokens and a thinking block with no key, 611 and none with
        # `{"type": "disabled"}`, 1354 with effort low. One production translation call ran to 64,000 output
        # tokens under it. No `output_config` effort goes with it (`complete_text` deletes the then-empty
        # `output_config`, so leaving the key out would raise `KeyError` there).
        #
        # ONLY AN ID IN `_EFFORT_MODELS` is sent the key: the ids outside it take neither `thinking` nor effort
        # today (see the set), so their request stays byte-identical.
        if model in _EFFORT_MODELS:
            if think:
                kwargs["thinking"] = {"type": "adaptive"}
                kwargs["output_config"] = {"effort": effort or self.config.effort}
            else:
                kwargs["thinking"] = {"type": "disabled"}
                kwargs["output_config"] = {}
        else:
            kwargs["output_config"] = {}
        return kwargs

    def _create(self, kwargs: dict):
        """One request, on the key this process calls on — and the same request ONCE MORE, on
        the backup, when the first key's organization refused it (`fails_over`).

        THE FAILOVER IS A BACKUP KEY: every call goes out on the first key; a call its
        organization cannot serve is sent again at once on the second, and the process stays
        there (`_KeyChoice`). Every request this client makes comes through here — a structured
        answer, text, each turn of a tool loop, both looks at a unit — so every path fails over
        alike. A refusal is a status the vendor answers the REQUEST with, so the SDK raises it
        where it sends the request, before anything was generated: the request is never paid
        twice. When the backup fails too, ITS error is raised, so a caller handles what it
        always handled; the first key's refusal stays on as that error's `__context__` and as a
        row in `usage`.
        """
        backup = self._backup
        on_backup = backup is not None and _KEYS.on_backup
        try:
            response = self._send(backup if on_backup else self._client,
                                  _BACKUP if on_backup else _PRIMARY, kwargs)
        except Exception as exc:
            if on_backup:
                _KEYS.backup_refused(exc, retried=_retries(backup))
                raise
            if backup is None or not fails_over(exc, retried=_retries(self._client)) or not _KEYS.switch(exc):
                raise
            try:
                response = self._send(backup, _BACKUP, kwargs)
            except Exception as again:
                _KEYS.backup_refused(again, retried=_retries(backup))
                raise
            on_backup = True
        if on_backup:
            _KEYS.backup_answered()
        return response

    def _send(self, sdk, key_name: str, kwargs: dict):
        """One request on one key, always streamed.

        Not an optimisation — a requirement. The SDK refuses a non-streaming
        request whose `max_tokens` could take it past ten minutes:

            ValueError: Streaming is required for operations that may take
            longer than 10 minutes.

        And `max_tokens` has to be large, because it is shared with reasoning and
        `thinking: adaptive` at effort=high spends most of it. So the budget the
        finder needs and the non-streaming path are mutually exclusive; streaming
        is the only configuration where both hold. `get_final_message()` returns
        the same assembled message a non-streaming call would, usage included, so
        nothing downstream changes.
        """
        started, started_at = time.monotonic(), time.time()
        # `response` IS KEPT FOR THE ERROR PATH: a stream that delivered its final message
        # and then failed to close has a bill the vendor reported, and the row keeps it.
        opened, response = False, None
        try:
            with sdk.messages.stream(**kwargs) as stream:
                # The SDK sends the request in `__enter__` and returns once the vendor
                # has answered with a stream, so reaching this line means it accepted.
                opened = True
                response = stream.get_final_message()
        except Exception as exc:
            # A DEAD CALL IS A ROW, NOT A GAP, and what it cost depends on WHEN it died.
            # Refused before the stream opened — a status error after the SDK's retries,
            # a connection that never answered — nothing was generated: zero tokens and
            # zero cost, `gemini._attempt_row`'s convention. Lost after it opened, the
            # vendor may have billed what it generated and nothing here saw the count, so
            # the row says unmeasured instead of free. Either way the time and the class
            # of the failure are real, and the error still goes on to the caller.
            self.usage.append(self._row(kwargs, started, started_at, response=response,
                                        outcome="error", reason=type(exc).__name__,
                                        opened=opened, key_name=key_name))
            if opened:
                try:
                    setattr(exc, _OPENED, True)
                except AttributeError:  # an exception type that takes no attributes was not the SDK's
                    pass
            raise
        self.usage.append(self._row(kwargs, started, started_at, response=response,
                                    opened=True, key_name=key_name))
        return response

    @staticmethod
    def _first_text(response) -> str:
        for block in response.content:
            if block.type == "text":
                return block.text
        raise TruncatedResponse(
            f"response carried no text block (stop_reason="
            f"{getattr(response, 'stop_reason', None)!r}, blocks="
            f"{[b.type for b in response.content]}) — the output budget was spent "
            f"before the answer began"
        )

    @staticmethod
    def _row(kwargs: dict, started: float, started_at: float, *, response=None,
             opened: bool, outcome: str = "ok", reason: Optional[str] = None,
             key_name: Optional[str] = None) -> dict:
        """One ledger row, in the column set every reader indexes (`gemini.py`'s).

        * `input` is the WHOLE prompt, as on every other vendor's row, and `cached` the
          part read from the cache. Anthropic reports the parts apart (`input_tokens`
          excludes both cache counts), so the uncached part and the cache write keep
          columns of their own and the cost is computed from all three.
        * `thoughts` is `None`: the vendor counts thinking inside `output_tokens` and
          reports no split, and a measurement nobody made is `None`, never `0`.
        * `slept` is `None` for the same reason: the SDK retries inside the call (see
          `MAX_RETRIES`) and reports neither how often nor how long it waited, so that
          wait is inside `seconds` and unmeasured on its own. `attempt` is this client's
          own attempt index, and it makes exactly one — the column is `NOT NULL`.
        * `cache_read`, `stop_reason`, `max_tokens` and `effort` are the names an
          earlier research harness gave the same facts, kept so the eval tools that
          read them keep working on the one ledger.
        * `provider`, `served` and `started_at` are `openrouter.py`'s: who served the
          weights (here always the vendor itself), which weights, and when.
        * `key_name` is WHICH KEY THE REQUEST WENT OUT ON — the variable's name from
          `ANTHROPIC_KEYS`, never its value — and so which organization was billed for it.
          `llm_calls` has no column for it: the run's count per key travels in the usage
          report (`harness/cli.usage_report`'s `anthropic_keys`), which the service stores
          whole. `None` on a row nobody named a key for.
        """
        model = kwargs.get("model")
        if response is None and not opened:
            # REFUSED BEFORE THE STREAM OPENED: nothing was generated, whatever the model.
            parts: Optional[tuple] = (0, 0, 0, 0)
            cost: Optional[float] = 0.0
        else:
            # Lost after it opened (no response at all), or answered: the bill is what the
            # vendor reported, and `None` wherever it reported nothing.
            parts = None if response is None else _billed_parts(getattr(response, "usage", None))
            cost = None if parts is None else call_cost(
                model, uncached=parts[0], cache_write=parts[1], cache_read=parts[2],
                output=parts[3])
        uncached, cache_write, cache_read, output = parts or (None, None, None, None)
        finish = getattr(response, "stop_reason", None)
        return {
            "model": model,
            "provider": ANTHROPIC_PROVIDER,
            "key_name": key_name,
            "served": getattr(response, "model", None),
            "input": None if parts is None else uncached + cache_write + cache_read,
            "output": output,
            "thoughts": None,
            "cached": cache_read,
            "uncached_input": uncached,
            "cache_write": cache_write,
            "cache_read": cache_read,
            "finish": finish,
            "stop_reason": finish,
            "blocks": [b.type for b in getattr(response, "content", None) or []],
            "max_tokens": kwargs.get("max_tokens"),
            "effort": (kwargs.get("output_config") or {}).get("effort"),
            "stage": current_stage(),
            "label": current_label(),
            # the judgment seat's two values (deleted with it on 2026-11-23), decided by whether there IS a cost:
            # "table" when the table priced the call (or a refused call cost a known zero), "missing" when
            # nothing could — no count, or a model the table has no row for. "table" beside
            # a `None` cost would claim a source for a price nobody computed.
            "cost_source": "table" if cost is not None else "missing",
            "cost": cost,
            "seconds": round(time.monotonic() - started, 3),
            "started_at": started_at,
            "attempt": 0,
            "slept": None,
            "outcome": outcome,
            "reason": reason,
        }

    def dollars(self) -> Optional[float]:
        """What this client's calls cost, or `None` when any call could not be priced —
        a model with no row in `PRICE_BY_MODEL`, or a call whose usage nobody saw (an
        answer without it, or a stream lost after it opened).

        WHY THE BASE CLIENT PRICES ITSELF. `RoutingClient.dollars()` refuses to total a
        review when a route cannot price itself, and the hosted service prices every
        review from that total (`usage.json`'s `dollars`). A `claude-` seat that could
        not answer would run and never be billed for anything but the floor. The rates
        are `PRICE_BY_MODEL`'s, audited against the vendor.
        """
        costs = [row["cost"] for row in self.usage]
        if any(cost is None for cost in costs):
            return None
        return float(sum(costs))

    def complete_structured(
        self,
        *,
        system: str,
        user: str,
        schema: dict,
        model: Optional[str] = None,
        effort: Optional[str] = None,
        cache_prefix: Optional[str] = None,
        cache_user: bool = False,
        think: bool = True,
        max_tokens: Optional[int] = None,
    ) -> dict:
        """One answer in `schema`. `think=False` and `max_tokens` are `complete_text`'s: the default call is
        what it always was."""
        kwargs = self._base_kwargs(system, user, model, effort, cache_prefix,
                                   cache_user=cache_user, think=think, max_tokens=max_tokens)
        kwargs["output_config"]["format"] = {"type": "json_schema", "schema": schema}
        return self._parse_answer(self._create(kwargs), kwargs)

    def _parse_answer(self, response, kwargs: dict) -> dict:
        if getattr(response, "stop_reason", None) == SCHEMA_FAILED:
            # RAISED BEFORE THE TEXT IS READ: it can parse and still not be the schema's. A `ValueError`, which is what
            # unparsable JSON raises below, so every caller already answers for it.
            raise ValueError(f"the answer did not match its schema (stop_reason={SCHEMA_FAILED!r})")
        text = self._first_text(response)
        try:
            return json.loads(text)
        except ValueError as exc:
            # Constrained generation cannot emit invalid JSON, so unparsable output
            # means the stream was cut. Reported as truncation rather than as a
            # decode error, because the two call for different responses: a larger
            # budget versus a different prompt.
            if getattr(response, "stop_reason", None) == "max_tokens":
                raise TruncatedResponse(
                    f"answer cut off at max_tokens={kwargs['max_tokens']} "
                    f"({len(text)} chars of JSON emitted)"
                ) from exc
            raise

    def run_tools(
        self,
        *,
        system: str,
        user: str,
        tools: list,
        final_tool: str,
        run_tool: "Callable[[str, dict], str]",
        model: Optional[str] = None,
        effort: Optional[str] = None,
        max_tool_calls: int = 8,
        max_tokens: Optional[int] = None,
        nudges: int = 0,
        nudge: Optional[str] = None,
        text_answer: Optional[str] = None,
    ) -> ToolRun:
        """A model that reads through `tools` until it calls `final_tool`; one metered row per request.

        A MANUAL LOOP, `tool_choice` left at auto: forcing a tool is a 400 on the 5.5 and 5.6 models, so
        the prompt asks for `final_tool` and the loop ends when it arrives. Every request goes
        through `_create`, so each is one ledger row under the caller's `call_stage`, priced like
        any other call. The assistant turn goes back EXACTLY as it came, thinking blocks
        included: a thinking block is bound to the turn that produced it. Automatic prompt
        caching (`cache_control` on the request) serves the growing transcript from the cache.

        `run_tool(name, input)` returns the text handed back; a `ValueError`, `TypeError` or
        `KeyError` it raises is ANSWERED to the model as a bad input — a model that sent
        `start="[100, 130]"` asks again rather than ending the loop. Over `max_tool_calls` the
        model is told to decide instead of the tool running, and the turns are capped at
        `max_tool_calls + 3`, so a model that never stops asking costs a bounded number of calls.

        A REPLY THAT FAILED ITS SCHEMA (`SCHEMA_FAILED`) is discarded and the same request sent once more, inside the same
        turn cap; a second one IN A ROW ends the loop with no verdict, and a reply that held gives the next request its
        own second try. Nothing in such a reply is run or read.

        A TURN WITH NO TOOL CALL ends the loop with no verdict (`stop` is the model's own, `end_turn`) — unless `nudges`
        is left: then the model is asked, once per nudge, to call `final_tool` with what it has verified, and the loop
        goes on inside the same turn cap. Off by default, so every caller that did not ask keeps the loop it was
        measured with; the look asks for one (`look.pipeline`).

        `nudge` REPLACES THE SENTENCE THAT ASKS, and only that. The default asks for "every problem you have verified",
        which is a review's question: a model answering a QUESTION read it as a request for a list of problems and sent
        that instead of its answer (one answer of 40 lost whole, one cut to a problem report, eleven more ending in a
        sentence about "verified problems").

        `text_answer` (a key) MAKES SUCH A TURN THE ANSWER when it carries text: the verdict is `{text_answer: text}` and
        the stop is the model's own (`end_turn`), so a caller tells it from a final-tool verdict by `stop`. A turn with no
        tool call and no text is still nudged. Off by default for the same reason as `nudges`; the console's question asks
        for it (`look.ask`), because a model that answers a question in plain text has answered it — 70 of 80 measured
        answers came that way once the nudge stopped rewriting them (E1b).
        """
        kwargs = self._base_kwargs(system, user, model, effort, None)
        if max_tokens is not None:
            kwargs["max_tokens"] = min(kwargs["max_tokens"], max_tokens)
        kwargs["tools"] = list(tools)
        kwargs["cache_control"] = {"type": "ephemeral"}
        messages = kwargs["messages"]
        seen: list = []
        calls = 0
        resends = 1
        for _turn in range(max_tool_calls + 3):
            response = self._create(kwargs)
            stop = getattr(response, "stop_reason", None)
            if stop == SCHEMA_FAILED:
                if resends <= 0:
                    return ToolRun(None, seen, calls, stop)
                resends -= 1
                continue
            resends = 1
            content = list(getattr(response, "content", None) or [])
            messages.append({"role": "assistant", "content": content})
            if stop == "max_tokens":
                return ToolRun(None, seen, calls, stop)
            uses = [b for b in content if getattr(b, "type", None) == "tool_use"]
            final = next((b for b in uses if b.name == final_tool), None)
            if final is not None:
                return ToolRun(dict(final.input), seen, calls, stop)
            if not uses:
                if text_answer is not None:
                    text = "".join(getattr(b, "text", "") or "" for b in content
                                   if getattr(b, "type", None) == "text").strip()
                    if text:
                        return ToolRun({text_answer: text}, seen, calls, stop)
                if nudges <= 0:
                    return ToolRun(None, seen, calls, stop)
                nudges -= 1
                messages.append({"role": "user", "content": nudge or (
                    f"(no tool was called — call {final_tool} now with every "
                    "problem you have verified, or with an empty list)")})
                continue
            results = []
            for block in uses:
                calls += 1
                args = dict(block.input) if isinstance(block.input, dict) else {}
                if calls > max_tool_calls:
                    out = f"(tool budget of {max_tool_calls} calls spent — call {final_tool} now)"
                else:
                    try:
                        out = run_tool(block.name, args)
                    except (ValueError, TypeError, KeyError) as exc:
                        out = f"(bad tool input: {type(exc).__name__}: {exc})"
                seen.append({"tool": block.name, "input": args, "output": out})
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": out})
            messages.append({"role": "user", "content": results})
        return ToolRun(None, seen, calls, "turn_limit")

    def complete_text(
        self,
        *,
        system: str,
        user: str,
        model: Optional[str] = None,
        effort: Optional[str] = None,
        cache_prefix: Optional[str] = None,
        cache_user: bool = False,
        think: bool = True,
        max_tokens: Optional[int] = None,
    ) -> str:
        """One plain-text answer. `think=False` sends `thinking: {"type": "disabled"}` and no effort, so a
        short answer is not preceded by reasoning that `max_tokens` must also cover; `max_tokens`
        replaces `config.max_tokens` for this call."""
        kwargs = self._base_kwargs(system, user, model, effort, cache_prefix,
                                   cache_user=cache_user, think=think, max_tokens=max_tokens)
        if not kwargs["output_config"]:
            del kwargs["output_config"]
        response = self._create(kwargs)
        return self._first_text(response)

