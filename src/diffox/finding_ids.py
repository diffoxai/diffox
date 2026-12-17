"""How a finding's id is made, and how a clash between two ids is renamed: the two rules every engine's findings share.

MOVED HERE on 2026-11-23 from the lens engine (`hunt/ensemble._finding_id`) and the union (`union_review.
disambiguate_ids`), so the look, which makes and renames ids by the same rules, imports neither (the engine that runs
live is the only engine). Both old homes read these back, so an id is made one way whichever engine made it, and a
stored id keeps meaning what it meant. The union, and its `-leg` suffix, were deleted on 2026-11-23; the lens engine
still reads `finding_id` back.
"""
from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING, Sequence

if TYPE_CHECKING:
    from diffox.models import Finding


def finding_id(file: str, claim: str, existing_code: str) -> str:
    """Snippet-based id: immune to line drift, stable across runs."""
    payload = f"{file}\x00{claim}\x00{existing_code}"
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def disambiguate_ids(first: "Sequence[Finding]", second: "Sequence[Finding]", *, suffix: str) -> int:
    """Rename, IN PLACE, every id of `second` that `first` already holds; how many were renamed.

    The same disambiguation `review._pipeline` applies to a dedup loser and the winner that absorbed it,
    for the same reason: two structures downstream are id-keyed, and a collision drops one finding's trace
    from the manifest (`build_manifest` refuses to build one at all) or marks a withheld finding published
    in the capture. The second finder's finding is the one renamed, so the first's ids are what they would
    have been in a review of one finder.

    `second` is checked against itself as it goes, so `first=[]` makes one list's ids unique — how the look
    (`look/pipeline.py`) and the lite pipeline rename a comment said twice, under a `suffix` that says which of the
    two happened.
    """
    live = {f.id for f in first if f.id}
    renamed = 0
    for f in second:
        if f.id and f.id in live:
            n = 2
            while f"{f.id}{suffix}{n}" in live:
                n += 1
            f.id = f"{f.id}{suffix}{n}"
            renamed += 1
        if f.id:
            live.add(f.id)
    return renamed
