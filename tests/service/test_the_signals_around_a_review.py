"""What a reader who never opens the thread sees: 👀 while the review runs, a status row
that names the stage, and a 👍 only when the review had nothing to say.

Read across eleven review products' live comments on 2026-09-04: two of them react 👀
on the pull request and 👍 on a clean finish; another's check row names its stage. Ours
said `reviewing…` for three minutes and reacted to nothing. What this file pins is the
ORDER — eyes with the placeholder, stages between prepare and post, eyes off and a thumb
after the label — and that a thumb never lands over published findings.
"""
from __future__ import annotations

import json

import pytest

from diffox.comment import i18n
from tests.service.test_handler import (  # noqa: F401 - `seeded` is a fixture, found by name
    _PAYLOAD, _PLACEABLE, _USAGE, _installed, _review, seeded,
)

pytestmark = pytest.mark.usefixtures("_database_gate")


def _wire(monkeypatch):
    from diffox.service import handler

    log: list = []
    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
    monkeypatch.setattr(handler, "post_inline_review", lambda *a, **k: 555)
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})

    def react(target, content, *, token):
        log.append(("react", content))
        return 9001

    def unreact(target, rid, *, token):
        log.append(("unreact", rid))
        return True

    def status(target, *, token, description, state="success", target_url=None):
        log.append(("status", state, description))

    def react_comment(target, comment_id, content, *, review_comment, token):
        log.append(("react_comment", comment_id, review_comment, content))
        return 9002

    return log, {"status": status, "react": react, "unreact": unreact,
                 "react_comment": react_comment}


def test_eyes_go_on_with_the_placeholder_and_come_off_after_the_label(seeded, tmp_path,  # noqa: F811 - the fixture, by name
                                                                        monkeypatch):
    log, seams = _wire(monkeypatch)
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, **seams,
            diagnostics=[_PLACEABLE], payload=_PAYLOAD)

    assert ("react", "eyes") in log
    assert ("unreact", 9001) in log, "the 👀 left on the pull request was not taken back"
    # ORDER: the eyes go on with the placeholder — after the first `reviewing…` row and
    # before any STAGE row — and come off after the success row.
    reviewing = i18n.t("d.reviewing", "en")
    stage_rows = [i for i, e in enumerate(log)
                  if e[0] == "status" and e[1] == "pending" and e[2] != reviewing]
    assert stage_rows, log
    assert log.index(("react", "eyes")) < min(stage_rows), log
    assert log.index(("unreact", 9001)) > max(i for i, e in enumerate(log)
                                              if e[0] == "status" and e[1] == "success")
    # AND NO THUMB: a finding was published, and a 👍 over it would read as approval.
    assert ("react", "+1") not in log


def test_a_clean_review_gets_a_thumb_and_a_review_with_findings_does_not(seeded, tmp_path,  # noqa: F811 - the fixture, by name
                                                                         monkeypatch):
    log, seams = _wire(monkeypatch)
    _review(seeded, tmp_path, monkeypatch=monkeypatch,
            usage=dict(_USAGE, funnel={"lenses_run": 9, "raw_candidates": 0,
                                       "after_corridor": 0, "published": 0}),
            **seams, diagnostics=[], payload=_PAYLOAD)
    assert ("react", "+1") in log
    assert log.index(("react", "+1")) > log.index(("unreact", 9001)), "eyes off, then the thumb"


def _held_capture(trace):
    """Two unpublished capture rows with `trace` — the shape `tests/service/test_handler.py` pins for the held line."""
    return [{"fingerprint": f"ffffff00000{i}", "published": False, "finding_id": f"held-{i}", "trace": trace,
             "finding": {"file": "app/pay.py", "line": 12, "severity": "low", "claim": f"minor {i}"}}
            for i in (1, 2)]


#: A complete run that read the diff, raised five candidates, kept two through verification, and posted none.
_HELD_FUNNEL = {"lenses_run": 14, "raw_candidates": 5, "after_corridor": 2, "published": 0}


