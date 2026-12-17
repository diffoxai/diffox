"""İnceleme, the detail of one review (premium panels S2, Task 12; spec §0, §4.4 `konsol-inceleme`, §5.1, §6.1, D1, D2,
D6, D26).

THE PROTOTYPE'S PAGE ON THE CAST: the way back to İncelemeler, the pull request's own title read live (its number when
GitHub gives none), the meta row — Depo, PR, Zaman, Süre, Commit, the review's PRODUCT (never a level, D26), Durum —
"PR'ı GitHub'da aç ↗", the metrics, the findings posted on the pull request (no text, D2) and the review's details.
Since 2026-11-01 the console's page draws what was posted and nothing diffox kept off the pull request; the held ones with
their text and "PR'a yaz", and what was not shown, are `detail(show_held=True)`'s (the operator's). The console's own
page left with the console this server drew (2026-12-11); what is held here is the one test that needs no page.

A HELD FINDING SAYS ONE OF THREE THINGS (D6, `hold_words`): the summary tallies its reasons by those words, so the
held view's tally has at most three rows that add up to what was held, and names no agent; the operator's review page
keeps one row per reason. A refuted finding stays on that view without a button.
"""
from __future__ import annotations

import re

import pytest

from diffox.service import kit

pytestmark = pytest.mark.usefixtures("_database_gate")


def _finding_by_anchor(html: str, seq: int) -> str:
    """The `class="finding"` element whose id is `f-{seq}` (`kit.finding(anchor=…)`), whole."""
    start = html.index(f'<div class="finding" id="f-{int(seq)}">')
    rest = html[start:]
    depth = 0
    for m in re.finditer(r"<(/?)div\b", rest):
        depth += -1 if m.group(1) else 1
        if depth == 0:
            return rest[:m.end() + 1]
    raise AssertionError(f"f-{seq} does not close")


def test_a_findings_code_spans_are_code_and_stay_text():
    """The prototype draws a finding's `code` as `<code>`; the span's own text is escaped like the rest of it. `kit.prose` is
    what the review page draws a finding's scenario and fix through; its only other reader, Bekleyen's rows, left with the
    held findings (2026-11-01), and this test moved here from that file with it."""
    assert kit.prose("`a<b>` and `x` and a lone ` tick") == "<code>a&lt;b&gt;</code> and <code>x</code> and a lone ` tick"
    assert "<code>" not in kit.prose("no code here"), "POSITIVE CONTROL: plain text gains no span"
