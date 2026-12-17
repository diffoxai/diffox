"""One inline comment's body is bounded, because the batch that carries it is not.

🔴 `POST /pulls/{n}/reviews` CARRIES EVERY INLINE COMMENT OF A REVIEW IN ONE CALL and
answers 422 for the BATCH. `comment/placement.py` opens with that sentence about a line
the diff does not contain and decides placement before anything is sent; a body past
GitHub's 65,536 characters is the same refusal for a different reason, and nothing
measured it. The summary has been measured on the string it POSTs since `BODY_LIMIT`
landed (`summary._bounded`); the surface the findings MOVED to had no bound at all — it
rendered `md_block(block)` where `summary._findings_section` renders
`md_block(block, limit=DETAIL_LIMIT)`, the same field through two renderers with one of
them passing the cap.

THE INPUT IS ASSEMBLED BY THE REAL PRODUCER, never by this file's idea of the shape: a
`Finding` through `harness/report._message` and then through `summary._finding_rows`,
which is exactly the path `handler._inline_comments` takes. A fixture the author imagined
proves the author's idea of the schema (`CLAUDE.md`).
"""
from __future__ import annotations

from diffox.comment import summary
from diffox.comment import inline
from diffox.comment.inline import finding_comment
from diffox.comment.summary import BODY_LIMIT
from diffox.comment.untrusted import md_block
from diffox.harness.report import _message
from diffox.models import Category, Finding, Severity

#: `"` escapes to `&quot;` — six characters for one, the widest expansion `html.escape`
#: has and the one `md_text` already records measuring at 2,400 characters out of 400 in.
#: A JSON fixture, a minified bundle and a stack trace are all quote-dense, so this is a
#: shape a reviewed repository supplies rather than one only an attacker would.
_QUOTES = '"'


def _row(scenario: str, *, fix: str | None = None) -> dict:
    finding = Finding(
        file="a.py", line=3, claim="The parser accepts an unterminated string.",
        failure_scenario=scenario, severity=Severity.HIGH, category=Category.CORRECTNESS,
        fix=fix,
    )
    diagnostic = {
        "message": _message(finding, marker=False) + "\n\n<!-- diffox:f=0123456789ab -->",
        "severity": "ERROR",
        "code": {"value": "correctness"},
        "location": {"path": "a.py",
                     "range": {"start": {"line": 3}, "end": {"line": 3}}},
    }
    (row,) = summary._finding_rows([diagnostic])
    return row


def test_a_quote_dense_finding_would_overflow_the_comment_it_is_posted_in(monkeypatch):
    """THE POSITIVE CONTROL, and the assertions below assert nothing without it.

    The bound is REVERTED rather than approximated — `_within` put back to what this
    module did before it existed, every block through `md_block` with no cap — and the
    real `finding_comment` is then measured. One schema-shaped finding is past GitHub's
    limit on its own, with `MESSAGE_LIMIT`, `CLAIM_LIMIT` and every per-field cap
    respected, which is what makes this a bound that was missing rather than a cap set
    too high.
    """
    # BOTH HALVES OF THE BOUND, PUT BACK: no per-field cap on a block, and no room to
    # spend — which together are exactly what this module did before `_within` existed.
    monkeypatch.setattr(inline, "_within",
                        lambda detail, room: [md_block(block) for block in detail])
    monkeypatch.setattr(inline, "BODY_LIMIT", 10 ** 9)

    body = finding_comment(_row(_QUOTES * (summary.MESSAGE_LIMIT + 4_000)),
                           marker="0123456789ab",
                           settings_url="https://example.invalid/settings")

    assert len(body) > BODY_LIMIT, len(body)


def test_the_body_stays_inside_the_limit_and_keeps_its_marker():
    """The bound is spent on the PARTS, so the marker survives it.

    A cut taken off the result would take the trailing `<!-- diffox:f=… -->` with it —
    the key a re-review dedupes on, a typed verdict is resolved through and a
    reaction is counted against — so a body that fits and cannot be joined would be a
    worse defect than the one this closes.
    """
    body = finding_comment(_row(_QUOTES * (summary.MESSAGE_LIMIT + 4_000)),
                           marker="0123456789ab",
                           settings_url="https://example.invalid/settings")

    assert len(body) <= BODY_LIMIT, len(body)
    assert body.endswith("<!-- diffox:f=0123456789ab -->"), body[-200:]
    # 🔴 A SEARCH FOR `…` OVER THE BODY STOOD HERE AND PROVED NOTHING. The input is
    # `MESSAGE_LIMIT + 4_000` characters, so `_finding_rows` cuts it and appends `"\n\n…"`
    # ITSELF — the ellipsis is a block of the INPUT before `finding_comment` runs, and a
    # `_within` that dropped nothing would leave it in the body all the same. `CLAUDE.md`
    # names the shape: a search over a FILE standing in for a claim about a LINE.
    #
    # THE CLAIM SIMPLY DOES NOT BELONG HERE, AND THE FIRST REPAIR MISSED THAT TOO: it
    # counted rendered lines instead, which is 1 whether the block was capped at
    # `DETAIL_LIMIT` or emitted whole. What this test is named for is the length and the
    # marker; that `_within` drops and says so is asserted where the decision is made —
    # `test_within_drops_whole_blocks_and_says_so`.


