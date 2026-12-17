"""The ledger as the charging years left it, written and read by hand for the tests that need an account to hold one.

NOTHING WRITES `balance_events` SINCE CLEANUP 8d OF THE OWN-KEY PROGRAM (2026-12-02): the charge a settlement wrote, the
refund that gave it back, the operator's credit and the reinstall's transfer left with the charge, and no page reads a
balance. The rows production holds stay (no schema change), so a test that sets an account up the way production holds it
writes the row the old writer wrote (`credit`), and a test that holds that a piece of work wrote nothing reads the ledger
back (`balance`, `lines`) — the same rows `records.add_balance` and `records.balance_of` wrote and read, in one place, so no
test invents a shape of its own.
"""
from __future__ import annotations

from typing import Any, Optional


def credit(db, installation_id: int, amount: Any, *, reference: Optional[str] = None) -> None:
    """A credit as `records.add_balance` wrote one: one `kind = 'credit'` row of `amount` dollars."""
    line(db, installation_id, amount, kind="credit", reference=reference)


def line(db, installation_id: int, amount: Any, *, kind: str, reference: Optional[str] = None,
         review_id: Optional[str] = None) -> None:
    """Any row the charging years wrote — a review's or a question's charge (`kind = 'review'` with its `review_id`,
    `'question'` with its reference, a negative `amount`), a refund, a transfer — on the installation it names."""
    db.execute("INSERT INTO balance_events (installation_id, amount_usd, kind, reference, review_id) "
               "VALUES (%s, %s::numeric, %s, %s, %s)", (installation_id, str(amount), kind, reference, review_id))


def balance(db, installation_id: int) -> Optional[float]:
    """The sum over an installation's ledger, as `records.balance_of` read it: `None` when it holds no row at all."""
    row = db.execute("SELECT sum(amount_usd) FROM balance_events WHERE installation_id = %s", (installation_id,)).fetchone()
    return None if row is None or row[0] is None else float(row[0])


def lines(db, installation_id: int) -> int:
    """How many rows the installation's ledger holds, whatever their kind."""
    return int(db.execute("SELECT count(*) FROM balance_events WHERE installation_id = %s", (installation_id,)).fetchone()[0])