def test_a_review_the_band_held_findings_on_is_thumbed_clean_since_the_level_left(
        seeded, tmp_path, monkeypatch):  # noqa: F811 - the fixture, by name
    """Until 2026-10-27 a failed `SENSITIVITY` step was the customer's own setting, and a review it emptied got no thumb and no
    `no findings` (2026-10-08: ten pull requests were thumbed beside a comment saying the settings held findings back). The
    level left the product: what the band, its ceiling
    and the highs' guard hold is the product's cut, as `F2_SELECT`'s bar is below, so such a review reads clean — thumb,
    label and heading alike — and nothing on the pull request mentions what was held."""
    log, seams = _wire(monkeypatch)
    held = [{"stage": "SENSITIVITY", "passed": False, "reason": "medium shows at most 5; this low finding ranks past them"}]
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=dict(_USAGE, funnel=_HELD_FUNNEL),
            **seams, diagnostics=[], payload=_PAYLOAD, capture=_held_capture(held))

    assert ("react", "+1") in log, "a review the band alone held is the product's clean answer"
    labels = [e[2] for e in log if e[0] == "status" and e[1] == "success"]
    assert labels and labels[-1] == i18n.t("d.no_findings", "en"), labels


def test_what_the_PRODUCTS_OWN_bar_held_still_reads_clean(seeded, tmp_path, monkeypatch):  # noqa: F811 - the fixture, by name
    """The control, and the line this change does not move: a candidate the selector held at its OWN threshold
    (`confidence`: p at or below 0.16) is held at High as well, so it is how the product normally behaves and
    not something the customer chose and can change. Only what the customer's setting held makes a review not
    clean — otherwise no review could ever earn the thumb, and the label would say less than it knows."""
    log, seams = _wire(monkeypatch)
    below_the_bar = [{"stage": "F2_SELECT", "passed": False, "reason": "p 0.120 <= 0.16"}]
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=dict(_USAGE, funnel=_HELD_FUNNEL),
            **seams, diagnostics=[], payload=_PAYLOAD, capture=_held_capture(below_the_bar))

    assert ("react", "+1") in log, "the product's own bar was counted as the customer's setting"
    labels = [e[2] for e in log if e[0] == "status" and e[1] == "success"]
    assert labels and labels[-1] == i18n.t("d.no_findings", "en"), labels


def test_the_status_row_names_the_stages_between_prepare_and_post(seeded, tmp_path,  # noqa: F811 - the fixture, by name
                                                                  monkeypatch):
    """Not a duration — what is KNOWN: the files the diff prepared, then the stage the engine's own
    artifact says is over. Both `pending`, both before the final `success` row.

    THE SECOND ROW NAMES NO COUNT ANY MORE (2026-10-11). It read "writing the comments · 3 raw → 2 verified",
    the funnel the comment itself gave up three days earlier; the funnel in the artifact still decides
    whether the row is written — the next test — and no longer what it says.

    THE LOOK'S FUNNEL: its yield in `raw_candidates` and `after_corridor` `None`, since manifest "23" (no corridor runs).
    The row reads the yield alone, so it is written on every look review that finished."""
    log, seams = _wire(monkeypatch)
    _review(seeded, tmp_path, monkeypatch=monkeypatch,
            usage=dict(_USAGE, funnel={"lenses_run": 1, "raw_candidates": 3,
                                       "after_corridor": None, "published": 1}),
            **seams, diagnostics=[_PLACEABLE], payload=_PAYLOAD)

    rows = [(e[1], e[2]) for e in log if e[0] == "status"]
    # THE NO-AGENTS WORD: the review runs on no arm, so on `Config()`, which is the look since 2026-11-24 and runs no
    # agents (it was the lens engine's, and said "agents reading", until then).
    prepared = i18n.t("d.stage_prepared_no_agents", "en", n=1, s="")
    verified = i18n.t("d.stage_verified", "en")
    assert ("pending", prepared) in rows, rows
    assert ("pending", verified) in rows, rows
    assert not any(ch.isdigit() for ch in verified), verified
    assert not any("→" in text or "raw" in text for _state, text in rows), rows
    assert rows.index(("pending", prepared)) < rows.index(("pending", verified))
    assert rows[-1][0] == "success", rows
    assert all(state == "pending" for state, _ in rows[:-1]), "every stage row is pending"


