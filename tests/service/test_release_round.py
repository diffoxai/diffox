"""A review round that is a release, and what the release brings (`diffox.service.release_round`).

The payloads are `diary_rest_pull.json`, a made-up pull request in the exact shape of GitHub's REST answer (`GET
/repos/{owner}/{repo}/pulls/{number}`), which is the object a `pull_request` delivery carries under `pull_request`,
edited only where a test says so. The DB tests write
through the diary's own writers (`diary_store`), so a row here is the row the recorder writes; each `None` is paired
with a control that answers otherwise once the one missing fact is there, so a `None` for the wrong reason fails. The
release's head is the newest change the diary recorded on `dev`, as a release opened from `dev` names it.
"""
from __future__ import annotations

import copy
import json
import pathlib
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from diffox.service import diary, diary_store, pulls, release_round
from diffox.service.identity import ReviewTarget, target_of
from diffox.service.release_round import (
    ASKED, CHARGE, DIARY_NOT_READY, DIRECT_COMMITS, FINAL_HEAD_UNREVIEWED, FREE, NOT_COVERED, NOTHING_BROUGHT, SKIP, WHY,
    UNREVIEWED_PULL, Brought, BroughtPull)

_REST_PULL = json.loads(pathlib.Path(__file__).with_name("diary_rest_pull.json").read_text(encoding="utf-8"))

_INSTALLATION = 71
_REPO = "acme/widgets"
_RID = 5_180_001
_OTHER_RID = 5_180_002
_T = datetime(2026, 11, 3, 12, 0, tzinfo=timezone.utc)
_HOUR = timedelta(hours=1)


# --- the head a round names --------------------------------------------------------------------------------------


def _delivery(pull: dict) -> dict:
    return {
        "action": "synchronize",
        "installation": {"id": _INSTALLATION},
        "repository": {"id": pull["base"]["repo"]["id"], "full_name": pull["base"]["repo"]["full_name"]},
        "pull_request": pull,
    }


def _edited(**head) -> dict:
    """The answer with `head` edited; a value of `...` deletes the key."""
    pull = copy.deepcopy(_REST_PULL)
    for key, value in head.items():
        if value is ...:
            del pull["head"][key]
        else:
            pull["head"][key] = value
    return pull


def test_target_of_reads_head_ref_and_cross_repository():
    same = _edited(ref="dev")
    assert same["head"]["repo"]["full_name"] == same["base"]["repo"]["full_name"]  # the artifact is not a fork
    got = target_of("pull_request", _delivery(same))
    assert (got.head_ref, got.cross_repository) == ("dev", False)

    fork = _edited(ref="dev", repo={**same["head"]["repo"], "full_name": "a-contributor/kbus"})
    assert target_of("pull_request", _delivery(fork)).cross_repository is True

    # Absent, and `null` as GitHub writes it for a deleted fork: the payload does not name the head's home.
    for unnamed in (_edited(ref="dev", repo=...), _edited(ref="dev", repo=None)):
        got = target_of("pull_request", _delivery(unnamed))
        assert (got.head_ref, got.cross_repository) == ("dev", None)


def _answering(payload):
    def _request(method, path, *, token, body=None, accept=None):
        return 200, payload
    return _request


def test_a_mention_learns_both_from_the_read_that_resolves_it():
    """A comment's `issue` names no head, so a mention carries neither until `pulls.resolved` reads the pull request:
    the same answer that gives it a head and a base gives it these, filled where the target had none, as the base is."""
    mention = target_of("issue_comment", {
        "action": "created",
        "installation": {"id": _INSTALLATION},
        "repository": {"id": _REST_PULL["base"]["repo"]["id"], "full_name": _REST_PULL["base"]["repo"]["full_name"]},
        "issue": {"number": _REST_PULL["number"], "pull_request": {"url": _REST_PULL["url"]}},
        "comment": {"id": 1, "body": "@diffoxai review", "user": {"type": "User"}},
    })
    assert (mention.head_ref, mention.cross_repository) == (None, None)

    got = pulls.resolved(mention, token="t", request=_answering(_REST_PULL))
    assert (got.head_ref, got.cross_repository) == (_REST_PULL["head"]["ref"], False)

    fork = _edited(repo={**_REST_PULL["head"]["repo"], "full_name": "a-contributor/kbus"})
    assert pulls.resolved(mention, token="t", request=_answering(fork)).cross_repository is True
    named = replace(mention, head_ref="dev", cross_repository=False)
    got = pulls.resolved(named, token="t", request=_answering(fork))
    assert (got.head_ref, got.cross_repository) == ("dev", False)


