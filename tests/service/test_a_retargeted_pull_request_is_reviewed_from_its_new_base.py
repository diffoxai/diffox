"""A pull request retargeted to another base branch is reviewed from that branch, not as a continuation.

Its author can retarget it to any branch of the repository, and `pull_request.edited` is not a trigger
(`webhook.TRIGGERING_PR_ACTIONS` says why), so the next push is what meets the new base. Until a review row recorded
its base branch, that push kept the incremental base — the last head a review published, read against the OLD branch —
and was reviewed as a continuation of it: the push alone, from a fork point and under rules that were another
branch's. A round is now based incrementally only on a published review made against the same base branch
(`records.reviewed_heads`' `base_ref`). A row completed before the column existed carries none, and it matches while
no review of the pull request names another branch, so the deploy does not turn the next push of every open pull
request into a review of the whole pull request — and a retarget made after the deploy does not lead back to it.
"""
from __future__ import annotations

import pytest

from diffox.service import records
from diffox.service.records import _ReviewKey, review_id_for_delivery
from diffox.service.states import KIND_MENTION
from tests.service import test_handler as _handler_tests
from tests.service.test_handler import _USAGE, _body, _completed, _review, _runner

seeded = _handler_tests.seeded

_ASKED = dict(installation_id=7, repo="acme/widgets", pr=12, published_only=True)


def _rid(head: str, pr: int = 12) -> str:
    return review_id_for_delivery(_ReviewKey(installation_id=7, repo="acme/widgets", pr=pr, head_sha=head))


def _published(conn, head: str, *, base_ref) -> None:
    """A review that ran and published at `head`, made against `base_ref` — `None` is a row completed before the
    column existed, which is every row the deploy finds."""
    _completed(conn, head=head, published=True)
    if base_ref is not None:
        records.record_base_ref(conn, _rid(head), base_ref)


def _spy(work, seen: list):
    def _run(cmd, *, cwd, env, stdin=None, timeout=None):
        seen.append(cmd)
        return _runner(work, usage=_USAGE)(cmd, cwd=cwd, env=env, stdin=stdin, timeout=timeout)
    return _run


def _flag(seen: list, name: str) -> str:
    prepare = next(c for c in seen if c[:2] == ["diffox", "prepare"])
    return prepare[prepare.index(name) + 1]


# ---- the rows ---------------------------------------------------------------------------------------------------------


def test_only_a_review_made_against_the_same_base_branch_is_a_base(seeded):
    """The base's question, asked of the rows: a review read against `main` is no base for a round into `dev`, one read
    against `dev` is, and asked with no base — the count's question — every one is there. A branch is named as git
    names it, and git's names are case-sensitive: `Release` and `release` are two branches of one repository. A set,
    because rows filed in one transaction share `created_at` and their order is not this test's subject."""
    _published(seeded, "read-against-main", base_ref="main")
    _published(seeded, "read-against-dev", base_ref="dev")
    _published(seeded, "read-against-Release", base_ref="Release")

    assert set(records.reviewed_heads(seeded, **_ASKED)) == {"read-against-main", "read-against-dev",
                                                             "read-against-Release"}, "control"
    assert records.reviewed_heads(seeded, **_ASKED, base_ref="dev") == ["read-against-dev"]
    assert records.reviewed_heads(seeded, **_ASKED, base_ref="main") == ["read-against-main"]
    assert records.reviewed_heads(seeded, **_ASKED, base_ref="Release") == ["read-against-Release"]
    assert records.reviewed_heads(seeded, **_ASKED, base_ref="release") == []


def test_a_row_completed_before_the_column_existed_matches_until_a_review_of_its_pull_request_names_another(seeded):
    """🔴 NULL IS "WRITTEN BEFORE", NOT "ANOTHER BRANCH" — AND NOT "EVERY BRANCH" EITHER. Nothing can say which branch
    such a review was read against. Reading it as another one would make the next push of every pull request open
    across the deploy a review of the whole pull request, charged as one; reading it as every one let a pull request
    reviewed into `main` after the deploy and retargeted to `dev` be based on its review from before the deploy. So it
    is taken to be made against the branch the pull request's recorded reviews name, and against none once one of them
    names another — a review that published nothing included, since it saw the branch as plainly. Another pull
    request's review says nothing about this one's branch."""
    _published(seeded, "before-the-column", base_ref=None)
    held = seeded.execute("SELECT base_ref FROM reviews WHERE review_id = %s", (_rid("before-the-column"),))
    assert held.fetchone() == (None,), "control: the row names no base, as every row the deploy finds"
    seeded.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, dollars, completed) "
        "VALUES (%s, 7, 'acme/widgets', 13, 'another-pull-request', '{}', 0.2, true)",
        (_rid("another-pull-request", pr=13),))
    records.record_base_ref(seeded, _rid("another-pull-request", pr=13), "main")

    for base in ("main", "dev"):
        assert records.reviewed_heads(seeded, **_ASKED, base_ref=base) == ["before-the-column"], base

    _completed(seeded, head="read-against-main", published=False)
    records.record_base_ref(seeded, _rid("read-against-main"), "main")

    assert records.reviewed_heads(seeded, **_ASKED, base_ref="main") == ["before-the-column"]
    assert records.reviewed_heads(seeded, **_ASKED, base_ref="dev") == []


