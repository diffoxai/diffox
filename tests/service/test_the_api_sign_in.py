"""The API's sign-in end to end, against the real schema and a fake GitHub: `api_auth`'s module docstring, asked.

The console and the fake GitHub it signs in through are `tests/service/api_console.py`'s, shared with the account
requests' tests.
"""
from __future__ import annotations

import datetime as dt
import secrets
from typing import Optional
from urllib.parse import parse_qs, urlsplit

import pytest

from diffox.service import api_auth, api_store, console_files, github, login
from tests.service.api_console import CONSOLE, NOW, REDIRECT, STATE, Console
from tests.service.api_console import refused as _refused

pytestmark = pytest.mark.usefixtures("_database_gate")


def test_the_whole_sign_in_from_meta_to_sign_out(db):
    console = Console(db)
    assert console.get("/api/v1/meta").json()["sign_in"]["provider"] == "github"

    went, _ = console.authorize()
    github_url = urlsplit(went.headers["location"])
    sent = parse_qs(github_url.query)
    assert (github_url.netloc, github_url.path) == ("github.com", "/login/oauth/authorize")
    assert sent["client_id"] == ["Iv1.client"] and sent["code_challenge_method"] == ["S256"]
    assert sent["redirect_uri"] == ["https://testserver/api/v1/auth/callback"]
    cookie = went.headers["set-cookie"]
    assert cookie.startswith(api_auth.STATE_COOKIE + "=") and "HttpOnly" in cookie and "Secure" in cookie
    assert "Path=/api/v1/auth" in cookie, cookie

    tokens = console.tokens()
    assert tokens["token_type"] == "Bearer" and tokens["expires_in"] == api_auth.ACCESS_SECONDS
    # THE SIGN-IN ENDS WHEN GITHUB'S TOKEN DOES, at most `login.SESSION_HOURS`: read off what the fake GitHub granted.
    ends = api_auth._instant(NOW + dt.timedelta(hours=login.session_hours(console.github.granted)))
    assert tokens["refresh_expires_at"] == ends, "the sign-in ends with GitHub's own token"
    me = console.me(tokens["access_token"])
    assert me.json() == {"github_user_id": 7, "login": "mert",
                         "avatar_url": "https://avatars.githubusercontent.com/u/7?v=4", "is_operator": False,
                         "session": {"expires_at": ends}}
    assert me.headers["cache-control"] == "no-store"

    console.clock.wait(minutes=14)
    asked_before = len(console.github.asked)
    renewed = console.refresh(tokens["refresh_token"])
    assert renewed.status_code == 200, renewed.text
    assert console.github.asked[asked_before:] == ["ghu_gh-code"], \
        "the refresh asked GitHub, with the token kept on the server"
    fresh = renewed.json()
    assert fresh["access_token"] != tokens["access_token"] and fresh["refresh_token"] != tokens["refresh_token"]
    assert fresh["refresh_expires_at"] == tokens["refresh_expires_at"], "a refresh never extends the family"
    assert console.me(fresh["access_token"]).status_code == 200

    assert console.revoke(fresh["access_token"]).status_code == 204
    _refused(console.me(fresh["access_token"]), 401, "unauthenticated")
    _refused(console.refresh(fresh["refresh_token"]), 400, "invalid_grant")
    assert console.events() == ["signed_in", "refreshed", "signed_out"]
    assert console.family() == ("signed_out", False), "a revoked family holds no GitHub token"


def test_the_github_token_is_kept_on_the_server_and_never_answered(db):
    console = Console(db)
    tokens = console.tokens()
    console.me(tokens["access_token"])
    console.refresh(tokens["refresh_token"])

    stored = db.execute("SELECT token FROM api_sessions").fetchone()[0]
    assert stored == "ghu_gh-code", "control: the token the search looks for is the one GitHub gave"
    assert len(console.seen) >= 5
    for response in console.seen:
        assert stored not in response.text and stored not in str(response.headers), response.request.url
    hashes = db.execute("SELECT refresh_hash, access_hash FROM api_tokens").fetchall()
    assert all(tokens["refresh_token"] not in row and tokens["access_token"] not in row for row in hashes)
    assert api_auth.digest(tokens["access_token"]) in {row[1] for row in hashes}, "control: stored as its hash"


