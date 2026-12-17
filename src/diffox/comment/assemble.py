"""The comment body, built from the fields rather than from a `Finding`.

WHY A SEAM EXISTS HERE AT ALL. Translation replaces three fields (`claim`,
`failure_scenario`, `fix`) and must never touch the fourth (`contradicted_by` is a
verbatim span of the reader's own file), nor the fences, nor the labels, nor the join
marker. `harness/report._message` took a `Finding` and did the scrubbing, the fencing,
the labelling and the joining in one breath, with nowhere to substitute a translated
field. This is that place: fields in, one body out.

IT KNOWS NOTHING ABOUT `Finding`, DELIBERATELY. The translated fields arrive as strings
from a capture row, not as a model object, and a function that insisted on the object
would force the translation path to rebuild one. `harness/report` is what holds a
`Finding` and it is the caller's job to take it apart.
"""
from __future__ import annotations

import re

from diffox.comment.untrusted import strip_markers

#: What the reader is told each quoted block IS. `contradicted_by` used to arrive under
#: `Contradicted by:`, which names a RELATIONSHIP — a reader met a bare fence and could
#: not tell the offending code from the corrected code from something a model invented.
#: This block is the one thing in the whole comment that is not model output.
QUOTE_LABEL = "Quoted from the file, verbatim:"
FIX_LABEL = "Suggested fix:"

#: A line that is a fence and nothing else — what `_fenced` writes, and what
#: `_fix_body` may remove. An info string (```` ```python ````) makes it the
#: model's line rather than ours.
_FENCE_ONLY = re.compile(r"`{3,}")


def without_evidence(blocks) -> list:
    """`blocks` with the verbatim-quote block removed. What a HUMAN reads.

    🔴 THE QUOTE CANNOT BE THE EVIDENCE FOR WHAT THIS PRODUCT IS BEST AT. Measured over
    the 73 findings it has published on its own pull requests: 41 (56%) claim a PROSE–CODE
    MISMATCH — a docstring, comment or test name saying one thing while the code does
    another. That claim is about TWO things disagreeing, and one verbatim span shows ONE
    of them, cut, without its counterpart. In the corpus: a claim that a module docstring
    names a test which does not exist quoted a `def` line; a claim about slot sets across
    two i18n tables quoted a single dict entry.

    AND IT IS REDUNDANT WHERE THE READER IS. The block was designed when findings were
    rendered in a summary far from the code. They are posted INLINE now, on the line in
    question, where GitHub already shows the real code with its neighbours — 45 of the 73
    carried a quote that repeated it, worse.

    NOT REMOVED FROM THE AI-PROMPT BLOCK, and the consumer is why: a model handed that
    block has to FIND the text to edit, so an exact span is an anchor rather than a
    duplicate, and it is not looking at a rendered diff.

    EVERY SPELLING OF THE LABEL, because a finding is rendered in the installation's
    language and matching one would drop the block in English and keep it in Turkish.
    """
    labels = _every_quote_label()
    return [b for b in blocks
            if not any(str(b).lstrip().startswith(label) for label in labels)]


def fix_as_prose(blocks) -> list:
    """`blocks` with a ONE-LINE fix block un-fenced. For a surface that escapes.

    🔴 ONLY CALL THIS WHERE THE BLOCK WILL GO THROUGH `md_block`. The fence in
    `assemble.message` is load-bearing for `rdjson` and `martian`, whose consumers render
    the string with nothing in between; removing it there is a defect this repository has
    already shipped and reverted once. On the escaped surfaces `md_text` neutralises the
    line starts the fence was covering — `#`, `-`, `>` and `1.` each get a zero-width
    space — so the fence has nothing left to do and costs the reader a monospace block
    where a sentence belongs.

    WHY ONE LINE IS THE BOUNDARY, and it is not a guess about whether the model wrote
    code: GFM keeps the line breaks of unfenced text as `<br>` but DROPS the leading
    whitespace of each line. Verified against GitHub's own renderer — `    return 1` came
    back as `return 1`. Indentation is the thing the fence protects, and a single line has
    none. Measured over the 73 published findings: 56 of the fixes are one line.
    """
    labels = _every_fix_label()
    out = []
    for block in blocks:
        body = _fix_body(str(block), labels)
        if body is None or "\n" in body or not body:
            out.append(block)
            continue
        label = next(x for x in labels if str(block).lstrip().startswith(x))
        # TWO BLOCKS, NOT ONE LINE-BREAKED STRING, AND A TEST CAUGHT THE DIFFERENCE.
        # `md_block` caps each PART it renders, and an un-fenced label and field are one
        # part: a `fix` of exactly `MAX_FIX_CHARS` came back with the label eating into
        # its budget and an `…` on the end. Fenced, the field is its own region with its
        # own cap — which is the invariant `md_block`'s docstring states, and splitting
        # here is how the prose path keeps it.
        out.append(label)
        out.append(body)
    return out


