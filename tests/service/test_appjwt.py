"""The App JWT: what it claims, how long it lives, and what its failures do NOT say.

THE KEY IS GENERATED HERE AND NOT CHECKED IN. A real PEM in a test fixture is a real
private key in git history, and "it is only a test key" is the sentence that precedes
every leaked credential. `cryptography` generates one per session; it never touches the
repository.

VERIFIED BY DECODING, NOT BY INSPECTING THE STRING. The test holds the PUBLIC half and
asks `jwt.decode` to verify the signature, which is the only check that distinguishes a
correctly signed token from three base64 blobs in the right shape.
"""
from __future__ import annotations

import os

import pytest

jwt = pytest.importorskip("jwt", reason="the `service` extra is not installed")
serialization = pytest.importorskip(
    "cryptography.hazmat.primitives.serialization",
    reason="the `service` extra is not installed",
)
rsa = pytest.importorskip(
    "cryptography.hazmat.primitives.asymmetric.rsa",
    reason="the `service` extra is not installed",
)

# `InstallationToken` and `REFRESH_MARGIN_S` are deliberately NOT imported. The margin
# test used to compute its boundary from the constant — which made it pass for every
# value of it — and the fix was to anchor on a fact about the world instead (a review
# takes minutes). The constant then had no business being named here, and the ruff
# ratchet over the tests is what said so.
from diffox.service.appjwt import (  # noqa: E402
    LIFETIME_S,
    MissingPrivateKey,
    TokenCache,
    TokenExchangeFailed,
    _MAX_LIFETIME_S,
    app_jwt,
    installation_token,
)
from diffox.service.settings import Settings  # noqa: E402


@pytest.fixture(scope="module")
def keypair():
    """One RSA key for the module — the size GitHub issues, and fast enough to generate."""
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    return pem, private.public_key()


@pytest.fixture()
def settings_with_key(keypair, tmp_path):
    pem, _ = keypair
    path = tmp_path / "app.pem"
    path.write_bytes(pem)
    return Settings(
        database_url="postgresql:///unused",
        webhook_secret="s",
        app_id="123456",
        app_private_key_path=str(path),
    )


def test_the_token_verifies_against_the_public_half_and_names_the_app(
    settings_with_key, keypair
):
    _, public = keypair
    token = app_jwt(settings_with_key, now=1_700_000_000)
    claims = jwt.decode(token, public, algorithms=["RS256"], options={"verify_exp": False})
    # From the fixture, not restated: a changed App id in the fixture would otherwise
    # fail this test while `app_jwt` was correct.
    assert claims["iss"] == settings_with_key.app_id


def test_iat_is_BACKDATED_because_the_receiving_clock_may_be_behind(settings_with_key, keypair):
    """GitHub refuses a JWT issued in the future. Backdating costs nothing: `exp` is
    measured from `iat`, so the usable window shrinks by exactly the skew and is still
    minutes long."""
    _, public = keypair
    now = 1_700_000_000
    claims = jwt.decode(
        app_jwt(settings_with_key, now=now),
        public,
        algorithms=["RS256"],
        options={"verify_exp": False},
    )
    assert claims["iat"] < now


def test_the_lifetime_stays_under_githubs_ten_minute_ceiling(settings_with_key, keypair):
    """600 seconds is GitHub's hard refusal, not a preference. Asking for less is what
    stops a clock a minute fast turning a valid request into a 401 nobody can attribute."""
    _, public = keypair
    claims = jwt.decode(
        app_jwt(settings_with_key, now=1_700_000_000),
        public,
        algorithms=["RS256"],
        options={"verify_exp": False},
    )
    assert claims["exp"] - claims["iat"] == LIFETIME_S
    assert LIFETIME_S < _MAX_LIFETIME_S


def test_a_token_signed_by_a_DIFFERENT_key_does_not_verify(settings_with_key):
    """The signature is the whole point, so a test that never checks it proves nothing.

    A second keypair's public half must reject this token — without this, every
    assertion above would pass against an unsigned blob of the right shape.
    """
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key()
    token = app_jwt(settings_with_key, now=1_700_000_000)
    with pytest.raises(jwt.InvalidSignatureError):
        jwt.decode(token, other, algorithms=["RS256"], options={"verify_exp": False})


