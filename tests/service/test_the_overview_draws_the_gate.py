"""THE HELPERS OF THE OVERVIEW'S TESTS, and what the overview no longer draws. Until repo diary P3 this file held the
approved Genel bakış's three metrics — İncelemeler, Merge öncesi değişen, Harcama — the product section and the newest
reviews; the page is the repository's diary now (`test_the_repo_overview.py`), and the three metrics are where they went:
İncelemeler and Harcama are Kullanım's, Merge öncesi değişen is Sağlık's D7 card
(`test_changed_before_merge_counts_what_was_shown.py`), the product choice is Ayarlar's, the reviews are İncelemeler's.
`IID`, `_client`, `_seed`, `_page` and `_metric` stay here because other files import them; each test left says that the
overview draws none of it, beside a control that the page it went to does.

NEVER WHAT A REVIEW COST. The change lines of the old figures live on Kullanım ("önceki N günde", spec §6.1); the balance
is the chip's and Ödeme's.

EVERY EXPECTED FIGURE IS READ FROM THE FUNCTION THE PAGE READS (`metrics.totals`,
`records.review_counts_by_status`, `metrics.runway`), called here
over the same seed and window — not hand-computed from the seed, which would agree with the
page's arithmetic only as long as both were wrong the same way. Every change line is built with
`ui.change` the same way, never typed.
"""
from __future__ import annotations

import datetime as dt

import pytest

from diffox.service import records
from diffox.service import panel as panel_mod

pytestmark = pytest.mark.usefixtures("_database_gate")
_NOW = dt.datetime(2026, 9, 14, 12, 0, tzinfo=dt.timezone.utc)
IID = 4881


# --- the three metrics (premium panels S2, Task 9) --------------------------------------------------


# THE BALANCE LEFT THE OVERVIEW WITH THE APPROVED PAGE (premium panels S2, Task 9; spec §4.4, design-spec §6.4): it is the
# sidebar's balance row and Ödeme's card, so its figure's tests left with it; what the overview still says about money — the
# one notice, with "Bakiye yükle" where the checkout opens — is held by the cannot-spend test below.


# --- no cost figure ------------------------------------------------------------------------------


# --- repositories and pace -----------------------------------------------------------------------
# THE CHART IS GONE (Derli Toplu, task 12): the Repositories card and the Pace card left with it,
# and the four tests that drew them here left this file in Task 13.


# `_latest_reviews` — DELETED, round 2, by decision. The Overview names
# no individual review any more; the Reviews tab's own table is what a reader reaches for that
# now (`_REVIEW_COLUMNS`, `render_reviews` and that tab's own tests).


# --- task 16, required item 1: one resolver behind the overview's own endings ------------------


# `console._latest_reviews`'s `row[19]` read — DELETED, round 2 (2026-09-28), with the function.
# The Overview reads no `_REVIEW_COLUMNS` row at all any more — `data["reviews"]`'s own fetch for
# that tab left with it — so there is no verdict left there for a short row to corrupt. The
# Reviews tab's own reader (then `panel.render_reviews`' customer branch, deleted with premium
# panels S2) was a DIFFERENT function, with a different, older convention (`len(row) > N`),
# untouched by this change.


# --- the branches one seed does not reach ---------------------------------------------------------


# --- a review that ended without running, in the reader's words ----------------------------------

#: Every ending `records.settle` writes, and the abandonment `records` writes beside them, as the
#: customer reads it in English — copy, pinned here. The Turkish page is read through `tx`, where no
#: word is its key, so a key printed raw (or a word left untranslated) fails there in every case.
_SETTLED_WORDS = {
    "paused": "paused", "capped": "cap reached", "already_paid": "could not be published",
    "empty": "nothing to review", "moved": "newer commit arrived",
    "abandoned": "newer commit arrived", "not_allowed": "account not enabled", "timed_out": "did not finish",
    "already_reviewed": "already reviewed",
    # A REVIEW ON THE ACCOUNT'S OWN ANTHROPIC KEY THAT ANTHROPIC REFUSED (2026-11-25): the key, or its credit.
    "key_refused": "Anthropic key not accepted", "key_no_credit": "Anthropic credit ran out",
    # A REVIEW HELD FOR THE ACCOUNT'S OWN KEY (step 6 of the own-key program): the approved wording.
    "no_key": "Anthropic key not added",
}


def test_every_ending_a_review_is_settled_with_has_a_word_and_an_unknown_one_is_not_printed_raw():
    assert set(_SETTLED_WORDS) == set(records.SETTLEMENTS) | {"abandoned"}, \
        "an ending was added or retired without its word"
    for key, word in _SETTLED_WORDS.items():
        assert panel_mod.settled_word(key) == word
    assert panel_mod.settled_word("a_key_nobody_wrote") == "nothing posted"
    # THE BALANCE'S OLD ENDING IS ONE OF THOSE NOW (cleanup 8b of the own-key program): nothing settles a review with
    # `out_of_money` since no work waits on a balance, and a row settled with it before reads as any key no writer knows.
    assert panel_mod.settled_word("out_of_money") == "nothing posted"


# `console_mod._latest_reviews` — DELETED, round 2 (2026-09-28), with the block it drew. A quiet
# ending carrying no pill beside "N of M shown", where a held one does, was that table's own
# markup; the Reviews tab's row card (`console_reviews.review_row` since premium panels S2) is a
# different renderer with its own tests, untouched by this change.
