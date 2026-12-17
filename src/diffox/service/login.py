"""Sign in with GitHub: the App's own OAuth, a server-side session, an opaque cookie.

WHY THE APP'S OWN OAUTH AND NOT A SECOND PROVIDER (identity spec §2): the person already
installs this App; a second identity provider would answer the same question in two
places. The web flow is `github.com/login/oauth/authorize` → `/callback?code&state` →
`POST github.com/login/oauth/access_token` → a user access token (`ghu_…`, 8 h).

🔴 THE TOKEN NEVER TOUCHES THE BROWSER (identity spec §4). The cookie carries an opaque
id; the row carries the token under the id's sha256, so neither a stolen cookie nor a
copied table alone is a session. `HttpOnly` keeps scripts out, `Secure` keeps it off
plain HTTP, `SameSite=Lax` keeps a cross-site form from riding it.

MOUNTED ONLY WHEN ALL THREE SECRETS ARE PRESENT, the rule `panel.mount_panel` follows for
its password: absence means off, not open, and an unconfigured deployment answers 404.

THE TWO CALLS THAT LEAVE THIS BOX ARE INJECTED (`exchange`, `whoami`): the test package
refuses the network, and a fake that accepts any keyword hides the contract — so the
fakes in the tests carry the real signatures.

`def` ROUTES, for the reason `panel.py` and `landing.py` give: a blocking call on the
event loop stalls every webhook delivery sharing the process.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import namedtuple
from typing import Any, Callable, ContextManager, Optional

from fastapi import Request
from fastapi.responses import RedirectResponse, Response

from diffox.service import console_files, github, traffic
from diffox.service.db import connect as default_connect
from diffox.service.panel import _base
from diffox.service.records import close_session, open_session, session_by_token_id
from diffox.service.settings import Settings

SESSION_COOKIE = "diffox_session"
#: THE HAT AN OPERATOR WORE LAST. `/admin` writes `admin`, `/console` writes `console`,
#: for a session that is an operator's — a customer has one hat and gets no cookie. The
#: sign-in reads it when no `next` was asked for, so the person who switched to their own
#: installations yesterday lands there today rather than on the fleet. A cookie and not a
#: row, because it is a preference of THIS browser and nothing has to outlive it.
HAT_COOKIE = "diffox_hat"
HATS = ("admin", "console")
#: THE ACCOUNT THE CONSOLE WAS USED IN LAST, as its installation id: `/console` reads it to open on that account instead
#: of the list (the design of 2026-11-14, decision 5). A cookie and not a row, for the hat's reason: a preference of THIS
#: browser, and nothing has to outlive it. IT GRANTS NOTHING AND DECIDES NOTHING: the console honours it only for an
#: account GitHub lists for the person on that very request, and no check of who may read or write ever reads it.
ACCOUNT_COOKIE = "diffox_account"
#: The longest number an installation id is: a PostgreSQL bigint's nineteen digits. Longer is not an id.
_ACCOUNT_DIGITS = 19
#: THE MARK `/welcome` PUTS ON THE ACCOUNT'S PAGE IT LANDS ON (step 6 of the own-key program, PR 3): `?welcome=1`, which the console reads to send a manager of an account that stores no Anthropic key to
#: Ayarlar's key card instead (`console._one`). A landing preference like the account cookie: it grants nothing, and the
#: console asks GitHub who the reader is and the key store what the account holds before it moves anybody.
WELCOME_MARK = "welcome"
STATE_COOKIE = "diffox_login"
#: GitHub's user access tokens live 8 hours (`expires_in` is always 28800 when expiry is
#: on); a session outliving its token would be a session that cannot ask GitHub anything.
SESSION_HOURS = 8
#: The state cookie only has to survive the round trip to GitHub.
STATE_MINUTES = 10
_AUTHORIZE = "https://github.com/login/oauth/authorize"
_TOKEN = "https://github.com/login/oauth/access_token"

Session = namedtuple("Session", "github_user_id login token expires_at token_id_hash")


class ExchangeFailed(RuntimeError):
    """GitHub did not turn the code into a token."""


def sign_in_available(settings: Settings) -> bool:
    """The one predicate for mounting the login, the console, and the landing's link."""
    return bool(settings.github_client_id and settings.github_client_secret
                and settings.session_secret)


