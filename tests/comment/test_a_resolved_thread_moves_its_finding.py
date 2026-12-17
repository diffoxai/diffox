"""A thread somebody resolves between two rounds moves its finding to the closed fold, and back when it is opened again
(`page.regroup`, 2026-12-16).

THE PAGE IS REWRITTEN BY ROUNDS, and a resolve is not a round: a reader who closed a finding they judged out of scope saw
"1 open finding" until the next push. `regroup` redraws what the open set decides from the rows the page carries on its
first line (`page._ROWS`), and the record keeps no prose for it to read instead.

THE ONE CLAIM, held as equality: a page drawn with some findings open and some closed, then regrouped, is the page the
round would have drawn with the moved rows on the other side. Where the head's other lines are about the round (its last
line, its cost) the comparison is of what `regroup` owns — the headline, the fox, the open list, the closed fold.
"""
from __future__ import annotations

import base64
import json
import re

from diffox.comment import i18n, images, page

ROOT = "https://diffox.example"
REPO, PR = "acme/api", 41
SHA = "6" * 40

#: Three earlier findings, each in its own thread: a blocking one, a minor one, and one somebody had already closed.
_A = {"path": "src/a.py", "line": 3, "severity": "ERROR", "comment_id": 101, "title": "Symlinks escape the root"}
_B = {"path": "src/b.py", "line": 9, "severity": "WARNING", "comment_id": 102, "title": "Retries never stop"}
_C = {"path": "src/c.py", "line": 27, "severity": "WARNING", "comment_id": 103, "title": "The cache is never cleared"}


def _diag(*, path: str, line: int, severity: str, claim: str, fingerprint: str,
          lens: str = "Logic & Correctness") -> dict:
    """A finding as `harness/report` emits it: the claim and the detail joined by a blank line, the marker last."""
    return {"message": f"{claim}\n\nA scenario.\n\n<!-- diffox:f={fingerprint} -->", "severity": severity,
            "code": {"value": lens}, "location": {"path": path, "range": {"start": {"line": line}}}}


def _render(**kw) -> str:
    args = dict(report={"cost_usd": 0.30, "seconds": 95}, n_comments=0, diagnostics=[], repo=REPO, sha=SHA, pr=PR,
                details_url=f"{ROOT}/console/r/1", mention="@diffoxai", inline_placed=set(), first_round=False,
                root=ROOT, lang="tr", carried=[], closed=[])
    args.update(kw)
    report, n = args.pop("report"), args.pop("n_comments")
    return page.render(report, n, **args)


def _stamp(body: str) -> dict:
    found = page._ROWS.search(body)
    assert found is not None, "positive control: the page carries its rows"
    return json.loads(base64.b64decode(found.group(1)))


def _without_stamp(body: str) -> str:
    return page._ROWS.sub("", body)


def test_a_resolved_earlier_finding_leaves_the_open_list_for_the_closed_fold():
    before = _render(carried=[_A, _B], closed=[_C])
    after = page.regroup(before, resolved={101: True, 102: False, 103: True}, ids={})

    expected = _render(carried=[_B], closed=[_C, _A])
    assert after is not None
    assert "### 1 açık bulgu" in after and "### 2 açık bulgu" in before, "positive control: the headline counts"
    assert _without_stamp(after) == _without_stamp(expected), "the round's own page with the row on the other side"
    assert _stamp(after) == _stamp(expected), "and the rows it carries, for the next redraw"


def test_a_reopened_thread_brings_its_finding_back_after_the_open_ones_of_its_severity():
    before = _render(carried=[_A, _B], closed=[_C])
    after = page.regroup(before, resolved={103: False}, ids={})

    expected = _render(carried=[_A, _B, _C], closed=[])
    assert after is not None and "<details>" in before and page.CLOSED_MARK in before, "positive control: a fold"
    assert _without_stamp(after) == _without_stamp(expected)
    assert page.CLOSED_MARK not in after and "<details>" not in after, "no fold for none"


def test_closing_the_last_open_finding_says_none_is_open_with_the_fox_at_rest():
    before = _render(carried=[_A])
    after = page.regroup(before, resolved={101: True}, ids={})

    assert after is not None
    assert images.fox(ROOT, "found") in before and images.fox(ROOT, "done") in after
    assert images.fox(ROOT, "found") not in after
    assert "### Açık bulgu yok" in after, "never the first round's clean verdict: something was found"
    assert page.FINDINGS_MARK not in after, "no heading over an empty list"
    assert "<summary><sub>1 bulgu kapatıldı</sub></summary>" in after
    assert f"https://github.com/{REPO}/pull/{PR}#discussion_r101" in after, "linked to the thread that holds it"
    # AND BACK: the open list returns where the round draws it, under the head.
    again = page.regroup(after, resolved={101: False}, ids={})
    assert again is not None and _without_stamp(again) == _without_stamp(before)


