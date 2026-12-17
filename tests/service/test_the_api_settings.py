"""The API's repository and settings requests (`api_settings`) and the saves both consoles make (`settings_writes`), end to
end against the real schema and a fake GitHub (`tests/service/api_console.py`).

The fake GitHub signs in user 7, `mert`, who owns their personal account (11) and administers `acme` (21), and is a
member of `beta` (22).
"""
from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

import pytest

from diffox.service import api_auth, api_store, appjwt, console, github, metrics, preferences, records, settings_writes
from tests.service.api_console import NOW, Console, refused, settings_for

pytestmark = pytest.mark.usefixtures("_database_gate")

ME = "mert"


def _row(db, installation_id: int, login: str) -> None:
    db.execute("INSERT INTO installations (installation_id, account_login, status, installed_at) "
               "VALUES (%s, %s, 'allowed', %s)", (installation_id, login, NOW - dt.timedelta(days=60)))


def _review(db, installation_id: int, review_id: str, repo: str, repository_id, *, days_ago: int = 1) -> None:
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, repository_id, pr, head_sha, funnel, completed, "
               "created_at) VALUES (%s, %s, %s, %s, 1, %s, '{}'::jsonb, true, now() - make_interval(days => %s))",
               (review_id, installation_id, repo, repository_id, f"head-{review_id}", days_ago))


def _signed_in(db, installation_token=None, confirm_key=None, **settings_over) -> tuple[Console, str]:
    """The console, signed in, and its access token. `acme` has three repositories: `api` and `web`, which the person
    reaches, and `vault`, which only the App does; `beta` has `site`, which the person reaches, and `secret`, which they do
    not. Each of the five was reviewed once. `confirm_key` is the fake Anthropic of a test that stores a key."""
    the = Console(db, settings=settings_for(**settings_over), installation_token=installation_token,
                  confirm_key=confirm_key)
    the.github.install(11, ME, "User")
    the.github.install(21, "acme", role="admin")
    the.github.install(22, "beta", role="member")
    for iid, login in ((11, ME), (21, "acme"), (22, "beta")):
        _row(db, iid, login)
    the.github.repository(21, 501, "acme/api")
    the.github.repository(21, 502, "acme/web")
    the.github.repository(21, 503, "acme/vault", person=False)
    the.github.repository(22, 601, "beta/site")
    the.github.repository(22, 602, "beta/secret", person=False)
    for n, (iid, name, rid) in enumerate(((21, "acme/api", 501), (21, "acme/web", 502), (21, "acme/vault", 503),
                                          (22, "beta/site", 601), (22, "beta/secret", 602))):
        _review(db, iid, f"r{n}", name, rid, days_ago=n + 1)
    return the, the.tokens()["access_token"]


def _stored(db, installation_id: int) -> dict:
    return preferences.repository_settings(db, installation_id)


def _actions(db, installation_id: int) -> list[tuple]:
    return db.execute("SELECT actor_login, actor_github_id, action, target, before, after FROM actions "
                      "WHERE installation_id = %s ORDER BY seq", (installation_id,)).fetchall()


def _names(response) -> list[str]:
    return [item["repository"]["full_name"] for item in response.json()["items"]]


# ---- who may read, and who may write -----------------------------------------------------------------------------


def test_a_member_lists_only_what_github_shows_them_and_an_owner_the_history_too(db):
    the, token = _signed_in(db)
    member = the.repositories(token, 22)
    assert member.status_code == 200, member.text
    assert _names(member) == ["beta/site"], "a reviewed repository GitHub keeps from the member is not listed to them"
    assert member.json()["list_state"] == "complete"
    # NOR IN A TAG: the list's tag hashes every stored repository, the ones kept from the member too.
    assert "etag" not in member.headers, member.headers
    owner = the.repositories(token, 21)
    assert owner.headers["etag"], "control: an owner's list carries the tag a save is checked against"
    assert _names(owner) == ["acme/api", "acme/web", "acme/vault"], "newest review first, the history included"
    accessible = {item["repository"]["full_name"]: item["accessible"] for item in owner.json()["items"]}
    assert accessible == {"acme/api": True, "acme/web": True, "acme/vault": False}, \
        "a repository a complete list does not hold is not accessible any more"
    assert owner.headers["cache-control"] == "no-store"
    assert owner.json()["add_repository_url"] == github.installation_settings_url("Organization", "acme", 21)