def test_a_one_time_code_works_once_and_its_second_use_ends_the_sign_in(db):
    console = Console(db)
    code, verifier = console.sign_in()
    first = console.trade(code, verifier)
    assert first.status_code == 200, first.text

    _refused(console.trade(code, verifier), 400, "invalid_grant")

    _refused(console.me(first.json()["access_token"]), 401, "unauthenticated")
    assert console.family() == ("code_reused", False)
    assert console.events() == ["signed_in", "code_reused"]


@pytest.mark.parametrize("wrong", ["late", "verifier", "address"])
def test_a_code_that_is_late_or_comes_with_the_wrong_verifier_or_address_is_refused_and_spent(db, wrong):
    console = Console(db)
    code, verifier = console.sign_in()
    if wrong == "late":
        console.clock.wait(seconds=api_auth.CODE_SECONDS + 1)
    turned_down = console.trade(code, secrets.token_urlsafe(48) if wrong == "verifier" else verifier,
                                redirect=REDIRECT + "/other" if wrong == "address" else REDIRECT)

    _refused(turned_down, 400, "invalid_grant")
    console.clock.at = NOW
    _refused(console.trade(code, verifier), 400, "invalid_grant")
    assert console.family() == ("code_refused", False)
    assert console.events() == ["signed_in", "code_refused"]


def test_a_code_one_second_before_its_end_is_still_good(db):
    """The positive control `late` above needs: the same wait, a second shorter, is not refused."""
    console = Console(db)
    code, verifier = console.sign_in()
    console.clock.wait(seconds=api_auth.CODE_SECONDS - 1)

    assert console.trade(code, verifier).status_code == 200


def test_a_code_nobody_issued_is_refused_and_ends_nothing(db):
    console = Console(db)
    code, verifier = console.sign_in()

    _refused(console.trade("a-code-nobody-issued-0123456789", verifier), 400, "invalid_grant")

    assert console.trade(code, verifier).status_code == 200, "the real code is untouched"


def test_a_spent_refresh_token_presented_again_ends_the_whole_family(db):
    console = Console(db)
    first = console.tokens()
    second = console.refresh(first["refresh_token"]).json()
    asked_before = len(console.github.asked)

    _refused(console.refresh(first["refresh_token"]), 400, "invalid_grant")
    assert len(console.github.asked) == asked_before, "a copy is caught before GitHub is asked anything"

    _refused(console.refresh(second["refresh_token"]), 400, "invalid_grant")
    _refused(console.me(second["access_token"]), 401, "unauthenticated")
    assert console.family() == ("refresh_reused", False)
    assert console.events() == ["signed_in", "refreshed", "refresh_reused"]


def test_a_refresh_token_spent_while_github_was_asked_ends_the_family_too(db):
    """The second presenter can arrive between the read and the lock: GitHub is asked with no row held."""
    console = Console(db)
    tokens = console.tokens()

    def _the_other_request() -> None:
        assert console.refresh(tokens["refresh_token"]).status_code == 200

    console.github.meanwhile = _the_other_request
    _refused(console.refresh(tokens["refresh_token"]), 400, "invalid_grant")

    assert console.family() == ("refresh_reused", False)


def test_github_answering_401_at_a_refresh_ends_the_sign_in(db):
    console = Console(db)
    tokens = console.tokens()
    console.github.refusal = github.GitHubError("GET /user failed (401)", status=401)

    refused = console.refresh(tokens["refresh_token"])

    _refused(refused, 401, "github_session_revoked")
    assert console.family() == ("github_revoked", False)
    assert console.events() == ["signed_in", "github_revoked"]
    _refused(console.me(tokens["access_token"]), 401, "unauthenticated")


