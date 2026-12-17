"""Replacing an unreviewable payload with a marker that names what it replaced.

WHY THIS WAS NOT `_windowed`. `context/packer._windowed` (deleted with the packer's
rendering on 2026-11-25) reduced a file to its changed ranges and was safe because it
"sliced and never rewrote" — every byte it kept was a byte of the real file, so a finding's
quoted `existing_code` still occurred there. This module DOES rewrite, which breaks that
half of the argument: everything that SEARCHES the body
stays correct, and everything that WRITES BACK must be taught to refuse a marker. That is
`fix/synth`, and it is not optional — a ```suggestion``` replaces the reader's real lines,
so a button offered on an elided line would delete the payload from their repository.

WHY IT IS NOT A PATH RULE. `packer.is_machine_generated` answered "did a tool write this
file", by path, and was the authority for lockfiles, vendor trees and minified bundles in the
lens prefix until it went with the packer's rendering on 2026-11-25. This is a CONTENT rule
about bytes no reviewer can read, inside a file that is otherwise ordinary source. Two
authorities over one decision is the duplication `CLAUDE.md` names as the defect, so this
rule does not read a path.

🔴 THE LINE COUNT IS AN INVARIANT, NOT A MEASUREMENT. The first draft of the spec argued
it from "0 of 13 payloads span a newline" on one file. A pattern that CAN cross a newline
collapses lines, and in the diff that is silent and total: `context/diff.py` ends a hunk at
the first body line that is not `+`/`-`/space, so the `@@` header keeps claiming counts the
body no longer has, every `changed_ranges` below it shifts, and every anchor is checked
against ranges built from the SAME corrupted diff (the lens engine's `k0_mechanical` was that
gate until 2026-11-24) — so the check agrees with itself and the review publishes at exit 0,
addressed to the wrong lines. Hence both classes
exclude whitespace BY CONSTRUCTION, and `elide` asserts the count itself rather than
trusting the pattern to stay that way.
"""
from __future__ import annotations

import hashlib
import re

from diffox.context.diff import parse_diff


class NewlineInvariantBroken(AssertionError):
    """A substitution changed the line count. See this module's header."""


#: 🔴 NEITHER GROUP MAY MATCH WHITESPACE. The mime class is `[^;,\s]` and not `[^;,]`
#: because a negated class matches `\n`: with `[^;,]+` a YAML `data:` key four lines above
#: an `x;base64,…` value is ONE match spanning four lines, in a file with no data URI in
#: it. The `{1,120}` bound is the same argument continued — an unbounded class scanning
#: for a `;base64,` that never comes is how a pathological input becomes a pathological
#: scan.
#:
#: PARAMETERS MAY STAND BEFORE `;base64,` (RFC 2397: `data:text/plain;charset=utf-8;
#: base64,`), and the first version of this pattern admitted a bare mime type only — so a
#: file whose payloads carried a `charset=` or a `name=` was dropped exactly as it was
#: before elision existed. Each parameter segment uses the SAME class as the mime type,
#: for the same two reasons: no whitespace, and `;` excluded so a segment boundary is
#: unambiguous — one way to split `a;b;c`, which is what keeps the repetition from
#: backtracking. Both the segment length and the segment COUNT are bounded, so a line of
#: `data:x;y;z;…` that never reaches `;base64,` costs a bounded scan per `data:` it holds
#: (`test_a_LONG_LINE_with_no_base64_is_scanned_in_BOUNDED_time`). The whole prefix,
#: parameters included, is group 1 and is kept verbatim; the marker still reads group 2
#: alone, so it stays a pure function of the payload.
#:
#: 🔴 BOUNDED IS NOT CHEAP, HENCE `{1,120}+`. With backtracking classes a start that
#: fails retries every segment at every shorter length first, and `data:` repeated inside
#: the segments makes that the cost of every one of ~200,000 starts per megabyte: 62x a
#: bare-mime scan, 3.2 s per MB. The classes exclude the `;` that must follow them, so a
#: shorter length can never succeed where the longest failed, and POSSESSIVE (Python
#: 3.11+) drops those retries without changing a single match — verified identical on a
#: real HTML page and every probe in its tests. It measures 15x
#: (`test_the_ADVERSARIAL_prefix_run_costs_a_SMALL_MULTIPLE_of_a_bare_mime_scan`).
#: THE `{0,8}` REPETITION MUST STAY BACKTRACKING: possessive, it would swallow the
#: `;base64` of `data:x;base64,` as a parameter and never give it back.
_DATA_URI = re.compile(
    r"(data:[^;,\s]{1,120}+(?:;[^;,\s]{1,120}+){0,8};base64,)([A-Za-z0-9+/=]+)"
)

