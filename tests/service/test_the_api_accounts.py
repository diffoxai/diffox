"""The API's account requests (`api_accounts`) and the roles behind them (`api_roles`), end to end against the real
schema and a fake GitHub that lists the person's installations and memberships (`tests/service/api_console.py`).

The fake GitHub signs in user 7, `mert`.
"""
from __future__ import annotations

import datetime as dt
from urllib.parse import parse_qs, urlsplit

import psycopg
import pytest

from diffox.service import api_auth, api_roles, api_store, console, diary_access, github, records
from tests.service.api_console import CONSOLE, NOW, Console, refused, settings_for

pytestmark = pytest.mark.usefixtures("_database_gate")

ME = "mert"


def _row(db, installation_id: int, login: str, *, status: str = "allowed", installed_at=None, uninstalled_at=None,
         lang=None) -> None:
    db.execute("INSERT INTO installations (installation_id, account_login, status, installed_at, uninstalled_at, lang) "
               "VALUES (%s, %s, %s, %s, %s, %s)",
               (installation_id, login, status, installed_at or NOW - dt.timedelta(days=60), uninstalled_at, lang))


def _review(db, installation_id: int, review_id: str, repo: str, *, completed: bool = True, days_ago: int = 0) -> None:
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, completed, created_at) "
               "VALUES (%s, %s, %s, 1, %s, '{}'::jsonb, %s, now() - make_interval(days => %s))",
               (review_id, installation_id, repo, f"head-{review_id}", completed, days_ago))


def _bearer(console_: Console) -> tuple[Console, dict]:
    """The console and the tokens its sign-in got."""
    return console_, console_.tokens()


def _every_kind(db) -> Console:
    """A person GitHub lists seven installations for, three of them theirs to read: their own personal account, an
    organization they administer and one they are a member of."""
    the = Console(db)
    the.github.install(11, ME, "User")
    the.github.install(12, "zed", "User")
    the.github.install(21, "acme", role="admin")
    the.github.install(22, "Beta", role="member")
    the.github.install(23, "gamma", role="billing_manager")
    the.github.install(24, "delta")
    the.github.install(25, "eps", role="member", state="pending")
    for iid, login in ((11, ME), (12, "zed"), (21, "acme"), (22, "Beta"), (23, "gamma"), (24, "delta"), (25, "eps")):
        _row(db, iid, login)
    return the


def _without_request_id(response) -> dict:
    return {k: v for k, v in response.json().items() if k != "request_id"}


def test_each_account_github_lists_is_read_as_its_role_or_not_at_all(db):
    the, tokens = _bearer(_every_kind(db))
    listed = the.accounts(tokens["access_token"])
    assert listed.status_code == 200, listed.text
    assert listed.headers["cache-control"] == "no-store"
    items = listed.json()["items"]
    assert [(i["installation_id"], i["login"], i["type"], i["role"]) for i in items] == [
        (21, "acme", "Organization", "owner"), (22, "Beta", "Organization", "member"), (11, ME, "User", "owner")], \
        "the console's order, by login whatever its case; somebody else's account, a billing manager, a non-member " \
        "and a pending invitation are not read"
    assert listed.json()["as_of"] == api_auth._instant(NOW), "the list says when GitHub was asked"

    nobody = the.account(tokens["access_token"], 999_999)
    refused(nobody, 404, "not_found")
    for theirs in (12, 23, 24, 25):
        answer = the.account(tokens["access_token"], theirs)
        refused(answer, 404, "not_found")
        assert _without_request_id(answer) == _without_request_id(nobody), \
            "an account GitHub lists to somebody who may not read it answers what one that does not exist answers"