# --- what the failures say, and what they must never say -----------------------


def test_no_configured_key_names_the_SETTING_and_explains_the_two_moments():
    settings = Settings(
        database_url="postgresql:///unused",
        webhook_secret="s",
        app_id="123456",
        app_private_key_path=None,
    )
    with pytest.raises(MissingPrivateKey) as caught:
        app_jwt(settings)
    assert "GITHUB_APP_PRIVATE_KEY_PATH" in str(caught.value)


def test_an_unreadable_key_names_the_PATH_and_NEVER_the_contents(tmp_path, keypair):
    """🔴 THE SECURITY TEST. An `OSError` from a partial read may carry buffer contents,
    and this buffer is a private key. The message must carry the path we were told to
    read and the exception CLASS, and nothing that was at that path."""
    if os.geteuid() == 0:
        # Root bypasses the mode bits, so this would pass while asserting nothing —
        # a skip that NAMES why beats a green that means the opposite.
        pytest.skip("running as root: chmod 000 does not deny, so this proves nothing")
    pem, _ = keypair
    path = tmp_path / "locked.pem"
    path.write_bytes(pem)
    path.chmod(0o000)
    settings = Settings(
        database_url="postgresql:///unused",
        webhook_secret="s",
        app_id="123456",
        app_private_key_path=str(path),
    )
    try:
        with pytest.raises(MissingPrivateKey) as caught:
            app_jwt(settings)
    finally:
        path.chmod(0o600)
    message = str(caught.value)
    assert str(path) in message
    assert "PRIVATE KEY" not in message
    assert pem.decode().splitlines()[1] not in message
    # 🔑 AND THE MESSAGE IS BUILT FROM THE EXCEPTION'S CLASS, NOT ITS TEXT. Without this
    # line the test passed against `f"({exc})"` — because a `PermissionError`'s own text
    # happens to carry no key material, so the assertions above could not tell the two
    # apart. `str(exc)` does NOT contain the class name; `type(exc).__name__` is all that
    # does. Measured: changing the module to interpolate `exc` fails here and nowhere
    # else.
    assert "PermissionError" in message


def test_a_directory_where_a_key_should_be_is_refused_rather_than_read(tmp_path):
    """The commonest deployment slip: the variable points at the directory holding the
    key. `read_bytes` raises `IsADirectoryError`, which is an `OSError` — caught here so
    it reads as a configuration problem rather than a traceback out of a worker."""
    settings = Settings(
        database_url="postgresql:///unused",
        webhook_secret="s",
        app_id="123456",
        app_private_key_path=str(tmp_path),
    )
    with pytest.raises(MissingPrivateKey):
        app_jwt(settings)


def test_the_settings_repr_still_carries_no_path(settings_with_key):
    """`app_private_key_path` is `repr=False`, and this module does not change that."""
    assert settings_with_key.app_private_key_path not in repr(settings_with_key)


def test_a_ROTATED_key_is_used_immediately_because_nothing_is_cached(tmp_path):
    """🔴 THE GUARANTEE THE MODULE CLAIMS AND NOTHING WAS HOLDING.

    `app_jwt`'s docstring says the key is read on every call and not cached, because "a
    cached key is a rotated key that keeps working, which is the kind of thing nobody
    notices until it matters". Every other test in this file passes against a module that
    caches the FIRST key it ever read, which is a familiar defect: a property asserted in
    prose with nothing executable behind it.

    Two keys, one path. The token minted after the swap must verify against the SECOND
    public half and be refused by the first — which is the only pair of assertions a
    cache cannot satisfy.
    """
    first = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    second = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def _pem(key):
        return key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )

    path = tmp_path / "rotating.pem"
    path.write_bytes(_pem(first))
    settings = Settings(
        database_url="postgresql:///unused",
        webhook_secret="s",
        app_id="123456",
        app_private_key_path=str(path),
    )

    before = app_jwt(settings, now=1_700_000_000)
    jwt.decode(before, first.public_key(), algorithms=["RS256"],
               options={"verify_exp": False})

    path.write_bytes(_pem(second))

    after = app_jwt(settings, now=1_700_000_000)
    jwt.decode(after, second.public_key(), algorithms=["RS256"],
               options={"verify_exp": False})
    with pytest.raises(jwt.InvalidSignatureError):
        jwt.decode(after, first.public_key(), algorithms=["RS256"],
                   options={"verify_exp": False})


