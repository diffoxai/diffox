"""Neutralising text that a reviewed repository chose.

WHY A MODULE AND NOT A HELPER IN THE SUMMARY RENDERER: the same neutralisation has to happen
at every site that interpolates model prose, and where the same derivation is written
by hand in several places the duplication IS the defect (`CLAUDE.md`). `fingerprint.py`
is in the tree for that reason.

THE THREAT MODEL IS THE REVIEWED REPO, NOT THE MODEL. The model is ours; its input is
not. A fork PR chooses the diff and the file names, and the text it provokes reaches a
comment we post under our own identity. Reachable without this: a phishing link wearing
our name, a `</details>` that escapes the fold and prints a fake "no issues found"
section, and an `<img>` that exfiltrates the lens system prompts through GitHub's camo
proxy. The forged-marker case is NOT handled here — it is closed where the imitation is
deleted (`harness/report._message`) and where the id is parsed (`fingerprint.short_id`),
because the id is read before anything is rendered.

THIS IS DELIBERATELY NOT AN HTML SANITISER. A sanitiser decides which markup to allow,
and every such decision is a place to be wrong. Here nothing is allowed: `<` cannot
start a tag, no line can open a markdown block, and no link syntax survives. The cost is
that a finding quoting real markup reads with escaped angle brackets, which is legible.

AND THE SECOND COST IS BACKTICKS, WHICH IS WHY THERE ARE THREE FUNCTIONS AND NOT ONE.
`md_text` substitutes EVERY backtick, so inline code in a claim reads as `ˋparse()ˋ`.
That is deliberate and not free: a run of three at the start of a line opens a fence, and
telling a safe run from a dangerous one needs a pairing rule that an unpaired backtick
defeats. The two places where code actually belongs get it back instead — `md_block`
keeps a fence our own renderer wrote and passes its contents through VERBATIM, and
`md_code` is for text that already sits inside a code span, where nothing is parsed at
all. Composing the wrong one over an assembled block is what this module shipped for one
commit: `md_text` rewrote the fences `harness/report._fenced` had just added, and every
finding's evidence and suggested fix rendered as three literal `ˋ` characters.
"""

import html
import re

#: Broad enough to delete an imitation of the marker `harness/report` emits. Never used
#: to PARSE one — `fingerprint.PATTERN` owns that, and is deliberately narrower.
#:
#: 🔴 THE ONLY DEFINITION, and it used to say the opposite. This comment read "kept equal
#: to `harness.report._MARKER_IMITATION` by a test rather than by an import: this file is
#: not in the wheel" — true when the file lived outside the package, and false from the
#: day it moved here. The sentence stayed, the duplicate stayed with it, and a test went
#: on pinning two copies equal for a boundary that no longer existed. `comment/assemble`
#: imports this one and `harness/report` renders through it;
#: `tests/harness/test_report.py::test_the_imitation_pattern_is_defined_ONCE_in_the_tree`
#: is what keeps a second copy from coming back.
#:
#: The engine strips the imitation before the id is ever parsed; this is the second door,
#: for text that reaches a render by another route.
# 🔴 EVERY SPELLING THE PARSER ACCEPTS, and the hole was opened by the fix for the other
# half. `fingerprint.PATTERN` was widened to `(?:proofread|diffox):f=` so that 198
# published findings stay joinable after the rename — and this, the DELETION half of the
# same mechanism, was left matching `diffox:` only. The two are one thing: `last_match`
# takes the LAST marker because ours is appended last, and this is what stops anything
# else from being in the body at all. Demonstrated before the fix: a forged
# `<!-- proofread:f=... -->` inside a model-written claim survived the scrub, and on a
# surface rendered with no marker of ours (`report._message(marker=False)`) it was the
# only candidate — `last_match` returned the FORGER's twelve characters.
#
# `CLAUDE.md`: a gate and the value it selects must search the same set.
#
# `[^<]*?` AND NOT `.*?`: measured quadratic on unclosed openers (dev @ adf67234, 2.9 s
# at 10k); every marker the parser reads carries no `<` inside, so the narrower class
# still covers the parser's set — `test_the_scrub_and_the_parse_search_one_set.py`.
MARKER_RE = re.compile(r"<!--\s*(?:proofread|diffox):[^<]*?-->",
                       re.IGNORECASE | re.DOTALL)