# --- what a release brings ---------------------------------------------------------------------------------------


def _target(head_sha, **overrides) -> ReviewTarget:
    """The release pull request under review, at `head_sha`: `dev` into `main`, inside the repository."""
    fields = dict(installation_id=_INSTALLATION, repo=_REPO, pr=530, head_sha=head_sha, base_ref="main",
                  head_ref="dev", cross_repository=False, repository_id=_RID)
    return ReviewTarget(**{**fields, **overrides})


def _branches(db, rid=_RID):
    diary_store.store_branches(db, installation_id=_INSTALLATION, repository_id=rid, default_branch="main",
                               diary_branch="dev", counted=None)


def _marker(db, merged_at, *, pr, rid=_RID, released_at=None):
    """A release pull request's marker, as the recorder writes one."""
    diary_store.write_release(db, installation_id=_INSTALLATION, repository_id=rid, sha=f"release-{pr}",
                              released_at=released_at or merged_at, pr_number=pr, default_branch="main",
                              merged_at=merged_at)


def _tag(db, sha, at, *, name):
    """A tag's marker, as the recorder writes one: no pull request and no merge time."""
    diary_store.write_release(db, installation_id=_INSTALLATION, repository_id=_RID, sha=sha, released_at=at, tag=name)


def _change(db, sha, at, *, number=None, kind="pr", state="final", branch="dev", change_kind="feat", title=None,
            source="live", rid=_RID):
    assert diary_store.write_change(db, diary_store.Change(
        installation_id=_INSTALLATION, repository_id=rid, repo=_REPO, sha=sha, branch=branch, kind=kind, state=state,
        source=source, pr_number=number, pending_pr=None, title=title, author_login="ana", author_name=None,
        author_is_bot=False, merged_by_login="lee" if kind == "pr" else None, occurred_at=at, utc_offset=None,
        files_changed=None, additions=None, deletions=None, paths=None, change_kind=change_kind, review_id=None))


def _sentence(db, sha, summary, *, lang, kind):
    target = diary_store.summary_target(db, _RID, sha, "pr")
    assert diary_store.write_summary(db, target, summary=summary, kind=kind, lang=lang, model=diary.SUMMARY_MODEL,
                                     cost_usd=None) == 1


def _review(db, number, *, completed, published=None, repo=_REPO, rid=_RID):
    """Pull request `number`'s review at `head-<number>`. A PUBLISHED one is as the box writes it: its summary named
    (`comment_id`) and marked (`funnel.posted`, `records.record_published`). `published` follows `completed` unless
    given."""
    published = completed if published is None else published
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, completed, repository_id, "
               "comment_id) VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s)",
               (f"rr-{rid}-{number}", _INSTALLATION, repo, number, f"head-{number}",
                json.dumps({"posted": True} if published else {}), completed, rid, 90_000 + number if published else None))


def test_of_is_none_unless_the_round_is_a_release(db):
    for rid in (_RID, _OTHER_RID):  # the same release in both; only the first has stored branches
        _marker(db, _T, pr=519, rid=rid)
        _change(db, "m520", _T + _HOUR, number=520, rid=rid)
    _branches(db, _RID)
    assert release_round.of(db, _target("m520")) is not None  # the control: this one is a release

    for case, target in {
        "base main, head feature": _target("m520", head_ref="feature"),
        "base dev, head feature": _target("m520", base_ref="dev", head_ref="feature"),
        "a fork's dev": _target("m520", cross_repository=True),
        "a head whose repository the payload does not name (a deleted fork)": _target("m520", cross_repository=None),
        "no stored branches": _target("m520", repository_id=_OTHER_RID),
        "no head branch named": _target("m520", head_ref=None),
        "no head commit named": _target(None),
        "no base named": _target("m520", base_ref=None),
        "no repository id": _target("m520", repository_id=None),
    }.items():
        assert release_round.of(db, target) is None, case


