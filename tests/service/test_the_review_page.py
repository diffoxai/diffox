"""A finding's text as markup (`kit.prose`): its code spans are drawn as code, and stay text.

The review page this file was named for left with the console the server drew (2026-12-11).
"""
from __future__ import annotations

import pytest

from diffox.service import kit

pytestmark = pytest.mark.usefixtures("_database_gate")


def test_a_findings_code_spans_are_code_and_stay_text():
    """The prototype draws a finding's `code` as `<code>`; the span's own text is escaped like the rest of it."""
    assert kit.prose("`a<b>` and `x` and a lone ` tick") == "<code>a&lt;b&gt;</code> and <code>x</code> and a lone ` tick"
    assert "<code>" not in kit.prose("no code here"), "POSITIVE CONTROL: plain text gains no span"