def strip_markers(text: str) -> str:
    """`text` with every marker-shaped string removed — to a FIXPOINT, not in one pass.

    🔴 ONE `sub` IS NOT A SCRUB. `re.sub` replaces NON-OVERLAPPING matches, so
    `<!-- <!-- diffox:a --> diffox:f=deadbeefcafe -->` has no match at its first
    `<!--` (what follows is another `<!--`, not `diffox:`); the INNER marker is what
    matches, and removing it closes the two halves into `<!--  diffox:f=… -->` — a
    valid marker, in the output, written by whoever wrote the field.

    WHAT THAT COSTS is an id. `fingerprint.last_match` takes the LAST marker in a body
    and names the one hole it cannot close on its own — a finding whose anchor text is
    empty carries no marker of ours — then says what does close it: the deletion here.
    Measured on one pull request: with that hole open, a forged `deadbeefcafe` was what the body
    reported as the finding's id.

    IT TERMINATES because every pass that changes anything removes at least a whole
    `<!--…-->`, and the loop stops at the first pass that changes nothing.
    """
    out = str(text)
    while True:
        stripped = MARKER_RE.sub("", out)
        if stripped == out:
            return out
        out = stripped

#: Characters that reinterpret their own line in GitHub-flavoured markdown. Ordered
#: list items (`1.`) are handled by the regex below instead.
#:
#: `~` IS HERE BECAUSE GFM TAKES A TILDE FENCE, and a `~~~` line in a detail block opens
#: one that runs to the end of the comment — swallowing the verdict commands, the rest of
#: the findings and every section below into one code box. That is a stronger outcome than
#: the `</details>` case this module was written for, and it was one character away.
#:
#: `>` is in the list because it IS a line leader, and it is also the one entry that never
#: fires: `html.escape` below has already turned it into `&gt;` by the time this runs. The
#: list describes markdown, not the division of labour — but a reader checking which line
#: neutralises a `>` should be sent to the escape, not here.
#:
#: `_` IS HERE FOR THE REASON `~` IS, AND IT WAS THE LAST SPELLING OF A CONSTRUCT ALREADY
#: IN THE LIST. Three or more underscores at the start of a line is a CommonMark thematic
#: break — the same block `---` and `***` open, both of which this list already caught.
#: Measured before the character was added: `md_text("___")`, `md_text("_____")` and
#: `md_text("  ___")` all came back byte-identical while `---` and `***` were broken, so
#: the one spelling nobody wrote a case for is the one that survived. The module docstring
#: says no line can open a markdown block, and until this character it was not true.
_LINE_LEADERS = "#>-*+|=~_"

_ORDERED = re.compile(r"^(\s*)(\d+)([.)])")

#: Four columns of leading whitespace open an INDENTED code block, with no leader
#: character to catch. A tab counts as four, so the test is on the expanded width.
_INDENT_COLUMNS = 4

#: What GFM autolinks with no syntax at all. Broken with a zero-width space after the
#: scheme rather than by escaping: the reader sees the same characters, and the string
#: stops being a link. `[text](url)` is closed separately, by the `]` substitution below —
#: that one is the worse form, because the reader never sees where it goes.
_AUTOLINK = re.compile(r"(?i)(https?:(?=//)|www\.)")

#: What GitHub turns into a notification or a cross-reference with no syntax at all:
#: `@login`, `@org/team`, `#123`, `owner/repo#123`, and the e-mail autolink. Broken like
#: an autolink — a zero-width space after the sigil — because a fork pull request can make
#: the model repeat any of them and a mention under the App's identity reaches a
#: stranger's inbox. Only a sigil FOLLOWED BY A WORD CHARACTER: `C#` and `#!` are text.
_MENTION = re.compile(r"([@#])(?=\w)")

