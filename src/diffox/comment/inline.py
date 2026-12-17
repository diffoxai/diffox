"""One finding, as the comment GitHub draws under its own diff hunk.

WHY THIS IS NOT THE SUMMARY'S RENDERING. On the summary a finding has to say WHERE it is:
the reader met it in a list and needs a way back to the code. Inline it is already there —
GitHub puts the hunk above the comment — so the path and the line would be the same fact
twice, on a surface whose measured problem is that 64% of the body was not a finding.

WHAT IS SHARED IS THE BADGES, and deliberately through one module: two renderers would
drift, and the drift would be a reader meeting one finding described two ways in one pull
request.

THE MARKER GOES LAST and carries the FULL fingerprint. It is what makes the comment
joinable three ways: the dedupe on a re-review reads it, the handler resolves a typed
verdict through it, and a per-finding reaction is counted against the comment it
identifies. Six characters are what a reader types; twelve are what a machine joins on.
"""
from __future__ import annotations

import html

from diffox.comment.badges import badges
from diffox.comment.i18n import t
from diffox.comment.assemble import (_every_fix_label, _fix_body, fix_as_prose,
                                     without_evidence)
# NO CYCLE: `summary` does not import this module, which is the same fact the lazy
# `_ai_prompt` import below already rests on. Both caps are TAKEN rather than repeated:
# `DETAIL_LIMIT` is the cap `summary._findings_section` already applies to these same
# blocks, and `BODY_LIMIT` is GitHub's own cap on a comment body — see `_within` for what
# each one closes and for what their absence cost.
from diffox.comment.summary import BODY_LIMIT, DETAIL_LIMIT, PATH_LIMIT, _blob_url, claim_limit
from diffox.comment.titles import TITLE_MAX
from diffox.comment.untrusted import md_block, md_code, md_text


#: What a dropped block leaves behind. NOT TRANSLATED, for `summary._bounded`'s reason:
#: `md_block` already marks a truncation with a bare `…` and this layer has no sentence
#: to add in either language.
_CUT = "…"

#: What one block costs beyond its own characters: the newline joining it to what came
#: before, and the blank line after it that keeps two fences apart.
_SEPARATOR = 2


def _foot(*, marker: "str | None", settings_url: "str | None") -> list[str]:
    """The ask and the marker — the last two lines of every inline comment.

    🔴 THE ASK, WHERE THE THING IT IS ABOUT IS. The scanner has been reading per-finding
    reactions all along — `thumbs` walks `pulls/comments` as well as `issues/comments`,
    and findings have had theirs read — and in the product's whole life it has collected
    ZERO, because the nudge lived only on the summary and a reader never learned that
    reacting to a FINDING did anything.

    BELOW the fold's substance and above the marker: it is the smallest thing on the
    comment and it must not come before what it is asking about.

    AND THE SETTINGS, ON THE SAME LINE. Every competitor's inline comment links to its own
    dashboard ("Configure here", "settings / rules"); ours told a reader nothing about
    where this installation's settings are. The link is the console's page for THIS
    installation, and it is absent — not invented — when the renderer has no console to
    name (the CLI).

    THE PROMPT FOLD IS NOT HERE, AND THIS PARAGRAPH USED TO SAY IT WAS. The fold is
    `finding_comment`'s, printed directly above these two lines and dropped whole when the
    budget will not hold it — so a docstring describing it here was describing code that
    had moved, which is the rot `CLAUDE.md` keeps a status claim out of prose for.

    WHAT IS HERE IS NEVER A CASUALTY. These two lines are a few dozen characters and are
    what a reader acts through; the fold carries the claim and the detail VERBATIM inside a
    fence and therefore grows with the finding, which makes it the part worth dropping
    instead. That casualty order is `_ai_prompt`'s own — "on a comment long enough to be
    cut, losing the prompt is the right casualty" — and on the summary `_bounded` already
    delivers it by cutting from the end.
    """
    out: list[str] = []
    ask = [t("f.thumbs")]
    if settings_url:
        ask.append(f'<a href="{html.escape(settings_url, quote=True)}">'
                   f'{t("x.settings")}</a>')
    out += ["", f"<sub>{' · '.join(ask)}</sub>"]

    if marker:
        # LAST, so no fence can swallow it.
        out += ["", f"<!-- diffox:f={marker} -->"]
    return out