def test_of_is_none_before_the_first_release_marker(db):
    _branches(db)
    for days, number in ((40, 510), (20, 511)):  # the diary's first ninety days arrive as one backfill
        _change(db, f"m{number}", _T - timedelta(days=days), number=number, source="backfill")
    _marker(db, _T - timedelta(days=60), pr=499, rid=_OTHER_RID)  # another repository's release
    assert release_round.of(db, _target("m511")) is None
    _tag(db, "tagged", _T - timedelta(days=60), name="v0.1")  # a repository that only tags has no cutoff either
    assert release_round.of(db, _target("m511")) is None

    # The control: a release pull request of its own, merged before them, and the same rows are brought.
    _marker(db, _T - timedelta(days=60), pr=500)
    assert [p.number for p in release_round.of(db, _target("m511")).pulls] == [510, 511]


def test_a_tag_does_not_move_the_cutoff(db):
    _branches(db)
    _marker(db, _T, pr=519)
    _change(db, "m520", _T + _HOUR, number=520)
    _tag(db, "m520", _T + timedelta(minutes=90), name="v0.9.1")  # a name for 520's commit, which nothing released
    _change(db, "m521", _T + 2 * _HOUR, number=521)
    assert [p.number for p in release_round.of(db, _target("m521")).pulls] == [520, 521]


def test_of_is_none_until_the_diary_has_recorded_the_head(db):
    _branches(db)
    _marker(db, _T, pr=519)
    _change(db, "m520", _T + _HOUR, number=520)
    _change(db, "m522", _T + timedelta(minutes=90), number=522, branch="main", change_kind="fix")  # a hotfix on main
    _change(db, "c1", _T + 2 * _HOUR, kind="commit", state="pending", change_kind=None, rid=_OTHER_RID)  # a fork's copy

    assert release_round.of(db, _target("c1")) is None  # pushed to `dev` a moment ago; the diary has not seen it
    assert release_round.of(db, _target("m522")) is None  # recorded, but on `main`, not the diary branch
    # Recorded as the merge commit of a pull request: that pull request is in what the release brings.
    assert [(p.number, p.sha) for p in release_round.of(db, _target("m520")).pulls] == [(520, "m520")]

    # Recorded as a pending direct commit: it is brought, so the round is charged.
    _change(db, "c1", _T + 2 * _HOUR, kind="commit", state="pending", change_kind=None)
    brought = release_round.of(db, _target("c1"))
    assert (brought.direct_commits, [p.number for p in brought.pulls]) == (1, [520])
    assert release_round.decide(brought, asked_for=False, final_head_reviewed=_never, covered=_never) == (
        CHARGE, DIRECT_COMMITS)


def test_of_reads_what_came_after_the_last_marker(db):
    _branches(db)
    _marker(db, _T - timedelta(days=3), pr=505)  # an older release
    # The last release merged at T. Its `released_at` is earlier, as a tag's commit time can make it (`releases` in
    # schema.sql): the bound is the merge, so 518, merged into `dev` in between, came with 519 and not with this.
    _marker(db, _T, pr=519, released_at=_T - 2 * _HOUR)
    _change(db, "m518", _T - _HOUR, number=518, title="feat: export as CSV")
    # Written before 520, so the order below is time and not insertion.
    _change(db, "m521", _T + 2 * _HOUR, number=521, change_kind="fix", title="fix: invoice date")
    _change(db, "m520", _T + _HOUR, number=520, change_kind="feat", title="feat: refund button")
    _change(db, "c1", _T + 3 * _HOUR, kind="commit", state="pending", change_kind=None, title="footer tweak")
    # What a query that lost its scope would pick up: a hotfix on `main`, which is there already, and a completed
    # review of ANOTHER repository's pull request 521.
    _change(db, "m522", _T + timedelta(minutes=90), number=522, branch="main", change_kind="fix", title="fix: hotfix")
    _sentence(db, "m520", "Ödeme sayfasına iade düğmesi eklendi.", lang="tr", kind="feat")
    _sentence(db, "m521", "Fixes the date printed on invoices.", lang="en", kind="fix")
    _review(db, 520, completed=True)
    _review(db, 521, completed=True, repo="acme/other", rid=_OTHER_RID)

    assert release_round.of(db, _target("c1")) == Brought(
        pulls=(
            BroughtPull(number=520, sha="m520", kind="feat", summary="Ödeme sayfasına iade düğmesi eklendi.",
                        summary_lang="tr", title="feat: refund button", reviewed=True),
            BroughtPull(number=521, sha="m521", kind="fix", summary="Fixes the date printed on invoices.",
                        summary_lang="en", title="fix: invoice date", reviewed=False),
        ),
        direct_commits=1,
    )