#: U+200B. Breaks the block-opening syntax without consuming a visible column, so a
#: leading `#` still reads as a `#` to a human and no longer to the renderer.
_ZWSP = "​"

#: U+02CB, a modifier letter rather than a delimiter, and U+2758 for the table column
#: separator. Look-alikes, not escapes: a backslash before a `|` is still one `|`
#: character to a table parser's column count.
_BACKTICK_SUB = "ˋ"
_PIPE_SUB = "❘"

_FENCE_OPEN = re.compile(r"^(`{3,})[^`]*$")

#: 🔴 THE CLOSER TAKES UP TO THREE LEADING SPACES BECAUSE GFM'S DOES. `md_block` passes a
#: region's lines through untouched on the argument that nothing between our opener and
#: our closer can end the block early, and that is only true if this pattern closes on
#: every line GFM closes on. Written at column 0 it did not: `` ```\nx\n  ```\n<img> ``
#: paired the column-0 fences, GFM closed at the indented one, and the `<img>`, a link and
#: an `@org/team` between them reached the page live, under the App's name. A TAB is not
#: accepted: it expands to four columns, and four columns is an indented code line, not a
#: closer. The opener stays at column 0: an indented one is not a region, so it falls
#: through to `md_text` and is escaped, which is the safe direction.
_FENCE_CLOSE = re.compile(r"^ {0,3}(`{3,})[ \t]*$")


def _renderer_opened(lines: list[str], i: int) -> bool:
    """True when line `i` is a fence OUR OWN renderer wrote, judged by what precedes it.

    `report._message` never opens a fence bare: it writes a label line (`Suggested fix:`,
    `Contradicted by:`) and puts the fence on the line under it, and that label is the
    FIRST line of the part, so the line before it is blank or the message starts there.
    Nothing in the shape is claimed about the label's words — the test is that the line
    ends in a colon and opens a part — because the labels live in the engine and this file
    is not in the wheel.

    🔴 AND "NOTHING IS CLAIMED ABOUT THE LABEL'S WORDS" WAS FALSE OF THE COLON, WHICH IS
    A WORD'S LAST CHARACTER. `report._message` writes those labels in ENGLISH and
    `PROOFREAD_LANG` ships `tr`: `change_diagram.translations` handed the whole message to a
    model told to re-word the prose around the fences, and THE LABEL IS PROSE. Measured
    through `summary._finding_rows(translated=...)` on a two-paragraph fix, which is the
    case that needs the anchoring at all — `Onerilen duzeltme:` kept the fence, and
    `Onerilen duzeltme`, `Onerilen duzeltme --` and `Onerilen duzeltme` with an accented
    spelling LOST it: the block split inside the fence and the suggested fix landed on the
    page as `ˋˋˋ` and prose, which is what `md_block`'s own docstring calls "exactly what
    this branch shipped for one commit". So the test is now POSITIONAL ONLY — a non-blank
    line with a blank line before it — and a model's punctuation decides nothing.

    THE COLON WAS DOING ONE OTHER JOB AND POSITION REPLACES IT RATHER THAN DROPPING IT.
    Under the old rule the message's FIRST line could anchor a fence (`i < 2` passed on its
    own), and the measured collapse `claim='text\n```'` failed to anchor only because
    `text` carries no colon. `parts[0]` is always the CLAIM and this renderer never fences
    a claim, so a fenced part always has a blank line before its label: requiring `i >= 2`
    refuses the first part by STRUCTURE, and that case stays closed with no test on words.
    """
    if i < 2 or not lines[i - 1].strip():
        return False
    return not lines[i - 2].strip()


