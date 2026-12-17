"""An earlier finding whose lines changed keeps its whole text, where it was, and gains one line at its end.

THE DECISION: the shape another review product uses — the comment
keeps its text and "✅ Addressed in commit a5fbb37" is appended — with this module's own words, which never say
"fixed". Until then the comment was folded: one line over its text inside a closed `<details>`. A comment folded then
is left as it is. The fixtures are made-up comments in the exact form the product posts them
(`earlier_finding_comments.json`).
"""
from __future__ import annotations

import json
import pathlib

import pytest

from diffox.comment import fingerprint, i18n, inline
from diffox.comment.summary import BODY_LIMIT
from diffox.service import addressed
from tests.service.test_a_rereview_resolves_what_changed import (  # noqa: F401 - `seeded` is a fixture
    _GitHub, _seed_earlier_review, seeded,
)

pytestmark = pytest.mark.usefixtures("_database_gate")

_COMMENTS = json.loads((pathlib.Path(__file__).parent / "earlier_finding_comments.json").read_text(encoding="utf-8"))
#: The `third_round` notifications.py:35 finding (5991780052): titled, with a prompt fold and its marker last — the one
#: whose lines that pull request's third round changed.
_BODY = next(c["body"] for c in _COMMENTS["third_round"] if c["id"] == 5991780052)
_MARK = fingerprint.last_match(_BODY)
#: The `folded` comment 5108224576 in the form the fold of 2026-10-12..14 left a comment.
_FOLDED = _COMMENTS["folded"]["body"]

_FILES = {("a.py", "old"): ["x", "y", "z"], ("a.py", "new"): ["x", "Y2", "z"],
          ("b.py", "old"): ["k", "l"], ("b.py", "new"): ["k", "l"]}


def _line(key="x.changed_since", sha="new"):
    return "✅ " + i18n.t(key, "en", sha=sha)


def _settle(conn, gh):
    return addressed.settle(conn, installation_id=7, repo="acme/widgets", pr=12, head_sha="new", token="t",
                            lang="en", request=gh)


def test_the_fixtures_are_what_they_claim():
    assert _MARK == "3f8bf98cfabb" and _BODY.rstrip().endswith(f"<!-- diffox:f={_MARK} -->")
    assert addressed.is_folded(_FOLDED) and not addressed.is_folded(_BODY)


def test_the_text_stays_where_it_was_and_one_line_is_appended_at_its_end():
    line = i18n.t("x.changed_since", "tr", sha="fa35a66")
    got = addressed.noted_body(_BODY, line=line)
    assert got.startswith(_BODY), "the whole text, byte for byte, open and first"
    assert got[len(_BODY):] == f"\n\n✅ {line}\n\n{addressed.NOTE_MARKER}", "one line, then the marker, and no more"
    assert "<details>" not in got[len(_BODY):] and "⏪" not in got, "no fold"
    assert got.count("✅") == 1


def test_the_fingerprint_marker_is_still_the_last_one_a_reader_finds():
    got = addressed.noted_body(_BODY, line="These lines changed in `new`.")
    assert fingerprint.last_match(got) == _MARK == "3f8bf98cfabb"
    assert addressed.NOTE_MARKER != addressed.FOLD_MARKER and "diffox:f=" not in addressed.NOTE_MARKER


def test_a_body_at_the_limit_keeps_the_line_and_both_markers():
    huge = "x" * (BODY_LIMIT - len(_MARK) - 30) + f"\n<!-- diffox:f={_MARK} -->"
    assert len(huge) <= BODY_LIMIT, "POSITIVE CONTROL: the body itself fits"
    got = addressed.noted_body(huge, line="These lines changed in `new`.")
    assert len(got) <= BODY_LIMIT
    assert fingerprint.last_match(got) == _MARK and addressed.is_noted(got)
    assert "x" * 100 not in got, "the copy is what was dropped; it is in the comment's edit history"
    assert addressed.noted_body(_BODY, line="l").startswith(_BODY), "POSITIVE CONTROL: a body that fits keeps it"