def test_a_review_that_never_completed_does_not_count(db):
    _branches(db)
    _marker(db, _T, pr=519)
    _change(db, "m520", _T + _HOUR, number=520)
    _review(db, 520, completed=False, published=True)  # everything but the one thing this test is about
    assert [p.reviewed for p in release_round.of(db, _target("m520")).pulls] == [False]

    db.execute("UPDATE reviews SET completed = true WHERE review_id = %s", (f"rr-{_RID}-520",))
    assert [p.reviewed for p in release_round.of(db, _target("m520")).pulls] == [True]  # the control: it was this review


@pytest.mark.parametrize("ending", ["abandoned", "already_paid"])
def test_a_completed_review_that_published_nothing_does_not_count(db, ending):
    """`abandoned` and `already_paid` keep `completed = true` and published nothing (`records.PUBLISHED_ENDING`), so a
    pull request whose one review ended so was not reviewed: not by the flag `decide` reads first, and not at its head.
    """
    _branches(db)
    _marker(db, _T, pr=519)
    _change(db, "m520", _T + _HOUR, number=520)
    _review(db, 520, completed=True)
    db.execute("UPDATE reviews SET funnel = funnel || jsonb_build_object('settled', %s::text) WHERE review_id = %s",
               (ending, f"rr-{_RID}-520"))
    assert [p.reviewed for p in release_round.of(db, _target("m520")).pulls] == [False]
    assert release_round.reviewed_at(db, _target("m520"), 520, "head-520") is False

    # The control: the same row counts, by both questions, once its ending is one that published.
    db.execute("UPDATE reviews SET funnel = funnel - 'settled' WHERE review_id = %s", (f"rr-{_RID}-520",))
    assert [p.reviewed for p in release_round.of(db, _target("m520")).pulls] == [True]
    assert release_round.reviewed_at(db, _target("m520"), 520, "head-520") is True


@pytest.mark.parametrize("unposted", ["no summary named", "named, never marked posted"])
def test_a_completed_review_whose_summary_never_reached_the_pull_request_does_not_count(db, unposted):
    """A review that ran to an ending that publishes but whose summary is not on the pull request (its post failed, or
    its comment was named and never marked posted) was shown to nobody (`records._PUBLISHED`): not reviewed, by either
    question."""
    _branches(db)
    _marker(db, _T, pr=519)
    _change(db, "m520", _T + _HOUR, number=520)
    _review(db, 520, completed=True)
    rid = f"rr-{_RID}-520"
    if unposted == "no summary named":
        db.execute("UPDATE reviews SET comment_id = NULL WHERE review_id = %s", (rid,))
    else:
        db.execute("UPDATE reviews SET funnel = funnel - 'posted' WHERE review_id = %s", (rid,))
    assert [p.reviewed for p in release_round.of(db, _target("m520")).pulls] == [False]
    assert release_round.reviewed_at(db, _target("m520"), 520, "head-520") is False

    # The control, through the other holder a summary has: a round published INTO A REVIEW BLOCK names that block in its
    # funnel and no issue comment (`records.record_published_in_block`), and it is on the pull request.
    db.execute("UPDATE reviews SET comment_id = NULL, funnel = %s::jsonb WHERE review_id = %s",
               (json.dumps({"posted": True, "block": 77_001}), rid))
    assert [p.reviewed for p in release_round.of(db, _target("m520")).pulls] == [True]
    assert release_round.reviewed_at(db, _target("m520"), 520, "head-520") is True


# --- what the round does ------------------------------------------------------------------------------------------


def _never(*_):
    raise AssertionError("asked a question the answer does not turn on")


def _brought(*reviewed: bool, direct_commits: int = 0) -> Brought:
    """Pull requests 520, 521, ... in that order, each reviewed or not."""
    return Brought(
        pulls=tuple(BroughtPull(number=520 + i, sha=f"m{520 + i}", kind="feat", summary=None, summary_lang=None,
                                title=f"#{520 + i}", reviewed=r) for i, r in enumerate(reviewed)),
        direct_commits=direct_commits,
    )