def fenced_regions(lines: list[str], *,
                   anchored: bool = False) -> list[tuple[int, int, str]]:
    """`(open, close, fence)` line indices for every CLOSED fence in `lines`.

    Parsed the way GFM parses it, which is the whole of why the contents can then be
    passed through untouched: the closing line is the first one whose backtick run is at
    least as long as the opening run, so nothing between them can end the block early. A
    fence that is never closed is NOT a region — it would run to the end of the comment,
    which is the outcome being prevented, so it falls back to being escaped as text.

    Shared with `summary._blocks`, which splits `report._message` on the blank line it
    joins its parts with: a blank line inside a fenced quote is not a part boundary, and
    splitting there breaks the pairing this function exists to find.

    🔴 `anchored` IS FOR THAT CALLER, AND IT EXISTS BECAUSE GREEDY PAIRING IS DEFEATED BY
    ONE STRAY FENCE. Across a WHOLE message the first ``` wins: a claim ending in a lone
    ``` pairs with the ``` that opens `Suggested fix:`, so every part between them stops
    being a boundary and the entire message collapses into the claim — measured with
    `claim='text\\n```'` and `fix='do x'`, which returned an EMPTY detail list and an empty
    fold. `has_fix` is true on 97 of 99 findings, so the second fence is nearly always
    there. With `anchored` an opener only counts when `_renderer_opened` says our own
    renderer wrote it, so a fence the MODEL wrote can no longer capture one of ours. It is
    not a safety rule — `md_text` neutralises the stray fence either way — it is what
    keeps the reader's content in the block it belongs to. `md_block` calls this WITHOUT
    the flag: there the question is only whether a fence is closed.

    🔴 AND "A FENCE THE MODEL WROTE CAN NO LONGER CAPTURE ONE OF OURS" IS THE CLAUSE THAT
    USED TO END THAT PARAGRAPH, AND IT IS MEASURABLY FALSE. `_renderer_opened` is a SHAPE
    test — its own docstring says nothing is claimed about the label's words — and the
    model writes the claim, so the model can write the shape. Measured against the rule as
    it now stands: a claim of `a\n\nobserved here:\n```` anchors, captures the fence that
    opens `Suggested fix:`, and reproduces the collapse in full. What `anchored` actually
    buys is NARROWER and is the whole of the true statement: an opener must sit at the
    second line of a part, so a fence in the first part of a message and a fence in the
    middle of a paragraph cannot capture one of ours. The rest of the hole PRE-EXISTS this
    flag — the unanchored scan collapses on the same input — and is not closed here.

    🔴 AND "PRE-EXISTS THIS FLAG" IS NOT THE WHOLE OF IT, BECAUSE THE POSITIONAL OPENER
    TEST IS A STRICTLY LARGER SET THAN THE COLON TEST IT REPLACED. Read alone the sentence
    above says this rule changed nothing here, and it changed something in both directions.
    Six claim shapes ({one paragraph, two} x {colon, no colon, dash}), each ending in a
    stray fence, rendered end to end through `summary._finding_rows` and
    `_findings_section` with a `fix` present so there is a second fence to capture:

        claim shape       colon rule        positional rule (shipped)
        one paragraph     1 of 3 collapses  0 of 3   <- the gain
        two paragraphs    1 of 3 collapses  3 of 3   <- the cost
        total             2 of 6            3 of 6

    SO IT IS A TRADE, AND HOSTILE EXPOSURE IS NOT THE AXIS IT MOVED ON. A repository that
    wants the collapse appends a colon, which was always trivial, so all six shapes were
    reachable under either rule. What regressed is the ACCIDENTAL case: a two-paragraph
    claim that happens to end in a stray fence renders one detail block here and three
    under the colon rule. The trade is taken because single-paragraph claims dominate and
    the gain lands on the path that SHIPS — `PROOFREAD_LANG` is `tr`, the labels are
    translated prose, and a model's punctuation decided the one-paragraph column, which is
    what `_renderer_opened`'s own docstring records.

    AND THE SCAN IS NO LONGER QUADRATIC. It rescanned to end-of-input for every opener it
    could not close — measured on lines of ```a: 2,000 -> 0.13s, 5,000 -> 0.78s,
    10,000 -> 3.17s, 20,000 -> 13.4s, with the caps applied INSIDE `md_text`/`md_block`,
    i.e. after this runs, so nothing bounded what it was handed. `unclosable` is the memo
    that closes it: if an opener of run L found no closer at or past `i`, then no opener of
    run >= L at any later position can find one either, because both the runs and the
    positions it would search are subsets of that failed search.
    """
    out: list[tuple[int, int, str]] = []
    i = 0
    unclosable: int | None = None
    while i < len(lines):
        opened = _FENCE_OPEN.match(lines[i])
        if opened and (not anchored or _renderer_opened(lines, i)):
            run = len(opened.group(1))
            if unclosable is None or run < unclosable:
                for j in range(i + 1, len(lines)):
                    closed = _FENCE_CLOSE.match(lines[j])
                    if closed and len(closed.group(1)) >= run:
                        out.append((i, j, opened.group(1)))
                        i = j
                        break
                else:
                    unclosable = run
        i += 1
    return out


