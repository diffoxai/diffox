"""The two guards on the front door: is this delivery GitHub's, and is it our own voice.

Both are `CLAUDE.md` defect classes with a bill behind them rather than tidiness, and
each test names the one that bought it. The third test here is unusual and deliberately
so: it reads the SOURCE of the function under test, because the property it asserts —
that the comparison takes the same time whichever byte differs first — is not observable
from a unit test at all. A timing assertion on a millisecond-scale difference would be a
flake generator, and a green flake generator is worse than no test.
"""
from __future__ import annotations

import hashlib
import hmac
import inspect
import json

from diffox.service.verify import is_our_own_comment, verify_signature


def test_a_missing_signature_header_is_REFUSED():
    """§5.3: a dropped header read as valid is the "absent key read as a value"
    class this repository has paid for more than any other."""
    assert verify_signature("s", b"{}", None) is False
    assert verify_signature("s", b"{}", "") is False


def test_the_hmac_is_over_the_raw_bytes_and_not_the_parsed_json():
    """Re-serialising changes whitespace and key order; the signature is over what
    GitHub sent, byte for byte."""
    # COMPACT ON PURPOSE, AND THE SPACES MUST NOT COME BACK. This test was first
    # written with `b'{"b": 1, "a": 2}'`, which is a FIXED POINT of the round trip —
    # `json.dumps` emits exactly `", "` and `": "` and a dict keeps its insertion
    # order, so the "re-serialised" bytes were byte-identical to the original and the
    # second assertion below was asserting that a body verifies against its own
    # signature, in a test whose whole subject is that it must not. Watched fail,
    # which is the only reason it was caught. `CLAUDE.md`: a test must be
    # mutation-verified before it is trusted.
    body = b'{"b":1,"a":2}'
    sig = "sha256=" + hmac.new(b"s", body, hashlib.sha256).hexdigest()
    assert verify_signature("s", body, sig) is True
    assert verify_signature("s", json.dumps(json.loads(body)).encode(), sig) is False


def test_comparison_is_constant_time():
    """Asserted by reading the implementation, because timing cannot be asserted in
    a unit test: the source must call `hmac.compare_digest` and must not use `==`."""
    src = inspect.getsource(verify_signature)
    assert "compare_digest" in src
    assert "==" not in src.split("compare_digest")[0].split("def ")[-1]


def test_our_own_comment_is_dropped_by_ID_and_not_by_LOGIN():
    """§5.2: `issue_comment.created` is both a trigger and the thing we write on every
    review. Logins are renamed and `sender` can be `ghost`; the id is stable."""
    assert is_our_own_comment(
        {"comment": {"user": {"type": "Bot"}}, "sender": {"id": 42}}, 42) is True
    assert is_our_own_comment(
        {"comment": {"user": {"type": "Bot"}}, "sender": {"id": 43}}, 42) is False
    assert is_our_own_comment(
        {"comment": {"user": {"type": "User"}}, "sender": {"id": 42}}, 42) is False