def test_a_list_github_did_not_give_lists_a_member_nothing_and_cannot_say_a_repository_is_gone(db):
    the, token = _signed_in(db)
    the.github.repository_refusal = github.GitHubError("GitHub is down", status=502)
    member = the.repositories(token, 22)
    assert member.status_code == 200 and member.json()["list_state"] == "unreadable"
    assert member.json()["items"] == [], "nothing is listed to a member when what GitHub shows them is unknown"
    owner = the.repositories(token, 21)
    assert owner.json()["list_state"] == "unreadable"
    assert {item["accessible"] for item in owner.json()["items"]} == {None}, \
        "a list that was not read cannot say whether a repository is still there"


def test_the_console_and_the_api_list_one_account_alike(db):
    """`console.repository_rows` draws Depolar from `console.repository_facts`, which the API answers: one order, one
    reading of whether each repository can still be set."""
    the, token = _signed_in(db)
    answer = the.repositories(token, 21).json()["items"]
    listed = github.installation_repositories("ghu_gh-code", 21, request=the.github.request)
    rows = console.repository_rows(listed, metrics.reviewed_repositories(db, installation_id=21),
                                   preferences.account_row(db, 21), settings_for())
    assert [(r.name, r.accessible) for r in rows] == [
        (i["repository"]["full_name"], i["accessible"] is not False) for i in answer]


def test_only_an_owner_saves_and_github_is_asked_at_the_save(db):
    the, token = _signed_in(db)
    member = the.save_repository(token, 22, 601, {"mode": "manual"})
    refused(member, 403, "forbidden")
    assert member.json()["permission"] == "repository_settings.write"
    assert _stored(db, 22) == {} and _actions(db, 22) == [], "a refused save stores and records nothing"

    # THE PERSON STOPPED ADMINISTERING `acme` AFTER THEY SIGNED IN: the role kept with the sign-in still says owner, and
    # GitHub, asked at the save, does not.
    the.github.memberships["acme"] = ("active", "member")
    demoted = the.save_repository(token, 21, 501, {"mode": "manual"})
    refused(demoted, 403, "forbidden")
    del the.github.memberships["acme"]
    left = the.save_repository(token, 21, 501, {"mode": "manual"})
    refused(left, 404, "not_found")
    the.github.memberships["acme"] = ("active", "admin")
    the.github.installations = [i for i in the.github.installations if i["id"] != 21]
    gone = the.save_repository(token, 21, 501, {"mode": "manual"})
    refused(gone, 404, "not_found")
    assert _stored(db, 21) == {} and _actions(db, 21) == []
    assert [item["role"] for item in the.accounts(token).json()["items"] if item["installation_id"] == 21] == ["owner"], \
        "control: what the sign-in kept still reads owner, so the refusals came from asking GitHub"


def test_a_save_asks_github_about_that_account_alone(db):
    the, token = _signed_in(db)
    the.github.requested.clear()
    saved = the.change(token, 21, {"change_notes": False})
    assert saved.status_code == 200, saved.text
    assert the.github.requested == ["/user/installations?per_page=100", "/user/memberships/orgs/acme"], \
        "the person's other organization (`beta`) is not asked about"


@pytest.mark.parametrize("failure, said", [(github.GitHubError("down", status=502), "GitHubError 502"),
                                           (github.RateLimited("slow", status=403, retry_after_s=60), "RateLimited 403"),
                                           (KeyError("installations"), "KeyError")])
