"""A finding this repository already answered with a 👎 is not posted on its next pull request.

Measured on this repository's own pull requests on 2026-10-12 (a replay of 239 findings posted on them): 14 carried a
fingerprint an EARLIER pull request had already been shown, all 14 on release pull requests, and 13 of them drew a 👎
again. Held by "the earlier comment drew more 👎 than 👍": 8 held, 8 of them 👎, no 👍 lost. Inside ONE pull request a
re-found fingerprint already posts nothing (`handler._record_inline_ids`); this is that rule carried across pull
requests of one repository, and only where the reader said no.

THE REACTION IS READ FROM GITHUB WHEN THE MATCH IS FOUND, not from the row: the thumbs timer reads a comment at the
first hourly tick after it exists and once more after its pull request closes (`service/thumbs.py`), and a release
pull request opens minutes after the one it carries merged.
"""
from __future__ import annotations

import pytest

from diffox.comment import i18n, summary
from diffox.service import handler, panel, records
from diffox.service.identity import ReviewTarget

pytestmark = pytest.mark.usefixtures("_database_gate")

_FP, _OTHER = "9fbe35916507", "aaaaaaaaaaaa"


def _install(db, iid):
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, 'acme', 'allowed')", (iid,))


def _review(db, iid, rid, *, repo="acme/api", pr):
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, completed) "
               "VALUES (%s, %s, %s, %s, %s, '{}'::jsonb, true)", (rid, iid, repo, pr, f"head-{rid}"))


def _finding(db, rid, fp, *, comment_id=None, up=None, down=None):
    db.execute("INSERT INTO findings (review_id, fingerprint, lens, published, reaction_up, reaction_down, comment_id) "
               "VALUES (%s, %s, 'Logic & Correctness', true, %s, %s, %s)", (rid, fp, up, down, comment_id))


def _diag(fp):
    return {"message": f"a claim\n\n<!-- diffox:f={fp} -->", "severity": "ERROR", "code": {"value": "Logic & Correctness"},
            "location": {"path": "a.py", "range": {"start": {"line": 3}}}}


def _target(iid, *, repo="acme/api", pr=9):
    return ReviewTarget(installation_id=iid, repo=repo, pr=pr, head_sha="new")


def _reader(monkeypatch, answers):
    """GitHub's answer per comment id, and the list of what was asked: `{comment_id: (up, down)}`; an id that is not
    named is unreadable, the reader's own `None`."""
    asked: list = []

    def read(repo, comment_id, *, token, request=None):
        asked.append((repo, comment_id, token))
        return {"up": answers[comment_id][0], "down": answers[comment_id][1]} if comment_id in answers else None

    monkeypatch.setattr(handler, "read_one_finding", read)
    return asked


def _now(db, iid, *, earlier_pr=7, earlier_repo="acme/api", stored=(None, None)):
    """An earlier pull request that was shown `_FP` in comment 4001, and today's review of pull request 9, which found
    `_FP` again beside a finding nobody has seen."""
    _install(db, iid)
    _review(db, iid, f"old-{iid}", repo=earlier_repo, pr=earlier_pr)
    _finding(db, f"old-{iid}", _FP, comment_id=4001, up=stored[0], down=stored[1])
    _review(db, iid, f"new-{iid}", pr=9)
    _finding(db, f"new-{iid}", _FP)
    _finding(db, f"new-{iid}", _OTHER)
    return [_diag(_FP), _diag(_OTHER)]


def _marks(db, iid):
    return dict(db.execute("SELECT fingerprint, held_by FROM findings WHERE review_id = %s", (f"new-{iid}",)).fetchall())


def test_a_finding_the_repository_gave_a_thumb_down_on_an_earlier_pull_request_is_held_marked_and_counted(db, monkeypatch):
    diags = _now(db, 6101)
    asked = _reader(monkeypatch, {4001: (0, 1)})
    shown, report = handler._hold_declined_before(db, _target(6101), "new-6101", diags, {"models": {"finder": "m"}},
                                                  token="ghs_x")
    assert [d["message"] for d in shown] == [_diag(_OTHER)["message"]], "the declined finding was posted again"
    assert report["held_by_reactions"] == {"count": 1, "earlier": ["https://github.com/acme/api/pull/7#discussion_r4001"]}, \
        "the summary cannot point at the comment that was turned down"
    assert report["models"] == {"finder": "m"}, "the report it was handed travels with it"
    assert _marks(db, 6101) == {_FP: records.DECLINED, _OTHER: None}
    assert asked == [("acme/api", 4001, "ghs_x")], "the earlier comment's reactions were not read from GitHub"