#: `]` immediately before a link form. The inline form is `](`, the reference form `][`
#: and the definition line `]:` — the three the comment at the call site has always named.
#: Written as a lookahead so the bracket itself is kept and only the follower is separated.
_ZWSP_AFTER_BRACKET = re.compile(r"\](?=[(\[:])")

#: A backtick pair on ONE line, with no backtick between them, and with NEITHER delimiter
#: touching another backtick.
#:
#: 🔴 THE LOOKAROUNDS ARE THE COMMONMARK RULE AND AN OLD GUARD CAUGHT THEIR ABSENCE. A run
#: of one backtick opens a span that closes on a run of ONE — a run of two does not close
#: it. Without `(?<!`)` and `(?!`)`, `a ` b `` c` matched from the lone backtick to the
#: first half of the pair, inventing a span CommonMark does not parse and leaving a real
#: backtick loose in the output.
#:
#: The refusal is the conservative direction on purpose: an ambiguous run is left to the
#: substitution, which is what this module does everywhere it cannot be sure.
_INLINE_SPAN = re.compile(r"(?<!`)`([^`\n]+)`(?!`)")

#: A DOUBLE-backtick span with no backtick inside it — ``usage_rows`` — which CommonMark
#: renders exactly as the single-backtick span of the same text. Not ambiguous, and so
#: not the substitution's to take.
#:
#: 🔴 IT WAS, AND THE READER MET `ˋˋusage_rowsˋˋ`. `_INLINE_SPAN` takes single runs only,
#: so both runs of a double span fell through to `_BACKTICK_SUB`: 279 comments on this
#: repository carried the doubled modifier letter, the last on 2026-09-13, and every one
#: was a name the model had quoted correctly and this module had broken. A span that DOES
#: carry a backtick is still refused, which is the conservative direction the paragraph
#: above chose.
_DOUBLE_SPAN = re.compile(r"(?<!`)``([^`\n]+)``(?!`)")