def test_github_not_answering_at_a_save_saves_nothing_and_the_journal_says_why(db, failure, said, capsys):
    the, token = _signed_in(db)
    capsys.readouterr()
    the.github.listing_refusal = failure
    answer = the.save_repository(token, 21, 501, {"mode": "manual"})
    refused(answer, 503, "github_unavailable")
    assert answer.headers["retry-after"]
    assert _stored(db, 21) == {} and _actions(db, 21) == []
    journal = capsys.readouterr().err.splitlines()
    assert f"diffox: api write on installation 21 could not ask GitHub for the role — {said}" in journal, journal


def test_the_app_not_answering_at_a_save_saves_nothing_and_the_journal_says_why(db, capsys):
    the, token = _signed_in(db)
    capsys.readouterr()
    the.github.app_refusal = github.GitHubError("down", status=502)
    refused(the.save_repository(token, 21, 501, {"mode": "manual"}), 503, "github_unavailable")
    assert _stored(db, 21) == {} and _actions(db, 21) == []
    journal = capsys.readouterr().err.splitlines()
    assert "diffox: api write on installation 21 could not ask GitHub as the App — GitHubError 502" in journal, journal


def test_githubs_401_at_a_save_ends_the_sign_in(db):
    the, token = _signed_in(db)
    the.github.listing_refusal = github.GitHubError("bad credentials", status=401)
    refused(the.change(token, 21, {"lang": "tr"}), 401, "github_session_revoked")
    assert the.family()[0] == api_store.GITHUB_REVOKED
    assert settings_writes.account_knobs(db, 21, lock=False)["lang"] is None


def test_every_request_needs_a_live_sign_in_and_an_account_it_may_read(db):
    the, token = _signed_in(db)
    no_token = the.client.get("/api/v1/installations/21/repositories")
    refused(no_token, 401, "unauthenticated")
    no_token_write = the.client.patch("/api/v1/installations/21/settings", json={"lang": "nope"})
    refused(no_token_write, 401, "unauthenticated")
    for answer in (the.repositories(token, 999), the.settings(token, 999), the.change(token, 999, {"lang": "tr"}),
                   the.save_repository(token, 999, 1, {"mode": "manual"}), the.key(token, 999),
                   the.keep_key(token, 999, {"key": "sk-ant-test-" + "x" * 40}), the.remove_key(token, 999)):
        refused(answer, 404, "not_found")
    the.github.install(31, "newco", role="admin")
    fresh = the.tokens()["access_token"]
    for answer in (the.repositories(fresh, 31), the.settings(fresh, 31), the.change(fresh, 31, {"lang": "tr"}),
                   the.key(fresh, 31), the.keep_key(fresh, 31, {"key": "sk-ant-test-" + "x" * 40}),
                   the.remove_key(fresh, 31)):
        refused(answer, 409, "account_arriving")


def test_a_write_whose_sign_in_ran_out_is_told_so_before_anything_about_its_body(db):
    """The console refreshes on `token_expired`: a write that answered what its body got wrong first would leave it
    re-sending the same request with the same dead token."""
    the, token = _signed_in(db)
    writes = (("patch", "/api/v1/installations/21/repositories/501/settings"),
              ("post", "/api/v1/installations/21/repositories"), ("patch", "/api/v1/installations/21/settings"),
              ("put", "/api/v1/installations/21/key"))
    bodies = ((b"{not json", "application/json", 400), (b"mode=manual", "application/x-www-form-urlencoded", 415))

    def _send(method: str, path: str, access: str, content: bytes, kind: str):
        return getattr(the, method)(path, headers={"Authorization": f"Bearer {access}", "Content-Type": kind},
                                    content=content)
    the.clock.wait(seconds=api_auth.ACCESS_SECONDS + 1)
    for method, path in writes:
        for content, kind, _status in bodies:
            refused(_send(method, path, token, content, kind), 401, "token_expired")
    fresh = the.tokens()["access_token"]
    for method, path in writes:
        for content, kind, status in bodies:
            assert _send(method, path, fresh, content, kind).status_code == status, \
                "control: with a live sign-in the same body is refused for what it is"