def _fix_body(block: str, labels: tuple) -> "str | None":
    """What the fix block SAYS, without its label or its fence. `None` if not one.

    🔴 ONLY THE PAIR `_fenced` WROTE, AND THE FIRST DRAFT DROPPED EVERY FENCE LINE. That
    is wrong precisely because `_fenced` grows its fence to one backtick MORE than the
    longest run inside the field — it is built for a fix that contains a fenced block of
    its own. A `fix` of ```` ```python\nresult = compute()\n``` ```` came back as the bare
    line `result = compute()`, which `fix_as_prose` then read as one line and published as
    prose.

    The pair is recognised by shape, not by length: a first line that is nothing but
    backticks and a last line identical to it. Anything else is returned whole — a block
    that is not fenced at all is a body, not a defect.
    """
    for label in labels:
        if not block.lstrip().startswith(label):
            continue
        rest = block.lstrip()[len(label):].strip()
        lines = rest.split("\n")
        if (len(lines) >= 2 and _FENCE_ONLY.fullmatch(lines[0].strip())
                and lines[-1].strip() == lines[0].strip()):
            lines = lines[1:-1]
        return "\n".join(lines).strip()
    return None


def _every_fix_label() -> tuple:
    """Each language's `x.fix_label`, plus this module's own default.

    The twin of `_every_quote_label`, and separate from it because the two labels are
    dropped by different rules — the quote for being already on the page, the fix for
    being already in the button.
    """
    from diffox.comment.i18n import TABLES  # noqa: PLC0415 - avoids an import cycle

    found = {FIX_LABEL}
    for table in TABLES.values():
        label = table.get("x.fix_label")
        if label:
            found.add(label)
    return tuple(found)


def _every_quote_label() -> tuple:
    """Each language's `x.quote_label`, plus this module's own default.

    Imported from the tables rather than typed out: a language added later would otherwise
    keep the block in exactly the installations nobody reviews in.
    """
    from diffox.comment.i18n import TABLES  # noqa: PLC0415 - avoids an import cycle

    found = {QUOTE_LABEL}
    for table in TABLES.values():
        label = table.get("x.quote_label")
        if label:
            found.add(label)
    return tuple(found)


def _clean(text: "str | None") -> str:
    """A model-written field, stripped and with any marker-shaped string removed.

    🔴 EVERY FIELD, `contradicted_by` INCLUDED. `fingerprint.last_match` takes the LAST
    marker in a body and the summary prints it as the id a reader's `/fp` joins on, so a
    marker forged inside a field would bind that verdict to a finding of the forger's
    choosing — and no text-level check can tell a forgery from the real thing afterwards.
    The quote is verbatim text from a repository we do not own: that is what makes it
    evidence, and also what makes it untrusted.
    """
    return strip_markers((text or "").strip()).strip()


def _fenced(text: str) -> str:
    """`text` inside a fence long enough to survive whatever backticks it contains.

    ALWAYS, at every length. A one-line quote needs it as much as a ten-line one:
    markdown reinterprets a line by its first character, and `#`, `-`, `>`, `1.` and `|`
    each do something the finder never asked for. Measured on this project's own pull
    request — a YAML comment rendered as an `<h1>` in the middle of a finding, with the
    rest of the quote falling into an accidental indented code block below it.
    """
    longest = 0
    run = 0
    for ch in text:
        run = run + 1 if ch == "`" else 0
        longest = max(longest, run)
    fence = "`" * max(3, longest + 1)
    return f"{fence}\n{text}\n{fence}"