@pytest.mark.parametrize("brought, asked_for, final_heads, covered, want", [
    pytest.param(None, False, None, None, (CHARGE, DIARY_NOT_READY), id="unplaced"),
    pytest.param(None, True, None, None, (CHARGE, DIARY_NOT_READY), id="unplaced, asked for"),
    pytest.param(_brought(True), True, None, None, (CHARGE, ASKED), id="asked for"),
    pytest.param(_brought(True), False, {520}, True, (SKIP, SKIP), id="one reviewed at its final head, covered"),
    pytest.param(_brought(True), False, {520}, False, (CHARGE, NOT_COVERED),
                 id="one reviewed at its final head, not covered"),
    pytest.param(_brought(True), False, {521}, None, (CHARGE, FINAL_HEAD_UNREVIEWED), id="one reviewed, final head not"),
    pytest.param(_brought(True, direct_commits=1), False, None, None, (CHARGE, DIRECT_COMMITS),
                 id="one reviewed plus a direct commit"),
    pytest.param(_brought(True, True), False, {520, 521}, True, (FREE, FREE),
                 id="two reviewed at their final heads, covered"),
    pytest.param(_brought(True, True), False, {520, 521}, False, (CHARGE, NOT_COVERED),
                 id="two reviewed at their final heads, not covered"),
    pytest.param(_brought(True, True), False, {520}, None, (CHARGE, FINAL_HEAD_UNREVIEWED),
                 id="two reviewed, the second final head not"),
    pytest.param(_brought(True, True), False, {521}, None, (CHARGE, FINAL_HEAD_UNREVIEWED),
                 id="two reviewed, the first final head not"),
    pytest.param(_brought(True, False), False, None, None, (CHARGE, UNREVIEWED_PULL), id="two, one not reviewed"),
    pytest.param(_brought(True, True, direct_commits=1), False, None, None, (CHARGE, DIRECT_COMMITS),
                 id="two reviewed plus a commit"),
    pytest.param(_brought(direct_commits=2), False, None, None, (CHARGE, DIRECT_COMMITS), id="direct commits alone"),
    pytest.param(_brought(), False, None, None, (CHARGE, NOTHING_BROUGHT), id="nothing brought"),
])
def test_decide(brought, asked_for, final_heads, covered, want):
    """`None` in a question's column means it must not be asked: the answer does not turn on it, and either may be a
    GitHub read. `covered` answers only about the `Brought` it was handed. The second half of each answer is why, and
    a word of `WHY`."""
    got = release_round.decide(
        brought, asked_for=asked_for,
        final_head_reviewed=_never if final_heads is None else final_heads.__contains__,
        covered=_never if covered is None else (lambda seen: seen is brought and covered),
    )
    assert got == want and (got.decision, got.why) == want
    assert got.why in WHY


def test_the_final_heads_are_asked_in_order_and_no_further_than_the_first_unreviewed():
    """Each is a GitHub read: a release whose second pull request was pushed after its review never asks about the
    third, and is charged without the comparison."""
    asked: list = []

    def final(number):
        asked.append(number)
        return number != 521

    got = release_round.decide(_brought(True, True, True), asked_for=False, final_head_reviewed=final, covered=_never)
    assert got == (CHARGE, FINAL_HEAD_UNREVIEWED) and asked == [520, 521]


def test_the_reasons_are_words_and_the_decisions_name_themselves():
    """`WHY` is what a row may say (`records.record_release_why` refuses anything else): plain words, each once, and a
    decision that is not a charge is its own reason."""
    assert len(set(WHY)) == len(WHY) and all(why.replace("_", "").isalpha() and why.islower() for why in WHY)
    assert {SKIP, FREE} <= set(WHY) and CHARGE not in WHY


def test_an_exception_from_either_question_reaches_the_caller():
    """The caller turns a failed read into `charge` and says so; absorbed here, the round would say nothing."""
    class Unread(Exception):
        pass

    def unread(*_):
        raise Unread

    with pytest.raises(Unread):
        release_round.decide(_brought(True), asked_for=False, final_head_reviewed=unread, covered=lambda _: True)
    with pytest.raises(Unread):
        release_round.decide(_brought(True), asked_for=False, final_head_reviewed={520}.__contains__, covered=unread)
    with pytest.raises(Unread):
        release_round.decide(_brought(True, True), asked_for=False, final_head_reviewed=unread, covered=_never)
    with pytest.raises(Unread):
        release_round.decide(_brought(True, True), asked_for=False, final_head_reviewed={520, 521}.__contains__,
                             covered=unread)