# ---- one repository's save ---------------------------------------------------------------------------------------


def test_a_repository_save_changes_only_what_it_names_and_answers_what_was_stored(db):
    the, token = _signed_in(db)
    first = the.save_repository(token, 21, 501, {"mode": "manual", "product": "diffox"})
    assert first.status_code == 200, first.text
    assert first.json()["stored"] == {"mode": "manual", "product": "diffox", "code_scan": False, "skip_branches": []}
    assert first.json()["effective"]["reviews_automatically"] is False
    assert sorted(first.json()["changed"]) == ["mode", "product"]
    second = the.save_repository(token, 21, 501, {"product": None})
    assert second.json()["stored"]["mode"] == "manual", "a field the body leaves out is left as stored"
    assert second.json()["stored"]["product"] is None, "null puts a field back to the account's"
    assert second.json()["changed"] == ["product"]
    entry = _stored(db, 21)["acme/api"]
    assert entry["mode"] == "manual" and "product" not in entry and entry["repository_id"] == 501


def test_a_repository_save_is_recorded_once_and_a_save_of_nothing_new_not_at_all(db):
    the, token = _signed_in(db)
    the.save_repository(token, 21, 502, {"mode": "manual"})
    again = the.save_repository(token, 21, 502, {"mode": "manual"})
    assert again.status_code == 200 and again.json()["changed"] == []
    rows = _actions(db, 21)
    assert len(rows) == 1, rows
    login, github_id, action, target, before, after = rows[0]
    assert (login, github_id, action, target) == (ME, 7, "settings", "acme/web")
    assert before == {"repository": {}} and after["repository"]["mode"] == "manual"


def test_an_entry_stored_before_ids_is_filed_under_its_id_without_a_history_row(db):
    the, token = _signed_in(db)
    db.execute("UPDATE installations SET repository_settings = %s::jsonb WHERE installation_id = 21",
               ('{"acme/web": {"mode": "manual"}}',))
    same = the.save_repository(token, 21, 502, {"mode": "manual"})
    assert same.status_code == 200, same.text
    assert same.json()["changed"] == [] and _actions(db, 21) == []
    entry = _stored(db, 21)["acme/web"]
    assert entry["mode"] == "manual" and entry["repository_id"] == 502, "the save did file the entry under its id"
    moved = the.save_repository(token, 21, 502, {"mode": "automatic"})
    assert moved.json()["changed"] == ["mode"] and len(_actions(db, 21)) == 1


def test_the_app_must_reach_the_repository_it_saves(db):
    the, token = _signed_in(db)
    refused(the.save_repository(token, 21, 999, {"mode": "manual"}), 404, "not_found")
    refused(the.save_repository(token, 21, 0, {"mode": "manual"}), 404, "not_found")
    refused(the.save_by_name(token, 21, {"full_name": "acme/nowhere", "mode": "manual"}), 404, "not_found")
    assert _stored(db, 21) == {} and _actions(db, 21) == []
    by_name = the.save_by_name(token, 21, {"full_name": "ACME/Vault", "mode": "manual"})
    assert by_name.status_code == 200, by_name.text
    assert by_name.json()["repository"] == {"id": 503, "full_name": "acme/vault"}, \
        "a repository the person's list does not show is set by its name, as GitHub's App reaches it"
    assert _stored(db, 21)["acme/vault"]["repository_id"] == 503


_NOT_BRANCHES = ("skip_branches", "not_branches")