def _hash(token_id: str) -> str:
    return hashlib.sha256(token_id.encode("utf-8")).hexdigest()


def form_token(session_secret: str, token_id_hash: str) -> str:
    """A token only the page that authenticated can know — the panel's argument, with the
    session standing where the operator's password stood: a browser attaches the session
    cookie to a cross-site form, and this token is what that form cannot carry. Used by
    the console for every customer write, and by the panel for an operator signed in
    with GitHub."""
    return hmac.new(session_secret.encode("utf-8"), token_id_hash.encode("utf-8"),
                    hashlib.sha256).hexdigest()


def is_operator(settings: Settings, github_user_id: Optional[int]) -> bool:
    """Whether this GitHub user id is one of the deployment's operators.

    THE ID, NEVER THE LOGIN. A login is renameable and re-registrable, so a login-based
    check reopens `/admin` for a stranger the moment the operator's old name is free
    again — the defect `Settings.operator_ids` exists to close (dev @ adf67234).
    """
    return github_user_id is not None and github_user_id in settings.operator_ids


def _sign(secret: str, payload: str) -> str:
    return hmac.new(secret.encode("utf-8"), payload.encode("utf-8"),
                    hashlib.sha256).hexdigest()


def safe_next(value: Any) -> Optional[str]:
    """A `next` we will send a browser to after the sign-in: one of OUR paths and nothing
    else. Absolute URLs, protocol-relative `//host`, backslashes and schemes are refused —
    an open redirect after a login is a phishing page with our sign-in in front of it."""
    if not isinstance(value, str) or not value.startswith("/") or value.startswith("//"):
        return None
    if "\\" in value or ":" in value.split("?", 1)[0]:
        return None
    return value[:512]


def asked_for(request: Any) -> Optional[str]:
    """The page this request asked for, as the `next` of a sign-in that is to bring the person back to
    it — or `None` when it cannot.

    A GET ONLY: the sign-in returns by GET, and the address of a write answers one with 405, so a form post
    that finds the session gone goes to a bare sign-in and the person does that action again.

    THE GATE IS `safe_next`, AND THE VALUE IS WHAT IT LET THROUGH IN FULL. It keeps 512 characters, and a
    cut address is a different page, so none is carried cut: past that — or with something it refuses in the
    query — the page is asked for alone, without its filters, and where the path alone would be cut or
    refused, nothing is asked for. The path is the one the app saw, with no proxy prefix: the prefix is
    joined after the sign-in (`_callback`), so one carried here would be there twice.
    """
    if request.method != "GET":
        return None
    path, query = request.url.path, request.url.query
    asked = f"{path}?{query}" if query else path
    kept = safe_next(asked)
    if kept == asked:
        return kept
    page = safe_next(path)
    return page if page == path else None


def login_url(base: str, next_path: Optional[str] = None) -> str:
    """The sign-in's address behind the proxy prefix `base`, asking to come back to `next_path` when given.

    ONE SPELLING OF IT: the install's `/welcome` and `/callback` and the console's redirect all write this
    address, and a `next` is encoded one way only. `next_path` is trusted here and judged where the sign-in
    reads it back (`safe_next`, twice: at `/login` and at `/callback`).
    """
    if not next_path:
        return f"{base}/login"
    return f"{base}/login?{urllib.parse.urlencode({'next': next_path})}"


def _ref_seal(secret: str, channel: str, user_id: int) -> str:
    """What says a console address's `ref` was written by THIS sign-in for THIS person (`console_channel`): the channel
    and the GitHub account it landed, signed with the session secret. Nothing is stored; the seal travels in the address
    with the channel it seals."""
    return _sign(secret, f"ref:{channel}:{user_id}")


def console_channel(secret: Optional[str], ref: Optional[str], seal: Optional[str], user_id: int) -> Optional[str]:
    """The channel a console page may carry on to the install (`traffic.install_link`): the `ref` the sign-in wrote into
    its landing address (`_callback`), and only when the seal beside it (`rs`) says so for the person signed in.

    A `/console?ref=` IS AN ADDRESS ANYONE CAN TYPE, SHARE OR HAVE THE SITE'S SCRIPT CARRY ONTO A LINK, and none of those
    is a counted press: an install is credited to a channel only when the press that started it was counted
    (`traffic.count_at_door`), and the seal is what keeps that true past the sign-in. Unsealed, sealed for
    another person, or no channel's name: nothing is carried."""
    channel = traffic.normalise(ref)
    if channel is None or not seal or not secret:
        return None
    return channel if hmac.compare_digest(seal.encode("utf-8"), _ref_seal(secret, channel, user_id).encode("utf-8")) \
        else None