def test_the_owner_may_manage_and_the_member_may_only_read(db):
    the, tokens = _bearer(_every_kind(db))
    owner = the.account(tokens["access_token"], 21).json()
    member = the.account(tokens["access_token"], 22).json()
    assert (owner["role"], member["role"]) == ("owner", "member")
    managing = {"settings.write", "repository_settings.write", "key.manage"}
    assert managing <= set(owner["permissions"]), owner["permissions"]
    assert not managing & set(member["permissions"]), member["permissions"]
    assert "settings.read" in owner["permissions"] and "settings.read" in member["permissions"]
    assert owner["permissions"] == list(api_roles.PERMISSIONS["owner"]), "the console is handed the role's list whole"
    assert the.account(tokens["access_token"], 11).json()["role"] == "owner", "a personal account is its owner's"


def test_between_refreshes_the_requests_ask_github_no_role(db):
    """THE ROLE IS THE ONE KEPT WITH THE SIGN-IN: no account request asks GitHub for the accounts or a membership again.
    The one thing the list asks is the repositories GitHub shows a member of each account they do not own, for its two
    counts (`api_accounts.reader_scope`), and that answer is kept: three lists ask it once."""
    the, tokens = _bearer(_every_kind(db))
    asked = list(the.github.requested)
    assert "/user/installations?per_page=100" in asked and "/user/memberships/orgs/acme" in asked, \
        "the sign-in asked GitHub for the accounts"
    for _ in range(3):
        assert the.accounts(tokens["access_token"]).status_code == 200
        assert the.account(tokens["access_token"], 22).status_code == 200
    assert the.github.requested[:len(asked)] == asked
    assert the.github.requested[len(asked):] == ["/user/installations/22/repositories?per_page=100&page=1"], \
        "no role was asked again, and the member's repositories were asked once, for the one account they do not own"


def test_a_refresh_reads_the_roles_again_and_until_then_the_last_answer_stands(db):
    the, tokens = _bearer(_every_kind(db))
    the.github.memberships["Beta"] = ("active", "admin")
    the.clock.wait(minutes=5)
    assert the.account(tokens["access_token"], 22).json()["role"] == "member", "at most one access token's life old"

    renewed = the.refresh(tokens["refresh_token"]).json()
    promoted = the.account(renewed["access_token"], 22).json()
    assert promoted["role"] == "owner" and "key.manage" in promoted["permissions"]
    assert promoted["as_of"] == api_auth._instant(NOW + dt.timedelta(minutes=5)), "the refresh asked GitHub again"

    del the.github.memberships["Beta"]
    the.clock.wait(minutes=5)
    again = the.refresh(renewed["refresh_token"]).json()
    refused(the.account(again["access_token"], 22), 404, "not_found")
    assert [i["installation_id"] for i in the.accounts(again["access_token"]).json()["items"]] == [21, 11], \
        "the person left Beta at GitHub, and the refresh after it no longer lists it"


@pytest.mark.parametrize("failure", [github.GitHubError("GET /user/installations did not reach GitHub (TimeoutError)"),
                                     github.GitHubError("GET /user/installations answered 502", status=502)])
def test_github_failing_to_list_at_a_refresh_keeps_the_accounts_and_the_refresh_token(db, failure):
    the, tokens = _bearer(_every_kind(db))
    the.clock.wait(minutes=14)
    the.github.listing_refusal = failure
    refused(the.refresh(tokens["refresh_token"]), 503, "github_unavailable")
    still = the.accounts(tokens["access_token"]).json()
    assert [i["installation_id"] for i in still["items"]] == [21, 22, 11]
    assert still["as_of"] == api_auth._instant(NOW), "nothing was written"

    the.github.listing_refusal = None
    assert the.refresh(tokens["refresh_token"]).status_code == 200, "the same refresh token works afterwards"


def test_github_answering_401_to_the_account_list_ends_the_sign_in(db):
    the, tokens = _bearer(_every_kind(db))
    the.github.listing_refusal = github.GitHubError("GET /user/installations answered 401", status=401)
    refused(the.refresh(tokens["refresh_token"]), 401, "github_session_revoked")
    assert the.family() == ("github_revoked", False)