@pytest.mark.parametrize("votes", [(1, 0), (1, 1), (0, 0), (2, 1)])
def test_an_earlier_comment_the_reader_did_not_turn_down_holds_nothing(db, monkeypatch, votes):
    """A tie is not a no, and neither is silence: the rule is the reader's majority, `adaptive.evidence`'s."""
    diags = _now(db, 6102)
    _reader(monkeypatch, {4001: votes})
    shown, report = handler._hold_declined_before(db, _target(6102), "new-6102", diags, None, token="t")
    assert shown == diags and "held_by_reactions" not in report
    assert _marks(db, 6102) == {_FP: None, _OTHER: None}


def test_the_same_pull_request_another_repository_and_another_installation_are_not_this_rules(db, monkeypatch):
    """Inside one pull request the standing comment already keeps a re-found fingerprint off (`_record_inline_ids`);
    a fingerprint is a hash of a file and a quote and can meet its twin in a repository that never saw the comment."""
    for iid, kw in ((6103, {"earlier_pr": 9}), (6104, {"earlier_repo": "acme/other"})):
        diags = _now(db, iid, stored=(0, 3), **kw)
        asked = _reader(monkeypatch, {4001: (0, 3)})
        shown, report = handler._hold_declined_before(db, _target(iid), f"new-{iid}", diags, None, token="t")
        assert shown == diags and "held_by_reactions" not in report, kw
        assert asked == [], f"GitHub was asked about a comment the rule does not read: {kw}"
    # another installation's 👎, same repository name: 6101's pattern, read as installation 6105
    _now(db, 6106, stored=(0, 3))
    _install(db, 6105)
    _review(db, 6105, "new-6105", pr=9)
    _finding(db, "new-6105", _FP)
    asked = _reader(monkeypatch, {4001: (0, 3)})
    shown, report = handler._hold_declined_before(db, _target(6105), "new-6105", [_diag(_FP)], None, token="t")
    assert len(shown) == 1 and "held_by_reactions" not in report and asked == []


def test_a_repository_with_no_earlier_comment_asks_github_nothing(db, monkeypatch):
    """What keeps this rule off a benchmark's copies by construction: each is a new repository with one pull request,
    so there is no earlier comment, no request, and the review is published as the engine wrote it."""
    _install(db, 6107)
    _review(db, 6107, "new-6107", pr=1)
    _finding(db, "new-6107", _FP)
    asked = _reader(monkeypatch, {})
    shown, report = handler._hold_declined_before(db, _target(6107, pr=1), "new-6107", [_diag(_FP)], None, token="t")
    assert len(shown) == 1 and report == {} and asked == []


def test_a_comment_github_would_not_show_is_judged_by_what_the_timer_last_read(db, monkeypatch):
    """An unreadable listing is not "nobody reacted" (`thumbs._read` answers `None`, `learn.reaction.thumbs` answers
    two `None`s). The row's own counts are what the timer read last; with none, nothing is known and the finding shows."""
    for iid, stored, answer, held in ((6108, (0, 2), None, True), (6109, (None, None), None, False),
                                      (6110, (0, 2), (None, None), True), (6111, (3, 0), None, False)):
        diags = _now(db, iid, stored=stored)
        _reader(monkeypatch, {} if answer is None else {4001: answer})
        shown, report = handler._hold_declined_before(db, _target(iid), f"new-{iid}", diags, None, token="t")
        assert (len(shown) == 1) is held, (iid, stored, answer)
        assert ("held_by_reactions" in report) is held, (iid, stored, answer)


def test_a_fresh_thumb_up_on_github_outranks_a_stale_thumb_down_on_the_row(db, monkeypatch):
    diags = _now(db, 6112, stored=(0, 1))
    _reader(monkeypatch, {4001: (2, 1)})
    shown, report = handler._hold_declined_before(db, _target(6112), "new-6112", diags, None, token="t")
    assert shown == diags and "held_by_reactions" not in report


def test_a_hold_that_cannot_be_computed_shows_everything(db, monkeypatch):
    """FAILS OPEN, `_hold_quiet_agents`' rule and for its reason: the review was paid for."""
    diags = _now(db, 6113)
    _reader(monkeypatch, {4001: (0, 1)})

    def broken(*a, **k):
        raise RuntimeError("the table is gone")

    monkeypatch.setattr(records, "earlier_comments_by_fingerprint", broken)
    shown, report = handler._hold_declined_before(db, _target(6113), "new-6113", diags, {"a": 1}, token="t")
    assert shown == diags and report == {"a": 1}


