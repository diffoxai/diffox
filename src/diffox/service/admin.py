"""The two things an operator does to the beta gate, with names.

🔴 THEY WERE HAND-WRITTEN SQL AND THE SCHEMA COMMENT WAS THE OPERATING INSTRUCTION. §4.4's
own note records where that leads: an operator followed it, typed `active`, and a customer
sitting on the allowlist got `not_allowed` on every delivery with their reviews silently
never running. The column now has a CHECK; this gives the action a name so the operator is
not composing SQL against a production table at all.

WHY IT LISTS AS WELL AS SETS. "Who is waiting" is the question the gate exists to answer,
and an operator who has to write a SELECT to find the id they are about to type is one
keystroke from typing the wrong one.

NOTHING HERE CREATES A ROW. A row appears when GitHub says the App was installed —
inventing one for an id somebody typed would be the beta gate with a different key.
"""
from __future__ import annotations

import argparse
from typing import Optional

from diffox.service.db import connect
from diffox.service.records import STATUSES, UnknownInstallation, set_status
from diffox.service.settings import load


def _parser() -> argparse.ArgumentParser:
    """The CLI's own grammar, SEPARATE so something else can check a command against it.

    `webhook._describe_refusal` prints a command an operator is meant to paste — and its
    first draft printed `--allow`, which this parser has never had. A line written to help
    somebody, handing them a command that fails. The test that catches that has to ask
    THIS function whether the command parses, and it cannot do that while the grammar is
    built inside `main` behind a database connection.
    """
    parser = argparse.ArgumentParser(
        prog="diffox-installations",
        description="List installations, or move one between " + ", ".join(STATUSES),
    )
    parser.add_argument(
        "--set", nargs=2, metavar=("INSTALLATION_ID", "STATUS"),
        help="move one installation to a status; prints what it was before",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    """`diffox-installations`: list them, or move one between the three statuses."""
    # KEPT, because `parser.error` below is what turns a bad id into a usage message
    # with an exit code rather than a traceback — that is the parser's job and it needs
    # the object, not just the parsed result.
    parser = _parser()
    args = parser.parse_args(argv)

    settings = load()
    with connect(settings) as conn:
        if args.set is None:
            for row in conn.execute(
                "SELECT installation_id, account_login, status, installed_at "
                "FROM installations ORDER BY installed_at"
            ).fetchall():
                # `uninstalled_at` is deliberately not printed: it is a fact about the
                # row, and what an operator is deciding here is the STATUS.
                print(f"{row[0]}\t{row[2]}\t{row[1]}\t{row[3]:%Y-%m-%d}")
            return 0

        raw, status = args.set
        try:
            installation_id = int(raw)
        except ValueError:
            parser.error(f"{raw!r} is not an installation id")
        try:
            was = set_status(conn, installation_id, status)
        except ValueError as exc:
            parser.error(str(exc))
        except UnknownInstallation as exc:
            parser.error(str(exc))
        # BOTH VALUES, because "allowed them" and "they were already allowed" are
        # different facts and an operator running this twice deserves to know which.
        print(f"{installation_id}: {was} -> {status}")
    return 0