def test_a_sign_in_whose_accounts_github_could_not_list_goes_back_with_temporarily_unavailable(db, capsys):
    the = _every_kind(db)
    the.github.listing_refusal = github.GitHubError("GET /user/installations answered 502", status=502)
    went, _ = the.authorize()
    theirs = parse_qs(urlsplit(went.headers["location"]).query)["state"][0]
    back = the.get("/api/v1/auth/callback", params={"code": "gh-code", "state": theirs})
    assert back.status_code == 302, back.text
    assert parse_qs(urlsplit(back.headers["location"]).query)["error"] == ["temporarily_unavailable"]
    assert db.execute("SELECT count(*) FROM api_sessions").fetchone()[0] == 0, "no sign-in was opened"
    assert "GitHubError" in capsys.readouterr().err


def test_a_sign_in_whose_accounts_were_never_read_is_sent_to_refresh_and_none_is_an_empty_list(db):
    the, tokens = _bearer(_every_kind(db))
    assert the.accounts(tokens["access_token"]).status_code == 200, "positive control: read, it answers"
    db.execute("DELETE FROM api_accounts")
    db.execute("UPDATE api_sessions SET accounts_read_at = NULL")
    refused(the.accounts(tokens["access_token"]), 401, "token_expired")
    refused(the.account(tokens["access_token"], 21), 401, "token_expired")

    renewed = the.refresh(tokens["refresh_token"]).json()
    assert len(the.accounts(renewed["access_token"]).json()["items"]) == 3, "the refresh read them"

    the.github.installations.clear()
    emptied = the.refresh(renewed["refresh_token"]).json()
    answer = the.accounts(emptied["access_token"])
    assert answer.status_code == 200 and answer.json()["items"] == [], \
        "GitHub listing nothing is an empty list, not a refresh"


def test_an_account_s_state_is_the_state_card_s_and_a_removed_one_is_not_found(db):
    the = Console(db)
    for iid, login in ((31, "arriving"), (32, "young"), (33, "waiting"), (34, "on"), (35, "off"), (36, "gone")):
        the.github.install(iid, login, role="member")
    _row(db, 32, "young", status="pending", installed_at=NOW - dt.timedelta(seconds=console.SETTING_UP_S - 10))
    _row(db, 33, "waiting", status="pending", installed_at=NOW - dt.timedelta(seconds=console.SETTING_UP_S + 10))
    _row(db, 34, "on", status="allowed", lang="tr")
    _row(db, 35, "off", status="blocked")
    _row(db, 36, "gone", uninstalled_at=NOW - dt.timedelta(minutes=1))
    tokens = the.tokens()
    states = {i["installation_id"]: i["state"] for i in the.accounts(tokens["access_token"]).json()["items"]}
    assert states == {31: "arriving", 32: "setting_up", 33: "pending", 34: "allowed", 35: "blocked"}, states
    refused(the.account(tokens["access_token"], 36), 404, "not_found")

    arriving = the.account(tokens["access_token"], 31).json()
    assert (arriving["state"], arriving["lang"], arriving["installed_at"]) == ("arriving", None, None)
    on = the.account(tokens["access_token"], 34).json()
    assert (on["state"], on["lang"]) == ("allowed", "tr")
    assert on["installed_at"] == api_auth._instant(NOW - dt.timedelta(days=60))


def test_the_key_is_named_by_its_last_four_and_its_seal_never_leaves(db):
    """AN OWNER READS WHEN AND BY WHOM, A MEMBER ONLY WHETHER AND THE LAST FOUR, as the key's own requests answer it
    (this answer once gave a member both). The control for the member is what an owner reads of
    the same kind of row, which shows both."""
    the, tokens = _bearer(_every_kind(db))
    seal = "v1.the-sealed-part.never-answered"
    for installation_id, tail in ((21, "abcd"), (22, "wxyz")):
        db.execute("INSERT INTO provider_keys (installation_id, provider, sealed, tail, set_at, set_by_id, set_by_login) "
                   "VALUES (%s, %s, %s, %s, %s, 7, %s)", (installation_id, records.OWN_KEY_PROVIDER, seal, tail, NOW, ME))
    keyed = the.account(tokens["access_token"], 21)
    assert keyed.json()["key"] == {"provider": records.OWN_KEY_PROVIDER, "present": True, "tail": "abcd",
                                   "set_at": api_auth._instant(NOW), "set_by": {"login": ME}}
    assert the.account(tokens["access_token"], 22).json()["key"] == {
        "provider": records.OWN_KEY_PROVIDER, "present": True, "tail": "wxyz", "set_at": None, "set_by": None}
    assert the.account(tokens["access_token"], 11).json()["key"] == {
        "provider": records.OWN_KEY_PROVIDER, "present": False, "tail": None, "set_at": None, "set_by": None}
    listed = the.accounts(tokens["access_token"])
    assert {i["installation_id"]: i["key_present"] for i in listed.json()["items"]} == {21: True, 22: True, 11: False}
    assert all(seal not in response.text for response in the.seen), "no answer carries the seal"


