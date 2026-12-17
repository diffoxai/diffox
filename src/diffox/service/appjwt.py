"""The App proving it is itself: a short-lived RS256 JWT, and nothing that spends it.

WHAT THIS IS FOR. A GitHub App authenticates in two steps. First it signs a JWT with its
own private key, which says only "I am App <id>" and can read nothing. That JWT is then
exchanged for an INSTALLATION token, which is what actually reads a repository. This
module is the first step and stops there — the exchange is an HTTP call and belongs with
the client that makes it, so that this half is testable with no network at all.

🔴 EVERY VALUE IN HERE IS A CREDENTIAL, AND THE ERRORS KNOW IT. The private key is the
App: whoever holds it can mint tokens for every installation until it is revoked, and the
JWT is a bearer credential for its whole lifetime. So no function here puts key bytes,
JWT text, or the contents of a failed read into an exception, a log line or a repr.
`MissingPrivateKey` names the SETTING and the PATH and never what was at the path — the
same rule `settings.Settings` follows with `repr=False`, and the same one CLAUDE.md
states for `.env`: ask the environment whether a key is present, never the file for its
contents.

THE CEILING IS GITHUB'S, NOT A CHOICE. GitHub refuses a JWT whose lifetime exceeds a
fixed maximum; `_MAX_LIFETIME_S` carries it and `LIFETIME_S` is what is actually asked
for, deliberately under it. The numbers live on those constants and are not restated
here — a policy written twice is a policy that drifts, which is the rule this file's own
neighbours keep paying for.
"""
from __future__ import annotations

import pathlib
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:  # pragma: no cover - import-time only
    from diffox.service.settings import Settings

#: GitHub's hard ceiling on `exp - iat`. Not ours to raise.
_MAX_LIFETIME_S = 600

#: What is asked for. Under the ceiling so a fast clock does not turn a valid request
#: into a rejected one — the failure would arrive as a 401 with no explanation attached
#: to the clock that caused it.
LIFETIME_S = 480

#: `iat` is backdated. GitHub's own documentation recommends it: the receiving server's
#: clock may be behind ours, and a JWT issued "in the future" is refused outright.
#: Backdating costs nothing — `exp` is measured from `iat`, so the usable window shrinks
#: by exactly this value and is still minutes long.
_CLOCK_SKEW_S = 60


class MissingPrivateKey(RuntimeError):
    """The App private key is not configured, or the file is not readable.

    Carries the SETTING NAME and the PATH. Never the file's contents, never the
    underlying `OSError`'s message beyond its class — a read that failed halfway can
    have part of a key in it.
    """


def _read_key(settings: "Settings") -> bytes:
    path = settings.app_private_key_path
    if not path:
        raise MissingPrivateKey(
            "GITHUB_APP_PRIVATE_KEY_PATH is not set, so no installation token can be "
            "minted. The service starts without it on purpose — it is what a REVIEW "
            "cannot run without, not what the front door cannot start without."
        )
    try:
        return pathlib.Path(path).read_bytes()
    except OSError as exc:
        # The class, and the path we were TOLD to read. Not `str(exc)`: an OSError from
        # a partial read is allowed to carry buffer contents, and this one is about a
        # private key.
        raise MissingPrivateKey(
            f"GITHUB_APP_PRIVATE_KEY_PATH points at {path!r}, which could not be read "
            f"({type(exc).__name__})."
        ) from None


def app_jwt(settings: "Settings", *, now: Optional[float] = None) -> str:
    """A signed JWT asserting this App's identity. Valid for `LIFETIME_S` seconds.

    `now` is a parameter so a test can pin the window without patching the clock, and it
    is the ONLY source of time here — `jwt.encode` is handed explicit `iat`/`exp` rather
    than being left to compute its own, so what this function claims and what it signs
    cannot disagree.

    THE KEY IS READ ON EVERY CALL AND NOT CACHED. A JWT lasts minutes and an
    installation token an hour, so mints are rare and the read is not a cost worth
    optimising — while a cached key is a rotated key that keeps working, which is the
    kind of thing nobody notices until it matters.
    """
    import jwt  # noqa: PLC0415 - behind the `service` extra; see the module docstring

    issued_at = int((time.time() if now is None else now)) - _CLOCK_SKEW_S
    expires_at = issued_at + LIFETIME_S
    assert expires_at - issued_at <= _MAX_LIFETIME_S, (
        "GitHub refuses a JWT whose lifetime exceeds ten minutes; LIFETIME_S is above "
        "the ceiling it is supposed to sit under"
    )
    return jwt.encode(
        {"iat": issued_at, "exp": expires_at, "iss": settings.app_id},
        _read_key(settings),
        algorithm="RS256",
    )


