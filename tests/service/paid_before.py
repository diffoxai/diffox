"""Paddle's payments as it left them, written by hand for the tests that read them.

NOTHING WRITES A PAYMENT SINCE CLEANUP 8c OF THE OWN-KEY PROGRAM (2026-12-02): the checkout, the webhook and the records
writers they called (`record_payment`, `credit_payment`, …) left with Paddle. The rows they wrote stay, and what still reads
them — the operator's Ödemeler (`records.payments_for`, `records.paddle_fees`) — is tested on rows of the same shape (the price
book's collection share read them too, until nothing was charged: cleanup 8d):

* `checkout`: a payment row alone — the one the console filed when a checkout started (`status='created'`, `raw={}`), or
  any other status a payment ended in (`refused`, `orphan`, a `credited` row read only for its `raw`);
* `paid`: a payment the webhook credited — the row `credited` with what Paddle said was paid and `raw` the block it kept
  (`{"transaction_id", "totals"}`), and the ledger's `top_up` line on the installation that paid, referenced by the
  transaction id. Exactly the two writes `records.credit_payment` made, in one place, so a test cannot
  write half of a payment.
"""
from __future__ import annotations

import json
from typing import Any, Optional

#: A $25 top-up from a buyer whose VAT is 20%, AS PADDLE REPORTED IT under `tax_mode: internal` (moved here from
#: a test file that left with the webhook in cleanup 8c). The key set is `details.totals` from Paddle's own
#: `transaction.completed` sample (https://developer.paddle.com/webhooks/transactions/transaction-completed/); the figures
#: are what a tax-inclusive $25.00 at 20% produces — the VAT is carved out of the price, so `subtotal` + `tax` = `total`, and
#: the fee is 5% + 50¢ of the TOTAL. DISCRIMINATING ON PURPOSE: `subtotal` (2083) is not `total` (2500).
INCLUSIVE_25 = {"fee": "175", "tax": "417", "total": "2500", "credit": "0", "balance": "0",
                "discount": "0", "earnings": "1908", "subtotal": "2083",
                "grand_total": "2500", "grand_total_tax": "417", "currency_code": "USD",
                "credit_to_balance": "0"}


def checkout(db, *, transaction_id: str, installation_id: Optional[int], amount_usd: Any, github_user_id: int = 7,
             login: Optional[str] = "mert", currency: str = "USD", status: str = "created",
             raw: Optional[dict] = None) -> None:
    """A payment row alone, with no ledger line: a checkout started (`created`), a card refused, a payment nothing matched
    — or a `credited` row a test reads only for what its `raw` kept (Paddle's fee, the collection share)."""
    db.execute("INSERT INTO payments (transaction_id, installation_id, github_user_id, login, amount_usd, currency, status, "
               "raw) VALUES (%s, %s, %s, %s, %s::numeric, %s, %s, %s::jsonb)",
               (transaction_id, installation_id, github_user_id, login, str(amount_usd), currency, status,
                json.dumps({} if raw is None else raw)))


def paid(db, *, transaction_id: str, installation_id: int, amount_usd: Any, github_user_id: int = 7,
         login: Optional[str] = "mert", raw: Optional[dict] = None) -> None:
    """A payment Paddle confirmed and the webhook credited, in USD: the row and its ledger line. `raw` is the block the
    webhook kept — the transaction id and Paddle's `details.totals` (`{"fee": "175"}` in cents) — and the id alone when
    Paddle sent no totals."""
    db.execute("INSERT INTO payments (transaction_id, installation_id, github_user_id, login, amount_usd, currency, status, "
               "raw, completed_at) VALUES (%s, %s, %s, %s, %s::numeric, 'USD', 'credited', %s::jsonb, now())",
               (transaction_id, installation_id, github_user_id, login, str(amount_usd),
                json.dumps({"transaction_id": transaction_id} if raw is None else raw)))
    db.execute("INSERT INTO balance_events (installation_id, amount_usd, kind, reference) "
               "VALUES (%s, %s::numeric, 'top_up', %s)",
               (installation_id, str(amount_usd), transaction_id))
