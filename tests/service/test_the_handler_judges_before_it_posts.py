"""The earlier findings are read before the summary is posted, and acted on after — from one answer."""
from __future__ import annotations

import functools

import pytest

from diffox.comment import fingerprint
from diffox.service import addressed, handler, merged
from diffox.service.records import _ReviewKey, review_id_for_delivery
from tests.service.test_a_rereview_resolves_what_changed import (  # noqa: F401 - `seeded` is a fixture
    _GitHub, _seed_earlier_review, seeded,
)
from tests.service.test_handler import _PAYLOAD, _PLACEABLE, _USAGE, _review

pytestmark = pytest.mark.usefixtures("_database_gate")

_FILES = {("a.py", "old"): ["x", "y", "z"], ("a.py", "abc123"): ["x", "Y2", "z"],
          ("b.py", "old"): ["k", "l"], ("b.py", "abc123"): ["k", "l"]}


def _earlier(**over):
    base = dict(comment_id=501, path="a.py", line=2, severity="error", fingerprint="0123456789ab", published=True,
                up=None, down=None, verdict=merged.UNCHANGED, thread_id="T", resolved=False, told=False,
                refound=False)
    return addressed.Earlier(**{**base, **over})


def test_what_is_still_open_is_what_nobody_settled():
    judged = addressed.Judged((
        _earlier(comment_id=1),
        _earlier(comment_id=2, verdict=merged.CHANGED),
        _earlier(comment_id=3, resolved=True, verdict=None),
        _earlier(comment_id=4, told=True, verdict=None),
        _earlier(comment_id=5, refound=True, verdict=None),
        _earlier(comment_id=6, thread_id=None, verdict=None),
        _earlier(comment_id=7, published=False),
        _earlier(comment_id=8, up=0, down=2),               # turned down: more 👎 than 👍
        _earlier(comment_id=9, up=1, down=1),               # a tie is not a no
    ), True)
    assert [row["comment_id"] for row in handler._still_open(judged, "acme/widgets")] == [1, 9]
    assert handler._still_open(judged, "acme/widgets")[0] == {
        "severity": "error", "path": "a.py", "line": 2, "comment_id": 1, "title": None}


def test_one_finding_that_could_not_be_read_makes_the_row_could_not_tell():
    whole = addressed.Judged((_earlier(comment_id=1), _earlier(comment_id=2, verdict=merged.UNREADABLE)), True)
    assert handler._still_open(whole, "acme/widgets") is None
    settled = addressed.Judged((_earlier(comment_id=1),
                                _earlier(comment_id=2, verdict=merged.UNREADABLE, resolved=True)), True)
    assert [row["comment_id"] for row in handler._still_open(settled, "acme/widgets")] == [1], \
        "POSITIVE CONTROL: an unreadable finding a person already resolved does not count"


def test_an_answer_that_is_not_whole_or_not_there_lists_nothing_as_could_not_tell():
    assert handler._still_open(None, "acme/widgets") is None
    assert handler._still_open(addressed.Judged((_earlier(),), False), "acme/widgets") is None
    assert handler._still_open(addressed.Judged((), True), "acme/widgets") == [], "POSITIVE CONTROL: none is []"


def test_the_judge_runs_before_the_post_and_the_settlement_after_from_the_same_answer(seeded, tmp_path,  # noqa: F811
                                                                                    monkeypatch, capsys):
    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
    order, handed = [], {}
    answer = addressed.Judged((_earlier(),), True)

    asked = {}
    # THE PULL REQUEST'S LOCK IS TAKEN INSIDE `_standing_summary`: the read of file contents must come before it,
    # or another review of the same pull request waits behind this round's GitHub reads. `None` is "no living
    # summary", so the round posts the old way.
    monkeypatch.setattr(handler, "_standing_summary", lambda *a, **k: order.append("standing"))

    def judge(conn, **kw):
        order.append("judge")
        asked.update(kw)
        return answer

    def post(*a, **k):
        order.append("post")
        handed.update(carried=k["carried"])
        return 4242

    def settle(conn, **kw):
        order.append("settle")
        handed.update(judged=kw["judged"])
        return {}

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=post, addressed=settle, judge=judge)
    assert order == ["judge", "standing", "post", "settle"], order
    assert handed["judged"] is answer, "one answer, both halves"
    assert asked["budget_s"] == addressed.EARLIER_BUDGET_S, "the pre-post read is bounded; a paid review is not stalled"
    assert asked["found"] == set(), "that delivery has no diagnostics; the next test hands it one"
    assert "texts" in asked and asked["texts"] is True, \
        "and it reads what each still-open finding's comment opens with, for the table"
    assert "1 earlier finding(s) judged before the post; 1 still open, 0 with changed lines" in capsys.readouterr().err
    assert handed["carried"] == [{"severity": "error", "path": "a.py", "line": 2, "comment_id": 501, "title": None}]