def test_the_counts_are_hesaplarim_s_and_say_their_window(db):
    the, tokens = _bearer(_every_kind(db))
    _review(db, 21, "r1", "acme/api")
    _review(db, 21, "r2", "acme/API")
    _review(db, 21, "r3", "acme/web", days_ago=console.OVERVIEW_DAYS + 10)
    _review(db, 21, "r4", "acme/api", completed=False)
    items = {i["installation_id"]: i for i in the.accounts(tokens["access_token"]).json()["items"]}
    assert items[21]["repositories_reviewed"] == 2, "two repositories finished a review, one name in two cases"
    assert items[21]["recent_reviews"] == {"days": console.OVERVIEW_DAYS, "count": 3}, "every review of the window"
    assert (items[22]["repositories_reviewed"], items[22]["recent_reviews"]["count"]) == (0, 0)

    busy, quiet = the.account(tokens["access_token"], 21).json(), the.account(tokens["access_token"], 22).json()
    assert (busy["ever_reviewed"], busy["reviewing_now"]) == (True, True)
    assert (quiet["ever_reviewed"], quiet["reviewing_now"]) == (False, False)


def test_a_member_s_counts_are_of_the_repositories_github_shows_them(db):
    """A MEMBER IS COUNTED WHAT HESAPLARIM COUNTS THEM (`api_accounts.reader_scope`): the repositories
    GitHub keeps from them are in neither count, and an account whose list GitHub did not give is counted nothing, `null`,
    with its `scope` saying why. An owner's account beside it is the control, counted whole and never asked about."""
    the, tokens = _bearer(_every_kind(db))
    the.github.repository(22, 601, "Beta/site")
    the.github.repository(22, 602, "Beta/secret", person=False)
    the.github.repository(21, 501, "acme/api", person=False)
    _review(db, 22, "s1", "Beta/site")
    _review(db, 22, "h1", "Beta/secret")
    _review(db, 22, "h2", "Beta/secret")
    _review(db, 21, "a1", "acme/api")
    items = {i["installation_id"]: i for i in the.accounts(tokens["access_token"]).json()["items"]}
    assert (items[22]["repositories_reviewed"], items[22]["recent_reviews"]["count"]) == (1, 1)
    assert items[22]["scope"] == {"kind": "visible", "state": "ok"}
    assert (items[21]["repositories_reviewed"], items[21]["recent_reviews"]["count"]) == (1, 1), \
        "an owner is counted a repository their own token does not list"
    assert items[21]["scope"] == {"kind": "account", "state": "ok"}

    the.github.repository_refusal = github.GitHubError("GitHub is down", status=502)
    diary_access._CACHE.clear()
    items = {i["installation_id"]: i for i in the.accounts(tokens["access_token"]).json()["items"]}
    assert (items[22]["repositories_reviewed"], items[22]["recent_reviews"]["count"]) == (None, None)
    assert items[22]["scope"] == {"kind": "visible", "state": "unreadable"}
    assert (items[21]["repositories_reviewed"], items[21]["recent_reviews"]["count"]) == (1, 1), "control: not asked"