def test_one_read_that_raises_is_one_comment_judged_by_its_row_and_not_the_whole_hold_lost(db, monkeypatch):
    """`thumbs._read` absorbs GitHub's refusals, and a
    timeout or a reset connection is neither — it reached the hold's outer `except` and showed EVERYTHING, the
    findings whose rows already said 👎 included. One comment that could not be asked is one comment judged by what
    the timer last read."""
    diags = _now(db, 6115, stored=(0, 2))
    _review(db, 6115, "third-6115", pr=4)
    _finding(db, "third-6115", _OTHER, comment_id=4002)

    def read(repo, comment_id, *, token, request=None):
        if comment_id == 4001:
            raise TimeoutError("the read timed out")
        return {"up": 0, "down": 1}

    monkeypatch.setattr(handler, "read_one_finding", read)
    shown, report = handler._hold_declined_before(db, _target(6115), "new-6115", diags, None, token="t")
    assert shown == [] and report["held_by_reactions"]["count"] == 2, "one failed read cost a hold the row could decide"


def test_github_is_asked_about_a_bounded_number_of_comments_and_the_rest_are_judged_by_their_rows(db, monkeypatch):
    """The reads happen before the comment is posted, one request each. A release that re-finds many fingerprints
    asks about the first `_LIVE_READS` and judges the others by what the timer last read."""
    n = handler._LIVE_READS + 3
    _install(db, 6116)
    _review(db, 6116, "old-6116", pr=7)
    _review(db, 6116, "new-6116", pr=9)
    fps = [f"c{i:011x}" for i in range(n)]
    for i, fp in enumerate(fps):
        _finding(db, "old-6116", fp, comment_id=5000 + i, up=0, down=1)
        _finding(db, "new-6116", fp)
    asked = _reader(monkeypatch, {5000 + i: (0, 1) for i in range(n)})
    shown, report = handler._hold_declined_before(db, _target(6116), "new-6116", [_diag(fp) for fp in fps], None, token="t")
    assert len(asked) == handler._LIVE_READS, len(asked)
    assert shown == [] and report["held_by_reactions"]["count"] == n
    # THE NEWEST COMMENTS ARE THE ONES ASKED ABOUT: a comment's row is stalest while
    # the comment is young — the timer has read it once or not at all — so the bound is spent from the newest down.
    assert sorted(c for _repo, c, _token in asked) == [5000 + i for i in range(3, n)], asked


def test_the_journal_says_how_many_comments_github_answered_for_and_how_many_their_rows_did(db, monkeypatch, capsys):
    """`thumbs._read` answers `None` for a read GitHub refused and says nothing, so a revoked token used to leave no
    trace here at all: every comment judged by a stale row, the findings posted again, and nothing to tell that
    run from one where the readers had simply not turned anything down."""
    diags = _now(db, 6117, stored=(0, 2))
    _review(db, 6117, "third-6117", pr=4)
    _finding(db, "third-6117", _OTHER, comment_id=4002)
    _reader(monkeypatch, {4002: (1, 0)})          # 4001 is unreadable: the reader's own `None`
    handler._hold_declined_before(db, _target(6117), "new-6117", diags, None, token="t")
    said = capsys.readouterr().err
    assert "2 earlier comment(s) for acme/api#9: 1 read from GitHub, 1 judged by its row" in said, said
    # and a review with no earlier comment says nothing: there was nothing to read
    _install(db, 6118)
    _review(db, 6118, "new-6118", pr=1)
    handler._hold_declined_before(db, _target(6118, pr=1), "new-6118", [_diag(_FP)], None, token="t")
    assert "earlier comment" not in capsys.readouterr().err


def test_the_summary_counts_what_the_readers_own_thumbs_held_and_says_so_in_every_language():
    report = {"held_by_reactions": {"count": 2}}
    assert summary.settings_held(report) == 2
    # THE QUIET AGENTS' RECORD ADDS NOTHING since the dial left (2026-11-06): the 👎's count is the whole of it.
    assert summary.settings_held({"held_by_reactions": {"count": 2}, "held_by_settings": {"count": 1, "agents": ["x"]}}) == 2
    for record in (None, "2", {"count": "many"}, {"count": 0}, {}):
        assert summary.settings_held({"held_by_reactions": record}) == 0, record
    for lang in i18n.TABLES:
        body = summary.render(report, n_comments=1, diagnostics=[_diag(_OTHER)], lang=lang)
        assert i18n.t("w.declined", lang, n=2) in body, lang
        assert "👎" in i18n.t("w.declined", lang, n=1), lang
    assert i18n.t("w.declined", "en", n=1) not in summary.render({}, n_comments=1, diagnostics=[_diag(_OTHER)], lang="en")