def test_a_judge_that_fails_costs_the_row_and_never_the_review(seeded, tmp_path, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
    handed = {}

    def boom(conn, **kw):
        raise TimeoutError("the read operation timed out")

    def settle(conn, **kw):
        handed.update(judged=kw["judged"])
        return {}

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  posted=lambda *a, **k: handed.update(carried=k["carried"]) or 4242,
                  addressed=settle, judge=boom)
    assert got == 4242 and handed["carried"] is None, "posted, with no row: could not tell is not none"
    assert handed["judged"] is None, "and the settlement judges for itself, after the post"
    assert "UNJUDGED" in capsys.readouterr().err


def test_the_real_judge_over_a_real_record_hands_the_unchanged_finding_to_the_summary(seeded, tmp_path,  # noqa: F811
                                                                                     monkeypatch):
    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501), ("b.py", 1, 503)])
    gh = _GitHub(_FILES)
    handed = {}
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            posted=lambda *a, **k: handed.update(carried=k["carried"]) or 4242,
            addressed=lambda conn, **kw: {}, judge=functools.partial(addressed.judge, request=gh))
    assert handed["carried"] == [{"severity": "error", "path": "b.py", "line": 1, "comment_id": 503, "title": None}], \
        "the finding whose lines stand, its comment unread here (the fake serves none); the changed one is the line's"


def test_this_rounds_own_fingerprints_are_handed_to_the_judge(seeded, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
    asked = {}

    def judge(conn, **kw):
        asked.update(kw)
        return addressed.Judged((), True)

    marker = fingerprint.last_match(_PLACEABLE["message"])
    assert marker, "POSITIVE CONTROL: the fixture carries a fingerprint"
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, diagnostics=[_PLACEABLE], payload=_PAYLOAD,
            posted=lambda *a, **k: 4242, addressed=lambda conn, **kw: {}, judge=judge)
    assert asked["found"] == {marker}


def test_a_judge_whose_query_fails_leaves_the_reviews_transaction_usable(seeded, tmp_path, monkeypatch,  # noqa: F811
                                                                         capsys):
    """A failed STATEMENT, not a Python error: without the savepoint the claim's transaction is aborted and every
    write after the post — the published mark, the commit — fails with it."""
    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)

    def judge(conn, **kw):
        conn.execute("SELECT 1/0")

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=lambda *a, **k: 4242,
                  addressed=lambda conn, **kw: {}, judge=judge)
    assert got == 4242 and "UNJUDGED" in capsys.readouterr().err
    filed_under = review_id_for_delivery(
        _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc123"))
    assert seeded.execute("SELECT funnel->>'posted' FROM reviews WHERE review_id = %s",
                          (filed_under,)).fetchone() == ("true",), \
        "the published mark was written AFTER the failed statement, in the same transaction"


def test_what_is_still_open_is_decided_without_asking_github(monkeypatch):
    asked = []
    monkeypatch.setattr(handler, "read_one_finding", lambda repo, comment_id, **k: asked.append(comment_id))
    judged = addressed.Judged((_earlier(comment_id=1, up=0, down=2), _earlier(comment_id=2)), True)
    assert [row["comment_id"] for row in handler._still_open(judged, "acme/widgets")] == [2]
    assert asked == [], "the row's counts decide; no reaction is read on the way to a post"
    handler._turned_down("acme/widgets", (1, 0, 2, 0), token="t", ask=True)
    assert asked == [1], "POSITIVE CONTROL: asked to, it does read"


def test_an_answer_the_budget_cut_short_is_not_handed_to_the_settlement(seeded, tmp_path, monkeypatch,  # noqa: F811
                                                                        capsys):
    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
    handed = {}
    partial = addressed.Judged((_earlier(verdict=None),), False)
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            posted=lambda *a, **k: handed.update(carried=k["carried"]) or 4242,
            addressed=lambda conn, **kw: handed.update(judged=kw["judged"]) or {},
            judge=lambda conn, **kw: partial)
    assert handed["carried"] is None, "no row: it could not be told whole"
    assert handed["judged"] is None, "and the settlement reads for itself, with no bound"
    assert "could not be told whole" in capsys.readouterr().err