def test_a_rounds_own_finding_is_joined_to_its_thread_through_the_record():
    findings = [_diag(path="src/tree.py", line=36, severity="WARNING", claim="Short ids are refused",
                      fingerprint="a" * 12),
                _diag(path="src/pipeline.py", line=159, severity="ERROR", claim="The loop is unchecked",
                      fingerprint="b" * 12)]
    before = _render(diagnostics=findings, n_comments=2, inline_placed={0, 1}, first_round=True)
    assert "### 2 açık bulgu" in before and "discussion_r" not in before, (
        "positive control: a first round's rows link to their lines, the threads do not exist yet")

    assert page.regroup(before, resolved={555: True}, ids={}) is None, "a row with no thread joined is left alone"
    after = page.regroup(before, resolved={555: True}, ids={"bbbbbb": 555})

    assert after is not None and "### 1 açık bulgu" in after
    fold = after[after.index(page.CLOSED_MARK):]
    assert "The loop is unchecked" in fold and f"#discussion_r555" in fold
    assert "Short ids are refused" in after[after.index(page.FINDINGS_MARK):after.index(page.CLOSED_MARK)]
    (moved,) = _stamp(after)["closed"]
    assert moved["comment_id"] == 555 and moved["key"] == "bbbbbb"


def test_two_findings_sharing_an_id_stay_where_their_round_drew_them_when_one_thread_is_resolved():
    """Two findings on one line in one category share the bare id, so the record's join names one comment for both
    when only one of them was posted. The page carries each twin's own key, which no bare id names."""
    findings = [_diag(path="src/tree.py", line=36, severity="WARNING", claim="Short ids are refused",
                      fingerprint="a" * 12),
                _diag(path="src/tree.py", line=36, severity="WARNING", claim="Long ids are truncated",
                      fingerprint="a" * 12),
                _diag(path="src/pipeline.py", line=159, severity="ERROR", claim="The loop is unchecked",
                      fingerprint="c" * 12)]
    before = _render(diagnostics=findings, n_comments=3, inline_placed={0, 1, 2}, first_round=True)
    keys = {row["title"]: row["key"] for row in _stamp(before)["open"]}
    assert keys["The loop is unchecked"] == "cccccc", "positive control: a lone finding is keyed by its id"
    assert keys["Short ids are refused"].startswith("aaaaaa") and keys["Long ids are truncated"].startswith("aaaaaa")
    assert "aaaaaa" not in keys.values() and len(set(keys.values())) == 3, "a twin's key is its own, never the id"

    assert page.regroup(before, resolved={555: True}, ids={"aaaaaa": 555}) is None, "neither twin moves"
    after = page.regroup(before, resolved={555: True, 556: True}, ids={"aaaaaa": 555, "cccccc": 556})
    assert after is not None and "### 2 açık bulgu" in after, "positive control: the lone finding's thread moves it"
    fold = after[after.index(page.CLOSED_MARK):]
    assert "The loop is unchecked" in fold
    assert "Short ids are refused" not in fold and "Long ids are truncated" not in fold


def test_a_finding_found_again_that_somebody_closed_by_hand_is_folded_under_its_thread_and_reopens_with_it():
    """A round that finds again what a reader resolved draws it in the closed fold under that thread
    (`closed_again`, `handler._closed_again`), not as open. Opening the thread brings it back, as any closed row."""
    findings = [_diag(path="src/tree.py", line=36, severity="WARNING", claim="Short ids are refused",
                      fingerprint="a" * 12),
                _diag(path="src/pipeline.py", line=159, severity="ERROR", claim="The loop is unchecked",
                      fingerprint="b" * 12)]
    # THE SECOND ON NO LINE (`inline_placed` leaves it out), so the page would list it in its own section as well.
    plain = _render(diagnostics=findings, n_comments=1, inline_placed={0}, first_round=False)
    folded = _render(diagnostics=findings, n_comments=1, inline_placed={0}, first_round=False, closed_again={1: 777})

    assert "### 2 açık bulgu" in plain and page.CLOSED_MARK not in plain, "positive control: both open, no fold"
    assert plain.count("The loop is unchecked") >= 2, "positive control: listed open and in the no-line section"
    assert "### 1 açık bulgu" in folded
    head_to_fold = folded[:folded.index(page.CLOSED_MARK)]
    assert "The loop is unchecked" not in head_to_fold, "counted, listed and handed to the assistant nowhere"
    assert "Short ids are refused" in head_to_fold
    fold = folded[folded.index(page.CLOSED_MARK):]
    assert "The loop is unchecked" in fold and "#discussion_r777" in fold
    stamp = _stamp(folded)
    assert [row["title"] for row in stamp["open"]] == ["Short ids are refused"]
    assert [(row["title"], row["comment_id"]) for row in stamp["closed"]] == [("The loop is unchecked", 777)]

    reopened = page.regroup(folded, resolved={777: False}, ids={})
    assert reopened is not None and "### 2 açık bulgu" in reopened and page.CLOSED_MARK not in reopened


