"""The two working names every look finding and every stored row carries: a finding's lens (`lite:<category>`) and the label
a unit is recorded under. They are DATA now — on every row the service stored, whatever pipeline wrote it — so they live
in a module that imports nothing, where the comment renderer, the suggester and the console read them without importing the
engine that writes them. The `lite:` spelling stays: it is what the stored rows hold, the look's included.
"""
from __future__ import annotations

from typing import Any

#: A lite finding's lens is this and its category: the reader's label (E7), never a lens key a 👎 can quiet (E13).
LENS_PREFIX = "lite:"

#: THE LABEL A UNIT WAS RECORDED UNDER — its death in `lens_failures`, its yield in `lens_yields`, its files in
#: `dead_unit_files` — and a WORKING NAME no reader may be shown (`comment/badges.lost_reading` refuses to print one). The
#: lite pipeline wrote it as this prefix and the unit's number until it was deleted on 2026-11-23, and its writer here,
#: `unit_label`, went on 2026-11-25 (step 8 of the one-engine removal): the look reads one unit and records it under its own
#: label. The stored rows carry it, so the reader that recognises it stays.
UNIT_LABEL_PREFIX = "lite unit "


def is_unit_label(label: Any) -> bool:
    """Whether `label` is one the lite pipeline wrote: the prefix and a unit's number, nothing else."""
    return (isinstance(label, str) and label.startswith(UNIT_LABEL_PREFIX)
            and label[len(UNIT_LABEL_PREFIX):].isdigit())
