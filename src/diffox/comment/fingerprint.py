"""The marker that joins a published finding to everything said about it, in ONE place.

`harness/report` prints `<!-- diffox:f=<12 hex> -->` on every alert, and three readers
join on it: the comment renderer (which prints the six-character id beside a finding), the
outcome collector (which matches `/fp 9fbe35` typed in a conversation comment), and the
translator (which must attach a translated finding to the right one). Each had written the
pattern out by hand, and a fourth copy was about to be added with a DIFFERENT pattern
entirely — `^id:\\s*([0-9a-f]{6,})`, which matches nothing this project emits and would have
translated zero findings while reporting success.

`CLAUDE.md`: where the same derivation is written by hand in several places, the duplication
IS the defect. The prefix length is here too, because "six characters" is a fact about the
join key rather than about any one reader — and two readers disagreeing about it would drop
every verdict silently, which is how the outcome store lost 37% of its rows once.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Iterable

from diffox.comment.untrusted import strip_markers

#: 🔴 BOTH SPELLINGS, AND ONLY ONE IS WRITTEN. `proofread` became `diffox` on 2026-08-30
#: and the marker went with it — but a marker is not a name, it is an IDENTIFIER IN TEXT
#: ALREADY PUBLISHED. Measured on the live installation the hour it shipped: many published
#: findings carrying `proofread:f=` in comments GitHub still serves, each one a 👍/👎 or a
#: `/fp` verdict that would join to nothing. Reading both is the migration; writing both
#: would be the drift it exists to survive.
#:
#: The old spelling comes out when no live comment carries it, which is a query and not a
#: date somebody picks.
PATTERN = re.compile(r"<!--\s*(?:proofread|diffox):f=([0-9a-f]{12})\s*-->")

#: What `harness/report._message` appends today. Twelve hex characters, always.
SENTINEL = "diffox:f="

#: Every spelling a marker has ever had, for the containment test below.
_SENTINELS = ("diffox:f=", "proofread:f=")


def carries(text: str) -> bool:
    """Does `text` carry a marker of ANY vintage?

    A reader uses this to tell "this comment carries a marker" from "it does not", and a
    body written under the old name is not a body without a marker. A single
    `SENTINEL in body` cannot answer that, which is why the question is a function.
    """
    return any(s in (text or "") for s in _SENTINELS)

#: What a reader sees and types back. Short enough to copy, long enough that a collision
#: inside one review is constructed rather than met — and an AMBIGUOUS prefix is skipped,
#: never guessed.
SHORT = 6


def last_match(text: str) -> str | None:
    """The full twelve-character fingerprint in `text`, or None. Every reader, one rule.

    THE LAST MATCH, NOT THE FIRST, AND THAT IS A SECURITY PROPERTY. `report._message`
    appends our marker after every block the model wrote, so ours is always last. A
    reviewed repository that puts a marker-shaped string in a claim would otherwise
    win the search and bind a reader's `/fp` verdict to a finding of its choosing.

    AND THE LAST-MATCH RULE IS NOT SUFFICIENT ON ITS OWN. What closes the gap is
    `report._message` deleting marker-shaped strings from every field the model wrote, so
    no imitation reaches this function to be ranked. The two halves are one mechanism and
    neither is complete alone.

    🔴 THE REASON GIVEN HERE WAS WRONG TWICE, and the second version is worth recording
    because it read as rigour. It said the gap opens "only for a finding that ANCHORED:
    `report._fingerprint12` returns None for one that did not, the append is skipped, and
    a forged marker inside the claim is then the ONLY match". Measured: `positioning.py`
    keeps the model's snippet when it cannot place it, `finding_fingerprint` hashes file
    + snippet + category, and an unanchored finding therefore carries a marker like any
    other — so the case this paragraph named as the one live hole does not exist. The
    CONCLUSION survived (deletion is what closes it, not last-match), which is exactly
    why nothing caught the premise: a correct answer standing on a false reason.

    The real hole is narrower and still real: a finding whose anchor text is EMPTY gets
    no marker (`report._fingerprint12`), and there a forgery would be the only match.
    Pinned in `tests/harness/test_report.py` rather than argued here.

    The full twelve is what a machine looks a capture row up by; `short_id`
    below is the six a reader sees and types back. Both take the same match, because two
    readers disagreeing about WHICH marker wins is the divergence this module exists to
    prevent — and `resolve_row` had its own first-match search until this was extracted.
    """
    found = PATTERN.findall(text or "")
    return found[-1] if found else None


def short_id(text: str) -> str | None:
    """The six-character id in `text`, or None. One derivation, every reader."""
    full = last_match(text)
    return full[:SHORT] if full else None


def shared(texts: Iterable[str]) -> set[str]:
    """The short ids more than one of `texts` carries: the ids a review cannot tell apart.

    `learn/outcome.finding_fingerprint` hashes file + the first content line of the anchor + category, so two findings
    on one line in one category carry one id, and everything joined by id — a translation, a title, a suggestion —
    is joined to whichever of them the join met last. ONE SET, READ BY EVERY JOIN: the placement's suggestion gate in
    the hosted service and the rows every surface renders (`summary._finding_rows`), so a finding denied a neighbour's
    patch cannot be handed its neighbour's translation.

    `None` IS NOT AN ID: a text with no marker is not counted, or every markerless review would read as a collision."""
    ids = [s for s in (short_id(text or "") for text in texts) if s]
    return {s for s, n in Counter(ids).items() if n > 1}


def twin_key(fid: str, body: str) -> str:
    """The key a finding is joined by when its id is SHARED in its review: the id, and eight hex characters of its own
    text (`body`, the message without its marker).

    🔴 THE ID STAYS WHAT IT WAS, AND ONLY THE JOIN CHANGES. Lite's own category is not in its fingerprint, because the
    model relabels a defect between rounds and an identity that moved with the label lost a third of the findings it
    should have found again (the lite branch's final review, `xround_drift.py`): four of its categories map to one
    engine category (`look/findings`). So a correctness finding and a documentation finding on one line carry one
    id, and the shared-id rule kept both from their translation and their title: English, under a Turkish reader's
    review. The text tells them apart within a review, and both sides of a join can build it: the
    comment reads it off the diagnostic (`join_keys`), the translator off the capture row (`capture_keys`), and the
    two were byte-identical on every stored pair.

    Two findings whose text is the same carry the same key, and the same translation is the right one for both."""
    return f"{fid}~{hashlib.sha256(body.encode('utf-8')).hexdigest()[:8]}"


def join_keys(messages: Iterable[str]) -> list:
    """For each message, the key everything written once per finding (a translation, a title) is joined by: its id when
    no other message of the review carries it, `twin_key` when one does, `None` with no marker. The comment's half;
    `capture_keys` is the translator's. "Shared" is `shared`, the one set every join reads."""
    texts = [text or "" for text in messages]
    dupes = shared(texts)
    keys = []
    for text in texts:
        fid = short_id(text)
        keys.append(None if not fid else twin_key(fid, strip_markers(text).strip()) if fid in dupes else fid)
    return keys


def capture_keys(rows: list) -> list:
    """`join_keys` for capture rows: the same key for the same finding, built from the fields its message was
    assembled from (`assemble.message`, the one assembler) rather than from the message, which a capture row does not
    carry. "Shared" is counted over `rows`, so the caller hands every published row of the review, the population its
    diagnostics are. A row with no fingerprint has no key."""
    from diffox.comment import assemble  # noqa: PLC0415 - the assembler is the comment's, not the marker's

    ids = [(row.get("fingerprint") or "")[:SHORT] or None for row in rows]
    dupes = {fid for fid, n in Counter(fid for fid in ids if fid).items() if n > 1}
    keys = []
    for fid, row in zip(ids, rows):
        if not fid or fid not in dupes:
            keys.append(fid)
            continue
        finding = row.get("finding") or {}
        body = assemble.message(claim=finding.get("claim") or "", failure_scenario=finding.get("failure_scenario"),
                                contradicted_by=finding.get("contradicted_by"), fix=finding.get("fix"))
        keys.append(twin_key(fid, body))
    return keys