def md_text(text: str | None, *, limit: int | None = None) -> str:
    """`text` rendered inert: no tag, no fence, no link, no block-opening line.

    Returns "" for None and for "" — the caller decides whether an empty field means
    "the model said nothing" or "the field was dropped", and this function must not
    invent a difference it cannot see.

    `limit` IS A CAP ON THE TEXT THE MODEL WROTE, applied BEFORE escaping. It used to be
    applied after, and that made the schema's own comment false in two ways at once: a
    claim of exactly `MAX_CLAIM_CHARS` containing angle brackets was truncated even though
    it respected the schema, and a cut landing inside `&amp;` printed `&a…` on the page.
    The escaped result may therefore be longer than `limit`; what is bounded is the
    PRE-ESCAPE text, which is the quantity the cap is for.

    🔴 THAT LAST CLAUSE READ "what is bounded is what the reviewed repository can make us
    print", AND ESCAPING IS EXACTLY THE STEP THAT MAKES THOSE TWO DIFFERENT. Measured:
    `md_text('"' * 400, limit=400)` returns 2,400 characters, six per quote, so what we
    print is bounded at a MULTIPLE of `limit` and not at `limit`. The sentence above it
    already said the escaped result may be longer; this one then said the opposite two
    lines later, which is the contradiction class this repository chases.
    """
    if not text:
        return ""
    out = strip_markers(text)
    # U+0000 → U+FFFD, which is not a choice: CommonMark §2.3 mandates exactly this
    # substitution, so a NUL that reaches a renderer is undefined output. Before the cap,
    # so the cap counts characters a reader will see. Found while testing the inline-span
    # path below, whose first draft used NUL as a placeholder the input could type.
    out = out.replace("\x00", "\ufffd")
    cut = limit is not None and len(out) > limit
    if cut:
        out = out[:limit].rstrip()
    # THE SPLIT COMES FIRST, before mention-breaking and escaping, AND EVERYTHING BELOW IS WHY.
    # Mentions are broken before escaping: `#` in `&#x27;` would otherwise be matched.
    # 🔴 THE SPLIT COMES FIRST, AND EVERYTHING BELOW IS WHY. CommonMark parses NOTHING
    # inside a code span (§6.1): no tag, no entity reference, no link, no emphasis. So
    # every guard in this function is written for the text BETWEEN spans, and running one
    # over a span's contents is not extra safety — it is damage. `md_code`'s docstring
    # says the same thing about escaping in particular, and said it before this path
    # existed.
    #
    # An earlier draft of this path had the split in the MIDDLE: spans were restored and
    # then the whole string was escaped, bracket-guarded and autolink-guarded again. Two
    # defects followed from that — `dict[&#x27;key&#x27;]` printed at the reader instead
    # of `dict['key']`, and a zero-width space injected into `matrix[0][1]`, which is the
    # very defect this change set exists to remove, reintroduced one layer in.
    parts = _INLINE_SPAN.split(_DOUBLE_SPAN.sub(r"`\1`", out))
    for i, part in enumerate(parts):
        if i % 2:
            # INSIDE a span. `md_code` takes text that has NOT been escaped — that is its
            # contract — and removes the three things a span cannot survive: a backtick,
            # which closes it early, a newline, which ends the line it lives on, and a
            # pipe, which splits a table cell. Nothing else has to be done, because
            # nothing else is parsed here. An empty pair is not a name: it goes back as
            # the substitution, like any other unpaired backtick.
            inner = md_code(part)
            parts[i] = f"`{inner}`" if inner else _BACKTICK_SUB * 2
            continue
        # OUTSIDE every span, where all of it is parsed and all of it is a threat.
        # Break mentions BEFORE escaping: `#` in `&#x27;` would otherwise be matched.
        part = _MENTION.sub(r"\1" + _ZWSP, part)
        # `html.escape` NEXT: after it there is no `<` left for a later step to make
        # into a tag. quote=True also covers `"`, so the result is safe inside an
        # attribute.
        part = html.escape(part, quote=True)
        # A leftover backtick is UNPAIRED — the split consumed every closed pair — and
        # one at the start of a line would open a fence the reader cannot see coming.
        # U+02CB is a modifier letter, not a delimiter.
        part = part.replace("`", _BACKTICK_SUB)
        # NO CLICKABLE LINK SURVIVES. `]` cannot be followed by `(`, `[` or `:`, which
        # kills the inline form, the reference form and the definition line in one
        # substitution; the scheme is broken separately for the bare form GFM autolinks
        # on its own. The threat named in this module's docstring is a phishing link
        # under our identity, and until this pair of lines every one of those forms
        # passed through unchanged.
        #
        # ONLY BEFORE A LINK FOLLOWER, AND THE COMMENT ABOVE ALWAYS SAID SO. This used to
        # append the space after EVERY `]`, which is broader than the threat it names —
        # and the breakage is not cosmetic: `directives[checks[0]]` copied out of a
        # published finding and grepped for matched nothing, because the pasted string
        # carried characters the file does not have. 16 of them reached readers inside
        # identifiers, across 11 claims.
        part = _ZWSP_AFTER_BRACKET.sub("]" + _ZWSP, part)
        parts[i] = _AUTOLINK.sub(r"\1" + _ZWSP, part)
    out = "".join(parts)
    lines = []
    for line in out.splitlines():
        stripped = line.lstrip()
        indent = line[: len(line) - len(stripped)]
        if stripped and len(indent.expandtabs(_INDENT_COLUMNS)) >= _INDENT_COLUMNS:
            # AT COLUMN ZERO, not after the indent: the block opens on the width of the
            # whitespace, so the zero-width space has to be what the line starts with.
            line = _ZWSP + line
        elif stripped and stripped[0] in _LINE_LEADERS:
            line = f"{indent}{_ZWSP}{stripped}"
        else:
            line = _ORDERED.sub(rf"\1{_ZWSP}\2\3", line)
        lines.append(line)
    out = "\n".join(lines)
    return out + "…" if cut else out


