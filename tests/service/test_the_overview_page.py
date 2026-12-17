"""The page kit's tooltip and row-link scripts: what a reader's or a customer's own text can do to them. A tooltip is
written as text and never as markup, and the row's link script leaves a tip and a link to their own click. (Genel bakış's
greeting was held here too until it left with the console this server drew, 2026-12-11.)
"""
from __future__ import annotations

import re

from diffox.service import kit


def test_the_row_link_script_leaves_a_tip_and_a_link_to_their_own_click():
    """The row's exact charge is a `data-tip` inside a `tr[data-href]` (`console_reviews.review_row`): a tap on it must
    show the tip, so the row's link script leaves an element with a tip to its own click, as it leaves a control. WHAT IS
    READ IS THE SCRIPT'S SKIP LIST (`kit.ROW_LINKS`' `closest(...)`), not a tap: the browser run is the pack's."""
    skipped = re.search(r"closest\('([^']*)'\)\)return;", kit.ROW_LINKS).group(1).split(",")
    assert "[data-tip]" in skipped and "a" in skipped, skipped


def test_a_tip_is_written_as_text_never_as_markup():
    """A `data-tip` carries words the page escaped once — a pull request's title, a charge, a sentence — and the browser
    unescapes an attribute when it reads it. Written into the tooltip as markup, a title holding `<img onerror>` would
    run on hover; written as text it is read. So the script writes the tooltip and the (i)'s live region as text, and
    has no way to write markup at all."""
    for way in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert way not in kit.TIP_SCRIPT, way
    assert "tip.textContent=t" in kit.TIP_SCRIPT, "positive control: the tip is written, as text"
    assert "live.textContent=el.getAttribute('data-tip')" in kit.TIP_SCRIPT, "and the live region, as text"
