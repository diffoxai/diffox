"""An account and its session token as the ledger round's tests wrote them, kept when the pages this server drew left (2026-12-11)."""
from __future__ import annotations


IID = 5101


def _install(db):
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, 'acme', 'allowed')", (IID,))
