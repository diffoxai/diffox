"""A review files who opened its pull request (`reviews.author_login`), for the console's cost screen (2026-12-11).

The diary learns a pull request's author only at its merge (`changes.author_login`), so the cost of reviewing one still
open, or closed unmerged, was filed under nobody. The delivery already names the author: the object that carries the
pull request's number (`pull_request`, or the `issue` a comment is on, which for a pull request IS it) carries its
`user.login` (`identity.target_of`). The review files it where it reserves its spend (`records.record_author`), and the
cost screen reads it where the diary has none (`costs._JOBS`).
"""
from __future__ import annotations

import json

import pytest

from diffox.service import costs, identity, records
from tests.service import test_handler as _handler_tests
from tests.service.test_the_api_costs import _merged, _review

#: `test_handler`'s database fixture, resolved through the package conftest.
seeded = _handler_tests.seeded
pytestmark = pytest.mark.usefixtures("_database_gate")


def _opened_by(login, event: str = "pull_request") -> bytes:
    """`test_handler`'s delivery body for `event`, its pull request (or the issue a comment is on) opened by `login`."""
    payload = json.loads(_handler_tests._body(event))
    payload["pull_request" if event != "issue_comment" else "issue"]["user"] = {"login": login, "type": "User"}
    return json.dumps(payload).encode()


def test_the_target_names_who_opened_the_pull_request_and_never_the_commenter():
    pushed = identity.target_of("pull_request", json.loads(_opened_by("octo-dev")))
    assert pushed is not None and pushed.author == "octo-dev"
    asked = json.loads(_opened_by("octo-dev", "issue_comment"))
    asked["comment"]["user"] = {"login": "a-reviewer"}
    mention = identity.target_of("issue_comment", asked)
    assert mention is not None and mention.author == "octo-dev", "the issue's user is the pull request's author"
    for nobody in (None, "", 42, {"name": "x"}):
        payload = json.loads(_handler_tests._body())
        payload["pull_request"]["user"] = {"login": nobody}
        target = identity.target_of("pull_request", payload)
        assert target is not None and target.author is None, nobody
    assert identity.target_of("pull_request", json.loads(_handler_tests._body())).author is None, "no user, no author"
    assert pushed == identity.target_of("pull_request", json.loads(_handler_tests._body())), \
        "one pull request at one head is one target, whoever it names as its author"


def test_a_review_files_the_login_that_opened_its_pull_request(seeded, tmp_path, monkeypatch):
    _handler_tests._review(seeded, tmp_path, monkeypatch=monkeypatch, body=_opened_by("octo-dev"))
    assert seeded.execute("SELECT author_login, key_owner FROM reviews WHERE installation_id = 7 AND head_sha = 'abc123'"
                          ).fetchone() == ("octo-dev", "customer"), "filed beside the key the review spent"


def test_a_login_nobody_gave_files_nothing_and_a_missing_column_costs_the_name_and_nothing_else(db, capsys):
    _review(db, 21, "r-filed", "acme/api", 501, 3, dollars="0.10", hours_ago=1)
    assert records.record_author(db, "r-filed", None) is False
    assert db.execute("SELECT author_login FROM reviews WHERE review_id = 'r-filed'").fetchone() == (None,)
    assert records.record_author(db, "r-filed", "octo-dev") is True, "control: a login given is filed"
    db.execute("ALTER TABLE reviews DROP COLUMN author_login")
    assert records.record_author(db, "r-filed", "octo-dev") is False
    assert "the author of review r-filed was not filed" in capsys.readouterr().err
    assert db.execute("SELECT count(*) FROM reviews WHERE review_id = 'r-filed'").fetchone() == (1,), \
        "the transaction the review runs in is still good"


def test_the_cost_screen_names_the_author_a_review_filed_where_the_diary_has_none(db):
    _review(db, 21, "r-open", "acme/api", 501, 1, dollars="0.30", hours_ago=2)
    _review(db, 21, "r-bot", "acme/api", 501, 2, dollars="0.10", hours_ago=2)
    _review(db, 21, "r-merged", "acme/api", 501, 3, dollars="0.20", hours_ago=2)
    _review(db, 21, "r-nobody", "acme/api", 501, 4, dollars="0.05", hours_ago=2)
    for review_id, login in (("r-open", "octo-dev"), ("r-bot", "renovate[bot]"), ("r-merged", "filed-name")):
        assert records.record_author(db, review_id, login)
    _merged(db, 21, "acme/api", 3, "merged-name")
    read = costs.read(db, 21, days=7)
    assert {p["login"]: p["reviews"]["usd"] for p in read["people"]} == {"octo-dev": 0.3, "merged-name": 0.2}, \
        "the diary's author where it read one, the filed one where it did not"
    assert read["automatic"]["reviews"] == {"usd": 0.1, "n": 1, "at_least": False}
    assert read["unnamed"]["reviews"] == {"usd": 0.05, "n": 1, "at_least": False}