def test_the_bound_does_not_depend_on_summary_s_own_input_cap(monkeypatch):
    """A PER-BLOCK CAP ALONE IS A MARGIN, AND THE MARGIN IS SOMEBODY ELSE'S CONSTANT.

    `md_block`'s `limit` bounds ONE block; the number of blocks is the reviewed
    repository's to choose, and what stops that product from crossing 65,536 today is
    `summary.MESSAGE_LIMIT` cutting the input — a constant derived from the
    finder's schema, for a different reason, in a different module. Measured at
    `limit=DETAIL_LIMIT` and nothing else, the worst shape reaches about 64.5k: under the
    limit by under a thousand characters, which is a coincidence of two unrelated numbers
    rather than a bound. This project has already shipped one defect that held only
    because two independent settings happened to agree.

    So the assertion is the one that separates the two mechanisms: raise the INPUT cap and
    the per-block arm goes over while the budgeted one does not. Nothing else moves.
    """
    scenario = "\n\n".join([_QUOTES * 128] * 200)
    monkeypatch.setattr(summary, "MESSAGE_LIMIT", 40_000)

    # THE CONTROL: the same renderer with the budget replaced by the per-block cap alone.
    # Scoped, so the assertion under it measures the shipped function and not a leftover.
    with monkeypatch.context() as per_block_only:
        per_block_only.setattr(
            inline, "_within",
            lambda detail, room: [md_block(block, limit=summary.DETAIL_LIMIT)
                                  for block in detail])
        per_block = finding_comment(_row(scenario), marker="0123456789ab")
    assert len(per_block) > BODY_LIMIT, len(per_block)

    body = finding_comment(_row(scenario), marker="0123456789ab")

    assert len(body) <= BODY_LIMIT, len(body)
    assert body.endswith("<!-- diffox:f=0123456789ab -->"), body[-200:]


def test_an_ordinary_finding_is_not_truncated():
    """THE FLOOR. A bound that cut every comment would pass all three tests above and be
    a worse product than no bound: the cap exists for the shape a repository chooses, not
    for the finding a reader actually reads.
    """
    body = finding_comment(
        _row("With `x = 0` the loop never terminates and the request times out.",
             fix="Guard the zero case before the loop."),
        marker="0123456789ab")

    assert "…" not in body, body
    assert "the loop never terminates" in body
    assert body.endswith("<!-- diffox:f=0123456789ab -->"), body[-200:]


def test_within_drops_whole_blocks_and_says_so():
    """`_within`'s own contract, asserted where the decision is made.

    NOT THROUGH `finding_comment`, and that is the point the first two attempts missed.
    A SCHEMA-CONFORMANT finding never reaches the budget — `summary.MESSAGE_LIMIT` caps the
    input well under the body's own cap, so that even at the six-fold escape it cannot
    fill one — so
    every input that makes the budget bite is one `_finding_rows` has ALREADY marked with
    an `…` of its own, and no search over the assembled body can tell the two ellipses
    apart. The unit that decides has no such ambiguity.

    THE FLOOR IS THE SECOND HALF: given room, nothing is dropped and no `…` is invented.
    Without it a `_within` that returned `["…"]` for every input would pass the first.
    """
    blocks = ["a" * 100, "b" * 100, "c" * 100]

    cramped = inline._within(blocks, room=260)

    assert cramped[-1] == "…", cramped
    assert len(cramped) < len(blocks) + 1, cramped
    assert cramped[0] == "a" * 100, "a kept block is emitted whole, never cut"

    roomy = inline._within(blocks, room=10_000)

    assert roomy == blocks, roomy


