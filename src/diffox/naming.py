"""Which environment names this project writes, and which it still reads.

🔴 READERS TAKE EVERY SPELLING, WRITERS PRODUCE ONE. That rule was paid for by the
`proofread` → `diffox` rename: six strings that leave the process and come back — comment
markers, the reviewdog bot mark, stored artifact names — broke the same way, because the
writer moved and the reader did not. An environment variable is exactly that kind of
string, and worse: it is written in a systemd unit on a box, in a CI secret and in an
operator's shell, three writers no commit can move at once.

So this module is the seam. `value` and `usable` accept `DIFFOX_*` and `PROOFREAD_*`;
`name` produces only `DIFFOX_*`. The old prefix leaves when nothing live carries it —
a query, not a date.

WHY A MODULE AND NOT A HELPER IN THE HOSTED SERVICE: the readers are spread across the
engine (`comment.i18n`, `llm.openrouter`, `harness.cli`, `harness.prepare`) and the
service, and a helper inside the service would be imported across a boundary the wheel
does not always cross. There were eleven hand-written `os.environ.get("PROOFREAD_…")`
calls before this; a rename with eleven sites is a rename with eleven chances to miss one.
"""
from __future__ import annotations

import os
from typing import Optional

#: What this project WRITES. One spelling, always.
PREFIX = "DIFFOX_"

#: What it still READS, in the order a value is looked for. Newest first, so a box
#: halfway through the conversion is described by the name this project chose rather
#: than by the one it is leaving.
PREFIXES = (PREFIX, "PROOFREAD_")


def _checked(suffix: str) -> str:
    """`suffix` without a prefix, or `ValueError`.

    THE ONE WAY TO MISUSE THIS MODULE is to hand it a full name — `value("PROOFREAD_LANG")`
    would look for `DIFFOX_PROOFREAD_LANG`, find nothing, and answer `None` for the rest of
    the deployment's life. Silent and permanent, so it is refused loudly instead.
    """
    if any(suffix.startswith(p) for p in PREFIXES):
        raise ValueError(
            f"{suffix!r} is a full name; pass the suffix — value({suffix.split('_', 1)[1]!r})")
    return suffix


def name(suffix: str) -> str:
    """The single name this project writes for `suffix`."""
    return PREFIX + _checked(suffix)


def spellings(suffix: str) -> tuple:
    """Every name a reader accepts for `suffix`, newest first."""
    return tuple(p + _checked(suffix) for p in PREFIXES)


def value(suffix: str, default: Optional[str] = None) -> Optional[str]:
    """The first spelling of `suffix` that is SET, verbatim, or `default`.

    Read with `in` and never `.get(name) or default`: an absent key and a key set to the
    empty string say different things, and this function does not get to decide which the
    caller meant — `usable` is where that judgement lives.
    """
    for spelling in spellings(suffix):
        if spelling in os.environ:
            return os.environ[spelling]
    return default


def usable(suffix: str) -> Optional[str]:
    """The first spelling of `suffix` that is set AND NOT BLANK, or `None`.

    PRESENCE IS NOT SUFFICIENCY — the hosted service carries the full argument, and this
    is the same rule across both spellings. The one thing added here: a BLANK new
    spelling does not mask a usable old one. A box halfway through the conversion may
    export `DIFFOX_ADMIN_TOKEN=` from a unit written before the value moved, and letting
    that hide `PROOFREAD_ADMIN_TOKEN` would take the control panel down — a 404 caused by
    the rename itself, which is the exact failure this module exists to prevent.

    The value comes back UNSTRIPPED: `strip()` decides whether a variable is blank, it
    does not get to rewrite what the operator set.
    """
    for spelling in spellings(suffix):
        got = os.environ.get(spelling)
        if got is not None and got.strip():
            return got
    return None