def test_naming_the_base_of_a_row_that_is_not_there_is_an_error(seeded):
    """A name written nowhere leaves the row it was meant for NULL, which reads as "written before the column" and
    matches a base it was never made against. `complete` writes the same row one statement earlier, so the error says
    the identity drifted, and it reaches the caller rather than passing as a write."""
    with pytest.raises(records.ReviewRowMissing):
        records.record_base_ref(seeded, _rid("never-filed"), "main")
    # POSITIVE CONTROL: the same call on a row that is there writes the name.
    _completed(seeded, head="filed")
    records.record_base_ref(seeded, _rid("filed"), "main")
    assert seeded.execute("SELECT base_ref FROM reviews WHERE review_id = %s",
                          (_rid("filed"),)).fetchone() == ("main",)


@pytest.mark.parametrize("base_ref", [None, ""], ids=["none", "empty"])
def test_a_review_is_never_recorded_without_its_base(seeded, base_ref):
    """A NULL written today would read as a row from before the column, and match every base a pull request is ever
    retargeted to. An empty name is the same absence spelled as a value."""
    _completed(seeded, head="no-base")
    with pytest.raises(ValueError):
        records.record_base_ref(seeded, _rid("no-base"), base_ref)
    # POSITIVE CONTROL: a name is written.
    records.record_base_ref(seeded, _rid("no-base"), "main")
    assert seeded.execute("SELECT base_ref FROM reviews WHERE review_id = %s",
                          (_rid("no-base"),)).fetchone() == ("main",)


# ---- the rounds -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("now_into, based_at", [("main", "a" * 40), ("dev", "origin/dev")],
                         ids=["same-base", "retargeted"])
def test_the_round_after_a_RETARGET_reads_the_whole_pull_request_from_the_new_base(seeded, tmp_path, monkeypatch,
                                                                                   capsys, now_into, based_at):
    """🔴 THE ROUND THAT WAS A CONTINUATION, END TO END THROUGH THE HANDLER'S OWN WRITE AND READ. The first round is
    reviewed and published into `main`; the next push meets the pull request merging into `now_into`. Into `main` it is
    incremental from the first round's head, as every later round is. Into `dev` that head was read against another
    branch, so the round reads the whole pull request from `origin/dev` — its diff, and its rules at that branch's tip —
    and the journal says why: the record of a first round reads the same."""
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=lambda *a, **k: 1,
            body=_body(sha="a" * 40, base="main"))
    assert records.reviewed_heads(seeded, **_ASKED) == ["a" * 40], "control: the first round published"
    capsys.readouterr()
    seen: list = []

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=lambda *a, **k: 2,
            run_override=_spy(tmp_path, seen), body=_body(sha="b" * 40, base=now_into))

    assert _flag(seen, "--base") == based_at
    assert _flag(seen, "--spec-base") == f"origin/{now_into}"
    said = "were made against another base branch" in capsys.readouterr().err
    assert said is (now_into != "main")


_NO_REVIEW = object()


@pytest.mark.parametrize("recorded, based_at, said", [("dev", "the-last-review", False),
                                                      (None, "the-last-review", False),
                                                      ("main", "origin/dev", True),
                                                      (_NO_REVIEW, "origin/dev", False)],
                         ids=["same-base", "before-the-column", "another-base", "first-round"])
def test_the_next_push_is_incremental_only_from_a_review_made_against_its_own_base(seeded, tmp_path, monkeypatch,
                                                                                   capsys, recorded, based_at, said):
    """The three rows a deploy can leave behind, read by a round into `dev`: one made against `dev` and one completed
    before the column existed are both its incremental base; one made against `main` is not, and the journal says
    that is why the round reads everything — which a first round, with no review at all, does without a word."""
    if recorded is not _NO_REVIEW:
        _published(seeded, "the-last-review", base_ref=recorded)
    seen: list = []

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=lambda *a, **k: 1,
            run_override=_spy(tmp_path, seen), body=_body(base="dev"))

    assert _flag(seen, "--base") == based_at
    assert ("were made against another base branch" in capsys.readouterr().err) is said


@pytest.mark.parametrize("history, based_at, said", [
    ((("before-the-column", None, True), ("read-against-main", "main", True)), "origin/dev", True),
    ((("read-against-main", "main", True), ("before-the-column", None, True)), "origin/dev", True),
    ((("before-the-column", None, True), ("abandoned-against-main", "main", False)), "origin/dev", True),
    ((("before-the-column", None, True), ("abandoned-against-dev", "dev", False)), "before-the-column", False),
    ((("read-against-dev", "dev", True), ("before-the-column", None, True)), "before-the-column", False),
], ids=["a-newer-review-names-another-branch", "an-older-review-names-another-branch",
        "an-unpublished-review-names-another-branch", "an-unpublished-review-names-this-branch",
        "an-older-review-names-this-branch"])
