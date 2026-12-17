"""What Bulgular draws above its list (`GET …/findings/summary`): the summary's figures, the findings by category with how
each category's ended, and the ones that merged unchanged by the reaction they drew — end to end against the real schema and
a fake GitHub, in the dashboard's world (`test_the_api_dashboard.found`): `acme/api`'s twelve findings, seven changed before
the merge and five merged unchanged (three of them blocking); `acme/web`'s two and `acme/vault`'s one on pull requests still
open; one kept off the pull request.

This file gives them categories and reactions. Five of `acme/api`'s are about correctness, two come from two lenses that
name no category of ours, and one of `acme/web`'s is about performance; the rest stay security. Of the five that merged
unchanged: one drew a 👍, one a 👍 and a 👎, one was read and drew nothing, one drew two 👎, and no scan has read the fifth.
"""
from __future__ import annotations

import pytest

from diffox.service import api_reviews, github, posted
from tests.service.api_console import refused
from tests.service.test_the_api_dashboard import found as _dashboard_world  # noqa: F401 - the fixture this one builds on
from tests.service.test_the_api_reviews import _as, _findings
from tests.service.test_the_api_reviews import _summary as _account_summary

pytestmark = pytest.mark.usefixtures("_database_gate")

ZERO = {"changed": 0, "unchanged": 0, "unchanged_blocking": 0, "open": 0}


def _summary(the, token, iid: int, **query):
    return the.get(f"/api/v1/installations/{iid}/findings/summary", headers=_as(token), params=query)


def _lens(db, lens: str, *fingerprints: str) -> None:
    db.execute("UPDATE findings SET lens = %s WHERE fingerprint = ANY(%s)", (lens, list(fingerprints)))


def _reacted(db, fingerprint: str, up, down) -> None:
    db.execute("UPDATE findings SET reaction_up = %s, reaction_down = %s WHERE fingerprint = %s", (up, down, fingerprint))


@pytest.fixture
def found(_dashboard_world, db):  # noqa: F811
    the, token = _dashboard_world
    _lens(db, "lite:correctness", "a-api-10", "a-api-11", "a-api-12", "a-api-13", "a-api-17")
    _lens(db, "a-lens-of-nobody", "a-api-20")
    _lens(db, "another-lens-of-nobody", "a-api-21")
    _lens(db, "lite:performance", "a-web-30")
    _reacted(db, "a-api-17", 1, 0)
    _reacted(db, "a-api-18", 1, 1)
    _reacted(db, "a-api-19", 0, 0)
    _reacted(db, "a-api-21", 0, 2)
    # a finding changed before the merge drew a 👎 too: it did not merge unchanged, so no reaction count holds it
    _reacted(db, "a-api-10", 0, 1)
    return the, token


def test_the_figures_are_the_summary_s(found):
    the, token = found
    body, summary = _summary(the, token, 21, days="30").json(), _account_summary(the, token, 21, days="30").json()
    assert set(summary) == {"scope", "days", *api_reviews.FIGURES}, "the names a counting of nothing nulls are the figures'"
    for key in ("scope", "days", *api_reviews.FIGURES):
        assert body[key] == summary[key], key
    assert body["findings_on_prs"]["current"] == 15 and body["positive_reaction"] == {"numerator": 2, "denominator": 5}, \
        "control: fifteen shown; five were read by a reaction scan and two of them drew a 👍"


def test_the_categories_add_up_to_the_findings_each_by_how_it_ended(found):
    the, token = found
    body = _summary(the, token, 21, days="30").json()
    assert body["by_category"] == [
        {"category": "security", "caught": 7, "changed": 3, "unchanged": 2, "unchanged_blocking": 2, "open": 2},
        {"category": "correctness", "caught": 5, "changed": 4, "unchanged": 1, "unchanged_blocking": 1, "open": 0},
        {"category": posted.UNCATEGORISED, "caught": 2, **ZERO, "unchanged": 2},
        {"category": "performance", "caught": 1, **ZERO, "open": 1},
    ], "the one with the most first; two lenses that name no category are one row, counted and never dropped"
    total = {key: sum(c[key] for c in body["by_category"]) for key in ("caught", "changed", "unchanged", "unchanged_blocking")}
    judged = body["fixed_before_merge"]
    assert total == {"caught": body["findings_on_prs"]["current"], "changed": judged["numerator"],
                     "unchanged": judged["denominator"] - judged["numerator"],
                     "unchanged_blocking": body["critical_merged_unchanged"]}
    listed = _findings(the, token, 21, days="30").json()["counts"]
    assert {c["category"]: c["caught"] for c in body["by_category"]} == {c["category"]: c["count"] for c in listed["categories"]}, \
        "each category holds what its chip on the list counts"
    assert sum(c["open"] for c in body["by_category"]) == listed["outcomes"]["open"] == 3


def test_the_unchanged_ones_are_said_by_the_reaction_they_drew(found):
    the, token = found
    body = _summary(the, token, 21, days="30").json()
    said = body["unchanged_by_reaction"]
    assert list(said) == list(posted.REACTIONS)
    assert said == {"unread": {"count": 1, "blocking": 0}, "down": {"count": 2, "blocking": 1},
                    "up": {"count": 1, "blocking": 1}, "none": {"count": 1, "blocking": 1}}, \
        "a 👎 is a 👎 whatever else the comment drew; a comment no scan has read is not one nobody reacted to"
    judged = body["fixed_before_merge"]
    assert sum(r["count"] for r in said.values()) == judged["denominator"] - judged["numerator"] == 5
    assert sum(r["blocking"] for r in said.values()) == body["critical_merged_unchanged"] == 3


def test_a_repository_and_a_reader_narrow_all_of_it(found):
    the, token = found
    web = _summary(the, token, 21, days="30", repository="acme/web").json()
    assert web["by_category"] == [{"category": "performance", "caught": 1, **ZERO, "open": 1},
                                  {"category": "security", "caught": 1, **ZERO, "open": 1}]
    assert web["unchanged_by_reaction"] == {key: {"count": 0, "blocking": 0} for key in posted.REACTIONS}, \
        "nothing of acme/web merged: every reaction is a measured zero"
    member = _summary(the, token, 22, days="30").json()
    assert member["scope"] == {"kind": "visible", "state": "ok"}
    assert member["by_category"] == [{"category": "security", "caught": 1, **ZERO, "open": 1}], \
        "beta/secret's critical finding is out of the member's sight"


def test_a_list_github_did_not_give_counts_nothing_and_the_period_is_asked(found):
    the, token = found
    refused(_summary(the, token, 21, days="14"), 400, "invalid_window")
    assert the.get("/api/v1/installations/21/findings/summary").status_code == 401
    the.github.repository_refusal = github.GitHubError("GitHub is down", status=502)
    body = _summary(the, token, 22).json()
    assert body["scope"]["state"] == "unreadable"
    assert all(body[key] is None for key in (*api_reviews.FIGURES, "by_category", "unchanged_by_reaction")), body
    assert _summary(the, token, 21).json()["by_category"], "control: a read by an owner asks GitHub nothing"