def _flat(text: str) -> str:
    """Whitespace collapsed and case dropped, for comparing one string against another.

    A fence reflows nothing and a claim wraps, so the same line arrives with a newline
    where the file had a space. Comparing raw would call those different — and the
    population this is measured over is exactly the one where they are the same text.
    """
    return re.sub(r"\s+", " ", text).strip().lower()


def _already_read(quote: str, *shown: str) -> bool:
    """True when the reader has already met this exact text in this comment.

    🔑 MEASURED, AND ON FINDINGS ALREADY ON DISK. 98 of 980 quote-carrying published
    findings across 122 stored runs — 10.0% — print the offending text twice: the claim
    quotes it INSIDE itself and the evidence fence repeats it verbatim underneath. A
    deterministic gate is settled by replaying stored findings, never by an A/B, and this
    one cost nothing to answer exactly.

    NO LENGTH FLOOR, because the question does not have one. The shortest measured case
    is `return false` under a claim reading "...both the branch and the statement
    following it unconditionally return `false`", and it is as redundant as the 251-char
    SCSS block at the other end. A floor would be a number with no failure behind it.

    THE COMPARISON IS AGAINST WHAT IS BEING RENDERED, which is what makes it right on the
    translated path too. The quote never goes to a translator — it is a span of the
    reader's own file — so an English quote sits under Turkish fields, and judging it
    against the SOURCE claim would suppress a string this reader has never seen. The
    fields passed in are the ones they will read.
    """
    flat = _flat(quote)
    return bool(flat) and any(flat in _flat(text) for text in shown if text)


def message(*, claim: str, failure_scenario: "str | None" = None,
            contradicted_by: "str | None" = None, fix: "str | None" = None,
            fingerprint: "str | None" = None,
            quote_label: str = QUOTE_LABEL, fix_label: str = FIX_LABEL) -> str:
    """The finding as one comment body.

    `fingerprint` is the twelve hex characters of the capture fingerprint, or nothing:
    a finding with no cross-run identity is published without an id rather than with an
    invented one.

    THE LABELS DEFAULT TO ENGLISH AND THE CALLER MAY REPLACE THEM. They are the one part
    of a translated finding that is not the model's words and not the reader's file, so
    they are ours — and being ours is what makes localising them our job. The first
    hosted comment assembled this way shipped Turkish findings under an English
    `Quoted from the file, verbatim:`.
    """
    parts = [_clean(claim)]
    scenario = _clean(failure_scenario)
    if scenario:
        parts.append(scenario)
    quote = _clean(contradicted_by)
    remedy = _clean(fix)
    # THE EVIDENCE STAYS WHEREVER IT IS EVIDENCE — 85.5% of the population — and goes
    # only where it is a second printing of a string already on the page. What the block
    # is FOR survives this: it is the one part of the comment that is not model output,
    # and removing a repetition is not removing the proof.
    if quote and not _already_read(quote, claim, failure_scenario or "", remedy):
        parts.append(f"{quote_label}\n{_fenced(quote)}")
    if remedy:
        # UNCONDITIONALLY, AND `_fenced_if_multiline` IS THE REASON — it stood here once
        # and was removed because a one-line fix beginning with `#`, `-`, `>`, `1.` or `|`
        # reinterprets as a heading, a list, a quote or a table. THIS STRING HAS TWO KINDS
        # OF CONSUMER and only one of them can protect itself: `rdjson` and `martian` hand
        # it to a renderer raw, so here the fence is the only guard there is. The surfaces
        # that DO escape — the inline comment and the summary — undo it for a single line
        # through `fix_as_prose`, where `md_text`'s own line-start guards take over.
        parts.append(f"{fix_label}\n{_fenced(remedy)}")

    # LAST, so it can never fall inside a fence: `fingerprint.last_match` takes the last
    # marker in the body, and one swallowed by a fence would hand the reader an id that
    # is not the one their verdict joins on.
    if fingerprint:
        parts.append(f"<!-- diffox:f={fingerprint} -->")
    return "\n\n".join(parts)