def test_github_unreachable_at_a_refresh_writes_nothing_and_the_same_token_works_after(db):
    console = Console(db)
    tokens = console.tokens()
    console.github.refusal = github.GitHubError("GET /user did not reach GitHub (TimeoutError)")

    refused = console.refresh(tokens["refresh_token"])

    _refused(refused, 503, "github_unavailable")
    assert refused.headers["retry-after"] == str(api_auth.GITHUB_RETRY_S)
    assert refused.json()["retry_after_s"] == api_auth.GITHUB_RETRY_S
    assert console.events() == ["signed_in"] and console.family() == (None, True)
    console.github.refusal = None
    assert console.refresh(tokens["refresh_token"]).status_code == 200, "the refresh token was not spent"


def test_a_person_renamed_at_github_is_shown_by_the_new_name_after_a_refresh(db):
    console = Console(db)
    tokens = console.tokens()
    console.github.user = (7, "mert-renamed")

    fresh = console.refresh(tokens["refresh_token"]).json()

    assert console.me(fresh["access_token"]).json()["login"] == "mert-renamed"


def test_a_different_person_behind_the_token_ends_the_sign_in(db):
    console = Console(db)
    tokens = console.tokens()
    console.github.user = (8, "someone-else")

    _refused(console.refresh(tokens["refresh_token"]), 401, "github_session_revoked")
    assert console.family() == ("github_revoked", False)


def test_an_access_token_that_ran_out_says_so_and_still_signs_out(db):
    console = Console(db)
    tokens = console.tokens()
    assert console.me(tokens["access_token"]).status_code == 200
    console.clock.wait(seconds=api_auth.ACCESS_SECONDS)

    _refused(console.me(tokens["access_token"]), 401, "token_expired")
    _refused(console.me("x" * 43), 401, "unauthenticated")
    _refused(console.get("/api/v1/me", headers={"Authorization": "Basic abc"}), 401, "unauthenticated")
    assert console.revoke(tokens["access_token"]).status_code == 204
    assert console.family() == ("signed_out", False)


def test_no_refresh_outlives_the_family(db):
    console = Console(db)
    tokens = console.tokens()
    console.clock.wait(hours=login.SESSION_HOURS)
    asked_before = len(console.github.asked)

    _refused(console.refresh(tokens["refresh_token"]), 400, "invalid_grant")
    assert len(console.github.asked) == asked_before, "an ended family does not ask GitHub anything"


def test_the_last_access_token_ends_with_the_family(db):
    console = Console(db)
    tokens = console.tokens()
    console.clock.wait(hours=login.SESSION_HOURS, minutes=-5)

    fresh = console.refresh(tokens["refresh_token"]).json()

    assert fresh["expires_in"] == 5 * 60, "five minutes were left of the family, not fifteen"


def test_a_sign_out_says_why_and_a_second_one_changes_nothing(db):
    console = Console(db)
    tokens = console.tokens()

    assert console.revoke(tokens["access_token"], reason="github_revoked").status_code == 204
    assert console.revoke(tokens["access_token"]).status_code == 204

    assert console.family() == ("github_revoked", False)
    assert console.events() == ["signed_in", "github_revoked"]
    _refused(console.revoke(tokens["access_token"], reason="bored"), 400, "validation_failed")
    _refused(console.revoke("y" * 43), 401, "unauthenticated")


@pytest.mark.parametrize("address", [
    "https://elsewhere.example/auth/back",
    "https://diffox.ai.elsewhere.example/auth/back",
    "https://diffox.ai@elsewhere.example/auth/back",
    "https://diffox.ai:8443/auth/back",
    "http://diffox.ai/auth/back",
    "https://diffox.ai/auth/back#fragment",
    "https://diffox.ai\\@elsewhere.example/",
    "//elsewhere.example/auth/back",
    "https://diffox.ai",
    "",
])
def test_authorize_sends_nobody_to_an_address_off_the_console_list(db, address):
    console = Console(db)

    refused, _ = console.authorize(redirect=address)

    _refused(refused, 400, "redirect_uri_not_allowed")
    assert "location" not in refused.headers and "set-cookie" not in refused.headers
    went, _ = console.authorize()
    assert went.status_code == 302, "control: the console's own address is sent on"


@pytest.mark.parametrize("field, value", [("state", "short"), ("code_challenge", "x" * 42),
                                          ("code_challenge_method", "plain")])
