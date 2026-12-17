"""One review's page for a customer, as the panel study draws it (panels-2026-10-08): the pull request's own
title read live over one line of when/how long/what it charged, the way back beside how the review ended, every
finding in a card or a row that names its agent, and the review's counts in one summary card.

DECISION 3: the heading is the pull request's title as GitHub states it
NOW, read with the signed-in person's own token and stored nowhere; when GitHub does not answer,
the heading is `{repo} #{pr}` as it was. So the tests below prove the title reaches `<h1>`, that
the PERSON's token asked for it (never the App's), and that a refusal or a failure leaves the
number — under an eyebrow that does not say it a second time.

THE FIXTURE WRITES WHAT PRODUCTION WRITES. `findings.lens` holds a lens KEY on older rows and a
TITLE on rows `records.finding_row` wrote since titles existed; `findings.severity` holds the
ENGINE's word (`high`, `medium`, `low`, `critical` — `tests/service/capture_rows.json`), which
the page speaks as the comment surface does: `blocking` or `minor`. The review is priced through
the real book (`tests/service/priced.py`), so the charge on the page is read back from the row
and never typed here.

THE PAGE IS READ THROUGH `tests/service/review_page.py`, whose readers raise when the card or the row they
slice is not there — so an `assert ... not in` below is about a slice that was found.
"""
from __future__ import annotations


import pytest

from diffox.comment.badges import agent_of
from tests.stored_roster import LENSES
from tests.service import preview_seed

pytestmark = pytest.mark.usefixtures("_database_gate")


# ---- the page's own readers (premium panels S2, Task 12: İnceleme, `console_reviews.detail`) --------------------------


# ---- the heading (Decision 3) -------------------------------------------------------------


# ---- what the review cost ---------------------------------------------------------------


# ---- the agents -------------------------------------------------------

def test_the_preview_seed_writes_lens_values_the_engine_writes():
    """The preview frames are drawn from `preview_seed`, and a lens nobody's roster claims
    prints as itself — which is how `k5_security` stood on the review page's frame. Every value
    there is a key or a title from `FINDER_LENSES`, and names an agent."""
    known = {lens.key for lens in LENSES} | {lens.title for lens in LENSES}
    lenses = [row[4] for row in preview_seed._FINDINGS]
    assert lenses, "the seed carries findings"
    for lens in lenses:
        assert lens in known, lens
        assert agent_of(lens)[0] != lens, lens


# ---- the cards and the rows ---------------------------------------------------------------------------