#: What `carries_marker` recognises. It is derived from `_marker`'s shape by the test
#: `test_the_predicate_recognises_exactly_what_the_marker_writes`, never kept in step by
#: hand.
#: THE MARKER'S FIXED OPENING, ONE SPELLING FOR THREE USES: `_marker` writes it, `_MARKER`
#: is built from it, and both predicates test for it with a plain `in` before running the
#: regex. `symbols.blast_radius` masks every line of every file and almost none carries a
#: marker, so the literal answers those without the regex; it cannot drift from the
#: wording because it IS the wording (`test_the_PRE_CHECK_LITERAL_is_in_every_marker_the_
#: module_writes`).
_MARKER_LEAD = "[payload elided: "
_MARKER = re.compile(re.escape(_MARKER_LEAD) + r"\d+ chars, sha1 [0-9a-f]{8}\]")


def _marker(payload: str) -> str:
    """The one line that stands in for `payload`, NAMED and never silent.

    THE HASH IS LOAD-BEARING. Without it a commit that swaps one payload for another
    renders to the model as a line that did not change, and the elision would hide the
    most consequential change in the commit — `CLAUDE.md`'s "a record that cannot
    distinguish nothing-was-wrong from the-stage-never-ran", at the scale of one line.
    Measured on a real HTML page: 2 of the last 25 commits touching it change such a line.

    It is SHA-1 truncated to 8 hex characters: enough to separate two sprites, and not a
    security claim.
    """
    digest = hashlib.sha1(payload.encode("utf-8", "surrogatepass")).hexdigest()[:8]
    return f"{_MARKER_LEAD}{len(payload)} chars, sha1 {digest}]"


def elide(text: str) -> str:
    """`text` with every qualifying base64 payload replaced by `_marker`.

    AN ELISION IS TAKEN ONLY WHEN IT PAYS FOR ITSELF — a comparison, not a tuned
    threshold. A payload shorter than its own marker costs more to announce than to
    include, which is the rule `packer._windowed` stated for its own elisions until it went
    on 2026-11-25, reused here rather than restated with a second number.
    """
    def _sub(match: "re.Match[str]") -> str:
        payload = match.group(2)
        marker = _marker(payload)
        if len(marker) >= len(payload):
            return match.group(0)
        return match.group(1) + marker

    out = _DATA_URI.sub(_sub, text)
    if out.count("\n") != text.count("\n"):
        raise NewlineInvariantBroken(
            f"elision changed the line count ({text.count(chr(10))} -> "
            f"{out.count(chr(10))}): the pattern matched across a newline, which "
            f"shifts every anchor below it and corrupts the diff's hunk headers"
        )
    return out


def carries_marker(text: "str | None") -> bool:
    """Does `text` contain a marker this module wrote?

    THE ONE AUTHORITY. Every consumer that must recognise an elided body — the coverage
    record, `fix/synth`'s refusal — asks here, and `symbols.blast_radius`'s scan asks
    `mask_markers`, which reads the same `_MARKER`. A call site
    that re-spelled the pattern would be a second authority that drifts the first time the
    marker's wording moves.

    🔴 IT IS A CONTENT TEST AND CANNOT NAME THE WRITER. A marker THIS run wrote and one a
    repository merely QUOTES read identically, because the only evidence either leaves is
    the text itself. A file documenting the format — this project's own design note did,
    until it was reworded — therefore reads as elided everywhere this predicate is
    consulted: `harness/cli`'s `coverage.files_elided` names it, `comment/summary` tells
    the reader its content was removed, and `fix/synth` refuses a suggestion on it. All
    three are wrong about that file, and none of them can tell.

    TIGHTENING THE PATTERN DOES NOT CLOSE IT and must not be attempted. A document showing
    what the marker looks like shows the `data:<mime>;base64,` prefix too, so any shape a
    real elision leaves is a shape a document can quote. The only fix available is on the
    document side: write the example so it is not a valid marker (spec §6). What is bounded
    instead is the BLAST RADIUS — a false positive costs a sentence in the band and a
    suggestion button, never a byte of anyone's file.
    """
    return bool(text) and _MARKER_LEAD in text and bool(_MARKER.search(text))


def mask_markers(text: str) -> str:
    """`text` with every marker's span blanked to spaces, and every other byte kept.

    FOR A SCAN, NEVER FOR A WRITE. A reference scan must not read the marker's own words
    (`payload`, `elided`, `chars`, `sha1` are ordinary identifiers) and must still read
    everything else on the line — minified HTML/CSS puts a real call and a data URI on
    one line, and skipping that whole line dropped the call as a caller.

    SPACES, SAME LENGTH. An empty replacement would join the bytes either side of the
    marker into one word and invent an identifier; spaces keep every word boundary and
    every column where they were. The pattern is `_MARKER`, so the wording stays one
    authority — see `carries_marker`.
    """
    if _MARKER_LEAD not in text:
        return text
    return _MARKER.sub(lambda m: " " * len(m.group(0)), text)


