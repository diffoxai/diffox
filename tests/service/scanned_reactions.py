"""The reaction scan's state, set up through the product's own writer (premium panels S5, Tasks 13 and 14).

Two tests drive the same fixture — Geri bildirim and the overview's priority rows — and each used to write its own copy of the
two helpers, so a change to the writer's arguments was one edit in two places. They live here once."""
from __future__ import annotations

from typing import Optional

from diffox.service import records


def slate(db) -> None:
    """No comment has been read by the scan: every thumb is NULL, so a test's own reactions are the only ones."""
    db.execute("UPDATE findings SET reaction_up = NULL, reaction_down = NULL, reaction_observed_at = NULL")


def react(db, lens: Optional[str], *, up: int, down: int) -> None:
    """One comment of `lens` read by the scan, through the writer the scan uses (`records.record_finding_reaction`).
    `lens=None` takes the first published comment and makes it a finding with no lens first."""
    if lens is None:
        seq, comment = db.execute("SELECT seq, comment_id FROM findings WHERE published AND comment_id IS NOT NULL "
                                  "ORDER BY seq LIMIT 1").fetchone()
        db.execute("UPDATE findings SET lens = NULL WHERE seq = %s", (seq,))
    else:
        seq, comment = db.execute("SELECT seq, comment_id FROM findings WHERE published AND lens = %s AND comment_id IS NOT NULL "
                                  "ORDER BY seq LIMIT 1", (lens,)).fetchone()
    assert records.record_finding_reaction(db, seq, comment_id=comment, up=up, down=down)