def md_code(text: str | None, *, limit: int | None = None) -> str:
    """`text` safe INSIDE a code span the caller writes the backticks for.

    A DIFFERENT JOB FROM `md_text`, AND THE DIFFERENCE IS NOT PARANOIA. CommonMark does
    not parse anything inside a code span: no tag, no entity reference, no link, no
    emphasis. So escaping is not only unnecessary here, it is WRONG — `html.escape` inside
    backticks prints `a&amp;b.py` on screen for a file named `a&b.py`, and `&lt;` for every
    angle bracket, because the entity is shown rather than resolved.

    What is left is what can end the span or the row that holds it: a backtick closes it,
    a newline ends the line the span lives on, and a `|` is a column separator to a table
    parser wherever it sits. All three are swapped for a look-alike. A backslash would work
    for the pipe — GFM does define `\\|` inside an inline span — but a substitution needs no
    guarantee from a parser, and the character it prints is the one a reader recognises.

    An input that is only whitespace comes back as "", which the caller renders as an empty
    code span. That is a cosmetic outcome for a degenerate path, and inventing a name for
    it here would put a string in a heading that no file is called.
    """
    if not text:
        return ""
    out = strip_markers(text)
    if limit is not None and len(out) > limit:
        out = out[:limit].rstrip() + "…"
    out = out.replace("`", _BACKTICK_SUB).replace("|", _PIPE_SUB)
    # Collapses newlines and tabs as well: a path may contain either, and one newline
    # ends the table row or the heading this span was written into.
    return " ".join(out.split())


#: Room for a detail block's own chrome: the label line, the two fence lines' newlines and
#: the blank lines a multi-paragraph field carries. Slack, not a measurement — the term
#: that decides the ceiling is the field itself.
_BLOCK_CHROME = 64


def _block_ceiling(limit: int) -> int:
    """The largest block a SCHEMA-CONFORMANT field can produce, which is what may be cut.

    DERIVED RATHER THAN PICKED, because the previous bound on this block was picked and cut
    a conformant answer. `report._fenced` grows a fence to one backtick MORE than the
    longest run inside the field it wraps, so a field of `limit` backticks — conformant,
    and nothing forbids it — arrives wrapped in two fences of `limit + 1` each. Three times
    the field is therefore the real worst case for one block, not `limit` plus a label.
    """
    return 3 * limit + _BLOCK_CHROME