def _within(detail: list, room: int) -> list[str]:
    """The detail blocks that fit, rendered, with a `…` line when one did not.

    🔴 ONE BODY OVER THE LIMIT LOSES EVERY OTHER FINDING'S COMMENT, and nothing bounded
    this one. `POST /pulls/{n}/reviews` carries every inline comment of a review in ONE
    call and answers 422 for the BATCH — `comment/placement.py` opens with that sentence
    about an unplaceable LINE, and a body past GitHub's 65,536 characters is the same
    refusal for a different reason. This module rendered `md_block(block)` where
    `summary._findings_section` renders `md_block(block, limit=DETAIL_LIMIT)`: the same
    field through two renderers, one of them passing the cap. MEASURED on the shipped
    renderer, one finding whose `failure_scenario` is quote-dense (`"` escapes to six
    characters): **65,643** characters, with `MESSAGE_LIMIT`, `CLAIM_LIMIT` and every
    per-field cap respected. The summary has been measured on the string it POSTs since
    `BODY_LIMIT` landed (`summary._bounded`); the surface the findings MOVED to had
    nothing.

    AND THE PER-FIELD CAP ALONE WOULD ONLY HAVE BEEN A MARGIN. It bounds ONE block; the
    number of blocks is the reviewed repository's to choose, and what holds that product
    under the limit today is `summary.MESSAGE_LIMIT` cutting the INPUT — a
    constant derived from the finder's schema, for an unrelated reason, in another module.
    At `limit=DETAIL_LIMIT` and nothing else the worst shape reaches about 64.5k: under by
    under a thousand characters, which is two numbers happening to agree rather than a
    bound. So the room is spent as a budget, and `finding_comment` charges the prompt fold
    against the same one.

    A BUDGET OVER THE PARTS, NOT A CUT ON THE RESULT — `md_block`'s own argument, one
    level up: a cut could land between an opening fence and its closer, leaving the
    opener unclosed so everything after it reads as code. Whole blocks are dropped
    instead, so what is emitted is always a complete block.

    `room` GOING NEGATIVE IS A REAL SHAPE and not an argument error: every block is then
    dropped and the reader is left the claim, the ask and the marker — the parts a bound
    may never cut, because they are what the reader acts through and what every later
    reading of this comment joins on.
    """
    out: list[str] = []
    spent = 0
    for i, block in enumerate(detail):
        rendered = md_block(block, limit=DETAIL_LIMIT)
        # THE SEPARATORS AND THE `…` ARE CHARGED TOO. A budget that counted only the
        # blocks would be wrong by two characters a block, and the one thing it must
        # never do is spend the room it reserved for the line that says it stopped.
        #
        # BUT ONLY WHILE A `…` COULD STILL FOLLOW. The last block has nothing after it to
        # announce, and charging it the reservation dropped a block that fitted and
        # printed a `…` in its place.
        after = len(_CUT) + _SEPARATOR if i < len(detail) - 1 else 0
        if spent + len(rendered) + _SEPARATOR + after > room:
            # 🔴 AND THE `…` HAS TO FIT TOO. Every kept block reserved its room, so only
            # the FIRST can find none — a `room` smaller than the line's own cost, or
            # below zero — and printing the line there anyway carried the body past the
            # limit this function exists to hold.
            if spent + len(_CUT) + _SEPARATOR <= room:
                out.append(_CUT)
            break
        out.append(rendered)
        spent += len(rendered) + _SEPARATOR
    return out


def where_link(row: dict, repo: "str | None", sha: "str | None") -> "str | None":
    """The line a finding is about, as the first line of its comment on the FILE: `file:line` linked to that line of the
    file at the reviewed commit — or `None` when the finding names no line.

    A COMMENT ON A LINE IS DRAWN UNDER ITS HUNK, so it needs no such line; a comment on the file stands under the file's
    header with nothing over it, and the line the finding is about is a line the diff does not print. The link is
    `_blob_url`'s, the one the summary's own prose and index use. When it cannot be named (no commit, or a path over
    `PATH_LIMIT`) the same words stand without a link: never an invented address."""
    path, line = row.get("path"), row.get("line")
    if not (isinstance(path, str) and path and isinstance(line, int) and not isinstance(line, bool) and line > 0):
        return None
    text = f"`{md_code(path, limit=PATH_LIMIT)}:{line}`"
    url = _blob_url(repo, sha, path, line)
    return f"[{text}]({html.escape(url, quote=True)})" if url else text


