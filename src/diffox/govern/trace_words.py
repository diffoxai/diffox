"""The words a selector wrote into a finding's trace that the hosted service still reads back from stored rows: the
stage a selector stamped, and the reason it gave a candidate its own threshold held.

A MODULE OF ITS OWN, so the writer (`calibrate/f2_select`, and the union's selector through it until 2026-11-23) and the
reader searched one definition while the reader imported nothing of the selectors, which stood on the lens engine. The
writer went with that engine on 2026-11-24, and its half here, `below_the_bar_reason`, on 2026-11-25 (step 8 of the
one-engine removal): nothing writes these words now. The stored captures carry them whatever runs, so the reader's half
outlives the selectors that wrote them.
"""
from __future__ import annotations

import re

#: The trace step a selector stamped on every candidate it weighed.
F2_SELECT_STAGE = "F2_SELECT"

#: THE ONE REASON A SELECTOR WROTE FOR A CANDIDATE ITS OWN THRESHOLD HELD (2026-10-08), and the one reader of it:
#: `records.held_reason` files such a row as `confidence` — "not sure enough to post" — where every failed step of this
#: stage used to read `budget`. The budget and the window wrote their own prose and keep `budget`. Both selectors wrote
#: it as `p {p:.3f} <= {tau:g}`, the union with its tag after it, which is the format the stored captures carry.
_BELOW_THE_BAR = re.compile(r"p \d+\.\d{3} <= ")


def is_below_the_bar(reason: object) -> bool:
    """Did a selector hold this candidate at its own threshold — the reason it wrote as `p {p:.3f} <= {tau:g}`?"""
    return isinstance(reason, str) and _BELOW_THE_BAR.match(reason) is not None