def test_a_funnel_the_engine_did_not_write_names_no_stage_rather_than_a_zero(seeded, tmp_path,  # noqa: F811 - the fixture, by name
                                                                             monkeypatch):
    log, seams = _wire(monkeypatch)
    _review(seeded, tmp_path, monkeypatch=monkeypatch,
            usage=dict(_USAGE, funnel={"published": 1}), **seams,
            diagnostics=[_PLACEABLE], payload=_PAYLOAD)
    rows = [e[2] for e in log if e[0] == "status"]
    # BY THE ROW ITSELF. This read `not any("→" in r …)`, which stopped being able to fail the day the row
    # lost its arrow; the test above is the control that the same call with a whole funnel does write it.
    assert i18n.t("d.stage_verified", "en") not in rows, rows
    # The no-agents word, for the test above's reason: no arm is `Config()`, the look.
    assert i18n.t("d.stage_prepared_no_agents", "en", n=1, s="") in rows, "the walk met no stage row at all"


def test_the_file_count_is_read_from_the_prepared_payload_and_None_when_it_cannot_be():
    from diffox.service.handler import _files_in
    assert _files_in(_PAYLOAD) == 1
    two = json.dumps({"diff": json.loads(_PAYLOAD)["diff"]
                      + "diff --git a/b.py b/b.py\n--- a/b.py\n+++ b/b.py\n@@ -1,1 +1,2 @@\n x\n+y\n"})
    assert _files_in(two) == 2
    assert _files_in("not json") is None
    assert _files_in(json.dumps({"diff": ""})) is None


def test_the_eyes_come_off_when_the_head_moves_under_the_review(seeded, tmp_path,  # noqa: F811 - the fixture, by name
                                                                monkeypatch):
    """`review()` re-raises `HeadMovedDuringReview` rather than ending the surface, so
    without this the 👀 stayed on as a false "reviewing" signal."""
    from diffox.service.handler import HeadMovedDuringReview
    log, seams = _wire(monkeypatch)
    with pytest.raises(HeadMovedDuringReview):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, moved_to="newer",
                **seams, diagnostics=[_PLACEABLE], payload=_PAYLOAD)
    assert ("react", "eyes") in log and ("unreact", 9001) in log, log
    assert ("react", "+1") not in log


def _mention_body(event: str) -> bytes:
    if event == "pull_request_review_comment":
        payload = {"installation": {"id": 7}, "repository": {"full_name": "acme/widgets"},
                   "pull_request": {"number": 12, "head": {"sha": "abc123"}, "base": {"ref": "main"}},
                   "comment": {"id": 501, "body": "@diffox-ai bir daha bak", "in_reply_to_id": 400}}
    else:
        payload = {"installation": {"id": 7}, "repository": {"full_name": "acme/widgets"},
                   "issue": {"number": 12, "pull_request": {}},
                   "comment": {"id": 77, "body": "@diffox-ai review"}}
    return json.dumps(payload).encode()


@pytest.mark.parametrize("event, comment_id, in_thread", [
    ("pull_request_review_comment", 501, True), ("issue_comment", 77, False)])
