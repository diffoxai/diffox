# tests/comment/test_the_old_marker_still_joins.py
"""Every marker this product ever wrote is still readable, and only the new one is written.

🔴 THE RENAME NEARLY BROKE THE JOIN KEY. `proofread` became `diffox` in one pass, and the
markers went with it: `<!-- proofread:f=... -->` to `<!-- diffox:f=... -->`,
`<!-- proofread:summary -->` to `<!-- diffox:summary -->`. Those are not names, they are
IDENTIFIERS IN TEXT WE ALREADY PUBLISHED — measured on the live installation the moment
it shipped: **summary comments and published findings** carrying the old spelling,
in comments GitHub still serves.

Two things break, both silently:

- `is_ours` stops recognising our own comment, so a re-reviewed pull request gets a
  SECOND summary instead of an edit — the duplicate a reader sees, which this project has
  a research note about.
- `fingerprint.PATTERN` stops matching, so every 👍/👎 and every `/fp` verdict on an
  existing finding joins to nothing. The outcome loop is this product's only human signal
  and it had 58 rows.

So readers take both spellings and writers emit one. The old spelling comes out when no
live comment carries it, which is not a date somebody picks — it is a query.
"""
from __future__ import annotations

from diffox.comment import fingerprint, summary
from diffox.service import comment as service_comment

_OLD_FP = "<!-- proofread:f=abcdef123456 -->"
_NEW_FP = "<!-- diffox:f=abcdef123456 -->"


def test_a_fingerprint_written_under_the_OLD_name_still_parses():
    """Published findings carry it. A reader's verdict joins on this or on nothing."""
    assert fingerprint.last_match(f"a finding\n\n{_OLD_FP}") == "abcdef123456"
    assert fingerprint.last_match(f"a finding\n\n{_NEW_FP}") == "abcdef123456"


def test_the_LAST_marker_still_wins_across_both_spellings():
    """🔴 THE SECURITY PROPERTY SURVIVES THE RENAME. Ours is appended last, so a reviewed
    repository that puts a marker-shaped string in its own code cannot win the search —
    and it must not be able to win it by using the OLD spelling either."""
    forged = "<!-- proofread:f=000000000000 -->"
    assert fingerprint.last_match(f"{forged}\n\nclaim\n\n{_NEW_FP}") == "abcdef123456"
    assert fingerprint.last_match(f"<!-- diffox:f=000000000000 -->\n\nx\n\n{_OLD_FP}") == (
        "abcdef123456")


def test_the_SENTINEL_test_answers_for_both():
    """A reader uses it to tell "this comment carries a marker" from "it does
    not" — a body with the old spelling is not a body without a marker."""
    assert fingerprint.carries(f"text {_OLD_FP}")
    assert fingerprint.carries(f"text {_NEW_FP}")
    assert not fingerprint.carries("a comment with no marker at all")


def test_our_own_comment_is_recognised_under_the_OLD_name():
    """Live summary comments carry it. Unrecognised, each one becomes a duplicate the
    next time its pull request is reviewed."""
    assert service_comment.is_ours(f"summary body\n{summary.MARKER}")
    assert service_comment.is_ours("summary body\n<!-- proofread:summary -->")
    assert not service_comment.is_ours("somebody else's comment")


def test_the_PLACEHOLDER_is_recognised_under_the_OLD_name_too():
    """The placeholder is what a finished review EDITS. Missed, the review posts a second
    comment and leaves the `working…` one standing forever."""
    assert service_comment.is_pending(f"x\n{summary.PENDING_MARKER}")
    assert service_comment.is_pending("x\n<!-- proofread:working -->")
    assert not service_comment.is_pending("x\n<!-- proofread:summary -->"), (
        "the placeholder test matched the finished comment")


def test_ONLY_THE_NEW_SPELLING_IS_WRITTEN():
    """Reading both is a migration; writing both would be the drift it exists to survive."""
    assert "diffox" in summary.MARKER and "proofread" not in summary.MARKER
    assert "diffox" in summary.PENDING_MARKER and "proofread" not in summary.PENDING_MARKER