def should_elide(*bodies: "str | None", max_file_chars: int) -> bool:
    """Whether this PATH's bodies get elided — decided ONCE, over every side.

    🔴 ONE GATE, NOT TWO. The caller resolves this per path and then applies the SAME
    answer to the head body, the base body and the diff section. `admit` deliberately
    does not re-derive it: a second gate reading a different set is how a path over the
    cap on one side and under it on the other came to be elided in the diff and raw in
    the base body — two surfaces disagreeing about one line, which leaves every finding
    quoting it unanchored. `CLAUDE.md`: a gate and the value it selects must search the
    same set.

    🔴 EVERY ARGUMENT MUST BE A STRING OR `None`. `*bodies` invites a caller to pass a
    single CONTAINER instead of unpacking it — `should_elide([head, base], ...)` — and
    `len(b)` would then measure the container's ELEMENT COUNT against `max_file_chars`
    rather than any body's length. With two elements that reads as "not over the cap"
    for almost any cap and returns `False` silently: an absorbed error, not a raised
    one. A generator fails loud already (`len()` raises `TypeError`); this guard closes
    the one shape that does not.
    """
    for b in bodies:
        if b is not None and not isinstance(b, str):
            raise TypeError(
                f"should_elide() expects each body to be str or None, got "
                f"{type(b).__name__} — pass bodies unpacked (should_elide(a, b, ...)), "
                "not as a single container (should_elide([a, b], ...))"
            )
    return any(b is not None and len(b) > max_file_chars for b in bodies)


def admit(content: "str | None", max_file_chars: int, *, elide_it: bool) -> "str | None":
    """The body a door hands over for `content`, or `None` when it is still too large.

    APPLIES a decision, never makes one — see `should_elide`. `elide_it` is keyword-only
    and has no default: every call site must state which decision it is applying rather
    than falling into re-deriving it from `content` alone, which is the exact defect
    `should_elide`'s docstring names.

    THE ELIDED SIZE DECIDES WHETHER THE RESULT IS ADMITTED. A file whose bulk is real
    source is not rescued by elision and is dropped exactly as before, which keeps that
    state separable in the record.

    THE ONE PLACE THIS RULE LIVES. `harness/prepare` and the eval door both bound the head
    content of the files a pull request CHANGED, and a rule written out at both call sites
    is the duplication `CLAUDE.md` names as the defect itself — the sibling bound
    `_MAX_FILES` was collapsed for exactly this reason on 2026-09-10.
    """
    if content is None:
        return None
    body = elide(content) if elide_it else content
    return body if len(body) <= max_file_chars else None


#: A `git diff` section boundary. Each file's section starts here, so eliding per PATH is
#: text surgery on whole sections rather than a diff-aware walk.
_DIFF_SECTION = re.compile(r"^diff --git ", re.M)


def elide_diff_sections(diff: str, paths: "set[str]") -> str:
    """`diff` with the sections belonging to `paths` elided, and nothing else touched.

    🔴 PER PATH, NOT WHOLESALE. The diff is one text covering every changed file. Eliding
    all of it would elide a SMALL file's payload while `file_context` kept that file raw —
    two surfaces disagreeing about one line, which makes every finding quoting it
    unanchored and is the defect class `CLAUDE.md` names as "two halves of one operation
    derived from two values".

    🔴 IT LIVES HERE, NOT AT A DOOR. This was `harness/prepare._elide_diff_sections`, which
    made the CLI door the only one that could elide a diff at all — and the eval door, the
    one every published number describes, handed its diff over RAW while its
    `file_context` carried markers. That is the same two-surfaces disagreement one level
    up: `positioning._anchor` searches `file_context`, so a finding quoting a payload line
    stopped anchoring, and where it still anchored K1 checked it against elided source.
    Generic text surgery over `parse_diff` has no business living in one door; both import
    it from here.

    THE PATH COMES FROM `parse_diff`, NOT A RE-SPELLING OF ITS RULES. A first cut here read
    the section's `+++ b/<path>` line with a bare `startswith`, which gets three real diffs
    wrong: a whole-file deletion's `+++` is `/dev/null` (the surviving identity is the
    `--- a/<path>` line); `core.quotePath` (on by default) renders a non-ASCII path as
    `+++ "b/f\\303\\266.py"`, which does not start with `+++ b/`; and a header line is only
    a header OUTSIDE a hunk body — a deleted `-- comment` in SQL/Lua/Haskell/Ada renders as
    `--- comment` INSIDE one. `parse_diff` already carries all three fixes (`_header_path`'s
    `/dev/null` fallback, `_unquote_c_path`, and the `current_hunk is None` guard), so this
    reuses it rather than re-deriving the same rules a second time — the exact duplication
    `CLAUDE.md` names as the defect itself. Each section is one file's `diff --git` block in
    isolation, so `parse_diff(section)`'s first hunk (if any) names it correctly; a section
    with no hunk (a pure rename, a mode-only change) has no content to elide either way.
    """
    if not paths:
        return diff
    bounds = [m.start() for m in _DIFF_SECTION.finditer(diff)]
    if not bounds:
        return diff
    bounds.append(len(diff))
    head = diff[:bounds[0]]
    out = [head]
    for start, stop in zip(bounds, bounds[1:]):
        section = diff[start:stop]
        hunks = parse_diff(section)
        target = hunks[0].file if hunks else None
        out.append(elide(section) if target in paths else section)
    return "".join(out)