# --- the second step: an App JWT buys an installation token --------------------
#
# The JWT above says only "I am App <id>". An INSTALLATION token is what reads a
# repository, and it is scoped to one installation and lives one hour. Design §6.3: it
# is minted PER JOB and never in advance for something still sitting in the queue.


@dataclass(frozen=True)
class InstallationToken:
    """A token and when it stops working.

    `repr=False` ON THE TOKEN, for `Settings`' reason: this object ends up in tracebacks,
    in logging calls that take `%r`, and in a debugger somebody screenshots. What is
    worth seeing is which installation it is for and how long it has left.
    """

    installation_id: int = 0
    token: str = field(default="", repr=False)
    expires_at: float = 0.0

    def expired(self, *, now: Optional[float] = None, margin_s: float = 0.0) -> bool:
        """Is it past `expires_at`, allowing `margin_s` of slack?

        A caller checks with a MARGIN rather than at the boundary, because a token that
        expires mid-review fails a call that has already been paid for.
        """
        return (time.time() if now is None else now) + margin_s >= self.expires_at


#: Refresh this long before expiry — the DEFAULT, for a caller whose work is one call.
#:
#: 🔴 THE SENTENCE HERE WAS "A REVIEW TAKES MINUTES", AND A CHANGE IN ANOTHER FILE MADE
#: IT FALSE. `handler.review` resolves a token ONCE and carries it as a plain string for
#: the rest of the review, so the margin has to cover the whole review and not the
#: longest single call. That was comfortable while reviews took about a minute; the
#: shipped seat moved to `z-ai/glm-5.3-flash`, whose reviews measure p50 1047s and have
#: been observed at 1453s, and five minutes stopped covering anything.
#:
#: THE SEAT MOVED AGAIN ON 2026-09-03 (see `Config.finder_model`; p90 266s measured)
#: and this margin was NOT reduced with it. The failure
#: this constant exists to stop is a token that expires mid-review, so the margin is
#: only ever wrong in the cheap direction when it is too large.
#:
#: Measured 2026-09-01: two reviews died on `GET /repos/…/pulls/N failed (401)` raised
#: from `handler._review_in` at the `moved()` call — which runs AFTER the engine, i.e.
#: twenty minutes after the token was handed out. Each left a commit status stuck on
#: "inceleniyor" with no ending, because a review that raises never settles its label.
#:
#: SO THE REVIEW PATH DOES NOT USE THIS NUMBER. It passes `engine.TIMEOUT_S`, which is
#: the longest a review may take and therefore the longest a token must survive; see
#: `handler._deps`. This default stays where the work really is one call — `thumbs.py`
#: asks GitHub for reaction counts and is done.
REFRESH_MARGIN_S = 300


def installation_token(
    settings: "Settings",
    installation_id: int,
    *,
    now: Optional[float] = None,
    request=None,
) -> InstallationToken:
    """Exchange an App JWT for a token scoped to one installation.

    `request` is injected so this is testable without a network and without patching a
    module global — the default is `github.request`, imported inside the function for the
    same reason `jwt` is: both are behind the `service` extra.

    THE EXPIRY IS TAKEN FROM GITHUB'S ANSWER AND NOT COMPUTED. GitHub returns
    `expires_at` as an ISO-8601 UTC instant, and assuming "now plus an hour" instead
    would put OUR clock in charge of THEIR deadline — the same class as the JWT's
    backdated `iat`, in the other direction. When the field is missing or unparseable the
    answer is refused rather than defaulted: a token whose lifetime nobody knows is one
    that will fail in the middle of a review instead of at the start.
    """
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415

    status, payload = request(
        "POST",
        f"/app/installations/{installation_id}/access_tokens",
        token=app_jwt(settings, now=now),
        body=None,
    )
    token = payload.get("token")
    expires_raw = payload.get("expires_at")
    if not isinstance(token, str) or not token:
        raise TokenExchangeFailed(
            f"the token exchange for installation {installation_id} answered {status} "
            "with no token"
        )
    if not isinstance(expires_raw, str):
        raise TokenExchangeFailed(
            f"the token exchange for installation {installation_id} answered {status} "
            "with no `expires_at`; a token whose lifetime is unknown is refused rather "
            "than assumed to last an hour"
        )
    try:
        parsed = datetime.fromisoformat(expires_raw.replace("Z", "+00:00"))
    except ValueError:
        raise TokenExchangeFailed(
            f"the token exchange for installation {installation_id} answered an "
            "`expires_at` that is not an instant"
        ) from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        # 🔴 A NAIVE TIMESTAMP IS NOT AN INSTANT, and `.timestamp()` does not say so —
        # it silently reads one in the WORKER'S LOCAL ZONE. That turns "the expiry comes
        # from GitHub's answer and is never computed", which is this function's whole
        # argument, into a local-clock computation: on a box at +03 the deadline lands
        # three hours from where GitHub put it, and the cache then hands out a token
        # that is already dead or holds one it could still have used.
        raise TokenExchangeFailed(
            f"the token exchange for installation {installation_id} answered an "
            "`expires_at` with no timezone; a naive value would be read in this "
            "worker's local zone rather than GitHub's"
        )
    expires_at = parsed.timestamp()
    return InstallationToken(
        installation_id=installation_id, token=token, expires_at=expires_at
    )