def test_a_mention_is_marked_SEEN_on_its_own_comment_before_anything_else(seeded, tmp_path,  # noqa: F811 - the fixture, by name
                                                                          monkeypatch, event, comment_id, in_thread):
    """The person who typed `@diffoxai` sees 👀 on that very comment within seconds —
    before the placeholder, before any stage row — whichever of the two places they typed
    it. A thread reply is marked through `/pulls/comments/`, a conversation comment
    through `/issues/comments/`."""
    log, seams = _wire(monkeypatch)
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, **seams,
            diagnostics=[_PLACEABLE], payload=_PAYLOAD, event=event, body=_mention_body(event))
    assert ("react_comment", comment_id, in_thread, "eyes") in log, log
    first_status = min(i for i, e in enumerate(log) if e[0] == "status")
    assert log.index(("react_comment", comment_id, in_thread, "eyes")) < first_status, log


def test_an_automatic_review_marks_no_comment(seeded, tmp_path, monkeypatch):  # noqa: F811 - the fixture, by name
    """A push is nobody asking, so there is no comment to mark — and the review still runs
    its whole signal sequence. THE POSITIVE CONTROL IS THE POINT: a `_review` that did
    nothing at all would satisfy "no react_comment" while proving the opposite of the
    name, which is the failure CLAUDE.md's `assert not found` rule was written for.
    """
    log, seams = _wire(monkeypatch)
    posted = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, **seams,
                     diagnostics=[_PLACEABLE], payload=_PAYLOAD)
    assert posted == 4242, "the review never ran, so 'no comment was marked' proves nothing"
    assert [e for e in log if e[0] == "status"], log
    assert ("react", "eyes") in [(e[0], e[1]) for e in log if e[0] == "react"], log
    assert not [e for e in log if e[0] == "react_comment"], log



def test_a_finding_this_repository_TURNED_DOWN_BEFORE_is_held_by_the_worker_and_the_review_is_not_called_clean(
        seeded, admin, tmp_path, monkeypatch):  # noqa: F811 - the fixture, by name
    """The third thing an installation's own signal holds, on the worker's path: the repository was shown this
    fingerprint on pull request 5 and its readers answered 👎, so pull request 12 is not shown it again
    (`handler._hold_declined_before`; the rule itself is `test_a_declined_finding_is_not_posted_again.py`).

    WHAT THIS FILE ADDS IS THE WIRING AND WHAT FOLLOWS FROM IT: the hold is reached with the worker's own token,
    and a review it emptied gets no 👍 and no `no findings` label — `settings_held`'s one value, a third time."""
    from diffox.service import handler

    admin.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
                  "VALUES ('an-earlier-pull-request', 7, 'acme/widgets', 5, 'e5', '{}'::jsonb)")
    admin.execute("INSERT INTO findings (review_id, fingerprint, lens, published, comment_id) "
                  "VALUES ('an-earlier-pull-request', '9fbe35916507', 'Logic & Correctness', true, 4001)")
    asked: list = []

    def read(repo, comment_id, *, token, request=None):
        asked.append((repo, comment_id, token))
        return {"up": 0, "down": 1}

    monkeypatch.setattr(handler, "read_one_finding", read)
    log, seams = _wire(monkeypatch)
    seen: dict = {}

    def _post(target, **k):
        seen["report"], seen["diagnostics"] = k["report"], k.get("diagnostics")
        return 4242

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, **seams, posted=_post,
            diagnostics=[_PLACEABLE], payload=_PAYLOAD)

    # POSITIVE CONTROL: GitHub was asked about the earlier comment, with the installation's token, so what is read
    # below is a review the hold emptied and not one that raised nothing.
    assert asked == [("acme/widgets", 4001, "ghs_for_7")], asked
    assert seen["report"].get("held_by_reactions") == {
        "count": 1, "earlier": ["https://github.com/acme/widgets/pull/5#discussion_r4001"]}, seen
    assert seen["diagnostics"] == [], seen
    assert ("react", "+1") not in log, "a review whose only finding the repository had turned down was thumbed clean"
    labels = [e[2] for e in log if e[0] == "status" and e[1] == "success"]
    assert labels and labels[-1] == i18n.t("d.none_posted", "en"), labels