def test_a_noted_body_is_recognised_whatever_line_endings_it_comes_back_with():
    got = addressed.noted_body(_BODY, line="l")
    assert addressed.is_noted(got), "POSITIVE CONTROL"
    assert addressed.is_noted(got.replace("\n", "\r\n") + "\r\n"), "as a browser's editor would send it back"
    assert not addressed.is_noted(_BODY) and not addressed.is_noted(_BODY.replace("\n", "\r\n"))


def test_a_body_that_only_quotes_the_marker_is_not_taken_for_noted():
    """The reviewed diff contained our marker, so the finding's suggestion fence quotes it."""
    quoting = (f"🔴 **blocking**\n**The marker is compared by substring**\n\n```suggestion\n"
               f'✅ x\n\n{addressed.NOTE_MARKER}\n```\n\n<!-- diffox:f={_MARK} -->')
    assert not addressed.is_noted(quoting)
    assert addressed.is_noted(addressed.noted_body(quoting, line="l")), "POSITIVE CONTROL"


def test_a_changed_finding_is_told_and_no_reply_is_posted(seeded):  # noqa: F811
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501), ("b.py", 1, 503)])
    gh = _GitHub(_FILES)
    gh.comments = {501: _BODY, 503: _BODY}
    counts = _settle(seeded, gh)
    assert (counts["changed"], counts["noted"], counts["unchanged"]) == (1, 1, 1)
    assert gh.comments[501] == _BODY + f"\n\n{_line()}\n\n{addressed.NOTE_MARKER}"
    assert gh.comments[503] == _BODY, "POSITIVE CONTROL: a finding whose lines stand is left exactly as it was"
    assert not any(c[1].endswith("/replies") for c in gh.calls), "no reply"


def test_telling_twice_is_telling_once(seeded):  # noqa: F811
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501)])
    gh = _GitHub(_FILES)
    gh.comments = {501: _BODY}
    _settle(seeded, gh)
    once = gh.comments[501]
    seeded.execute("UPDATE findings SET addressed_notice_at = NULL")      # the row's write was lost
    counts = _settle(seeded, gh)
    assert gh.comments[501] == once and once.count("✅") == 1, "the body says it was told"
    assert counts["noted"] == 0 and counts["already_noticed"] == 1
    assert seeded.execute("SELECT count(*) FROM findings WHERE addressed_notice_at IS NOT NULL"
                          ).fetchone()[0] == 1, "and the row is written again from the body's word"


def test_a_comment_folded_in_the_old_form_is_left_as_it_is(seeded):  # noqa: F811
    """Its row was lost, so only the body can say it was told — in the form nothing writes any more."""
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501)])
    gh = _GitHub(_FILES)
    gh.comments = {501: _FOLDED}
    counts = _settle(seeded, gh)
    assert counts["changed"] == 1, "POSITIVE CONTROL: its lines did change, so a line was owed"
    assert gh.comments[501] == _FOLDED, "the record is not rewritten, and no line is added under the fold"
    assert not any(c[0] == "PATCH" for c in gh.calls)
    assert (counts["noted"], counts["already_noticed"]) == (0, 1), counts
    assert seeded.execute("SELECT count(*) FROM findings WHERE addressed_notice_at IS NOT NULL"
                          ).fetchone()[0] == 1, "and the row is written from the fold's own word"


def test_a_file_that_is_gone_gets_its_own_sentence(seeded):  # noqa: F811
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501)])
    gh = _GitHub({("a.py", "old"): ["x", "y", "z"]})
    gh.comments = {501: _BODY}
    _settle(seeded, gh)
    assert gh.comments[501] == _BODY + f"\n\n{_line('x.gone_since')}\n\n{addressed.NOTE_MARKER}"


def test_a_thread_a_person_resolved_is_not_told(seeded):  # noqa: F811
    """`_GitHub`'s threads say 502's is resolved: its lines changed and it is skipped before any file is read."""
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 502)])
    gh = _GitHub(_FILES)
    gh.comments = {502: _BODY}
    counts = _settle(seeded, gh)
    assert counts["skipped"] == 1 and counts["noted"] == 0 and gh.comments[502] == _BODY
    assert not any("/contents/" in c[1] or c[0] == "PATCH" for c in gh.calls)