# --- the exchange: an App JWT buys an installation token -----------------------


def _answering(payload, *, status=201, record=None):
    """A stand-in for `github.request` that returns `payload` and records the call."""

    def _request(method, path, *, token, body=None, accept=None):
        if record is not None:
            record.append({"method": method, "path": path, "token": token, "body": body})
        return status, payload
    return _request


_GOOD = {"token": "ghs_live", "expires_at": "2026-08-26T12:00:00Z"}


def test_the_exchange_posts_to_the_installation_and_carries_the_APP_JWT(settings_with_key, keypair):
    """The JWT is what proves the App; the token it buys is what reads a repository."""
    _, public = keypair
    calls = []
    got = installation_token(
        settings_with_key, 4242, now=1_700_000_000,
        request=_answering(_GOOD, record=calls),
    )
    assert calls[0]["method"] == "POST"
    assert calls[0]["path"] == "/app/installations/4242/access_tokens"
    # The bearer is the App JWT, verified rather than assumed: decoding it with the
    # public half is what tells an App JWT from any other string.
    claims = jwt.decode(calls[0]["token"], public, algorithms=["RS256"],
                        options={"verify_exp": False})
    assert claims["iss"] == settings_with_key.app_id
    assert got.installation_id == 4242
    assert got.token == "ghs_live"


def test_the_expiry_comes_from_GITHUBS_ANSWER_and_is_never_computed(settings_with_key):
    """Assuming "now plus an hour" would put OUR clock in charge of THEIR deadline —
    the same class as the JWT's backdated `iat`, in the other direction."""
    got = installation_token(
        settings_with_key, 1, now=0, request=_answering(_GOOD)
    )
    from datetime import datetime, timezone
    assert got.expires_at == datetime(
        2026, 8, 26, 12, 0, 0, tzinfo=timezone.utc
    ).timestamp()


@pytest.mark.parametrize(
    "payload, why",
    [
        ({"expires_at": "2026-08-26T12:00:00Z"}, "no token"),
        ({"token": "", "expires_at": "2026-08-26T12:00:00Z"}, "empty token"),
        ({"token": "ghs_live"}, "no expires_at"),
        ({"token": "ghs_live", "expires_at": "soon"}, "expires_at is not an instant"),
        ({"token": "ghs_live", "expires_at": 12345}, "expires_at is not a string"),
        # 🔴 NAIVE, and `.timestamp()` does not complain — it reads it in the WORKER'S
        # LOCAL ZONE. On a box at +03 the deadline lands three hours from where GitHub
        # put it, so the cache either hands out a dead token or holds one it could have
        # kept using. "The expiry comes from GitHub's answer and is never computed" is
        # this function's whole argument, and a naive value quietly makes it a local
        # computation.
        ({"token": "ghs_live", "expires_at": "2026-08-26T12:00:00"}, "no timezone"),
        ({"token": "ghs_live", "expires_at": "2026-08-26 12:00:00"}, "no timezone, space"),
    ],
)
def test_an_answer_without_a_USABLE_token_is_refused_rather_than_defaulted(
    settings_with_key, payload, why
):
    """🔴 A MISSING `expires_at` IS NOT AN HOUR. A token whose lifetime nobody knows is
    one that fails in the MIDDLE of a review instead of at the start, and the middle is
    after the model has been paid."""
    with pytest.raises(TokenExchangeFailed):
        installation_token(settings_with_key, 1, now=0, request=_answering(payload))


def test_the_token_is_absent_from_the_repr(settings_with_key):
    got = installation_token(settings_with_key, 7, now=0, request=_answering(_GOOD))
    assert "ghs_live" not in repr(got)
    assert "7" in repr(got), "which installation it is for is worth seeing"