def test_a_head_that_moved_after_the_post_is_not_settled_against(seeded, tmp_path, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
    asked, ran = [], []

    def moved(target, **k):
        asked.append(len(asked))
        return "f" * 40

    def posted(*a, **k):
        # `_review` re-patches `handler.moved` on every call (its `moved_to` is a constant), so the fake that
        # counts and answers "moved" is installed from inside the post: the ask before it got `_review`'s None,
        # the ask after it gets this one.
        monkeypatch.setattr(handler, "moved", moved)
        return 4242

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=posted,
                  addressed=lambda conn, **kw: ran.append("settle") or {},
                  judge=lambda conn, **kw: addressed.Judged((), True))
    assert got == 4242, "the review is posted either way"
    assert asked == [0] and ran == [], "asked again after the post, and the settlement did not run"
    assert "the head moved after the post; earlier findings" in capsys.readouterr().err


def test_a_head_that_cannot_be_asked_about_after_the_post_is_not_settled_against(seeded, tmp_path,  # noqa: F811
                                                                                 monkeypatch, capsys):
    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
    ran = []

    def moved(target, **k):
        raise TimeoutError("github did not answer")

    def posted(*a, **k):
        monkeypatch.setattr(handler, "moved", moved)       # after `_review`'s own patch, as above
        return 4242

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=posted,
                  addressed=lambda conn, **kw: ran.append("settle") or {},
                  judge=lambda conn, **kw: addressed.Judged((), True))
    err = capsys.readouterr().err
    assert got == 4242 and ran == []
    assert "could not ask whether the head moved" in err
    assert "the head moved after the post; earlier findings" not in err, "one sentence per cause"


def test_a_still_open_row_that_cannot_be_built_costs_the_row_and_never_the_review(seeded, tmp_path,  # noqa: F811
                                                                                  monkeypatch, capsys):
    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
    handed = {}

    def boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(handler, "_still_open", boom)
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  posted=lambda *a, **k: handed.update(carried=k["carried"]) or 4242,
                  addressed=lambda conn, **kw: {}, judge=lambda conn, **kw: addressed.Judged((_earlier(),), True))
    assert got == 4242 and handed["carried"] is None
    assert "could not be built" in capsys.readouterr().err


def test_a_still_open_finding_carries_what_its_comment_opens_with():
    judged = addressed.Judged((_earlier(comment_id=1, text="Kısmi form eski sessiz kaydı temizleyemiyor"),
                               _earlier(comment_id=2)), True)
    assert [row["title"] for row in handler._still_open(judged, "acme/widgets")] == [
        "Kısmi form eski sessiz kaydı temizleyemiyor", None], "a text nobody could read stays `None`, never invented"


def test_the_findings_whose_lines_changed_are_counted_from_the_set_the_settlement_tells():
    judged = addressed.Judged((
        _earlier(comment_id=1, verdict=merged.CHANGED),
        _earlier(comment_id=2, verdict=merged.FILE_GONE),
        _earlier(comment_id=3, verdict=merged.CHANGED, told=True),
        _earlier(comment_id=4, verdict=merged.CHANGED, resolved=True),
        _earlier(comment_id=5, verdict=merged.CHANGED, thread_id=None),
        _earlier(comment_id=6, verdict=merged.UNCHANGED),
        _earlier(comment_id=7, verdict=merged.UNREADABLE),
    ), True)
    assert handler._changed_under(judged) == 2
    assert [f.comment_id for f in judged.findings if f.owed_line] == [1, 2], "the settlement's own selection"
    assert handler._changed_under(addressed.Judged(judged.findings, False)) is None, "not whole: not counted"
    assert handler._changed_under(None) is None


def test_the_count_reaches_the_summary_and_the_same_answer_reaches_the_settlement(seeded, tmp_path,  # noqa: F811
                                                                                  monkeypatch):
    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
    answer = addressed.Judged((_earlier(comment_id=1, verdict=merged.CHANGED), _earlier(comment_id=2)), True)
    handed = {}
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            posted=lambda *a, **k: handed.update(changed_under=k["changed_under"], carried=k["carried"]) or 4242,
            addressed=lambda conn, **kw: handed.update(judged=kw["judged"]) or {}, judge=lambda conn, **kw: answer)
    assert handed["changed_under"] == 1 and [row["comment_id"] for row in handed["carried"]] == [2]
    assert handed["judged"] is answer, "the one the count was taken from is the one the line is appended from"