def test_authorize_names_what_is_wrong_with_the_rest(db, field, value):
    console = Console(db)
    params = {"redirect_uri": REDIRECT, "state": STATE, "code_challenge": "a" * 43, "code_challenge_method": "S256"}
    params[field] = value

    refused = console.get("/api/v1/auth/authorize", params=params)

    _refused(refused, 400, "validation_failed")
    assert [wrong["name"] for wrong in refused.json()["fields"]] == [field]


def test_a_return_this_browser_did_not_start_is_refused_and_sent_only_to_the_console_s_own_door(db):
    """Refused: the code is never traded and the address the person asked for is never used. And a person is at this
    address in a browser, so the answer is the console's door, which says the link is no longer good, and not a
    page of JSON (which a dark-themed browser drew as a black screen with a line on it). The door's address is
    this server's and fixed: nothing of the request rides on it."""
    console = Console(db)

    stranger = console.get("/api/v1/auth/callback", params={"code": "c", "state": "s"})
    console.authorize()
    forged = console.get("/api/v1/auth/callback", params={"code": "c", "state": "not-the-one-we-sent"})

    for refused in (stranger, forged):
        assert refused.status_code == 302, refused.text
        assert refused.headers["location"] == console_files.SIGN_IN_NOT_STARTED == "/console/sign-in?reason=not_started"
    assert console.github.exchanged == [], "no code was traded"
    assert db.execute("SELECT count(*) FROM api_sessions").fetchone()[0] == 0


def test_a_return_to_a_console_no_longer_on_the_list_goes_to_the_door_too(db):
    """The sign-in began for a console this server sent codes to, and by its return that origin had left the list
    (`Settings.console_origins`). The address it asked for is not used, and the person is at the console's door
    rather than a page of JSON. THE SAME SECRET ON BOTH SIDES, so the cookie is good and only the list changed."""
    from tests.service.api_console import settings_for

    before = Console(db)
    went, _verifier = before.authorize()
    assert went.status_code == 302, went.text
    theirs = parse_qs(urlsplit(went.headers["location"]).query)["state"][0]
    after = Console(db, settings=settings_for(console_origins=("https://elsewhere.example",)))
    after.client.cookies = before.client.cookies
    back = after.get("/api/v1/auth/callback", params={"code": "c", "state": theirs})
    assert back.status_code == 302 and back.headers["location"] == console_files.SIGN_IN_NOT_STARTED, back.text
    # POSITIVE CONTROL: with the list as it was, the same return goes back to the console with its code
    control = before.get("/api/v1/auth/callback", params={"code": "c", "state": theirs})
    assert control.status_code == 302 and control.headers["location"].startswith(REDIRECT), control.headers.get("location")


def test_a_person_who_declines_at_github_goes_back_to_the_console_with_access_denied(db):
    console = Console(db)
    went, _ = console.authorize()
    theirs = parse_qs(urlsplit(went.headers["location"]).query)["state"][0]

    back = console.get("/api/v1/auth/callback", params={"error": "access_denied", "state": theirs})

    assert back.status_code == 302
    assert parse_qs(urlsplit(back.headers["location"]).query) == {"error": ["access_denied"], "state": [STATE]}
    assert console.github.exchanged == [] and console.events() == []


def test_the_code_is_traded_with_the_callback_address_the_authorize_step_named(db):
    """Two halves of one operation: GitHub refuses a trade whose `redirect_uri` is not the one its authorize page was
    given, so the address is resolved once, at the first step, and the callback's own headers do not decide it."""
    console = Console(db)
    went = console.get("/api/v1/auth/authorize", headers={"x-forwarded-host": "first.example"}, params={
        "redirect_uri": REDIRECT, "state": STATE, "code_challenge": "a" * 43, "code_challenge_method": "S256"})
    named = parse_qs(urlsplit(went.headers["location"]).query)
    theirs = named["state"][0]

    back = console.get("/api/v1/auth/callback", headers={"x-forwarded-host": "second.example"},
                       params={"code": "gh-code", "state": theirs})

    assert back.status_code == 302, back.text
    assert named["redirect_uri"] == ["https://first.example/api/v1/auth/callback"], "control: the header was read"
    assert [traded["redirect_uri"] for traded in console.github.exchanged] == named["redirect_uri"]


