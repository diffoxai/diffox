"""A lite finding's claim is its WHOLE message, so it is rendered whole — and a lens finding's claim keeps the schema's cap.

THE DEFECT THIS HOLDS OFF. `summary.CLAIM_LIMIT` is the lens schema's own cap (`llm/schemas.MAX_CLAIM_CHARS`), and every surface
cut a claim there. The lite finder's schema has no such cap and its message is the claim (`lite/findings.to_finding`), so the
cut fell in the middle of a sentence the model finished: read on this repository's own pull requests on 2026-10-23, 44 of the 86
inline findings published since lite became the default were cut at 400 characters and ended in "…". Translation is what pushes
them over — a translated claim may grow to 1.3 times its source (`translate/gate`) — and the cross-file fold appends a sentence.
"""
from __future__ import annotations

import re

import pytest

from diffox.comment import summary as comment_summary
from diffox.comment.inline import finding_comment
from diffox.look.findings import LENS_PREFIX

#: Words only — `md_text` rewrites backticks and angle brackets, and a claim that comes back rewritten would test the escaping.
_LONG = ("Bu kural kapanmış bir bulgunun eski yorumunu sayfada tutuyor ve temizlik o bulgu için tamamlanmamış oluyor. " * 6).strip()

_FOLD = re.compile(r"<details>.*?</details>", re.S)


def _visible(body: str) -> str:
    """What a reader sees without opening a fold. The AI-prompt fold hands an assistant the whole message, uncut, so a claim
    found only in there is a claim the reader was never shown — a search of the whole body would pass with the defect in place."""
    return _FOLD.sub("", body)


def _row(lens: str, claim: str, title: "str | None" = None) -> dict:
    """A row as `summary._finding_rows` makes it, from a diagnostic in the shape `harness/report` emits."""
    diagnostic = {
        "message": f"{claim}\n\n<!-- diffox:f=9fbe35916507 -->",
        "severity": "ERROR",
        "code": {"value": lens},
        "location": {"path": "tools/one_block_cleanup.py", "range": {"start": {"line": 12}}},
    }
    row = comment_summary._finding_rows([diagnostic])[0]
    if title is not None:
        row["title"] = title
    return row


def _summary(row: dict) -> str:
    return "\n".join(comment_summary._findings_section([row], "o/r", "sha"))


def test_the_claim_is_longer_than_the_lens_cap_and_shorter_than_the_lite_cap():
    """POSITIVE CONTROL for every test below: a claim inside the lens cap would pass them all without the fix."""
    assert comment_summary.CLAIM_LIMIT < len(_LONG) < comment_summary.LITE_CLAIM_LIMIT


def test_a_lite_claim_past_the_lens_cap_is_rendered_whole_inline():
    body = _visible(finding_comment(_row(LENS_PREFIX + "correctness", _LONG, title="Kapalı bulgunun eski yorumu kalıyor")))
    assert _LONG in body
    assert "…" not in body


@pytest.mark.parametrize("title", [None, "Kapalı bulgunun eski yorumu kalıyor"])
def test_a_lite_claim_past_the_lens_cap_is_rendered_whole_in_the_summary(title):
    """Both of the summary's shapes: the claim under a title, and the claim on the anchor line."""
    body = _visible(_summary(_row(LENS_PREFIX + "correctness", _LONG, title=title)))
    assert _LONG in body
    assert "…" not in body


def test_a_lens_claim_past_its_cap_is_still_cut_where_the_schema_cuts_it():
    """The lens pipeline's rule is untouched: its schema caps a claim at `CLAIM_LIMIT`, so a longer one is a model ignoring it.
    It is also the POSITIVE CONTROL for `_visible`: the fold does carry the whole claim, so stripping it is what the tests read."""
    row = _row("Logic & Correctness", _LONG)
    inline = finding_comment(row)
    assert _LONG in inline and _LONG not in _visible(inline), "the AI-prompt fold carries the whole claim; the line cuts it"
    for body in (inline, _summary(row)):
        assert _LONG not in _visible(body)
        assert "…" in _visible(body)


def test_a_lite_claim_is_still_bounded():
    """Whole is not unbounded: GitHub refuses a body past 65,536 characters, and the cut stays visible."""
    row = _row(LENS_PREFIX + "security", "x" * 5000)
    for body in (finding_comment(row), _summary(row)):
        assert "…" in _visible(body)
        assert "x" * (comment_summary.LITE_CLAIM_LIMIT + 1) not in _visible(body)


def test_the_lite_cap_is_the_detail_cap():
    """DERIVED, NOT PICKED: a lite claim is a lens finding's claim and its detail in one field, and `DETAIL_LIMIT` is what the
    largest detail field may carry. Measured against it: the stored lite rounds of check 2 (2033 messages, English) top
    out at 605 characters, and 1.3 times that is 787."""
    assert comment_summary.LITE_CLAIM_LIMIT == comment_summary.DETAIL_LIMIT
