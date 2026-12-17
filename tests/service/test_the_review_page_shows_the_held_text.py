"""The review page's held sections, read through the opt-in view (2026-09-06; held-findings-leave, Task 4).

A held finding whose text is kept is read whole -- the claim, what goes wrong and the fix it offered; a manager gets the
form to post it there, a member reads and cannot post; every held finding says why, in the console's three sentences (D6);
and since premium panels S2 (Task 12) the page reads as the approved İnceleme: what was posted, what is held, what was not
shown, then the record. A shown finding is a row that leads to its comment on GitHub.

SINCE 2026-11-01 THE CONSOLE DRAWS NONE OF THE HELD HALF: its route hands `console_reviews.detail` the posted rows and no
form, so a customer is told what reached the pull request and nothing of what diffox kept off it. The half is live all the
same -- the operator's review page (premium panels S4) draws these parts with `show_held=True`, and the test below
reads it there. The console's page left with the console this server drew (2026-12-11).
"""
from __future__ import annotations


import pytest

from tests.service.test_the_review_page import _finding_by_anchor

pytestmark = pytest.mark.usefixtures("_database_gate")
IID = 4951


def _seed(db):
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, 'acme', 'allowed')", (IID,))
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, dollars, seconds, completed, "
               " comment_id, created_at) VALUES ('rp-1', %s, 'acme/mobile', 63, 'sha', '{}'::jsonb, 0.04, 150, true, 777, now())", (IID,))
    db.execute("INSERT INTO findings (review_id, fingerprint, file, line, anchor_end_line, category, lens, severity, confidence, "
               " published, comment_id, at_merge, held_by, claim, failure_scenario, fix) VALUES "
               "('rp-1', 'shown-1', 'web/lib/cart.ts', 222, NULL, 'performance', 'Performance', 'minor', 0.94, true, 4242, 'changed', NULL, NULL, NULL, NULL), "
               "('rp-1', 'held-text', 'src/api/auth.py', 291, 294, 'error-handling', 'Silent Failure Hunter', 'blocking', 0.57, false, NULL, NULL, NULL, "
               "  'refund() swallows StripeError and returns None. The caller then records the refund as done.', "
               "  'A declined refund leaves the order marked refunded while the money never moved.', "
               "  'raise RefundFailed(order.id) from exc'), "
               "('rp-1', 'held-quiet', 'src/api/auth.py', 160, NULL, 'naming', 'Convention', 'minor', 0.55, false, NULL, NULL, 'quiet:Convention', NULL, NULL, NULL), "
               "('rp-1', 'held-gone', 'src/db/orders.sql', 120, NULL, 'nullability', 'Nullability', 'minor', 0.87, false, NULL, NULL, 'budget', NULL, NULL, NULL)")


def _row(page: str, db, fingerprint: str) -> str:
    """One finding's element on the page (`kit.finding`), found by its anchor."""
    seq = db.execute("SELECT seq FROM findings WHERE fingerprint = %s", (fingerprint,)).fetchone()[0]
    return _finding_by_anchor(page, seq)


def _section(page: str, sid: str) -> str:
    return page.split(f'<section class="sec" aria-labelledby="{sid}">', 1)[1].split("</section>", 1)[0]


def test_the_operator_reads_the_same_reader_with_the_cost_beside_it(db):
    """The operator's review page IS the console's İnceleme (premium panels S4, Task 14; map-customer-a D8): the same held
    text, read and never posted — no "PR'a yaz", and no sentence addressed to a customer where it would be — with what only
    the operator reads beside it, its cost by stage among them. Each finding is named by its agent, where the console names
    none."""
    from tests.service import test_the_panel as tp  # noqa: PLC0415

    _seed(db)
    page = tp._client(db).get(f"/admin/i/{IID}/r/rp-1", headers=tp._auth()).text
    assert 'data-route="operasyon-inceleme"' in page and "A declined refund leaves the order marked refunded" in page
    assert 'aria-labelledby="opi-h-stages"' in page and "/publish/" not in page, \
        "the operator reads; the customer publishes"
    assert "Only the account owner or an organization admin can publish it." not in page, \
        "a sentence addressed to a customer does not reach the operator"

    held = _row(page, db, "held-text")
    assert "<span>Silent Failure Agent</span>" in held
    assert "refund() swallows StripeError and returns None. The caller then records the refund as done." in held
    assert "raise RefundFailed(order.id) from exc" in held and held in _section(page, "ind-h-held")
    shown = _row(page, db, "shown-1")
    assert "<span>Hot Path Agent</span>" in shown and ">changed<" in shown and shown in _section(page, "ind-h-written")
    assert 'href="https://github.com/acme/mobile/pull/63#discussion_r4242"' in shown
    assert "web/lib/cart.ts:222" in shown and "finding-text" not in shown, "nothing to read: the text is on the pull request"
