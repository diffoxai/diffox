"""The thumb on the review comment: how it is counted, and what its absence means.

WHY THIS IS NOT IN `outcome.py`. That module holds the VERDICT grammar — `/fp`,
`/wontfix`, `/fixed` — and the rule that a dismissal without a written reason is refused.
A reaction is deliberately none of those: it says a review was or was not useful and says
nothing about WHICH rejection it was, so it can never be minted into an `Outcome`. Two
modules keep that distinction where a reader will meet it.

WHY IT IS IN THE WHEEL AT ALL. It was born in a script outside the package, which did
not ship — `pyproject.toml` includes `diffox*` and `eval*` and nothing else. The
comment surface (`diffox.comment.summary`) was used by BOTH transports then: the
Actions path and the hosted worker. So the moment the summary started asking for a
thumb, the hosted half was printing "we read it" with no reader inside its own wheel.
This module is that reader — the same move, for the same reason, that brought the
verdict markers into the wheel on 2026-08-25. The Actions half retired with
`review-pr.yml` on 2026-09-13, and with it `summary_reaction`, the one reader that
found the summary by its mark; the hosted one reads the id the handler recorded.

THE COUNT IS REVIEW-LEVEL AND CANNOT BE MADE FINER. GitHub attaches a reaction to a
COMMENT, and our comment carries every finding of the review, so a 👍 on it is a verdict
on the review and names no finding. Resolving it through the per-finding path would be
worse than imprecise: the summary body holds one `<!-- diffox:f=… -->` per finding and
`fingerprint.last_match` takes the LAST, so the click would be credited, silently, to
whichever finding happened to render last.
"""
from __future__ import annotations

#: The two contents `f.thumbs` asks for. GitHub serves eight; a `rocket` is enthusiasm
#: and not a verdict, and admitting it would make this field and the per-finding buckets
#: answer different questions under one name.
UP = "+1"
DOWN = "-1"

def count_contents(listing) -> "dict | None":
    """GitHub's reactions listing collapsed to `{content: count}`, or None if unreadable.

    TWO STEPS, NOT ONE, and the seam is where the two transports differ. The Actions
    collector already owned this counting inside its own `reactions_for` closure and its
    six tests inject the COUNTED shape; the hosted worker gets the raw listing back from
    GitHub. So the listing→counted step lives here for the caller that needs it, and
    `thumbs` below takes the counted shape both can produce.

    `None` in, `None` out: a failed request must not read as "nobody reacted".
    """
    if listing is None:
        return None
    counted: dict[str, int] = {}
    for item in listing or []:
        content = item.get("content") if isinstance(item, dict) else None
        if content:
            counted[content] = counted.get(content, 0) + 1
    return counted


def thumbs(counted) -> dict:
    """`{"up": int, "down": int}` from `{content: count}`, or `None` counts if unreadable.

    An absent measurement is `None` and never `0` — the rule this repository states for
    every field that stands in for something nobody said.
    """
    if counted is None:
        return {"up": None, "down": None}
    return {"up": int(counted.get(UP) or 0), "down": int(counted.get(DOWN) or 0)}