def test_a_review_with_no_base_is_a_base_only_while_no_review_of_the_pull_request_names_another_branch(
        seeded, tmp_path, monkeypatch, capsys, history, based_at, said):
    """🔴 THE DEPLOY'S ROWS AFTER A RETARGET, read by a round into `dev`, oldest first. A review from before the deploy
    names no branch; once another review of the pull request names `main` — newer, as a review into `main` after the
    deploy is, or older, as one is when a rolled-back wheel wrote the row with no base — the pull request was reviewed
    against `main`, and that review is no base for `dev`. A review naming `dev` leaves it the base it always was, and
    one that published nothing still says which branch it ran against."""
    for minutes_ago, (head, base_ref, published) in zip((120, 60), history):
        _completed(seeded, head=head, published=published)
        if base_ref is not None:
            records.record_base_ref(seeded, _rid(head), base_ref)
        seeded.execute("UPDATE reviews SET created_at = now() - make_interval(mins => %s) WHERE review_id = %s",
                       (minutes_ago, _rid(head)))
    seen: list = []

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=lambda *a, **k: 1,
            run_override=_spy(tmp_path, seen), body=_body(base="dev"))

    assert _flag(seen, "--base") == based_at
    assert ("were made against another base branch" in capsys.readouterr().err) is said


def test_a_MENTION_after_a_retarget_ends_on_the_published_review_and_leaves_its_base_as_it_was(seeded, tmp_path,
                                                                                               monkeypatch, capsys):
    """🔴 THE BASE IS WRITTEN WHEN THE ENGINE HAS RUN, AND NEVER WHEN THE ROW IS HELD. Every delivery on a head shares
    its row, and a mention is the one a member can send after a retarget: GitHub now answers the new base for the pull
    request, and the mention ends on the head's published review without reviewing anything. Written when the row was
    held, the new base's name would land on a review read against `main` — and the next push into the new base would be
    a continuation of it instead of a review of the whole pull request."""
    head = _handler_tests._RESOLVED_HEAD
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=lambda *a, **k: 1,
            body=_body(sha=head, base="main"), delivery_id="d-push")
    capsys.readouterr()

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=lambda *a, **k: 2,
            event="issue_comment", body=_body("issue_comment"), kind=KIND_MENTION, delivery_id="d-mention")

    assert "already carries its published review" in capsys.readouterr().err, \
        "control: the mention reached the head's row and ended on its review"
    assert seeded.execute("SELECT base_ref FROM reviews WHERE review_id = %s", (_rid(head),)).fetchone() == ("main",)
    seen: list = []
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=lambda *a, **k: 3,
            run_override=_spy(tmp_path, seen), body=_body(sha="b" * 40, base=_handler_tests._RESOLVED_BASE),
            delivery_id="d-next-push")
    assert _flag(seen, "--base") == f"origin/{_handler_tests._RESOLVED_BASE}"


def test_a_base_that_cannot_be_written_still_leaves_the_review_priced(seeded, tmp_path, monkeypatch):
    """The base is written after the engine is paid for, so it is written inside the block whose `finally` settles the
    price (`handler._review_in`): a write there that raised before the block opened left a review that ran, cost money
    and carried no price. The error still reaches the caller; the bill is settled as the floor it is."""
    def _cannot(*_a, **_k):
        raise records.ReviewRowMissing("the identity drifted")

    monkeypatch.setattr("diffox.service.records.record_base_ref", _cannot)

    with pytest.raises(records.ReviewRowMissing):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=lambda *a, **k: 1,
                body=_body(sha="abc123", base="main"))

    charged, partial = seeded.execute("SELECT charged_usd, usage->'stages_partial' FROM reviews WHERE review_id = %s",
                                      (_rid("abc123"),)).fetchone()
    assert charged is not None and partial is True, (charged, partial)


def test_the_review_a_round_runs_records_the_base_branch_it_was_made_against(seeded, tmp_path, monkeypatch):
    """The row the next round's base is matched against names the branch this round read — the pull request's own
    base, by the name `prepare` was handed as `origin/<name>`."""
    seen: list = []

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=lambda *a, **k: 1,
            run_override=_spy(tmp_path, seen), body=_body(sha="abc123", base="dev"))

    assert _flag(seen, "--base") == "origin/dev", "control: the round read `dev`"
    assert seeded.execute("SELECT completed, base_ref FROM reviews WHERE review_id = %s",
                          (_rid("abc123"),)).fetchone() == (True, "dev")


def test_a_retarget_does_not_reset_the_ceiling(seeded, tmp_path, monkeypatch):
    """The base's question narrows to the new branch and the count's does not: the ceiling is a ceiling on the bill,
    and the reviews read against the old branch were paid for. A pull request at its ceiling is still at it after a
    retarget."""
    for n in range(records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS):
        _published(seeded, f"read-against-main-{n}", base_ref="main")
    ran: list = []

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=lambda *a, **k: 1,
                  run_override=_spy(tmp_path, ran), body=_body(base="dev"))

    assert got is None and not ran, "a retarget bought the pull request a fresh ceiling"