def test_a_comment_that_is_gone_is_counted_and_the_rest_are_still_told(seeded, capsys):  # noqa: F811
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501), ("a.py", 3, 503)])
    gh = _GitHub({("a.py", "old"): ["x", "y", "z"], ("a.py", "new"): ["x", "Y2", "Z2"]})
    gh.comments = {503: _BODY}                                             # 501 was deleted by somebody
    counts = _settle(seeded, gh)
    assert (counts["changed"], counts["noted"]) == (2, 1)
    assert addressed.is_noted(gh.comments[503])
    assert "comment 501 was NOT told" in capsys.readouterr().err, "and the journal names the one it could not tell"


def test_a_body_the_engine_really_wrote_keeps_its_marker_last():
    row = {"path": "a.py", "line": 2, "severity": "ERROR", "lens": "Logic & Correctness",
           "claim": "The handle is not escaped", "detail": ["It reaches the page raw."], "id": "9fbe35",
           "top": False}
    with i18n.speaking("en"):
        real = inline.finding_comment(row, marker="0123456789ab", suggestion="    escape(handle)")
    assert "```suggestion" in real and fingerprint.last_match(real) == "0123456789ab", "POSITIVE CONTROL: a real body"
    noted = addressed.noted_body(real, line=i18n.t("x.changed_since", "en", sha="new"))
    assert noted.startswith(real) and addressed.is_noted(noted) and not addressed.is_noted(real)
    assert fingerprint.last_match(noted) == fingerprint.last_match(real) is not None


def test_a_told_finding_found_again_is_counted_as_such(seeded):  # noqa: F811
    judged = addressed.Judged((
        addressed.Earlier(501, "a.py", 2, "error", "0123456789ab", True, None, None, None, "T_open", False,
                          told=True, refound=True),
        addressed.Earlier(503, "b.py", 1, "error", "ba9876543210", True, None, None, None, "T_kept", False,
                          told=False, refound=True),
    ), True)
    counts = addressed.settle(seeded, installation_id=7, repo="acme/widgets", pr=12, head_sha="new", token="t",
                              lang="en", request=_GitHub(_FILES), judged=judged)
    assert (counts["refound"], counts["refound_noted"], counts["already_noticed"]) == (2, 1, 0)


def test_a_notice_that_cannot_be_written_leaves_the_line_and_the_transaction(seeded, monkeypatch, capsys):  # noqa: F811
    """The write of the notice fails as a STATEMENT (a lock it could not get): the line is on the page, the journal
    says the row is missing, and the transaction the review is committed in is still usable."""
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501)])
    gh = _GitHub(_FILES)
    gh.comments = {501: _BODY}

    def fails(conn, *a, **k):
        conn.execute("SELECT 1/0")

    monkeypatch.setattr(addressed.records, "record_addressed_notice", fails)
    counts = _settle(seeded, gh)
    assert counts["noted"] == 1 and addressed.is_noted(gh.comments[501])
    assert "its row could not be written" in capsys.readouterr().err
    assert seeded.execute("SELECT 1").fetchone() == (1,), "the transaction was not left aborted"


# --- what the summary's table names an earlier finding by -----------------------------------------------------

def test_the_text_of_a_posted_comment_is_its_title_or_its_claim():
    by_id = {c["id"]: addressed.finding_text(c["body"]) for c in _COMMENTS["third_round"]}
    assert by_id[5210295109] == "`charged` kota sınır kontrolünü atlıyor", "titled"
    assert by_id[5991780052] == "`save_channels` kapalı kanalları siliyor, bildirim geri geliyor", "titled"
    assert by_id[5921311808].startswith("`refunded` durumundaki kotayı"), "untitled: its claim"


def test_the_text_is_unescaped_once_for_the_table_to_escape_again():
    body = "🟡 **minör** · ➗ Logic Agent\nPOST&#x27;u &amp; `x`\n\nrest"
    assert addressed.finding_text(body) == "POST'u & `x`"


def test_a_body_this_renderer_did_not_write_has_no_text():
    assert addressed.finding_text(_FOLDED) is None, "the old fold opens with its line, not a badge"
    assert addressed.finding_text("") is None and addressed.finding_text(None) is None
    assert addressed.finding_text("plain words\nmore") is None
    assert addressed.finding_text(_BODY) is not None, "POSITIVE CONTROL"