def test_within_never_spends_more_room_than_it_is_given():
    """🔴 THE `…` WAS THE ONE PART NOT CHECKED AGAINST THE ROOM. Every kept
    block reserves the room for the line that says the rest was dropped, so only
    the FIRST block can find none — and `_within` printed the line there anyway:
    `room=0` came back as `["…"]`, three characters against a budget of none,
    which is the body past the limit this bound exists to hold.

    EVERY ROOM, from below zero to past all three blocks, so the boundary is
    walked rather than sampled. THE FLOOR: a `…` that fits is still printed —
    without it a `_within` that never said it stopped would pass the walk.
    """
    blocks = ["a" * 100, "b" * 100, "c" * 100]
    whole = sum(len(block) + inline._SEPARATOR for block in blocks)

    for room in range(-5, whole + 10):
        out = inline._within(blocks, room=room)
        spent = sum(len(part) + inline._SEPARATOR for part in out)
        assert spent <= max(room, 0), (room, out)

    cut_only = len(inline._CUT) + inline._SEPARATOR
    assert inline._within(blocks, room=cut_only) == [inline._CUT]


def test_the_last_block_is_not_charged_for_a_cut_that_cannot_follow_it():
    """A `…` announces what came AFTER the block that did not fit, so the last
    block has nothing to reserve for. Charging it the reservation anyway dropped a
    block that fitted and printed a `…` in its place — a comment saying "something
    was cut" about a comment that fitted.

    TWO ROOMS ONE CHARACTER APART, so this is about the boundary and not about a
    `_within` that keeps everything. The first block is one `md_block` CHANGES, so
    the equality is with the real rendering and not with the input: a `_within`
    that stopped rendering would fail here, which the floor above cannot see.
    """
    blocks = [_QUOTES * 20, "b" * 100]
    rendered = [md_block(block, limit=summary.DETAIL_LIMIT) for block in blocks]
    assert rendered[0] != blocks[0], "the control: `md_block` must change this block"
    exact = sum(len(part) + inline._SEPARATOR for part in rendered)

    assert inline._within(blocks, room=exact) == rendered
    assert inline._within(blocks, room=exact - 1) == [rendered[0], inline._CUT]


def test_an_oversized_suggestion_loses_its_button_and_KEEPS_THE_FIX_AS_PROSE():
    """The one part of the head that is the caller's to size, charged like the rest.

    IT WAS OUTSIDE THE BUDGET: the offer reached the body before the room was measured, so
    a long enough one carried the body past the limit on its own. `fix.gate` refuses a
    patch past its own cap today, which is why nothing had been measured over it — and a
    constant in another module, written for another reason, is exactly the kind of
    agreement this bound exists to stop leaning on.

    🔴 AND DROPPING THE BUTTON TOOK THE PROSE WITH IT. The containment filter (retired with
    K11) removed the fix block when the button already said the same thing — "`suggestion`
    of `None` is the … findings with no button at all, where this block is the only remedy
    there is" — and the first version decided the drop locally while still handing it the
    original, so the reader got NEITHER. The first version of this test could not see
    that: it paired a `fix` with an unrelated `suggestion`, so the containment branch never
    ran, and it asserted the prose survived nowhere at all.

    THE SIZE IS CHARGED AGAINST THE ROOM AND NOT AGAINST THE CAP, which is the second thing
    the first version could not tell apart: a suggestion larger than `BODY_LIMIT` is
    refused by any total check whatsoever. This one is SMALLER than the cap and still does
    not fit beside the head and the foot, so only a budget over the remaining room drops
    it.
    """
    fix = "guard(x)"
    row = _row("With `x = 0` the loop never terminates.", fix=fix)
    oversized = f"{fix}\n" + "#" * (BODY_LIMIT - 200)

    assert len(oversized) < BODY_LIMIT, "the offer must be refused by the ROOM, not the cap"

    # THE LABEL IS DERIVED FROM THE ROW, never written out here: `report._message` chooses
    # it and a second spelling in this file would go stale the day that one moves. Counted
    # at TOP LEVEL — the AI-prompt fold carries the whole row again, indented, so a bare
    # substring search would find the fix there whatever the renderer did with the block.
    label = "\n" + row["detail"][-1].split("\n")[0] + "\n"

    body = finding_comment(row, marker="0123456789ab", suggestion=oversized)

    assert len(body) <= BODY_LIMIT, len(body)
    assert "```suggestion" not in body
    assert body.count(label) == 1, "the button went; the prose it duplicated is the remedy"
    assert body.endswith("<!-- diffox:f=0123456789ab -->"), body[-200:]

    # THE FLOOR, AND IT IS TWO-SIDED. A conformant offer still gets its button — without
    # this, dropping every suggestion would satisfy the assertions above — AND the prose it
    # duplicates is still removed, which is what K11's drop is for and what a blanket
    # `None` would quietly undo.
    ok = finding_comment(row, marker="0123456789ab", suggestion=f"{fix}\n")

    assert f"```suggestion\n{fix}" in ok, ok
    assert ok.count(label) == 0, "with the button printed, the prose is the second copy"
