"""The lens engine's finder roster as the stored rows name it, in the shape these tests read it: `LENSES`, each lens with
its `key` and `title` in the roster's order, and `failure_label(lens)`, the label a lens that raised was recorded under;
and `unit_label(i)`, the label the lite pipeline recorded a unit under.

READ FROM `diffox.lens_roster`, the copy the stored-row readers name agents from (`comment/badges.agent_of`), because the
lens engine and its `hunt/lenses.FINDER_LENSES` were deleted on 2026-11-24 (step 6b-3 of the one-engine removal). The
tests that read this are about reviews the lens engine stored, and those rows outlive it; `lens_roster` was held equal to
`FINDER_LENSES` until that day.
"""
from __future__ import annotations

from typing import NamedTuple

from diffox import lens_roster
from diffox.look.labels import UNIT_LABEL_PREFIX


class StoredLens(NamedTuple):
    key: str
    title: str


LENSES: tuple[StoredLens, ...] = tuple(StoredLens(key, title) for key, title in lens_roster.ROSTER)


def failure_label(lens: StoredLens) -> str:
    """`lens_roster.failure_label` of one lens, as `hunt/lenses.failure_label(lens)` was called."""
    return lens_roster.failure_label(lens.key, lens.title)


def unit_label(i: int) -> str:
    """The label unit `i` of a lite review was stored under: the prefix the reader recognises (`look/labels`) and the
    unit's number. `look/labels.unit_label` wrote it until it went on 2026-11-25 (step 8 of the one-engine removal), the
    lite pipeline that called it having been deleted on 2026-11-23; the stored rows these tests stand in for carry it."""
    return f"{UNIT_LABEL_PREFIX}{i}"