def install_channel(secret: Optional[str], state: Optional[str], user_id: Optional[int]) -> Optional[str]:
    """The channel an install's end counts under: the one its `state` names (`traffic.channel_of_state`), and only when
    the seal beside it is the one the sign-in gave that channel for the person signed in at the end (`_ref_seal`).

    THE SAME SEAL TWICE, because an address can be typed at both ends: the console carries a
    `ref` only sealed, and the install's end counts a `state` only sealed for whoever is signed in there, so nobody can
    write an install under a channel their own press was not counted under. What a seal cannot stop is a signed-in person
    repeating the end of their own install: that counts again under their own press's channel, and nothing else."""
    parsed = traffic.channel_of_state(state)
    if parsed is None or user_id is None:
        return None
    channel, seal = parsed
    return console_channel(secret, channel, seal, user_id)


def seal(secret: str, payload: dict) -> str:
    """`payload` as a signed cookie value: base64url JSON, a dot, its HMAC. Readable by anyone, writable only with
    `secret`. The two sign-ins' state cookies are both this (`_pack_state`, `api_auth`)."""
    body = json.dumps(payload, separators=(",", ":"))
    enc = base64.urlsafe_b64encode(body.encode("utf-8")).decode("ascii").rstrip("=")
    return f"{enc}.{_sign(secret, enc)}"


def unseal(secret: str, value: Optional[str], *, now: int) -> Optional[dict]:
    """What `seal` wrote, or `None` for anything forged, malformed, or older than `STATE_MINUTES` by its `t`, the
    issue time every sealed state carries; and `None` unless it carries the sign-in's `state` and verifier as `s` and
    `v`, the two fields both sign-ins check before anything else."""
    if not value or "." not in value:
        return None
    enc, sig = value.rsplit(".", 1)
    if not hmac.compare_digest(sig.encode("utf-8"), _sign(secret, enc).encode("utf-8")):
        return None
    try:
        padded = enc + "=" * (-len(enc) % 4)
        body = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(body, dict) or now - int(body.get("t", 0)) > STATE_MINUTES * 60:
        return None
    if not isinstance(body.get("s"), str) or not isinstance(body.get("v"), str):
        return None
    return body


def pkce_challenge(verifier: str) -> str:
    """PKCE's S256 challenge for `verifier` (RFC 7636 §4.2): base64url of its sha256, unpadded. What this server sends
    GitHub, and what it checks a console's verifier against (`api_auth`)."""
    return base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")


