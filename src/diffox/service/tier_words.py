"""The review setting's words in the history the actions feed keeps (premium panels S1, spec §4.6, D27).

THE LEVEL LEFT THE PRODUCT ON 2026-10-27: no control
sets it and no route writes it, so what is left of these words is history — the `settings` rows of the actions feed that
moved a level while it existed, which the operator panel still words.

AN AUDIT ROW SAYS A POSITION IN THE WORDS OF THE FAMILY IT WAS MADE IN. The stored word ("high") is one set for both
families: Hepsi on a units arm, Yüksek on a threshold one. A row that recorded its family beside the setting (under
`FAMILY_KEY`) is said in that family's words, and a row that recorded none names both, the band first (`audit_word`). No
live row records a family: the level left before any writer that recorded one shipped, so every row the box holds names
both, and the prototype's cast holds one row of each family (`proto_seed.py`).

NO WORD IS DRAWN FROM AN ARM SINCE 2026-11-24. The threshold an operator-mapped repository ran at (`runs_at`, spec §4.6 b
as amended 2026-10-28) was named here from the arm, and the family an arm's setting was worded in (`family`) with the
writer of a row's family (`recorded`); all three went when the lens arms did (step 6b-2 of the one-engine removal). The
look's two arms run no threshold and no level, so the first answered `None` for every arm left, and the other two had no
caller outside the tests. What stays reads stored history.

A LEAF MODULE: it imports `language` and the engine's tier list and nothing of `ui`, `console` or `panel`.
"""
from __future__ import annotations

from typing import Any, Optional

from diffox.config import SENSITIVITY_TIERS
from diffox.service.language import tx

#: The key an audit row's `after` carries beside a review setting: the family its words were in (spec §4.6 a).
FAMILY_KEY = "sensitivity_family"


def word(tier: str, *, units: bool) -> str:
    """A position's name, in the reader's words (`config.SENSITIVITY_TIERS`; `calibrate/sensitivity.TIERS` until the lens
    engine went on 2026-11-24), in the family `units` names. The look applies no level, so the positions a reader is
    shown are the ones stored rows recorded.

    ON A UNITS ARM A POSITION WAS A BAND OF CLASSES (`sensitivity.LITE_BANDS`, lite's, deleted on 2026-11-23) and is named by what it posted — Critical only ·
    Critical and warnings · Everything (in Turkish "Yalnız kritik · Kritik ve uyarılar · Hepsi"). Anywhere else it
    is how sure a finding must be, and keeps High · Medium · Low: "Critical only" would be false of a threshold. The stored
    words are one set for both. REQUIRED, NO DEFAULT: a caller that forgets the family must fail, not name a band a
    threshold's way."""
    if units:
        return {"high": tx("Everything"), "medium": tx("Critical and warnings"), "low": tx("Critical only")}[tier]
    return {"high": tx("High"), "medium": tx("Medium"), "low": tx("Low")}[tier]


def audit_word(stored: Any, family: Optional[str]) -> str:
    """A recorded position in the words of its recorded family. A row that recorded no family (`None`) cannot say which
    family it was made in, so it names both, the band first — "Hepsi · Yüksek" — rather than guess one. A stored value no
    tier is (a retired word, a hand edit) is printed as it was stored."""
    if stored not in SENSITIVITY_TIERS:
        return str(stored)
    if family == "units":
        return word(stored, units=True)
    if family == "threshold":
        return word(stored, units=False)
    return f"{word(stored, units=True)} · {word(stored, units=False)}"
