"""One review through the record the way `handler` does it: complete, then settle.

SIX COPIES OF THIS STOOD IN SIX TEST FILES for one afternoon, which is the duplication
`CLAUDE.md` calls the defect: the copy the next reader edits least is the one that rots.
It lives here because `tests/service` is a package and every caller can import it.

TWO CALLS BECAUSE PRODUCTION MAKES TWO, and a helper that made one would be a fixture
agreeing with nothing. `records.complete` records that the engine ran; `records.settle_price`
closes the bill and is the only author of `dollars`' whole figure, `charged_usd` (0: nothing is
charged since cleanup 8d of the own-key program) and `price_version`, the product's tag.
"""
from __future__ import annotations

from typing import Any


def priced(conn: Any, review_id: str, dollars: Any, *, seconds: float = 1,
           calls: int = 1, stages: "dict[str, tuple] | None" = None, book: Any = None,
           **fields: Any):
    """Complete and settle one review at `dollars`; answer the settlement (`pricing.Charge`: its tag and cost).

    `stages` — `{stage: (dollars, calls)}` — is the review whose bill more than the engine
    bought, which is what a real hosted review is: the handler goes on to pay for the
    translation, the finding titles and the suggestion patches, and `Bill.STAGES` names them.
    A caller that passes it owes a split that SUMS TO `dollars`, because `complete` writes
    that figure and `settle_price` overwrites it with `Bill.total()` — two numbers for one
    cost is the disagreement this helper exists to make impossible. The default is the
    engine alone, which is what every caller before `preview_seed` meant.

    `book` is the product's book the review is tagged by; `None` is diffox's (`pricing.NORMAL`).

    `fields` — `funnel`, `partial`, `lens_failures`, `sensitivity`, `selector` — go into
    `records.complete`'s dict beside the cost, as the worker writes them in the same call;
    `complete` refuses a name it does not hold, so a typo here fails rather than vanishing.
    """
    from diffox import pricing  # noqa: PLC0415
    from diffox.service import records  # noqa: PLC0415
    from diffox.service.bill import Bill  # noqa: PLC0415

    records.complete(conn, review_id, {**fields, "dollars": dollars, "seconds": seconds})
    bill = Bill()
    for stage, (amount, stage_calls) in (stages or {"engine": (dollars, calls)}).items():
        bill.add(stage, amount, stage_calls)
    return records.settle_price(conn, review_id, bill,
                                book=pricing.NORMAL if book is None else book)