def test_a_server_without_the_apps_key_refuses_a_repository_save_without_a_time_to_retry(db):
    """A deployment started without the App's private key (`appjwt.MissingPrivateKey`) cannot check a repository as the
    App, and waiting will not change that: `503 app_unavailable`, no `Retry-After`, and nothing stored."""
    def _no_key(_installation_id):
        raise appjwt.MissingPrivateKey("GITHUB_APP_PRIVATE_KEY_PATH is not set")
    the, token = _signed_in(db, installation_token=_no_key)
    answer = the.save_repository(token, 21, 501, {"mode": "manual"})
    refused(answer, 503, "app_unavailable")
    assert "retry-after" not in answer.headers and "retry_after_s" not in answer.json()
    assert _stored(db, 21) == {} and _actions(db, 21) == []
    refused(the.save_by_name(token, 21, {"full_name": "acme/vault", "mode": "manual"}), 503, "app_unavailable")


class _Tokens:
    """An App token source as `appjwt.AppTokens` is one: the same token until it is forgotten, a new one after."""

    def __init__(self) -> None:
        self.minted: dict[int, int] = {}
        self.forgotten: list[int] = []

    def __call__(self, installation_id: int) -> str:
        return f"app-{installation_id}-{self.minted.setdefault(installation_id, 0)}"

    def forget(self, installation_id: int) -> None:
        self.forgotten.append(installation_id)
        self.minted[installation_id] = self.minted.get(installation_id, 0) + 1


def test_a_token_github_refuses_is_dropped_so_the_next_save_asks_with_a_new_one(db):
    tokens = _Tokens()
    the, token = _signed_in(db, installation_token=tokens)
    the.github.app_refusal = github.GitHubError("Bad credentials", status=401)
    refused(the.save_repository(token, 21, 501, {"mode": "manual"}), 503, "github_unavailable")
    assert tokens.forgotten == [21]
    the.github.app_refusal = None
    assert the.save_repository(token, 21, 501, {"mode": "manual"}).status_code == 200
    assert the.github.app_asked_with == ["app-21-0", "app-21-1"], "the save after the refusal asked with a new token"
    # ANY OTHER FAILURE KEEPS THE TOKEN: GitHub being down says nothing against it.
    the.github.app_refusal = github.GitHubError("down", status=502)
    refused(the.save_repository(token, 21, 502, {"mode": "manual"}), 503, "github_unavailable")
    assert tokens.forgotten == [21]


def test_the_app_token_source_forgets_through_its_one_cache(monkeypatch):
    made: list = []

    class _Cache:
        def __init__(self, _settings) -> None:
            self.forgot: list[int] = []
            made.append(self)

        def get(self, installation_id: int):
            return SimpleNamespace(token=f"t{installation_id}")

        def forget(self, installation_id: int) -> None:
            self.forgot.append(installation_id)
    monkeypatch.setattr(appjwt, "TokenCache", _Cache)
    tokens = appjwt.tokens_for(settings_for())
    tokens.forget(21)
    assert made == [], "nothing is made to forget a token never held"
    assert tokens(21) == "t21" and tokens(22) == "t22" and len(made) == 1, "one cache for the door"
    tokens.forget(21)
    assert made[0].forgot == [21]


@pytest.mark.parametrize("body, field", [
    ({"mode": "sometimes"}, ("mode", "not_offered")), ({"product": "lite"}, ("product", "not_offered")),
    ({"code_scan": "yes"}, ("code_scan", "not_a_boolean")), ({"skip_branches": "main"}, _NOT_BRANCHES),
    ({"skip_branches": ["staging,main"]}, _NOT_BRANCHES), ({"skip_branches": ["a b"]}, _NOT_BRANCHES),
    ({"skip_branches": [""]}, _NOT_BRANCHES),
    ({"skip_branches": [f"b{n}" for n in range(preferences.MAX_SKIP_BRANCHES + 1)]}, _NOT_BRANCHES),
])
def test_a_repository_value_the_console_could_not_store_is_refused_by_name(db, body, field):
    the, token = _signed_in(db)
    answer = the.save_repository(token, 21, 501, body)
    refused(answer, 400, "validation_failed")
    assert answer.json()["fields"] == [{"name": field[0], "code": field[1]}]
    assert _stored(db, 21) == {}


