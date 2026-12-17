"""Whether Anthropic takes a key a customer pasted: asked once, by the console, before the key is stored (2026-11-25).

WHY A CALL AT ALL. A key of the right shape (`vault.checked`) can still be revoked, mistyped by one character or from
another provider, and stored it would fail every review of the account afterwards, on the pull request, long after the
person who pasted it left the page. So the console asks Anthropic while that person is still there, and says what came
back in a sentence (`console._save_key`).

WHY THIS CALL. `GET /v1/models?limit=1` is Anthropic's cheapest authenticated question: it runs no model, costs nothing
and answers 401 for a key Anthropic does not know and 403 for one it refuses. It does NOT say whether the key's
organization has credit left: no free call does, and a spent credit is what step 4's note on the pull request is for.

WHAT GOES OUT WITH IT: the key, as `x-api-key`, the API's version header and the HTTP library's own client name, to a
fixed address. No installation, no account, no login, no operator key. THE REQUEST IS BUILT BY HAND AND NOT BY THE SDK:
`anthropic.Anthropic` reads its environment even when handed a key — `ANTHROPIC_BASE_URL`
unless given an address, and `ANTHROPIC_CUSTOM_HEADERS` always — and its HTTP client follows the proxy variables, so a
variable in the front door's environment could add a header beside a customer's key. Here the address is written below
and the headers are these, and the client follows no redirect, so the key goes to Anthropic and nowhere else. THE CLIENT
DOES READ THE PROXY AND CERTIFICATE VARIABLES (`trust_env`, httpx's default), as every review's own call to Anthropic does:
a box that reaches Anthropic only through a proxy reaches it the same way for the check, or a key
that works for every review could never be saved. THE ADDRESS IS NEVER READ FROM `ANTHROPIC_BASE_URL`,
and a review reaches the same one: its engine reads no such variable, because `engine.engine_env` builds the
engine's environment from scratch, and the worker's own clients take the SDK's default address unless the worker's
environment names one, which `provider.env` must not. One request, no retry: a page request does not hold its thread
for a backoff.

WHAT NEVER COMES BACK: the key, and Anthropic's own words. `Answer.why` is a class name and a status, for the journal; an
error body may quote what it was sent (the key-disclosure audit of 2026-11-19 left that open), so its message is never read. A
LEAF: no database, no page, no words; `console` turns an `Answer` into a sentence.
"""
from __future__ import annotations

from typing import NamedTuple, Optional

import httpx

from diffox.llm.client import KEY_NO_CREDIT, KEY_REFUSED, key_refusal

#: The three answers a check has. `UNREACHABLE` is every answer that is not about the key: no connection, a timeout, a
#: rate limit, an overload, and a status nobody expected — each "try again", none "this key is wrong".
LIVE, REFUSED, UNREACHABLE = "live", "refused", "unreachable"
OUTCOMES = (LIVE, REFUSED, UNREACHABLE)

#: Written, never read from the environment (the docstring's third paragraph).
ANTHROPIC_URL = "https://api.anthropic.com"
#: The API version the request names, as Anthropic requires of every call.
ANTHROPIC_VERSION = "2023-06-01"
#: The statuses that say "this key": 401 for a key Anthropic does not know, 403 for one it refuses. Any other is not about
#: the key.
_REFUSED_STATUSES = frozenset({401, 403})
#: A page request waits on this, so it is short: connecting is the part a dead route makes long.
CHECK_TIMEOUT = httpx.Timeout(10.0, connect=5.0)


#: THE CODE WORD A CONSOLE JOB'S ROW CARRIES WHEN ANTHROPIC REFUSED THE ACCOUNT'S OWN KEY WHILE IT RAN (2026-11-26): a
#: question (`ask_job`) or a code scan (`code_scan_job`), each read back by its page, which then says what to do about the key
#: (`console_ask._not_answered`, `console_scan`) instead of "try again in a moment". One pair for both jobs.
KEY_REFUSED_WORD, KEY_NO_CREDIT_WORD = "key:refused", "key:no_credit"
#: THE CODE WORD OF A QUESTION WHOSE ACCOUNT STORED NO KEY WHEN IT RAN (`ask_job`, 2026-12-08): asked with a key that was then
#: removed, it is never answered on the operator's key (`records.held_back`'s rule), and its page says how to add one.
KEY_MISSING_WORD = "key:missing"
_WORDS = {KEY_REFUSED: KEY_REFUSED_WORD, KEY_NO_CREDIT: KEY_NO_CREDIT_WORD}


def refusal_word(exc: BaseException, *, own_key: bool) -> Optional[str]:
    """The row's word for a console job that failed on `exc` (`KEY_REFUSED_WORD`, `KEY_NO_CREDIT_WORD`) when the job ran on
    the account's own key (`own_key`) and Anthropic refused that key itself (`llm.client.key_refusal`), else `None` and the
    job keeps its own word. ONLY ON AN OWN KEY: on the operator's key the same refusal is ours to mend, and the reader is not
    told to check a key they never gave."""
    if not own_key:
        return None
    refusal = key_refusal(exc)
    return None if refusal is None else _WORDS[refusal]


class Answer(NamedTuple):
    """What Anthropic said of a key: one of `OUTCOMES`, and `why` for the journal (a class and a status, never a message)."""
    outcome: str
    why: str


def _client() -> httpx.Client:
    """The client the check is sent with: the network path every review's call takes (`trust_env`, the default the SDK's
    own client keeps), and no redirect, so no answer can send the key on."""
    return httpx.Client(timeout=CHECK_TIMEOUT, trust_env=True, follow_redirects=False)


def confirm(key: str, *, http_client: Optional[httpx.Client] = None) -> Answer:
    """Ask Anthropic once whether it takes `key`. `http_client` is a test's (`httpx.MockTransport`): no test reaches the
    network. A failure this module cannot name raises, so a defect of ours is not filed as Anthropic's silence."""
    client = http_client if http_client is not None else _client()
    request = client.build_request("GET", f"{ANTHROPIC_URL}/v1/models", params={"limit": 1},
                                   headers={"x-api-key": key, "anthropic-version": ANTHROPIC_VERSION})
    try:
        with client:
            response = client.send(request)
    except httpx.TransportError as exc:
        # No connection, a timeout, a protocol failure: none is about the key. The class only — its message names the
        # request it failed on.
        return Answer(UNREACHABLE, type(exc).__name__)
    status = response.status_code
    if status == 200:
        return Answer(LIVE, "200")
    return Answer(REFUSED if status in _REFUSED_STATUSES else UNREACHABLE, f"HTTPStatus {status}")