def test_a_round_whose_only_finding_somebody_had_closed_says_none_is_open_and_nothing_about_severities():
    """The round found again only what a reader had resolved: nothing is open, and the head says nothing else. A count
    of the round's findings left at one over no rows read as "the severities never arrived" (`verdict_head`)."""
    findings = [_diag(path="src/pipeline.py", line=159, severity="ERROR", claim="The loop is unchecked",
                      fingerprint="b" * 12)]
    with i18n.speaking("tr"):
        missing = i18n.t("s.no_severities_why")
    plain = _render(diagnostics=findings, n_comments=1, inline_placed={0}, first_round=False)
    folded = _render(diagnostics=findings, n_comments=1, inline_placed={0}, first_round=False, closed_again={0: 777})

    assert "### 1 açık bulgu" in plain and missing not in plain, "positive control: one open, severities known"
    assert "### Açık bulgu yok" in folded and "#discussion_r777" in folded[folded.index(page.CLOSED_MARK):]
    assert missing not in folded


def test_nothing_moves_and_nothing_is_written_when_no_thread_changed_side():
    before = _render(carried=[_A, _B], closed=[_C])

    assert page.regroup(before, resolved={}, ids={}) is None
    assert page.regroup(before, resolved={101: False, 102: False, 103: True, 999: True}, ids={}) is None


def test_a_page_a_round_stands_over_is_left_to_that_round():
    before = _render(carried=[_A])
    searching = page.searching_over(before, old=SHA, lang="tr", root=ROOT)
    assert searching is not None and page.is_searching(searching), "positive control: a round is drawing"

    assert page.regroup(searching, resolved={101: True}, ids={}) is None
    paused = page.paused_over(before, banner="⏸️ **Duraklatıldı** sınır", lang="tr", root=ROOT)
    assert paused is not None and page.regroup(paused, resolved={101: True}, ids={}) is None


def test_a_page_with_no_stamp_or_one_nobody_wrote_is_not_redrawn():
    before = _render(carried=[_A])
    assert page.regroup(before, resolved={101: True}, ids={}) is not None, "positive control: this page is redrawn"

    assert page.regroup(_without_stamp(before), resolved={101: True}, ids={}) is None, "a page from before the stamp"
    data = _stamp(before)
    for tampered in ({**data, "pr": "41"}, {**data, "open": [{**data["open"][0], "line": True}]},
                     {**data, "open": [{**data["open"][0], "extra": 1}]}, {**data, "fixed": -1}):
        raw = base64.b64encode(json.dumps(tampered).encode()).decode()
        body = page._ROWS.sub(f"<!-- diffox:rows:{raw} -->", before)
        assert page.regroup(body, resolved={101: True}, ids={}) is None, tampered
    assert page.regroup(page._ROWS.sub("<!-- diffox:rows:not-base64! -->", before), resolved={101: True},
                        ids={}) is None


def test_a_page_cut_short_is_not_redrawn():
    before = _render(carried=[_A])
    cut = before.rsplit("\n", 1)[0] + "\n…"

    assert page.regroup(cut, resolved={101: True}, ids={}) is None


def test_the_stamp_carries_no_more_of_a_title_than_twice_what_a_row_draws():
    long = {**_A, "title": "x" * (5 * page.TITLE_LIMIT)}
    (row,) = _stamp(_render(carried=[long]))["open"]

    assert len(row["title"]) == page.STAMP_TITLE > page.TITLE_LIMIT
    assert re.fullmatch(r"x+", row["title"])


def _head(body: str) -> str:
    return body[body.index(page.HEAD_OPEN):body.index(page.HEAD_CLOSE)]


_ADVICE = "Merge etmeden önce okumaya değer."


def test_the_blocking_advice_leaves_with_the_last_blocking_finding_and_returns_with_it_under_a_last_round_line():
    before = _render(carried=[_B], closed=[_A])
    assert _ADVICE not in before and "Son tur" in _head(before), "positive control: a later round, nothing blocking open"

    after = page.regroup(before, resolved={101: False}, ids={})

    assert after is not None and _ADVICE in _head(after)
    assert _without_stamp(after) == _without_stamp(_render(carried=[_B, _A], closed=[]))


def test_the_blocking_advice_returns_under_the_headline_where_the_head_has_no_last_round_line():
    blocking = [_diag(path="src/pipeline.py", line=159, severity="ERROR", claim="The loop is unchecked",
                      fingerprint="b" * 12)]
    before = _render(diagnostics=blocking, n_comments=1, inline_placed={0}, first_round=True)
    head = _head(before).split("\n")
    assert "Son tur" not in _head(before) and head[head.index(_ADVICE) - 2].startswith("### "), (
        "positive control: a first round's head, the advice straight under its headline")

    closed = page.regroup(before, resolved={555: True}, ids={"bbbbbb": 555})
    assert closed is not None and _ADVICE not in closed
    again = page.regroup(closed, resolved={555: False}, ids={})

    assert again is not None and _head(again) == _head(before)