def test_a_body_naming_nothing_or_something_unknown_is_refused(db):
    the, token = _signed_in(db)
    refused(the.save_repository(token, 21, 501, {}), 400, "validation_failed")
    unknown = the.save_repository(token, 21, 501, {"mode": "manual", "sensitivity": "high"})
    refused(unknown, 400, "unknown_field")
    assert unknown.json()["fields"] == [{"name": "sensitivity", "code": "unknown"}]
    refused(the.save_by_name(token, 21, {"full_name": "not a name", "mode": "manual"}), 400, "validation_failed")
    assert _stored(db, 21) == {}


def test_the_branches_to_skip_are_kept_once_each_in_order_and_null_clears_them(db):
    the, token = _signed_in(db)
    saved = the.save_repository(token, 21, 501, {"skip_branches": ["staging", "release/*", "staging"]})
    assert saved.json()["stored"]["skip_branches"] == ["staging", "release/*"]
    assert preferences.resolve(db, 21, "acme/api", repository_id=501).skip_branches == ("staging", "release/*")
    cleared = the.save_repository(token, 21, 501, {"skip_branches": None})
    assert cleared.json()["stored"]["skip_branches"] == [] and cleared.json()["changed"] == ["skip_branches"]


def test_a_code_scan_and_ultra_are_saved_only_where_this_box_offers_them(db):
    the, token = _signed_in(db)
    scan = the.save_repository(token, 21, 501, {"code_scan": True})
    refused(scan, 400, "validation_failed")
    assert scan.json()["fields"] == [{"name": "code_scan", "code": "not_offered"}]
    ultra = the.save_repository(token, 21, 501, {"product": "ultra"})
    refused(ultra, 400, "validation_failed")
    assert ultra.json()["fields"] == [{"name": "product", "code": "not_offered"}]
    assert _stored(db, 21) == {}


def test_a_code_scan_and_ultra_are_saved_where_this_box_offers_them(db):
    the, token = _signed_in(db, ultra_selectable=True, scan_repos=("*",), code_scan_repos=("*",))
    saved = the.save_repository(token, 21, 501, {"code_scan": True, "product": "ultra"})
    assert saved.status_code == 200, saved.text
    assert saved.json()["stored"]["code_scan"] is True and saved.json()["effective"]["code_scan"] is True
    assert saved.json()["code_scan_offered"] is True


def test_a_save_over_a_list_that_moved_since_it_was_read_is_refused(db):
    the, token = _signed_in(db)
    tag = the.repositories(token, 21).headers["etag"]
    first = the.save_repository(token, 21, 501, {"mode": "manual"}, if_match=tag)
    assert first.status_code == 200, first.text
    assert first.headers["etag"] != tag and first.headers["etag"] == the.repositories(token, 21).headers["etag"]
    stale = the.save_repository(token, 21, 502, {"mode": "manual"}, if_match=tag)
    refused(stale, 412, "precondition_failed")
    assert "acme/web" not in _stored(db, 21) and len(_actions(db, 21)) == 1
    assert the.save_repository(token, 21, 502, {"mode": "manual"}, if_match=first.headers["etag"]).status_code == 200
    assert the.save_repository(token, 21, 502, {"mode": "automatic"}, if_match="*").status_code == 200


# ---- the account's own settings ----------------------------------------------------------------------------------


