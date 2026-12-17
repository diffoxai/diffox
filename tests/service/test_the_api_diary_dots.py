"""The timeline's dots say which attention rules their change tripped (`api_diary.attention`), end to end against the real
schema and a fake GitHub, in `test_the_api_diary.py`'s world: `diary_seed`'s real merged pull requests in `acme/web` and
`acme/api`, and in `acme/api` one change a review wrote findings on.

The claim is one set: a dot says a rule exactly when the timeline asked `rule=` that rule lists the change.
"""
from __future__ import annotations

import pytest

from diffox.service import api_diary, console_diary, diary_access, diary_rules, github, merged
from tests.service.api_console import refused
from tests.service.test_the_api_diary import _timeline, reviewed, world  # noqa: F401 - the fixtures this file reads

pytestmark = pytest.mark.usefixtures("_database_gate")


def _dots(the, **query) -> list:
    answer = _timeline(the, days="90", page_size="1", **query)
    assert answer.status_code == 200, answer.text
    return answer.json()["dots"]


def _key(dot: dict) -> tuple:
    return dot["repository_id"], dot["sha"]


@pytest.fixture
def unfixed(reviewed, db):  # noqa: F811
    """`reviewed`, with its review's findings merged as they were written: a critical finding left unfixed."""
    db.execute("UPDATE findings SET at_merge = %s WHERE review_id = 'rv-diary-1' AND published", (merged.UNCHANGED,))
    db.execute("UPDATE reviews SET merged_at = now(), closed_at = now() WHERE review_id = 'rv-diary-1'")
    return reviewed


def test_a_dot_says_a_rule_exactly_when_that_rule_s_own_list_holds_it(unfixed):
    whole = _dots(unfixed)
    assert all(set(dot["attention"]) <= set(api_diary.DOT_RULES) for dot in whole)
    seen = {}
    for rule in api_diary.DOT_RULES:
        listed = {_key(dot) for dot in _dots(unfixed, rule=rule)}
        said = {_key(dot) for dot in whole if rule in dot["attention"]}
        assert said == listed, rule
        seen[rule] = len(said)
    assert seen["critical"] == 1, "the one change whose review's blocking findings merged as they were"
    assert sum(1 for rule in diary_rules.RULES if seen[rule]) >= 2, f"control: the seed trips more than one path rule: {seen}"
    assert sum(1 for dot in whole if not dot["attention"]) > len(whole) // 2, "control: most changes trip nothing"


def test_the_rules_are_said_in_one_order_and_an_automatic_change_says_none(unfixed):
    whole = _dots(unfixed)
    order = {rule: at for at, rule in enumerate(api_diary.DOT_RULES)}
    assert all(dot["attention"] == sorted(dot["attention"], key=order.__getitem__) for dot in whole)
    assert any(len(dot["attention"]) > 1 for dot in whole), "control: one change can trip two rules"
    automatic = [dot for dot in whole if dot["kind"] == "auto"]
    assert automatic and all(dot["attention"] == [] for dot in automatic), \
        "a bot's dependency bump touches a lockfile and is in no rule's list, so its dot says none"


def test_the_same_sha_in_another_repository_is_not_the_change_the_finding_was_left_on(unfixed, db):
    """A fork beside its source shares every sha. The finding was left unfixed in ONE repository's change."""
    (marked,) = [dot for dot in _dots(unfixed) if "critical" in dot["attention"]]
    other = next(dot for dot in _dots(unfixed) if dot["repository_id"] != marked["repository_id"] and not dot["attention"])
    moved = db.execute("UPDATE changes SET sha = %s WHERE repository_id = %s AND sha = %s",
                       (marked["sha"], other["repository_id"], other["sha"])).rowcount
    assert moved == 1, "control: the other repository now holds a change with the marked change's sha"
    twins = [dot for dot in _dots(unfixed) if dot["sha"] == marked["sha"]]
    assert sorted(_key(dot) for dot in twins) == sorted([_key(marked), (other["repository_id"], marked["sha"])])
    assert [_key(dot) for dot in twins if "critical" in dot["attention"]] == [_key(marked)]
    assert [_key(dot) for dot in _dots(unfixed, rule="critical")] == [_key(marked)], "and the rule's own list agrees"


def test_a_critical_finding_that_was_fixed_marks_nothing(reviewed):  # noqa: F811
    assert _dots(reviewed), "control: the timeline holds dots, so the negative below is not over an empty list"
    assert not [dot for dot in _dots(reviewed) if "critical" in dot["attention"]], \
        "the review's findings have no word from the merge check: nothing was left unfixed"


def test_the_trend_rules_are_asked_of_the_timeline_and_are_no_dot_s_mark(unfixed):
    assert _timeline(unfixed, days="90", rule="untested").status_code == 200
    refused(_timeline(unfixed, days="90", rule="hotspot"), 400, "validation_failed")
    assert "untested" not in api_diary.DOT_RULES and "hotspot" not in api_diary.DOT_RULES


def test_nothing_is_read_for_a_timeline_that_has_no_change_to_mark(unfixed, db, monkeypatch):
    read = []
    evidence = console_diary.critical_evidence
    monkeypatch.setattr(console_diary, "critical_evidence", lambda *a, **kw: read.append(1) or evidence(*a, **kw))
    assert _dots(unfixed) and read == [1], "control: a timeline with something to draw reads the evidence once"
    unfixed.github.repository_refusal = github.GitHubError("GitHub is down", status=502)
    diary_access._CACHE.clear()
    gone = _timeline(unfixed, 22, days="90")
    assert gone.status_code == 200 and gone.json()["state"] == "unreadable" and gone.json()["dots"] is None
    assert read == [1], "a list GitHub did not give reads no evidence"
    # a diary that can be read and holds no change: nothing to draw, no dot to mark, so no evidence is read either
    unfixed.github.repository_refusal = None
    diary_access._CACHE.clear()
    db.execute("DELETE FROM changes WHERE installation_id = 22")
    empty = _timeline(unfixed, 22, days="90")
    assert empty.status_code == 200 and empty.json()["state"] == "ok" and empty.json()["dots"] == []
    assert read == [1], "a diary with no change in the days it draws reads no evidence"
    assert _dots(unfixed) and read == [1, 1], "control: the account that has changes still reads it"