def md_block(text: str | None, *, limit: int | None = None) -> str:
    """A block OUR OWN renderer assembled, rendered inert WITHOUT losing its fences.

    `harness/report._message` builds each detail block itself — `Suggested fix:` or
    `Contradicted by:`, then the field inside a fence long enough to survive whatever
    backticks it contains. Sending that through `md_text` rewrites those fences to `ˋˋˋ`
    and drops the evidence and the fix onto the page as prose, which is exactly what this
    branch shipped for one commit. The fence is the thing to keep, not the thing to escape.

    WHY THE CONTENTS CAN BE PASSED THROUGH UNTOUCHED: `fenced_regions` finds the closing
    line the way GFM finds it, so what is emitted between two fences is what GFM will read
    between them. Nothing inside can end the block early, and a code block's contents are
    literal text — no tag, no link, no marker. An UNCLOSED fence is not a region and falls
    through to `md_text`, so a lone `` ``` `` in model prose still cannot open one.

    `limit` applies to EACH field, never to the assembled block. Capping the block would
    truncate a schema-conformant fix — its own label and fence push it over — and after the
    fence became unconditional it would also have cut the closing fence off.

    🔴 AND "NEVER TO THE ASSEMBLED BLOCK" LEFT IT WITH NO BOUND AT ALL, WHICH IS WORSE THAN
    THE DEFECT ABOVE. A block holds as many fenced REGIONS as the text contains, and each
    one keeps `limit` characters: a `failure_scenario` of 50 closed fences of 1,200
    characters (60,449 in) rendered a 60,706-character findings section, where the same
    input capped as one block had rendered 1,458. GitHub's comment body stops at 65,536 —
    past it the POST fails and the whole paid review is lost, so an unbounded render costs
    strictly more than a truncated one.

    THE BOUND IS A BUDGET OVER THE PARTS, NOT A CUT ON THE RESULT, and that is the half
    that matters: cutting the result could take a closing fence with it and swallow the
    rest of the comment, which is the outcome this whole module exists to prevent. Whole
    parts are dropped instead, so what is emitted is always a complete fence or a complete
    escaped run. Truncating the INPUT was tried first and is worse than either: it cuts the
    closing fence off a block whose only defect is an over-long field, which is the case
    the per-field cap already handles correctly.

    THE BUDGET IS SPENT IN THE PRE-ESCAPE CURRENCY, like every other cap here — see
    `md_text`, where the escaped result may be several times its own limit.

    🔴 AND THE 65,536 IN THAT PARAGRAPH IS A LIMIT ON THE COMMENT, WHICH THIS FUNCTION
    CANNOT SEE. What is bounded here is ONE BLOCK of one finding's message; the comment
    carries one block per published finding and a review publishes up to eight
    (`Config.attention_budget` then; `look.pipeline.MAX_COMMENTS` since that field went on
    2026-11-25), so this bound and `summary.MESSAGE_LIMIT` above it are both per-finding and 8 hostile
    findings still rendered 79,453 characters with both respected. The body is bounded by
    `pr_summary.BODY_LIMIT`, measured on the string that is POSTed. Reading this paragraph
    as though it closed the POST failure is what let that through.
    """
    if not text:
        return ""
    # A LONE `\r` ENDS A LINE FOR GFM, so splitting on `\n` alone let one region line hold
    # what GFM reads as several, a closing fence among them, and the text after it went out
    # live. `md_text` never had this hole: `splitlines` already breaks on `\r`.
    lines = str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    ceiling = None if limit is None else _block_ceiling(limit)
    parts: list[str] = []
    cursor = 0
    spent = 0
    cut = False
    for start, end, fence in fenced_regions(lines):
        if limit is not None and len(fence) > limit + 1:
            # A FENCE LONGER THAN THE FIELD IT COULD WRAP IS NOT ONE OF OURS, and passing
            # one through verbatim was the one part of this render with no bound of its
            # own: `report._fenced` grows to one backtick MORE than the longest run inside
            # a field capped at `limit`, so anything longer was written by the model and
            # would print twice over at whatever length it chose. Not skipped past —
            # skipped as a REGION, so its lines stay in the text run beside them, where
            # `md_text` caps them and takes the backticks with it.
            continue
        if ceiling is not None and spent >= ceiling:
            cut = True
            break
        if start > cursor:
            chunk = "\n".join(lines[cursor:start])
            parts.append(md_text(chunk, limit=limit))
            spent += len(chunk) if limit is None else min(len(chunk), limit)
        inner = strip_markers("\n".join(lines[start + 1:end]))
        if limit is not None and len(inner) > limit:
            inner = inner[:limit].rstrip() + "…"
        parts.append(f"{fence}\n{inner}\n{fence}")
        spent += len(inner) + 2 * len(fence)
        cursor = end + 1
    if cursor < len(lines):
        if ceiling is not None and spent >= ceiling:
            cut = True
        else:
            parts.append(md_text("\n".join(lines[cursor:]), limit=limit))
    out = "\n".join(p for p in parts if p)
    # ON ITS OWN LINE. `out + "…"` would append to whatever the last line is, and when
    # that line is a closing fence `` ```… `` no longer closes anything — GFM wants
    # nothing but whitespace after a closing run, so the ellipsis would reopen the block
    # it was reporting the truncation of.
    return f"{out}\n…" if cut else out