def test_the_account_settings_read_their_defaults_and_what_the_limits_counted(db):
    the, token = _signed_in(db)
    answer = the.settings(token, 22)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["product"] == {"value": None, "offered": [], "runs": "diffox"}
    assert body["lang"]["value"] is None and body["lang"]["offered"] == list(records.LANGS)
    assert body["change_notes"] is True, "a column never written is on"
    assert body["limits"]["daily"] == {"value": None, "default": settings_for().daily_review_cap, "used_today": 0}
    assert body["limits"]["weekly"] == {"value": None, "default": None, "used_this_week": 0}
    assert body["limits"]["per_pull_request"] == {"value": None,
                                                  "default": records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS}
    assert body["mention"] == "@diffox-ai"
    assert answer.headers["cache-control"] == "no-store"
    # A MEMBER'S READ CARRIES NO TAG (`api_settings._owners_tag`): only an owner writes, so only an owner's needs one.
    assert "etag" not in answer.headers, answer.headers
    assert the.settings(token, 21).headers["etag"], "control: a read by an owner carries the tag"


def test_the_limits_say_what_their_windows_counted(db, monkeypatch):
    the, token = _signed_in(db)
    db.execute("INSERT INTO engine_runs (review_id, installation_id, at) VALUES ('e0', 21, now()), ('e1', 21, now())")
    db.execute(f"INSERT INTO engine_runs (review_id, installation_id, at) VALUES ('e2', 21, {records.UTC_WEEK_START})")
    db.execute("INSERT INTO engine_runs (review_id, installation_id, at) VALUES ('e3', 21, now() - interval '8 days')")
    limits = the.settings(token, 21).json()["limits"]
    today, week = records.runs_in_window(db, 21)
    assert today >= 2 and week == 3, "control: the runs were counted, and the one before the week was not"
    assert (limits["daily"]["used_today"], limits["weekly"]["used_this_week"]) == (today, week)
    # THE TWO WINDOWS APART: on a Monday the day and the week are one count, so the answer is also read against a
    # counter that cannot coincide.
    monkeypatch.setattr(records, "runs_in_window", lambda _conn, _iid: (2, 5))
    limits = the.settings(token, 21).json()["limits"]
    assert (limits["daily"]["used_today"], limits["weekly"]["used_this_week"]) == (2, 5)


def test_an_account_settings_save_writes_what_it_names_and_null_is_the_default(db):
    the, token = _signed_in(db)
    saved = the.change(token, 21, {"lang": "tr", "change_notes": False,
                                   "limits": {"daily": 40, "weekly": 100, "per_pull_request": 0}})
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["lang"]["value"] == "tr" and body["change_notes"] is False
    assert [body["limits"][k]["value"] for k in ("daily", "weekly", "per_pull_request")] == [40, 100, 0]
    assert sorted(body["changed"]) == ["change_notes", "lang", "limits.daily", "limits.per_pull_request",
                                       "limits.weekly"]
    back = the.change(token, 21, {"lang": None, "change_notes": None, "limits": {"weekly": None}})
    assert back.json()["lang"]["value"] is None and back.json()["change_notes"] is True
    assert back.json()["limits"]["weekly"]["value"] is None and back.json()["limits"]["daily"]["value"] == 40, \
        "a limit the body leaves out is left as stored"
    knobs = settings_writes.account_knobs(db, 21, lock=False)
    assert (knobs["lang"], knobs["change_notes"], knobs["weekly_review_cap"], knobs["daily_review_cap"]) == \
        (None, None, None, 40), "on is stored as NULL, as the console stores it"


def test_an_account_settings_save_is_recorded_once_and_a_save_of_nothing_new_not_at_all(db):
    the, token = _signed_in(db)
    the.change(token, 21, {"lang": "tr"})
    again = the.change(token, 21, {"lang": "tr"})
    assert again.status_code == 200 and again.json()["changed"] == []
    rows = _actions(db, 21)
    assert len(rows) == 1, rows
    login, github_id, action, target, before, after = rows[0]
    assert (login, github_id, action, target, before, after) == (ME, 7, "settings", None, {"lang": None},
                                                                 {"lang": "tr"})