def authorize_url(client_id: str, redirect_uri: str, state: str, challenge: str) -> str:
    """GitHub's authorize page for this App, asking it to come back to `redirect_uri` with `state`."""
    query = urllib.parse.urlencode({
        "client_id": client_id, "redirect_uri": redirect_uri,
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256"})
    return f"{_AUTHORIZE}?{query}"


def callback_uri(request: Any, path: str) -> str:
    """The public address of this server's `path`, as GitHub must be told it: the proxy strips a prefix and terminates
    TLS, and the address GitHub compares against the App's registered callbacks is the public one, so it is built from
    what the proxy forwarded."""
    scheme = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "")
    return f"{scheme}://{host}{_base(request)}{path}"


def session_hours(granted: dict) -> int:
    """How long a session opened on GitHub's answer `granted` may last: GitHub's own token's life in whole hours, at
    least one and at most `SESSION_HOURS`. Both sign-ins open theirs on it, so neither outlives the token it asks
    GitHub with."""
    return min(SESSION_HOURS, max(1, int(granted.get("expires_in", 28800)) // 3600))


def _pack_state(secret: str, state: str, verifier: str, issued: int,
                next_path: Optional[str] = None, channel: Optional[str] = None) -> str:
    """The sign-in's state cookie: its `state`, its PKCE verifier, when it was issued, where to land after it (`n`) and,
    for a press of "Continue with GitHub" the door counted, the channel it was counted under (`c`,
    `traffic.count_at_door`) — the part of the return address the console's install link carries on (`_callback`).
    Signed, and gone in `STATE_MINUTES`."""
    payload = {"s": state, "v": verifier, "t": issued}
    if next_path:
        payload["n"] = next_path
    if channel:
        payload["c"] = channel
    return seal(secret, payload)


def _unpack_state(secret: str, cookie: Optional[str], *, now: int) -> Optional[dict]:
    """The state cookie's contents, or `None` for anything forged, malformed or stale."""
    return unseal(secret, cookie, now=now)


def exchange(*, client_id: str, client_secret: str, code: str, code_verifier: str,
             redirect_uri: str) -> dict:
    """`POST github.com/login/oauth/access_token` → GitHub's JSON. Raises `ExchangeFailed`."""
    data = urllib.parse.urlencode({
        "client_id": client_id, "client_secret": client_secret, "code": code,
        "code_verifier": code_verifier, "redirect_uri": redirect_uri,
    }).encode("utf-8")
    req = urllib.request.Request(_TOKEN, data=data, method="POST", headers={
        "Accept": "application/json", "User-Agent": "diffox",
        "Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=github.TIMEOUT_S) as response:
            body = json.loads(response.read() or b"{}")
    except (urllib.error.URLError, ValueError) as exc:
        raise ExchangeFailed(
            f"token exchange did not complete ({type(exc).__name__})") from None
    if not isinstance(body, dict) or "access_token" not in body:
        why = body.get("error") if isinstance(body, dict) else "unreadable"
        raise ExchangeFailed(f"token exchange refused ({why})")
    return body


def whoami(token: str) -> tuple[int, str]:
    """`GET /user` with the user's own token → `(id, login)`."""
    _, body = github.request("GET", "/user", token=token)
    return int(body["id"]), str(body["login"])


def current_session(request: Any, conn: Any, *, now=None) -> Optional[Session]:
    """The signed-in customer behind the request's cookie, or `None`."""
    raw = request.cookies.get(SESSION_COOKIE)
    if not raw:
        return None
    digest = _hash(raw)
    row = session_by_token_id(conn, digest, now=now)
    if row is None:
        return None
    return Session(row[0], row[1], row[2], row[3], digest)


def _cookie(response: Response, name: str, value: str, *, max_age: int) -> None:
    response.set_cookie(name, value, max_age=max_age, httponly=True, secure=True,
                        samesite="lax", path="/")


def remember_hat(response: Response, hat: str) -> None:
    """Record which of the two surfaces this browser is on, for the next sign-in.

    Called by the two shells for a reader who HAS two hats (an operator with a GitHub
    session) and by nothing else: a customer's console sets no cookie, so the cookie's
    presence is itself "this browser belongs to an operator" — read only at the sign-in,
    where `is_operator` is checked again anyway.
    """
    if hat not in HATS:
        raise ValueError(hat)
    _cookie(response, HAT_COOKIE, hat, max_age=365 * 24 * 3600)


def remember_account(response: Response, installation_id: int) -> None:
    """Record the account a console page was served in, for the console's door (`ACCOUNT_COOKIE`). Written as
    `remember_hat` writes the hat — the same cookie attributes, the same year — and by `console._shell` alone, for an
    account GitHub listed for the reader on that request. A `ValueError` for anything that is not a positive integer:
    the caller has an installation id or has nothing to remember."""
    if isinstance(installation_id, bool) or not isinstance(installation_id, int) or installation_id <= 0:
        raise ValueError(installation_id)
    _cookie(response, ACCOUNT_COOKIE, str(installation_id), max_age=365 * 24 * 3600)


def remembered_account(request: Any) -> Optional[int]:
    """The installation id `ACCOUNT_COOKIE` carries, or `None`: AN INTEGER OR NOTHING. A cookie is whatever a browser
    sent, so it is read as ASCII digits of an id's length and nothing else — no sign, no space, no other alphabet's
    digits — and what it names is still only a number: the caller checks it against the accounts GitHub lists for the
    person now, and uses it for where to land and never for what may be read."""
    raw = request.cookies.get(ACCOUNT_COOKIE) or ""
    if not (raw.isascii() and raw.isdigit() and len(raw) <= _ACCOUNT_DIGITS):
        return None
    value = int(raw)
    return value if value > 0 else None


def mount_login(app, settings: Settings, *,
                connect: Optional[Callable[[], ContextManager[Any]]] = None,
                exchange: Callable[..., dict] = exchange,
                whoami: Callable[[str], tuple[int, str]] = whoami,
                now: Optional[Callable[[], dt.datetime]] = None,
                tally: Optional[traffic.Tally] = None) -> bool:
    """Mount `/login`, `/callback`, `/logout`, `/welcome` — or only a `/welcome` that
    lands on the front door. Answers whether the sign-in was mounted.

    AN INSTALL LANDS ON THE CONSOLE'S OWN ADDRESS, AND WITHOUT THIS SERVER'S SIGN-IN FIRST: the console signs its
    reader in itself, so sending a person through `/login` before it was one more trip to GitHub for a cookie nothing
    they then opened reads. The count is made here, before the redirect, for a browser
    this server's sign-in knows. A return this server cannot answer goes to the console's door. (The console this
    server drew took a stranger through `/login` first; it and that way left on 2026-12-11.)

    `tally` IS WHERE A PRESS OF "CONTINUE WITH GITHUB" IS COUNTED, at `/login` before the redirect
    (`_login`). Every call to action on the site is that button, so a GET of `/login` is the
    owner's "pressed Install" (site-traffic design, 2026-10-22). With none, `/login` does what it
    always did and counts nothing.

    `/welcome` IS MOUNTED EITHER WAY because GitHub calls it: it is the App's Setup URL,
    where GitHub sends a person who has just installed (or reconfigured) the App, with
    `installation_id` and `setup_action` in the query. Before the secrets exist it can
    only show the front door; a 404 at the end of an install is the dead-button defect
    with GitHub holding the door.

    THE CHANNEL RIDES TO THE INSTALL (installs are counted per channel). A counted press carries the channel it
    was counted under (`traffic.count_at_door`) in the state cookie; the sign-in lands on `/console?ref=<channel>`, sealed
    for the person it landed (`console_channel`); the console's install link carries it as the install's `state` (`traffic.install_link`); and GitHub hands that back where the
    install ends — `/welcome`, or `/callback` when the App asks for the person's authorisation during the install —
    where `tally` counts one `install` under it (`traffic.count_install`). Nothing of it is written to an account.
    """
    if not sign_in_available(settings):
        @app.get("/welcome", include_in_schema=False)
        def _welcome_without_a_door(request: Request):
            return RedirectResponse(f"{_base(request)}/", status_code=302)
        return False
    client_id: str = settings.github_client_id  # type: ignore[assignment]
    client_secret: str = settings.github_client_secret  # type: ignore[assignment]
    secret: str = settings.session_secret  # type: ignore[assignment]
    opener = connect if connect is not None else (lambda: default_connect(settings))
    clock = now if now is not None else (lambda: dt.datetime.now(dt.timezone.utc))

    def _redirect_uri(request: Request) -> str:
        return callback_uri(request, "/callback")

    def _target(installation_id: str) -> str:
        # `isdecimal`, NOT `isdigit`: a superscript two is a digit `int` refuses, and
        # this runs on two anonymous routes, where that one character was a 500. AND ASCII,
        # AND NO LONGER THAN A GITHUB ID (`_ACCOUNT_DIGITS`): `int` reads an Arabic-Indic three
        # as 3, and refuses four thousand digits with an error, which was a 500 too.
        # THE ADDRESS IS MARKED AS THE INSTALL'S OWN LANDING (`WELCOME_MARK`).
        known = installation_id.isascii() and installation_id.isdecimal() and len(installation_id) <= _ACCOUNT_DIGITS
        if not known:
            return "/console"
        # THE CONSOLE'S ADDRESS OF THE ACCOUNT'S HOME
        return f"/console/a/{int(installation_id)}/home?{WELCOME_MARK}=1"

    def _install_channel(request: Request, state: str) -> Optional[str]:
        """The channel an install's end may count under (`install_channel`), for the person signed in on this browser.
        NEVER RAISES, and reads the database only for a `state` shaped like a sealed channel on a signed-in browser: the
        install's end is a redirect the person is waiting on, and a check that fails costs a count and not that."""
        if traffic.channel_of_state(state) is None or not request.cookies.get(SESSION_COOKIE):
            return None
        try:
            with opener() as conn:
                session = current_session(request, conn, now=clock())
        except Exception as exc:  # noqa: BLE001 - see above: a missed count, never a failed redirect
            print(f"diffox: an install's channel could not be checked — {type(exc).__name__}", file=sys.stderr)
            return None
        return install_channel(secret, state, session.github_user_id if session is not None else None)

    @app.get("/welcome", include_in_schema=False)
    def _welcome(request: Request, installation_id: str = "", setup_action: str = "", state: str = ""):
        """GitHub's Setup URL: the person has just installed the App, and lands on that account's home in the
        console, which signs its reader in itself. An install that started on this site brings back the sealed
        channel its link carried (`state`), and is counted under it first (`_install_channel`).

        THE PAGE IS MARKED AS THE INSTALL'S LANDING (`WELCOME_MARK`, step 6 of the own-key program, PR 3), and the console
        sends a manager of an account that stores no key on to Ayarlar's key card: nothing runs before it."""
        if tally is not None:
            traffic.count_install(tally, request, _install_channel(request, state), setup_action)
        return RedirectResponse(f"{_base(request)}{_target(installation_id)}", status_code=302)

    def _count_press(request: Request, into: traffic.Tally) -> Optional[str]:
        """Count this request as a press of the sign-in button, when it is one: the gate a door's press goes
        through (`traffic.count_at_door`) and, here, the rule that is the sign-in's own. Answers the channel the press
        was counted under, `None` when it was not counted.

        A PRESS IS A SIGN-IN THE VISITOR ASKED FOR FROM A PAGE WE COUNT. The caller has already left out one that
        carries a `next`: `/welcome`, the install branch of `/callback` and the console's and admin's own doors
        all send people here with one, and nobody pressed anything. The page is the same-origin `Referer`'s path
        (`traffic.press_page`), and it must also be one the route table serves (`traffic.served`) — a `Referer`
        is whatever its sender wrote, and `seo.indexable` accepts any path of the right shape, so without that
        check `Referer: https://diffox.ai/<anything>` would mint a row of the Growth page for every string a
        stranger cared to send."""
        def page(own: frozenset[str]) -> Optional[str]:
            found = traffic.press_page(request.headers.get("referer"), own)
            return found if found is not None and traffic.served(app, found) else None

        return traffic.count_at_door(into, request, settings.public_url, "press", page)

    @app.get("/login", include_in_schema=False)
    def _login(request: Request, next: str = ""):  # noqa: A002 - GitHub's own word for it
        # THE CHANNEL THE PRESS WAS COUNTED UNDER, and none for a press the door did not count: an install is
        # credited to a channel only when the press that started it was (`traffic.count_at_door`).
        channel = _count_press(request, tally) if tally is not None and not next else None
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        response = RedirectResponse(
            authorize_url(client_id, _redirect_uri(request), state, pkce_challenge(verifier)), status_code=302)
        _cookie(response, STATE_COOKIE,
                _pack_state(secret, state, verifier, int(clock().timestamp()),
                            next_path=safe_next(next), channel=channel),
                max_age=STATE_MINUTES * 60)
        return response

    @app.get("/callback", include_in_schema=False)
    def _callback(request: Request, code: str = "", state: str = "",
                  installation_id: str = "", setup_action: str = "", error: str = ""):
        # THE INSTALLATION-STARTED VARIANT. With "Request user authorization during
        # installation" on, GitHub sends the person here straight from the install, with a
        # `code` and the `installation_id` and NO `state` — the flow did not start with
        # us, so nothing signed it. The code is NOT exchanged: a callback without our state
        # is a login-CSRF vector (a stranger's code, a victim's browser, a victim topping
        # up a stranger's balance). The person is sent through our own sign-in with the
        # installation as `next`; GitHub has just authorised the App, so it answers with
        # no screen and the bounce is invisible.
        #
        # ITS `state`, WHEN IT HAS ONE, IS THE INSTALL LINK'S AND NOT A SIGN-IN'S: the sealed channel the console's
        # link carried (`traffic.channel_of_state`), which no sign-in's state can be taken for. It is counted when its
        # seal holds for the person signed in (`_install_channel`), and the bounce is the same either way.
        if installation_id.isdecimal() and (not state or state.startswith(traffic.CHANNEL_STATE)):
            if tally is not None:
                traffic.count_install(tally, request, _install_channel(request, state), setup_action)
            # THE INSTALL'S END TOO, so it carries the landing's mark as `/welcome` does (`WELCOME_MARK`), and lands
            # on the console directly, as `/welcome` does: it signs its reader in itself.
            return RedirectResponse(f"{_base(request)}{_target(installation_id)}", status_code=302)
        packed = _unpack_state(secret, request.cookies.get(STATE_COOKIE),
                               now=int(clock().timestamp()))
        if packed is None or not state or not hmac.compare_digest(
                packed["s"].encode("utf-8"), state.encode("utf-8")):
            # THE CONSOLE'S DOOR, as the API's own return does (`console_files.SIGN_IN_NOT_STARTED`): a person, and a
            # line of plain text was a black screen in a dark-themed browser. Nothing of the request rides on it.
            return RedirectResponse(f"{_base(request)}{console_files.SIGN_IN_NOT_STARTED}", status_code=302)
        def door(reason: str) -> RedirectResponse:
            # A SIGN-IN THAT ENDED WITHOUT ONE, said on the console's door: the reason it has words for, and the
            # sign-in's cookie gone with it. A line of plain text was a black screen in a
            # dark-themed browser. Nothing of GitHub's answer rides on the address.
            response = RedirectResponse(f"{_base(request)}{console_files.sign_in_door(reason)}", status_code=302)
            response.delete_cookie(STATE_COOKIE, path="/")
            return response

        if not code:
            # GITHUB'S OWN WORD FOR A PERSON WHO DECLINED is `access_denied`; anything else is GitHub not finishing
            return door("declined" if error == "access_denied" else "unavailable")
        try:
            granted = exchange(client_id=client_id, client_secret=client_secret, code=code,
                               code_verifier=packed["v"], redirect_uri=_redirect_uri(request))
            user_id, login = whoami(granted["access_token"])
        except (ExchangeFailed, github.GitHubError, KeyError, ValueError) as exc:
            # The message names the class and the exchange's own words; never the code.
            print(f"diffox: sign-in failed at GitHub — {type(exc).__name__}: {exc}",
                  file=sys.stderr)
            return door("unavailable")
        hours = session_hours(granted)
        expires = clock() + dt.timedelta(hours=hours)
        raw = secrets.token_urlsafe(32)
        with opener() as conn:
            open_session(conn, token_id_hash=_hash(raw), github_user_id=user_id,
                         login=login, token=granted["access_token"], expires_at=expires)
        # WHERE THE PERSON WORKS, when they asked for nowhere in particular. An
        # operator's surface is the fleet; a customer's is their own installations. An
        # explicit `next` still wins — the install brings people back with one, and it is
        # the console's path even for an operator.
        remembered = request.cookies.get(HAT_COOKIE)
        landing = (safe_next(packed.get("n"))
                   or (f"/{remembered}" if is_operator(settings, user_id) and remembered in HATS
                       else "/admin" if is_operator(settings, user_id) else "/console"))
        # THE CHANNEL GOES ON IN THE ADDRESS, to the console's install link: a customer's landing on the console's
        # door, and only that one — an explicit `next` and an operator's door are no install's start. SEALED for the
        # person it landed (`console_channel`): an address is something anyone can type.
        carried = traffic.normalise(packed["c"]) if "c" in packed and isinstance(packed["c"], str) else None
        if carried is not None and landing == "/console":
            landing = f"/console?{urllib.parse.urlencode({'ref': carried, 'rs': _ref_seal(secret, carried, user_id)})}"
        response = RedirectResponse(f"{_base(request)}{landing}", status_code=302)
        _cookie(response, SESSION_COOKIE, raw, max_age=hours * 3600)
        response.delete_cookie(STATE_COOKIE, path="/")
        return response

    @app.post("/logout", include_in_schema=False)
    def _logout(request: Request):
        raw = request.cookies.get(SESSION_COOKIE)
        if raw:
            with opener() as conn:
                close_session(conn, _hash(raw))
        response = RedirectResponse(f"{_base(request)}/", status_code=303)
        response.delete_cookie(SESSION_COOKIE, path="/")
        return response

    return True