def finding_comment(row: dict, marker: "str | None" = None,
                    suggestion: "str | None" = None,
                    settings_url: "str | None" = None,
                    line_link: "str | None" = None) -> str:
    """The body of one inline review comment.

    `line_link` IS `where_link(row, repo, sha)`, passed for a comment on the FILE that is about a line (`handler.
    _inline_comments`): it OPENS the body, because nothing else on a file comment says which line it means. It is charged
    to the same budget as every other part.

    `row` is a `summary._finding_rows` row: the same shape both surfaces read, so a field
    added for one arrives in the other rather than being derived twice.

    `suggestion` is a replacement for the lines this comment is anchored to, already past
    `fix.gate`. When the body has room for it — the budget below drops it WHOLE when it
    has not — it is rendered VERBATIM inside a ```suggestion fence, not through
    `md_text`, which rewrites every backtick into `ˋ` and would put that character into
    the reader's source file. There is nothing to escape: what a fence protects against
    is markdown injection, and the only thing that could break out is a fence run, which
    the gate refuses at any indentation.
    """
    out = ([line_link, ""] if line_link else []) + [badges(row)]
    if row.get("title"):
        # BOLD, ONE LINE, ABOVE THE CLAIM — what the eye lands on in the Files tab. Every
        # competitor read on 2026-09-04 opens a finding this way; ours opened with two
        # shields and a sentence. Absent when nobody wrote one, and the claim is then
        # the first line as it always was.
        out.append(f"**{md_text(str(row['title']), limit=TITLE_MAX)}**")
    # THE CLAIM'S CAP IS THE SUMMARY'S (`summary.claim_limit`): a comment GitHub refuses for length is a finding nobody sees,
    # and the limit belongs to the finding rather than the surface — so one row gets one cap on both.
    out.append(md_text(row.get("claim") or t("f.no_claim"), limit=claim_limit(row)))

    # THE QUOTE LEAVES WHAT A HUMAN READS — see `assemble.without_evidence` for the
    # two measurements that decided it. The AI-prompt block keeps it.
    # BUILT NOW, PRINTED LAST — see `_foot`. The marker it ends with is what a re-review
    # dedupes on, what a typed verdict is resolved through and what a reaction
    # is counted against, so it is the one part of this body a bound may never cut; that
    # is why the bound below is spent on the parts and not taken off the result.
    foot = _foot(marker=marker, settings_url=settings_url)
    room = BODY_LIMIT - len("\n".join(out)) - len("\n".join(foot)) - 2 * _SEPARATOR

    # BETWEEN THE EVIDENCE AND THE EXPLANATION, and it used to lead both. It sat "above the
    # fold, because a collapsed action is a button nobody sees" — from when the detail was
    # a fold; it has been prose since 2026-09-05, so nothing below it is hidden any more.
    # What the order has to serve now is the decision in front of the button: a reader
    # judges whether the claim holds BEFORE committing a patch for it, and the evidence
    # for that is the failure scenario, which printed under the patch. So: claim, scenario,
    # the button — and the fix prose only where there is no button (see `_emit(remedy)`).
    # GitHub draws it from the info string; the commit is the READER'S, under their name —
    # which is why the label says so rather than implying we are about to write to their
    # branch.
    #
    # 🔴 AND IT WAS THE ONE PART OUTSIDE THE BUDGET. It reached `out` BEFORE the room was
    # measured, so a long enough offer left a negative room — every other part dropped —
    # and still carried the body past the limit on its own. What holds it under today is
    # `fix.gate.MAX_CHARS`, a constant in another module for an unrelated reason: the same
    # two-numbers-happen-to-agree this bound exists to stop leaning on.
    #
    # DROPPED WHOLE AND NEVER TRUNCATED. A ```suggestion``` block is a ONE-CLICK REPLACEMENT
    # of the reader's own lines, so half a patch behind that button writes broken code into
    # their file — worse than every outcome this bound is about. Losing the button and
    # keeping the comment is the downgrade `placement.covers` already applies wherever the
    # anchor cannot carry a replacement.
    #
    # 🔴 `offered` IS THE DECISION, AND WHAT FOLLOWS READS IT RATHER THAN RE-DERIVING IT: the remedy prose is
    # printed only when no button was (K11, below). Deciding the drop locally and still treating the original
    # `suggestion` as the answer left the reader with NEITHER — no button, and the prose stripped because a
    # button that was never printed "already carries it".
    offered = None
    offer: list[str] = []
    if suggestion:
        offer = ["", t("f.suggestion"), "", "```suggestion", suggestion, "```"]
        cost = len("\n".join(offer)) + _SEPARATOR
        # RESERVED NOW, PRINTED AFTER THE SCENARIO: the budget still decides the button
        # before any prose can spend its room, which is the order its argument above needs.
        if cost <= room:
            room -= cost
            offered = suggestion
        else:
            offer = []

    detail = without_evidence(list(row.get("detail") or []))
    # THE FIX NEEDS NO FILTER OF ITS OWN (K11): with a button offered the whole remedy is dropped below, and
    # without one it is the only remedy there is.
    # SPLIT BEFORE `fix_as_prose`, which turns a one-line fix block into TWO blocks (the
    # label, then the sentence) that `_fix_body` no longer recognises as one.
    labels = _every_fix_label()
    evidence = [b for b in detail if _fix_body(str(b), labels) is None]
    remedy = [b for b in detail if _fix_body(str(b), labels) is not None]

    def _emit(blocks: list) -> None:
        """Blocks as prose, under the shared budget. `md_block`, NOT `md_text`, because
        `report._message` fences the evidence and the fix and `md_text` rewrites every
        backtick; and `_within`, because on this surface one body over GitHub's limit costs
        every other finding's comment in the batch."""
        nonlocal room
        kept = _within(fix_as_prose(blocks), room)
        if not kept:
            return
        out.append("")
        for block in kept:
            out.append(block)
            out.append("")
            room -= len(block) + _SEPARATOR
        out.pop()

    # 🔴 THE DETAIL IS PROSE, NOT A FOLD, 2026-09-05 — and the three typed verdicts that
    # used to ride in it left the body the same day.
    _emit(evidence)
    out += offer
    # 🔴 ONE FIX PER COMMENT (2026-10-08, the comment from scratch, K11). With a button offered, the
    # finder's remedy prose printed under it too, and once the two disagreed — the button changed the
    # code, the prose said no code change was needed. A comment arguing with itself is the one a reader
    # stops trusting. The button IS the fix; the finder's own words stay in the summary's prompt fold,
    # which carries every finding's detail. Without a button the prose is the only remedy and stays.
    if not offered:
        _emit(remedy)

    # ONE CLOSED FOLD FOR A FINDING NO BUTTON REACHES — the block the summary carries
    # for every finding, narrowed to this one. (It said "FOR EVERY FINDING" until the
    # branch below stopped printing it under a button, and a sentence the diff beside it
    # falsified is how the next reader puts the third copy back. Reported by this
    # reviewer on the pull request that introduced it.)
    # The prompt sits on the finding itself. On the summary alone, a reader fixing ONE
    # finding from the Files tab had to go back to the Conversation tab and pick their
    # item out of a six-item block.
    # A template writes it — zero calls — and it ships closed, so a reader who does not
    # open it meets one line. `row` is handed over whole, quote and all, because a model
    # has to FIND the text to edit (see `assemble.without_evidence`).
    #
    # 🔴 AND NOT AT ALL WHEN THE BUTTON ABOVE ALREADY CARRIES THE FIX. The fold hands a
    # model the instructions for a change the reader can commit in one click, so one fix
    # shipped three times on one comment: the ```suggestion``` fence, this block, and the
    # summary's own copy of this block. The remedy prose above follows the same policy
    # — do not print a string the reader has already met on this page — and this was
    # the one block that escaped it, because it is assembled after the filters rather
    # than passed through them.
    #
    # NOTHING GOES WITH IT. What the fold carries beyond the patch is the instruction to
    # a model NOT to change the code when the claim does not hold, and that sentence
    # exists for the agent path this branch removes; the reader's own way out is the
    # 👍/👎 below, which is on every comment either way. (This paragraph said the
    # fingerprint's exit `/fp <id>` rode inside the fence. It has not since the verdict
    # grammar left the product on 2026-09-05, and `test_inline.py`'s fold test asserts
    # `"/fp" not in inside` — a comment falsified by a change in another file, which is
    # what the rule against recording status in prose is about.)
    #
    # A FINDING WITH NO BUTTON KEEPS ITS FOLD, and most of the reasons it has none are
    # not "the patch was wrong": a range conflict, an id this review cannot resolve, a
    # synthesiser that came back empty, the stage switched off — or an offer the budget
    # above could not hold. For those the fold is the only path this comment offers from
    # the finding to a change, which is why the test is `offered` and not `suggestion`:
    # the button that was PRINTED, the same decision the remedy prose above reads, for
    # the same reason.
    #
    # AND ONLY IF WHAT IS LEFT WILL HOLD IT. It carries the claim and the detail
    # VERBATIM inside a fence, so it grows with the finding exactly as the detail does —
    # leaving it out of the budget would have made the budget describe part of the body
    # and bound none of it, which is the shape `md_block` was already repaired for one
    # layer down. Dropped WHOLE rather than cut: half a fenced prompt is a fence nobody
    # closes.
    if not offered:
        from diffox.comment.summary import _ai_prompt  # noqa: PLC0415 - no cycle: summary does not import this module

        prompt = _ai_prompt([row], heading=t("x.prompt_open_one"))
        if prompt and len("\n".join(prompt)) + _SEPARATOR <= room:
            out += [""] + prompt

    out += foot
    return "\n".join(out).strip()

