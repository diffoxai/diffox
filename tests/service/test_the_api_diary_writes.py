"""Asking the diary to read a repository's history, through the API and today's console alike (`diary_writes`,
`api_diary`'s write): each read opened leaves its row in the settings history, written once for both consoles.

The API's world is `test_the_api_diary.py`'s: the person owns `acme` (21), whose `acme/web` and `acme/api` are read, and is
a member of `beta` (22), whose `beta/site` was never read and whose `beta/secret` GitHub does not show them. Today's console's
is the prototype cast's `acme`, two of whose repositories are read and the rest never were.
"""
from __future__ import annotations


import pytest

from diffox.service import diary, diary_access, github
from tests.service import proto_seed
from tests.service.api_console import refused
from tests.service.test_the_api_diary import _get, world  # noqa: F401 - the fixture, registered by its name

pytestmark = pytest.mark.usefixtures("_database_gate")


def _ask(the, iid: int, repo: str):
    return the.post(f"/api/v1/installations/{iid}/repositories/{proto_seed.repo_id(repo)}/diary-backfill",
                    headers={"Authorization": f"Bearer {the.token}"})


def _actions(db, iid: int) -> list:
    return db.execute("SELECT action, target, actor_login, actor_github_id, after FROM actions WHERE installation_id = %s "
                      "ORDER BY seq", (iid,)).fetchall()


def _reads(db, iid: int) -> list:
    return db.execute("SELECT repo, state FROM diary_backfills WHERE installation_id = %s ORDER BY repo", (iid,)).fetchall()


# ---- the API -------------------------------------------------------------------------------------------------------


def test_a_member_asks_for_a_repository_s_history_once_and_it_says_who_asked(request, db):
    the = request.getfixturevalue("world")
    asked = _ask(the, 22, "beta/site")
    assert asked.status_code == 202 and asked.json() == {"created": True, "state": "queued"}, asked.text
    assert _reads(db, 22) == [("beta/site", "queued")]
    ((action, target, login, github_id, after),) = _actions(db, 22)
    assert (action, target, login, github_id) == ("diary_backfill_requested", "beta/site", "mert", 7)
    assert after == {"repository_id": proto_seed.repo_id("beta/site"), "days": diary.BACKFILL_DAYS}
    again = _ask(the, 22, "beta/site")
    assert again.status_code == 200 and again.json() == {"created": False, "state": "queued"}
    assert len(_actions(db, 22)) == 1, "a repeat that opens nothing writes no row"
    summary = _get(the, "22/diary/summary").json()
    assert summary["backfill"] == {"suggested": None} and summary["history"]["reading"] is True, \
        "the read the write opened is the one the diary is now doing"


def test_a_history_already_read_is_not_asked_again(request, db):
    the = request.getfixturevalue("world")
    done = _ask(the, 21, "acme/api")
    assert done.status_code == 200 and done.json() == {"created": False, "state": "done"}
    assert _actions(db, 21) == []


def test_each_write_asks_github_now_and_reaches_only_what_the_reader_may_see(request, db):
    the = request.getfixturevalue("world")
    refused(_ask(the, 22, "beta/secret"), 404, "not_found")
    del the.github.memberships["beta"]
    refused(_ask(the, 22, "beta/site"), 404, "not_found")
    the.github.memberships["beta"] = ("active", "member")
    the.github.listing_refusal = github.GitHubError("GitHub is down", status=502)
    refused(_ask(the, 22, "beta/site"), 503, "github_unavailable")
    the.github.listing_refusal = None
    db.execute("UPDATE installations SET status = 'pending' WHERE installation_id = 22")
    before = len(the.github.requested)
    refused(_ask(the, 22, "beta/site"), 409, "account_not_allowed")
    assert len(the.github.requested) == before, "an account that is not on is said before GitHub is asked"
    db.execute("UPDATE installations SET status = 'allowed' WHERE installation_id = 22")
    the.github.reachable[22][0].pop("default_branch")
    diary_access._CACHE.clear()
    refused(_ask(the, 22, "beta/site"), 409, "no_default_branch")
    assert _actions(db, 22) == [] and _reads(db, 22) == [], "no refusal writes a row or opens a read"
    the.github.reachable[22][0]["default_branch"] = "main"
    diary_access._CACHE.clear()
    assert _ask(the, 22, "beta/site").status_code == 202, "control: the same write once all of it holds"


# ---- today's console ------------------------------------------------------------------------------------------------
