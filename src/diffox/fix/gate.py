"""What a synthesised patch has to survive before a reader is offered a button.

ASYMMETRIC ON PURPOSE, like `translate/gate`. Refusing a good patch costs a button;
accepting a bad one puts wrong code in somebody's branch. Measured user-facing wrongness
is 10.2% (Wilson 95% CI [6.2%, 16.4%]) — a patch is that number applied to code rather
than to prose, so the detector is broad and refusal is cheap.

A REFUSED PATCH IS A DOWNGRADE, NEVER A DISCARD. The finding still ships; it ships
without a button, which is exactly what every finding did yesterday.
"""
from __future__ import annotations

import re

from diffox.comment.untrusted import MARKER_RE as _MARKER

#: The caps the most mature competitor ships behind the same button. A patch bigger than
#: this is a rewrite, and a rewrite is not something a reader can check by reading a
#: comment — which is the only checking that happens before the click.
MAX_LINES = 15
MAX_CHARS = 1000

#: Anything marker-shaped. A patch carrying one would put our join key into the reader's
#: SOURCE FILE, where a verdict reader would later read it as a finding's identity.
#:
#: IMPORTED, NOT REDECLARED. The first draft of this file compiled its own copy and
#: `test_the_imitation_pattern_is_defined_ONCE_in_the_tree` failed on the same commit —
#: the test written this morning for exactly this, catching the person who wrote it.

#: 🔴 ANY FENCE RUN, at any indentation, and the reason is not the one it looks like.
#: CommonMark only closes on a run indented three spaces or less, so a deeper one could
#: be rendered safely — and `assemble._fenced` grows the outer fence anyway. What a fence
#: inside a PATCH actually means is that the model answered with MARKDOWN instead of with
#: code, and applying that to a source file writes backticks into it. A malformed answer
#: is refused whatever its indentation.
_FENCE = re.compile(r"`{3,}")


def _indent(text: str) -> str:
    first = next((ln for ln in text.splitlines() if ln.strip()), "")
    return first[:len(first) - len(first.lstrip())]


def check(original: str, patch: str) -> list[str]:
    """Why this patch may not be offered. Empty means it may.

    `original` is the anchored slice as it stands in the reader's file; `patch` is what
    would replace it.
    """
    reasons: list[str] = []
    if not (patch or "").strip():
        reasons.append("the patch is empty: deleting the lines may be right, but an "
                       "empty block is a change the reader never saw")
        return reasons
    if patch == original:
        reasons.append("the patch is identical to the code it replaces: a button that "
                       "does nothing teaches the reader the tool is not looking")
    if len(patch) > MAX_CHARS or len(patch.splitlines()) > MAX_LINES:
        reasons.append(f"the patch is {len(patch.splitlines())} lines and {len(patch)} "
                       f"characters, past {MAX_LINES}/{MAX_CHARS}: a rewrite cannot be "
                       f"checked by reading a comment")
    if _FENCE.search(patch):
        reasons.append("the patch contains a fence: the model answered with markdown "
                       "rather than with code, and applying it would write backticks "
                       "into the reader's file")
    if _MARKER.search(patch):
        reasons.append("the patch contains a marker-shaped string, which would put our "
                       "join key into the reader's source file")
    # 🔴 THE FAILURE THAT LOOKS FINE AND BREAKS THE FILE. A patch replaces WHOLE LINES, so
    # a replacement whose first line lost its leading whitespace moves the code to column
    # zero — valid-looking in the review and a syntax error in Python. Refusing costs the
    # button on a language where indentation is free; accepting costs a broken branch.
    # 🔴 THE WHOLE PREFIX, AND IT USED TO BE `want[:1]`. One character made four spaces
    # and one space look the same — which in Python is not a syntax error but a
    # DIFFERENT BLOCK, silently, in the gate written to stop exactly that. A patch may
    # indent FURTHER (a fix that wraps the slice in a `with` or a `try` keeps the prefix
    # and adds to it); it may not indent LESS.
    want = _indent(original)
    got = _indent(patch)
    if want and not got.startswith(want):
        reasons.append(f"the patch is indented by {len(got)} and the code it replaces "
                       f"by {len(want)}: applied, it would move the block out of its "
                       f"own scope")
    return reasons