# --- the cache -----------------------------------------------------------------

def _expires_of(payload=None) -> float:
    """The instant `_GOOD["expires_at"]` names, DERIVED rather than written down.

    The first draft of this file hard-coded the epoch seconds and was wrong by exactly
    one year — 31,536,000 seconds — which one test caught and the others would happily
    have run against. A constant nobody can check by eye is the wrong place to put a
    fact that `datetime` computes for free.
    """
    from datetime import datetime

    raw = (payload or _GOOD)["expires_at"]
    return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()


_EXPIRES = _expires_of()


def test_a_held_token_is_reused_instead_of_bought_again(settings_with_key):
    calls = []
    cache = TokenCache(settings_with_key, request=_answering(_GOOD, record=calls))
    early = _EXPIRES - 3600
    assert cache.get(7, now=early).token == "ghs_live"
    assert cache.get(7, now=early).token == "ghs_live"
    assert len(calls) == 1, "the second get bought a second token"


def test_a_token_INSIDE_the_refresh_margin_is_replaced_before_it_expires(settings_with_key):
    """"Usable" means more than the margin left, not merely unexpired: a token that
    expires mid-review fails a call the review has already paid for."""
    calls = []
    cache = TokenCache(settings_with_key, request=_answering(_GOOD, record=calls), margin_s=300)
    cache.get(7, now=_EXPIRES - 3600)
    # Still valid for 60 seconds, which is inside the margin.
    cache.get(7, now=_EXPIRES - 60)
    assert len(calls) == 2


def test_a_token_with_TWO_MINUTES_left_is_refreshed_by_the_SHIPPED_margin(settings_with_key):
    """🔴 THE BOUNDARY IS A FIXED NUMBER, NOT ONE DERIVED FROM THE CONSTANT UNDER TEST.

    The first version of this test asked at `_EXPIRES - REFRESH_MARGIN_S + 1`, which
    moves with the constant and therefore passes for EVERY value of it — measured:
    setting the margin to 0 left this file entirely green. So the offset here is a fact
    about the world instead: a review takes minutes, so a token with two minutes left
    will expire in the middle of one, and refreshing it is the whole reason the margin
    exists.
    """
    calls = []
    cache = TokenCache(settings_with_key, request=_answering(_GOOD, record=calls))
    cache.get(7, now=_EXPIRES - 3600)
    cache.get(7, now=_EXPIRES - 120)
    assert len(calls) == 2, (
        "a token with two minutes left was kept; the shipped REFRESH_MARGIN_S is too "
        "small to outlast a review"
    )


def test_a_token_with_an_hour_left_is_KEPT_by_the_shipped_margin(settings_with_key):
    """The other direction, so the margin cannot be 'refresh every time'. An exchange
    per delivery would spend a signature and a request on a credential already held."""
    calls = []
    cache = TokenCache(settings_with_key, request=_answering(_GOOD, record=calls))
    cache.get(7, now=_EXPIRES - 3600)
    cache.get(7, now=_EXPIRES - 3599)
    assert len(calls) == 1


def test_two_installations_do_not_share_a_token(settings_with_key):
    calls = []
    cache = TokenCache(settings_with_key, request=_answering(_GOOD, record=calls))
    now = _EXPIRES - 3600
    cache.get(7, now=now)
    cache.get(8, now=now)
    assert [c["path"] for c in calls] == [
        "/app/installations/7/access_tokens",
        "/app/installations/8/access_tokens",
    ]


def test_forget_makes_the_next_get_buy_a_new_one(settings_with_key):
    """A 401 on a token this cache believes is current means the App was uninstalled,
    the key rotated or the token revoked — none of which change `expires_at`."""
    calls = []
    cache = TokenCache(settings_with_key, request=_answering(_GOOD, record=calls))
    now = _EXPIRES - 3600
    cache.get(7, now=now)
    cache.forget(7)
    cache.get(7, now=now)
    assert len(calls) == 2


def test_the_caches_repr_counts_installations_and_names_no_token(settings_with_key):
    cache = TokenCache(settings_with_key, request=_answering(_GOOD))
    cache.get(7, now=_EXPIRES - 3600)
    assert "ghs_live" not in repr(cache)
    assert "installations=1" in repr(cache)


