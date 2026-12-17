"""What a reader does on Güvenlik, through the API and today's console alike (`scan_writes`, `api_security`'s writes): ask for
a rule check, ask for a code scan, and close or reopen a code scan's issue — each leaving its row in the settings history,
written once for both consoles.

The API's world is `test_the_api_security.py`'s: the person owns `acme` (21) and is a member of `beta` (22). `acme` stores an
Anthropic key of its own; `beta` does not.
"""
from __future__ import annotations

import pytest

from diffox.service import github, scan_store
from tests.service import proto_seed
from tests.service.api_console import refused
from tests.service.test_the_api_security import _report, world  # noqa: F401 - the fixture, registered by its name

pytestmark = pytest.mark.usefixtures("_database_gate")


@pytest.fixture
def writable(request, db):
    """`world`, its checks queued an hour ago so a new one may be asked for, and `acme` holding a key of its own."""
    the = request.getfixturevalue("world")
    db.execute("UPDATE repo_scans SET queued_at = now() - interval '1 hour'")
    db.execute("INSERT INTO provider_keys (installation_id, provider, sealed, tail) VALUES (21, 'anthropic', "
               "'v1.sealed.writes-test', 'Q7xa')")
    return the


def _as(the) -> dict:
    return {"Authorization": f"Bearer {the.token}"}


def _rule_check(the, iid: int, repo: str):
    return the.post(f"/api/v1/installations/{iid}/repositories/{proto_seed.repo_id(repo)}/rule-checks", headers=_as(the))


def _code_scan(the, iid: int, repo: str, body=None):
    return the.post(f"/api/v1/installations/{iid}/repositories/{proto_seed.repo_id(repo)}/code-scans", headers=_as(the),
                    json={"lang": "en"} if body is None else body)


def _closure(the, iid: int, repo: str, fingerprint: str, *, close: bool):
    path = f"/api/v1/installations/{iid}/repositories/{proto_seed.repo_id(repo)}/code-findings/{fingerprint}/closure"
    return the.put(path, headers=_as(the)) if close else the.delete(path, headers=_as(the))


def _actions(db, iid: int) -> list:
    return db.execute("SELECT action, target, actor_login, actor_github_id, after FROM actions WHERE installation_id = %s "
                      "ORDER BY seq", (iid,)).fetchall()


# ---- the API -------------------------------------------------------------------------------------------------------


def test_a_member_asks_for_a_rule_check_and_it_says_who_asked(writable, db):
    asked = _rule_check(writable, 22, "beta/site")
    assert asked.status_code == 202, asked.text
    scan_id = asked.json()["scan_id"]
    assert asked.json()["created"] is True and scan_id
    assert db.execute("SELECT requested_by FROM repo_scans WHERE scan_id = %s", (scan_id,)).fetchone()[0] == 7
    ((action, target, login, github_id, after),) = _actions(db, 22)
    assert (action, target, login, github_id) == ("rule_check_requested", "beta/site", "mert", 7)
    assert after == {"repository_id": proto_seed.repo_id("beta/site"), "scan_id": scan_id}
    again = _rule_check(writable, 22, "beta/site")
    refused(again, 429, "rule_check_recent")
    assert again.headers["retry-after"] == str(scan_store.AGAIN_AFTER_MINUTES * 60)
    assert len(_actions(db, 22)) == 1, "a refusal writes no row"


def test_a_code_scan_runs_on_the_account_s_key_and_a_waiting_one_is_not_asked_twice(writable, db):
    asked = _code_scan(writable, 21, "acme/api")
    assert asked.status_code == 202 and asked.json()["created"] is True, asked.text
    row = db.execute("SELECT trigger, requested_by, lang FROM code_scans WHERE scan_id = %s",
                     (asked.json()["scan_id"],)).fetchone()
    assert row == ("manual", 7, "en")
    again = _code_scan(writable, 21, "acme/api")
    assert again.status_code == 202 and again.json() == {"created": False, "scan_id": None}
    assert [a[0] for a in _actions(db, 21)] == ["code_scan_requested"], "one row: the waiting scan was not asked twice"
    refused(_code_scan(writable, 22, "beta/site"), 409, "key_missing")
    refused(_code_scan(writable, 21, "acme/web"), 404, "not_found")
    refused(_code_scan(writable, 21, "acme/api", {"lang": "xx"}), 400, "validation_failed")
    refused(_code_scan(writable, 21, "acme/api", {"lang": "en", "model": "big"}), 400, "validation_failed")


def test_an_issue_is_closed_and_reopened_by_its_fingerprint_once_each(writable, db):
    fingerprint = _report(writable, 21, "acme/api").json()["code_scan"]["open"][0]["fingerprint"]
    closed = _closure(writable, 21, "acme/api", fingerprint, close=True)
    assert closed.status_code == 200 and closed.json()["changed"] is True and closed.json()["closed_at"], closed.text
    assert _closure(writable, 21, "acme/api", fingerprint, close=True).json()["changed"] is False
    assert _report(writable, 21, "acme/api").json()["code_scan"]["open"] == [], "control: the report reads it closed"
    reopened = _closure(writable, 21, "acme/api", fingerprint, close=False)
    assert reopened.json() == {"fingerprint": fingerprint, "closed_at": None, "changed": True}
    assert _closure(writable, 21, "acme/api", fingerprint, close=False).json()["changed"] is False
    assert [a[0] for a in _actions(db, 21)] == ["code_finding_closed", "code_finding_reopened"], \
        "a repeat that changes nothing leaves no row"
    assert _actions(db, 21)[1][4] == {"repository_id": proto_seed.repo_id("acme/api"), "fingerprint": fingerprint}
    refused(_closure(writable, 21, "acme/api", "0" * 32, close=True), 404, "not_found")
    refused(_closure(writable, 21, "acme/api", "not-a-fingerprint", close=True), 404, "not_found")


def test_each_write_asks_github_now_and_reaches_only_what_the_reader_may_see(writable, db):
    refused(_rule_check(writable, 22, "beta/secret"), 404, "not_found")
    del writable.github.memberships["beta"]
    refused(_rule_check(writable, 22, "beta/site"), 404, "not_found")
    writable.github.memberships["beta"] = ("active", "member")
    writable.github.listing_refusal = github.GitHubError("GitHub is down", status=502)
    refused(_rule_check(writable, 22, "beta/site"), 503, "github_unavailable")
    writable.github.listing_refusal = None
    db.execute("UPDATE installations SET status = 'pending' WHERE installation_id = 22")
    refused(_rule_check(writable, 22, "beta/site"), 409, "account_not_allowed")
    assert _actions(db, 22) == [], "no refusal writes a row"
    db.execute("UPDATE installations SET status = 'allowed' WHERE installation_id = 22")
    assert _rule_check(writable, 22, "beta/site").status_code == 202, "control: the same write once all of it holds"


# ---- today's console ------------------------------------------------------------------------------------------------
