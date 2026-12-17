"""Panel review, round 2: the numbers and the words a customer reads.

Money in cents everywhere a person scans (the fourth place only in the one field an
operator prices from); durations in a person's units; every review's ending named and
the exceptions in colour; *agent*, never *lens*. (A charge in the ledger, named by its day and linked to its reviews,
was the billing page's, which left in cleanup 8c of the own-key program.) The customer's half is read on the console's
own pages since premium panels S2.
"""
from __future__ import annotations

import datetime as dt


from diffox import pricing
from diffox.service import admin_reviews, console_reviews, language, panel

_WHEN = dt.datetime(2026, 9, 3, 12, 0, tzinfo=dt.timezone.utc)


def test_money_reads_in_cents_and_the_pricing_field_keeps_the_fourth_place():
    assert panel._money(0.5395) == "$0.54"
    assert panel._money(1234.5) == "$1,234.50"
    assert panel._money(None) == "—"


def test_durations_read_in_a_persons_units():
    assert panel._duration(48) == "48s"
    assert panel._duration(61) == "1m 01s"
    assert panel._duration(392) == "6m 32s"
    assert panel._duration(11045) == "3h 04m"
    assert panel._duration(None) == "—"


def _review(**changes) -> console_reviews.ReviewRow:
    """One review as `records.REVIEW_COLUMNS` selects it, by name (`ReviewRow`): completed whole, 2 of 4 posted, tagged by
    the shipped book, with the charge a row settled before cleanup 8d carries — `changes` moves what a test is about."""
    row = dict(repo="acme/api", pr=143, created_at=_WHEN, dollars=0.4521, seconds=387, completed=True, partial=False,
               lens_failures=0, reaction_up=1, reaction_down=0, settled=None, found=4, published=2,
               usage_lens_failures=None, review_id="r-1", merged_at=None, charged=0.46, price_version=pricing.NORMAL.tag,
               blocking_published=0, held_text=0, funnel=None, shown=2, shown_blocking=0)
    return console_reviews.ReviewRow(**{**row, **changes})


def _line(r: console_reviews.ReviewRow) -> str:
    """The operator's row for `r` (`admin_reviews.review_line`), wearing the ending `admin_reviews.ending` gives it."""
    return admin_reviews.review_line(r, href="/admin/i/42/r/r-1", title=None, now=_WHEN, ending=admin_reviews.ending(r))


def test_the_operator_s_row_names_how_a_review_ended_and_the_exceptions_have_colour():
    """THE OPERATOR'S ROW IS THE CONSOLE'S WITH THE COST (premium panels S4, Task 13; `admin_reviews`): an ordinary ending
    wears no pill — a pill only where a row differs (COMPONENTS §7) — and the exceptions do: Kısmi, Sürüyor, and an
    ending before the engine ran in the reader's words with its stored key on the tooltip, never as the pill's text. The
    model cost reads in cents, its exact figure on its tooltip; the charge stood beside it until nothing was charged
    (cleanup 8d of the own-key program), and a row that carries one draws none. How long it took, the agents that did not
    run and their vendor's reason are the review page's (Task 14's `dead_agents`)."""
    with language.speaking("en"):
        plain = _line(_review())
        partial, running, capped = (_line(_review(**c)) for c in (
            {"partial": True}, {"completed": False}, {"completed": False, "settled": "capped"}))
    assert 'class="pill' not in plain, plain
    assert 'data-tip="$0.4521">$0.45</span>' in plain and "$0.46" not in plain, plain
    assert "Partial<span" in partial and '<span class="pill">Running</span>' in running
    assert '<span class="pill pill-attn" data-tip="capped">cap reached</span>' in capped and ">capped<" not in capped


# --- the CUSTOMER's numbers, on the console's own pages (premium panels S2) ----------------------------------------