def test_a_limit_out_of_range_refuses_the_whole_save_and_names_each_limit(db):
    the, token = _signed_in(db)
    answer = the.change(token, 21, {"lang": "tr", "limits": {"daily": 0, "weekly": -3, "per_pull_request": 5}})
    refused(answer, 400, "validation_failed")
    assert answer.json()["fields"] == [{"name": "limits.daily", "code": "out_of_range"},
                                       {"name": "limits.weekly", "code": "out_of_range"}]
    assert settings_writes.account_knobs(db, 21, lock=False)["lang"] is None and _actions(db, 21) == [], \
        "nothing of the save was written"


@pytest.mark.parametrize("body, field", [
    ({"product": "ultra"}, ("product", "not_offered")), ({"product": ""}, ("product", "not_offered")),
    ({"lang": "xx"}, ("lang", "not_offered")), ({"change_notes": "false"}, ("change_notes", "not_a_boolean")),
    ({"limits": {"daily": "40"}}, ("limits.daily", "not_a_number")),
    ({"limits": {"daily": True}}, ("limits.daily", "not_a_number")),
])
def test_an_account_value_the_console_could_not_store_is_refused_by_name(db, body, field):
    the, token = _signed_in(db)
    answer = the.change(token, 21, body)
    refused(answer, 400, "validation_failed")
    assert answer.json()["fields"] == [{"name": field[0], "code": field[1]}]
    assert _actions(db, 21) == []


def test_an_unknown_account_field_is_refused_not_ignored(db):
    the, token = _signed_in(db)
    for body, name in (({"summary_mode": "short"}, "summary_mode"), ({"limits": {"monthly": 3}}, "limits.monthly")):
        answer = the.change(token, 21, body)
        refused(answer, 400, "unknown_field")
        assert answer.json()["fields"] == [{"name": name, "code": "unknown"}]


def test_only_an_owner_changes_the_account_settings(db):
    the, token = _signed_in(db)
    answer = the.change(token, 22, {"lang": "tr"})
    refused(answer, 403, "forbidden")
    assert answer.json()["permission"] == "settings.write"
    assert settings_writes.account_knobs(db, 22, lock=False)["lang"] is None


def test_an_account_settings_save_over_settings_that_moved_is_refused(db):
    the, token = _signed_in(db)
    tag = the.settings(token, 21).headers["etag"]
    first = the.change(token, 21, {"lang": "tr"}, if_match=tag)
    assert first.status_code == 200 and first.headers["etag"] == the.settings(token, 21).headers["etag"] != tag
    refused(the.change(token, 21, {"lang": "de"}, if_match=tag), 412, "precondition_failed")
    assert settings_writes.account_knobs(db, 21, lock=False)["lang"] == "tr"
    assert the.change(token, 21, {"lang": "de"}, if_match=first.headers["etag"]).status_code == 200


def test_the_api_offers_ultra_only_where_the_box_serves_it(db):
    served, token = _signed_in(db, ultra_selectable=True)
    assert served.settings(token, 21).json()["product"]["offered"] == ["ultra"]
    saved = served.change(token, 21, {"product": "ultra"})
    assert saved.status_code == 200, saved.text
    assert saved.json()["product"]["value"] == "ultra" and saved.json()["changed"] == ["product"]
    assert served.change(token, 21, {"product": None}).json()["product"]["value"] is None


def test_the_shared_writer_refuses_a_stale_tag_before_it_writes(db):
    """`settings_writes` itself, without a door in front: the console passes no tag and is never refused for one."""
    _row(db, 41, "solo")
    actor = {"actor_kind": "customer", "actor_login": ME, "actor_github_id": 7}
    with pytest.raises(settings_writes.Moved):
        settings_writes.save_account(db, 41, actor=actor, expect='"not-the-tag"', lang="tr")
    assert settings_writes.account_knobs(db, 41, lock=False)["lang"] is None
    assert settings_writes.save_account(db, 41, actor=actor, lang="tr") == ({"lang": None}, {"lang": "tr"})
