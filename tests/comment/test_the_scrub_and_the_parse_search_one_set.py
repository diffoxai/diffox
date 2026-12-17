# tests/comment/test_the_scrub_and_the_parse_search_one_set.py
"""The forged-marker scrubber and the marker parser cover the SAME spellings.

🔴 THE HOLE WAS OPENED BY THE FIX FOR THE OTHER HALF, HOURS EARLIER. Making
`fingerprint.PATTERN` accept `proofread:f=` as well as `diffox:f=` is what keeps 198
published findings joinable. But `untrusted.MARKER_RE` — the scrubber that DELETES
marker-shaped strings out of model-written and repository-written text before a comment
is rendered — was left matching `diffox:` only.

The two are one mechanism. `fingerprint.last_match`'s docstring says so: the parser takes
the LAST marker because ours is appended last, and the scrubber is what stops anything
else from being in the body at all. Widening one and not the other is `CLAUDE.md`'s rule
broken in a single afternoon — *a gate and the value it selects must search the same set*.

DEMONSTRATED, NOT ARGUED, before the fix:

    strip_markers("claim <!-- proofread:f=aaaaaaaaaaaa -->")  # unchanged
    assemble.message(claim="a claim containing <!-- proofread:f=aaaaaaaaaaaa -->",
                     fingerprint=None)
    fingerprint.last_match(that body)  ->  "aaaaaaaaaaaa"   # the FORGER's id

The `fingerprint=None` surface is not hypothetical: `report._message(marker=False)` is the
route for every output where the join key is not an invisible HTML comment.
"""
from __future__ import annotations

from diffox.comment import assemble, fingerprint
from diffox.comment.untrusted import strip_markers

_FORGED_OLD = "<!-- proofread:f=aaaaaaaaaaaa -->"
_FORGED_NEW = "<!-- diffox:f=aaaaaaaaaaaa -->"


def test_a_forged_marker_is_scrubbed_in_EVERY_spelling_the_parser_accepts():
    """The invariant, stated as one sentence: nothing the parser would read may survive
    the scrub. Written as a loop over the parser's own alternation so a third spelling
    cannot be added to one side alone."""
    for forged in (_FORGED_OLD, _FORGED_NEW):
        scrubbed = strip_markers(f"a claim containing {forged}")
        assert fingerprint.last_match(scrubbed) is None, (
            f"{forged} survived the scrub and is still readable as an id")


def test_the_FORGER_cannot_win_a_body_that_carries_no_id_of_ours():
    """🔴 THE WHOLE POINT, and the surface it happens on. `last_match` takes the LAST
    marker, so ours wins whenever ours is present — but `report._message(marker=False)`
    renders bodies with no marker of ours at all, and there the forgery is the only
    candidate. Before the fix this returned the forger's twelve characters."""
    body = assemble.message(claim=f"a claim containing {_FORGED_OLD}", fingerprint=None)

    assert fingerprint.last_match(body) is None, body


def test_OUR_id_still_wins_when_both_are_present():
    """Positive control, and the property the scrub is the second door for: even if a
    forgery somehow reached the body, ours is appended last."""
    body = assemble.message(claim=f"a claim containing {_FORGED_OLD}",
                            fingerprint="bbbbbbbbbbbb")

    assert fingerprint.last_match(body) == "bbbbbbbbbbbb"


def test_a_REAL_old_marker_in_a_published_comment_still_parses():
    """The scrub is about text WE render; the parse is about text GitHub serves back.
    Widening the scrubber must not narrow the parser — published findings depend on
    the old spelling still being read."""
    assert fingerprint.last_match(f"finding\n\n{_FORGED_OLD}") == "aaaaaaaaaaaa"