# --- a token has to outlive the review it is handed to -------------------------------

def test_a_token_that_CANNOT_SURVIVE_A_REVIEW_is_replaced_before_it_is_handed_out(
        settings_with_key):
    """🔴 THE PRODUCTION FAILURE OF 2026-09-01, AS AN ASSERTION.

    `handler.review` resolves a token ONCE and carries it as a plain string to the end,
    so what the margin has to cover is the whole review — not the longest single call,
    which is what `REFRESH_MARGIN_S`'s own comment assumed. That was comfortable while a
    review took about a minute. The shipped seat moved to `z-ai/glm-5.3-flash` (p50
    1047s, observed 1453s) and two reviews died on
    `GET /repos/…/pulls/N failed (401)` — raised from `_review_in` at the `moved()` call,
    which runs AFTER the engine.

    THE CASE IS A TOKEN WITH LESS LIFE LEFT THAN A REVIEW MAY TAKE — derived from
    `engine.TIMEOUT_S` rather than written as a number, because the number moved
    (3300 -> 900 on 2026-09-05) and a hard-coded "twenty minutes" then sat OUTSIDE the
    margin and turned this assertion false. `_life_left()` is inside the engine's margin
    and outside the old 300s one, so the control below still means something.
    """
    from diffox.service import engine

    calls = []
    cache = TokenCache(settings_with_key, request=_answering(_GOOD, record=calls),
                       margin_s=engine.TIMEOUT_S)
    cache.get(7, now=_EXPIRES - 3600)
    cache.get(7, now=_EXPIRES - _life_left())

    assert len(calls) == 2, (
        f"a token with {_life_left()}s left was handed to a review that may take "
        f"{engine.TIMEOUT_S}s")


def _life_left() -> int:
    """Seconds of token life that a review may outlive: inside `engine.TIMEOUT_S`, and
    outside the 300s margin the control test uses — both by a clear 300s."""
    from diffox.service import engine

    assert engine.TIMEOUT_S >= 900, "the two margins no longer leave room for one case"
    return engine.TIMEOUT_S - 300


def test_and_the_OLD_margin_would_have_handed_that_same_token_out(settings_with_key):
    """THE CONTROL THAT MAKES THE TEST ABOVE MEAN SOMETHING. Without it, a `get` that
    happened to mint twice for any other reason would satisfy the assertion and the
    margin could be anything at all."""
    calls = []
    cache = TokenCache(settings_with_key, request=_answering(_GOOD, record=calls),
                       margin_s=300)
    cache.get(7, now=_EXPIRES - 3600)
    cache.get(7, now=_EXPIRES - _life_left())

    assert len(calls) == 1, "the old margin was not the thing that let the dead token out"


def test_the_MARGIN_covers_the_longest_a_review_may_take(settings_with_key):
    """An INSTALLATION token lasts an hour; a review may take `engine.TIMEOUT_S`. If that
    ceiling ever rises past the hour, no margin can save it — the review path would need a
    token it can refresh MID-review, which is a different design. This says so out loud
    rather than leaving it to be discovered by a 401 twenty minutes into a paid review.

    🔴 NOT `LIFETIME_S`, WHICH IS A DIFFERENT TOKEN. That constant is the APP JWT's life —
    480s, because GitHub caps that one at ten minutes — and the first version of this
    assertion compared a review against it and failed at `3300 < 480`. The two tokens are
    one exchange apart and neither docstring said which was which.

    The hour is GitHub's published contract for `POST /app/installations/{id}/access_tokens`
    and is not a constant of ours to read; naming it here, once, beside the only claim
    that depends on it, is the honest way to write down a fact we do not own.
    """
    from diffox.service import engine

    installation_token_life_s = 3600

    assert engine.TIMEOUT_S < installation_token_life_s, (
        f"a review may take {engine.TIMEOUT_S}s and an installation token lives "
        f"{installation_token_life_s}s: one token can no longer cover one review, and "
        "the margin is not the fix"
    )