def test_github_failing_the_trade_goes_back_to_the_console_with_temporarily_unavailable(db, capsys):
    console = Console(db)
    console.github.trade_refusal = login.ExchangeFailed("token exchange refused (bad_verification_code)")
    went, _ = console.authorize()
    theirs = parse_qs(urlsplit(went.headers["location"]).query)["state"][0]

    back = console.get("/api/v1/auth/callback", params={"code": "c", "state": theirs})

    assert parse_qs(urlsplit(back.headers["location"]).query) == {"error": ["temporarily_unavailable"],
                                                                  "state": [STATE]}
    err = capsys.readouterr().err
    assert "bad_verification_code" in err and back.headers["x-request-id"] in err, err
    assert db.execute("SELECT count(*) FROM api_sessions").fetchone()[0] == 0


def test_the_token_request_names_unknown_and_missing_fields(db):
    console = Console(db)
    code, verifier = console.sign_in()

    extra = console.post("/api/v1/auth/token", json={"grant_type": "refresh_token", "refresh_token": "r",
                                                     "scope": "everything"})
    missing = console.post("/api/v1/auth/token", json={"grant_type": "authorization_code", "code": code,
                                                       "redirect_uri": REDIRECT})
    other = console.post("/api/v1/auth/token", json={"grant_type": "password"})
    form = console.post("/api/v1/auth/token", data={"grant_type": "refresh_token", "refresh_token": "r"})

    _refused(extra, 400, "unknown_field")
    assert extra.json()["fields"] == [{"name": "scope", "code": "unknown"}]
    _refused(missing, 400, "validation_failed")
    assert missing.json()["fields"] == [{"name": "code_verifier", "code": "missing"}]
    _refused(other, 400, "unsupported_grant_type")
    _refused(form, 415, "unsupported_media_type")
    assert console.trade(code, verifier).status_code == 200, "a refused request spent nothing"


def test_an_operator_is_told_so(db):
    console = Console(db)
    console.github.user = (99, "the-operator")

    assert console.me(console.tokens()["access_token"]).json()["is_operator"] is True


def test_the_sweep_takes_ended_and_unfinished_sign_ins_and_keeps_the_rest(db):
    def family(*, ends: dt.datetime, code_ends: Optional[dt.datetime] = None, used: bool = False,
               pair: bool = False) -> int:
        made = api_store.open_family(db, github_user_id=7, login="mert", token="ghu_x", origin=CONSOLE,
                                     at=NOW, expires_at=ends)
        if code_ends is not None:
            api_store.issue_code(db, code_hash=secrets.token_hex(8), family_id=made.family_id,
                                 redirect_uri=REDIRECT, code_challenge="c", expires_at=code_ends)
            if used:
                db.execute("UPDATE oauth_codes SET used_at = %s WHERE family_id = %s", (NOW, made.family_id))
        if pair:
            api_store.issue_pair(db, family_id=made.family_id, access_hash=secrets.token_hex(8),
                                 refresh_hash=secrets.token_hex(8), at=NOW, access_expires_at=NOW)
        api_store.record(db, made, api_store.SIGNED_IN, at=NOW)
        return made.family_id

    later = NOW + dt.timedelta(hours=8)
    live = family(ends=later, code_ends=NOW - dt.timedelta(seconds=1), used=True, pair=True)
    waiting = family(ends=later, code_ends=NOW + dt.timedelta(seconds=30))
    ended = family(ends=NOW, pair=True)
    abandoned = family(ends=later, code_ends=NOW - dt.timedelta(seconds=1))
    refused = family(ends=later, code_ends=NOW + dt.timedelta(seconds=30), used=True)

    assert api_store.sweep(db, now=NOW) == 3

    kept = {row[0] for row in db.execute("SELECT family_id FROM api_sessions")}
    assert kept == {live, waiting}, (kept, {"ended": ended, "abandoned": abandoned, "refused": refused})
    assert db.execute("SELECT count(*) FROM api_tokens").fetchone()[0] == 1, "the ended family's pair went with it"
    assert db.execute("SELECT count(*) FROM auth_events").fetchone()[0] == 5, "the record outlives the sessions"