def test_the_list_hands_the_install_link_meta_hands(db):
    the, tokens = _bearer(_every_kind(db))
    install = the.get("/api/v1/meta").json()["sign_in"]["install_url"]
    assert install and the.accounts(tokens["access_token"]).json()["install_url"] == install


def test_the_install_link_carries_the_channel_a_counted_press_arrived_by_and_no_other(db):
    """The sign-in lands a counted press on the console with its channel and that channel's seal for the person
    (`login._callback`: `?ref=&rs=`). The console hands the two back, and the install link then carries them as the
    install's `state`, exactly as the console this server drew wrote its own link: what GitHub hands back where the
    install ends is what `login.install_channel` counts for the same person.

    FOUR THINGS CARRY NOTHING, each the plain address: no `ref`, a `ref` with no seal (an address somebody typed), a
    seal made for another person, and a name that is no channel's."""
    from diffox.service import login, traffic

    the, tokens = _bearer(_every_kind(db))
    secret = settings_for().session_secret
    plain = the.get("/api/v1/meta").json()["sign_in"]["install_url"]
    channel = sorted(traffic.CHANNELS)[0]
    mine, theirs = login._ref_seal(secret, channel, 7), login._ref_seal(secret, channel, 8)
    assert mine != theirs, "the fake GitHub signs user 7 in, and a seal is one person's"

    def link(query: str) -> str:
        answer = the.get(f"/api/v1/installations{query}", headers={"Authorization": f"Bearer {tokens['access_token']}"})
        assert answer.status_code == 200, answer.text
        return answer.json()["install_url"]

    carried = link(f"?ref={channel}&rs={mine}")
    assert carried.startswith(plain + "?state=") and carried != plain
    state = parse_qs(urlsplit(carried).query)["state"][0]
    assert login.install_channel(secret, state, 7) == channel, "the install's end counts it, for the same person"
    assert login.install_channel(secret, state, 8) is None, "and for nobody else"
    for nothing in ("", f"?ref={channel}", f"?rs={mine}", f"?ref={channel}&rs={theirs}", f"?ref=not%20a%20channel&rs={mine}",
                    f"?ref={channel}&rs="):
        assert link(nothing) == plain, nothing


def test_a_request_without_a_live_token_is_refused_before_anything_is_read(db):
    the, tokens = _bearer(_every_kind(db))
    refused(the.get("/api/v1/installations"), 401, "unauthenticated")
    refused(the.get("/api/v1/installations/21"), 401, "unauthenticated")
    refused(the.accounts("x" * 43), 401, "unauthenticated")
    the.clock.wait(seconds=api_auth.ACCESS_SECONDS)
    refused(the.accounts(tokens["access_token"]), 401, "token_expired")
    refused(the.account(tokens["access_token"], "not-a-number"), 400, "validation_failed")


def test_the_table_takes_the_two_roles_and_every_kind_the_console_reads_and_no_other(db):
    """A role or kind the code hands the table and its CHECK refuses would fail every sign-in that met it."""
    family = api_store.open_family(db, github_user_id=7, login=ME, token="ghu_x", origin=CONSOLE, at=NOW,
                                   expires_at=NOW + dt.timedelta(hours=1))
    every = [api_store.Account(len(api_roles.ROLES) * k + r, f"acc{k}{r}", kind, role)
             for k, kind in enumerate(console._KINDS) for r, role in enumerate(api_roles.ROLES)]
    api_store.keep_accounts(db, family.family_id, every, at=NOW)
    assert sorted(api_store.accounts_of(db, family.family_id)[1]) == sorted(every)
    with pytest.raises(psycopg.errors.CheckViolation):
        with db.transaction():
            api_store.keep_accounts(db, family.family_id, [api_store.Account(9, "org9", "Organization", "admin")],
                                    at=NOW)


def test_an_operator_setting_does_not_widen_what_github_lists(db):
    the = Console(db, settings=settings_for(operator_ids=(7,)))
    the.github.install(12, "zed", "User")
    tokens = the.tokens()
    assert the.accounts(tokens["access_token"]).json()["items"] == []
    refused(the.account(tokens["access_token"], 12), 404, "not_found")
