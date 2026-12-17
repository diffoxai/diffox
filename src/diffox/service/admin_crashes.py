"""Konsol kırılmaları, the operator's page of what the new console said when one of its screens broke (2026-12-11):
`crash_reports`' rows, one a kind of break, the last seen first. The overview's card (`admin_overview._console_breaks`)
says how many kinds broke over the last day and opens this page.

NOTHING OF THE PERSON IS SHOWN, because nothing of them is kept: the account a report named (only if its reader read it),
the console's route pattern, the error's name and its cleaned message, and the build.
"""
from __future__ import annotations

import datetime as dt

from diffox.service import crash_reports, fmt, kit
from diffox.service.language import tx

#: The route this page is drawn at, and its `kit.page` name.
ROUTE = "/admin/console-errors"
_PLACE = {"page": "whole page", "screen": "in the frame"}


def _row(row: crash_reports.Row, *, now: dt.datetime) -> str:
    account = kit.e(row.login or (str(row.installation_id) if row.installation_id is not None else "—"))
    screen = (f'<span class="m">{kit.e(row.screen)}</span>'
              f'{kit.cell_sub(tx(_PLACE[row.place]) if row.place in _PLACE else row.place)}')
    error = f'<span class="m">{kit.e(row.name)}</span>{kit.cell_sub(row.message)}'
    build = f'<span class="m">{kit.e(row.build[:8])}</span>' if row.build else "—"
    return (f"<tr><td>{kit.e(fmt.moment_text(row.last_at, now=now))}</td><td class=\"num\">{kit.e(fmt.number(row.times))}</td>"
            f"<td>{account}</td><td>{screen}</td><td>{error}</td><td>{build}</td></tr>")


def page(rows: list, *, now: dt.datetime) -> str:
    """The page: its title and what it lists, and the table of `rows` (`crash_reports.recent`)."""
    days = fmt.number(crash_reports.KEPT_DAYS)
    head = kit.title_row(kit.h1(tx("Console breaks")), lede=tx(
        "What the new console said when one of its screens broke, one row a kind of break, the last seen first. Kept {days} "
        "days from the last report; nothing of the person who saw it.", days=days))
    table = kit.table(
        [(tx("Last seen"), ""), (tx("Times"), "num"), (tx("Account"), ""), (tx("Screen"), ""), (tx("Error"), ""),
         (tx("Build"), "")],
        [_row(row, now=now) for row in rows], caption=tx("The console's breaks"),
        cols=["136px", "72px", "144px", "24%", "", "96px"],
        empty=kit.empty(tx("No screen of the new console broke in the last {days} days.", days=days), icon="inbox"))
    return kit.page("console-errors", head + kit.card(table, kind="tbl"))