class TokenExchangeFailed(RuntimeError):
    """GitHub answered the exchange without a usable token.

    Distinct from `github.GitHubError`, which is "the call failed": this is "the call
    succeeded and the answer is not one we can use", and the two want different handling
    — the first is worth retrying, the second is a configuration or permission problem
    that retrying will reproduce.
    """


class TokenCache:
    """Installation tokens, kept in memory for as long as they are usable.

    WHY A CACHE AT ALL. A token lasts an hour and a review takes minutes, so a worker
    that exchanged one per delivery would spend a request and a signature on every job
    for a credential it already held. The exchange is also the one call that cannot be
    retried cheaply: it is what proves the App's identity.

    🔴 IN MEMORY, AND THAT IS THE POINT RATHER THAN A LIMITATION. The evaluation harness caches to
    disk keyed on the URL, which is right for replaying a frozen corpus and would here
    write a live bearer credential into a file and hand it back after it had expired.
    This dict dies with the process, which is the correct lifetime for a thing that
    expires in an hour.

    NOT THREAD-SAFE, STATED RATHER THAN GUARDED. The worker is one loop in one process —
    `worker.run_forever` claims, handles and settles in sequence — so two threads never
    reach this at once today. A lock nobody contends is a guarantee nobody tests. If a
    worker ever grows threads, the fix is a lock HERE and this paragraph is what says so;
    what must not happen is two threads silently racing a refresh and each believing it
    holds the current token.
    """

    def __init__(
        self,
        settings: "Settings",
        *,
        request=None,
        margin_s: float = REFRESH_MARGIN_S,
    ) -> None:
        self._settings = settings
        self._request = request
        self._margin_s = margin_s
        self._tokens: dict[int, InstallationToken] = {}

    def __repr__(self) -> str:
        """How many installations, never which tokens."""
        return f"TokenCache(installations={len(self._tokens)})"

    def get(self, installation_id: int, *, now: Optional[float] = None) -> InstallationToken:
        """A usable token for `installation_id`, minting one if there is not one.

        "Usable" means more than `margin_s` of life left, not merely unexpired: a token
        that expires mid-review fails a call the review has already paid for.
        """
        held = self._tokens.get(installation_id)
        if held is not None and not held.expired(now=now, margin_s=self._margin_s):
            return held
        fresh = installation_token(
            self._settings, installation_id, now=now, request=self._request
        )
        self._tokens[installation_id] = fresh
        return fresh

    def forget(self, installation_id: int) -> None:
        """Drop a token, for a caller that saw GitHub refuse it.

        A 401 on a token this cache believes is current means the App was uninstalled,
        the key was rotated, or the token was revoked — none of which change
        `expires_at`, so nothing else here would ever notice.
        """
        self._tokens.pop(installation_id, None)


class AppTokens:
    """An installation's App token by its id (`tokens(installation_id)`), for a front door that calls GitHub as the App
    now and then (the repository check behind a settings save), and `forget` for a token GitHub refused.

    THE CACHE IS MADE ON THE FIRST CALL, so a server without the App's keys still mounts the door, and each door that asks
    gets one of its own: `TokenCache` is held by one door's calls, as the worker holds its own."""

    def __init__(self, settings: "Settings") -> None:
        self._settings = settings
        self._cache: Optional[TokenCache] = None

    def __call__(self, installation_id: int) -> str:
        if self._cache is None:
            self._cache = TokenCache(self._settings)
        return self._cache.get(installation_id).token

    def forget(self, installation_id: int) -> None:
        """Drop the token held for `installation_id` (`TokenCache.forget`), so the next call mints a new one."""
        if self._cache is not None:
            self._cache.forget(installation_id)


def tokens_for(settings: "Settings") -> AppTokens:
    """A door's own `AppTokens`."""
    return AppTokens(settings)