def _declined_line(body, lang):
    return next(ln for ln in body.splitlines() if i18n.t("w.declined", lang, n=1) in ln)


def test_the_summary_links_the_comment_that_was_turned_down_and_says_how_to_bring_the_finding_back():
    """The main summary says which findings were held back, why, and how to bring one back. A count
    with a reason and no way back is half a sentence. The way back is the reader's own thumb, so the line links the
    comment it sits on."""
    url = "https://github.com/acme/api/pull/7#discussion_r4001"
    for lang in i18n.TABLES:
        body = summary.render({"held_by_reactions": {"count": 1, "earlier": [url]}}, n_comments=1,
                              diagnostics=[_diag(_OTHER)], lang=lang)
        line = _declined_line(body, lang)
        assert f'<a href="{url}">{i18n.t("w.declined_see", lang)}</a>' in line, (lang, line)
        assert i18n.t("w.declined_undo", lang) in line, (lang, line)


def test_the_line_links_a_few_comments_and_not_a_list_of_them():
    urls = [f"https://github.com/acme/api/pull/{n}#discussion_r{n}00" for n in range(1, 7)]
    body = summary.render({"held_by_reactions": {"count": 6, "earlier": urls}}, n_comments=1,
                          diagnostics=[_diag(_OTHER)], lang="en")
    line = next(ln for ln in body.splitlines() if i18n.t("w.declined", "en", n=6) in ln)
    assert line.count("<a href=") == 3 and urls[0] in line and urls[3] not in line, line


@pytest.mark.parametrize("earlier", [None, "https://github.com/a/b/pull/1#discussion_r1", [], [7], ["javascript:alert(1)"],
                                     ["https://evil.example/acme/api/pull/7#discussion_r4001"],
                                     ['https://github.com/a/b/pull/1#discussion_r1"><script>x</script>']])
def test_a_link_nobody_recorded_or_that_is_not_githubs_comment_is_never_drawn(earlier):
    """The record is a dict anything can have written. No address, or one that is not a pull request comment on
    GitHub, draws no link and promises no way back — the count and its reason still stand."""
    record = {"count": 1} if earlier is None else {"count": 1, "earlier": earlier}
    body = summary.render({"held_by_reactions": record}, n_comments=1, diagnostics=[_diag(_OTHER)], lang="en")
    line = _declined_line(body, "en")
    assert "<a " not in line and "script" not in line, line
    assert i18n.t("w.declined_undo", "en") not in line, line


def test_only_the_comments_that_said_no_are_linked(db, monkeypatch):
    """Two earlier pull requests were shown the fingerprint; one reader liked it and one turned it down. The link is
    to the comment whose 👎 is holding the finding, the only one whose thumb brings it back."""
    diags = _now(db, 6114)
    _review(db, 6114, "older-6114", pr=3)
    _finding(db, "older-6114", _FP, comment_id=3001)
    _reader(monkeypatch, {4001: (0, 1), 3001: (1, 0)})
    _shown, report = handler._hold_declined_before(db, _target(6114), "new-6114", diags, None, token="t")
    assert report["held_by_reactions"] == {"count": 1, "earlier": ["https://github.com/acme/api/pull/7#discussion_r4001"]}


def test_the_console_says_why_in_words():
    """The row's mark is the service's, beside `quiet:<agent>` and outside the engine's `HELD_REASONS`. WHAT BRINGS
    THE FINDING BACK is the reader taking the 👎 off the earlier comment: the hold asks GitHub every time
    (`test_a_fresh_thumb_up_on_github_outranks_a_stale_thumb_down_on_the_row`)."""
    assert records.DECLINED not in records.HELD_REASONS, "the engine does not hold by reaction; the service does"
    unknown = panel.held_sentence("something nobody wrote")
    assert panel.held_sentence(records.DECLINED) not in (unknown, panel.held_sentence("quiet:Security"))
    assert "👎" in panel.held_sentence(records.DECLINED)
