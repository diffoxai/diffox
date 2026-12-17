"""The two front-door guards: is this delivery GitHub's, and is it our own voice.

Neither function touches the network, the database or the clock. They are pure
predicates over bytes and a mapping, so neither of them is time §5.1's ten seconds have
to pay for — and that is what lets them be tested without a server. What DOES pay, and
what is not bounded at all, is in `webhook.py`'s §5.1 block.

WHY THE COMPARISON IS `hmac.compare_digest` AND NEVER `==` (§5.3(b)). Python's string
and bytes equality returns at the first differing byte, so the time it takes leaks how
long a forged prefix matched. An attacker who can send many deliveries recovers the
digest one byte at a time from that timing, without ever knowing the secret.
`compare_digest` compares every byte whichever way it goes. This property is NOT
ASSERTABLE from a unit test — a timing assertion at this scale is a flake generator, and
a green flake generator is worse than no test — so
`test_verify.py::test_comparison_is_constant_time` reads the SOURCE of
`verify_signature` instead, for the callee's name and for the absence of the operator.
BOTH ARE NAMED IN THIS MODULE DOCSTRING AND NEITHER INSIDE THAT FUNCTION, and that is a
constraint rather than a preference: the test's predicate is a substring search over the
function's own source, so an argument against the operator written inside it would fail
the test that exists to forbid the operator.

WHY THE SIGNATURE IS OVER RAW BYTES AND NOT OVER A PARSED PAYLOAD (§5.3(a)). `json.loads`
followed by `json.dumps` is not the identity: it normalises whitespace, may reorder
nothing but re-spaces everything, and unescapes what GitHub escaped. The HMAC is over
what GitHub sent, byte for byte, so the caller must hand this function the request body
BEFORE anything parses it. `test_verify.py` pins that by round-tripping a
body through `json` and asserting the round-tripped bytes verify as FALSE.

WHY A MISSING HEADER IS A REFUSAL AND NOT A SKIP (§5.3(c)). A dropped header read as
valid is `CLAUDE.md`'s "absent key read as a value" — the most expensive defect class in
this repository — arriving where it costs the most: a proxy that strips headers, or an
attacker who simply omits one, would then be indistinguishable from GitHub. Absent and
present-but-empty are one refusal, because an empty header is what a shell variable that
did not interpolate looks like.
"""
from __future__ import annotations

import hashlib
import hmac
from typing import Optional

#: The prefix GitHub puts on `X-Hub-Signature-256`, carried here rather than at the call
#: site so the expected value and the parse of the received one cannot drift apart —
#: where the same derivation is written by hand in several places, the duplication is
#: the defect. It is part of what is COMPARED and never something stripped first: a
#: comparison over the whole header refuses `sha1=<40 hex>` for free, and this service
#: never accepts SHA-1.
_PREFIX = "sha256="


def verify_signature(secret: str, body: bytes, header: Optional[str]) -> bool:
    """Is `header` GitHub's signature over exactly these `body` bytes.

    `body` is the RAW request body. Passing a re-serialised payload here is the defect
    the module docstring names first, and the caller cannot be talked out of it by this
    function — it can only be pinned by the test that round-trips one.

    An absent or empty `header` is `False` and never an exception: `/webhook` answers a
    bad signature with 401 and a drop is not a crash, and a `TypeError` reaching the
    handler would turn a refusal into a lost delivery that GitHub will not resend.
    """
    if not header:
        return False
    # `secret` and `header` are encoded rather than compared as `str`, and that is not
    # cosmetic: the constant-time comparison below raises `TypeError` on a `str` holding
    # a non-ASCII character, and a header is attacker-controlled text that Starlette
    # decodes as latin-1. Encoding both sides makes a hostile header a mismatch — which
    # is a 401 — instead of a 500, a delivery GitHub counts as failed and never retries.
    #
    # AND IT IS NAMED "the comparison below" RATHER THAN BY ITS NAME ON PURPOSE. The
    # test that guards this function searches its SOURCE for the callee's name and then
    # checks the text BEFORE the first occurrence for the equality operator. A comment
    # naming the function satisfies that search with prose, so when the call itself was
    # mutated away the test stayed green — measured, not feared. The name appears in
    # this function exactly once, on the line that calls it.
    expected = _PREFIX + hmac.new(
        secret.encode("utf-8"), body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected.encode("utf-8"), header.encode("utf-8"))


def _field(payload: object, *path: str) -> object:
    """The value at `path` inside nested mappings, or `None` if any step is absent.

    Read with `in` and never `.get(key) or default`, because those two say different
    things about an absent key — and here the difference decides whether an unknown
    payload shape is a silent pass through a security guard.

    THE `isinstance` CHECK IS NOT DEFENSIVE PADDING. GitHub sends `"user": null` for an
    account that has since been deleted, and `payload["comment"]["user"]["type"]` on
    that document raises `TypeError`. In `/webhook` an exception is not a refusal: it is
    a 500, which GitHub records as a failed delivery and does not resend (§5.1), so a
    ghost commenter would cost a review rather than a drop.
    """
    for key in path:
        if not isinstance(payload, dict) or key not in payload:
            return None
        payload = payload[key]
    return payload


def is_our_own_comment(payload: dict, our_bot_id: int) -> bool:
    """Did we write this comment. §5.2.

    `issue_comment` `created` is both a trigger this service subscribes to and the thing
    it writes on every single review, so without this guard a review posts a comment,
    the comment arrives as a webhook, and the service reviews again — at our cost, with
    no upper bound, and on a surface where a finding is never deleted, so every loop
    that finds anything leaves a permanent second copy.

    THE COMPARISON IS ON THE ID AND NEVER ON THE LOGIN. A login is renamed by its owner
    at any time, and `sender` comes back as `ghost` for a deleted account — a guard
    keyed on either of those unlatches quietly, which is to say it unlatches without
    anything failing. The numeric id is stable for the life of the account.

    BOTH HALVES ARE REQUIRED. `comment.user.type` alone would drop every other bot's
    comment on our customers' pull requests, including the `@`-mention that design §5.4
    says is the one `issue_comment` that MAY queue work; `sender.id` alone would drop a
    `pull_request` event we happen to have sent. A payload with no `comment` at all —
    every `pull_request` delivery — is `False` here, which is what makes this safe to
    call on the way past rather than only inside the comment branch.
    """
    if _field(payload, "comment", "user", "type") != "Bot":
        return False
    return _field(payload, "sender", "id") == our_bot_id
