"""A look's (or a lite) comment as the `Finding` every stage after the engine reads.

MOVED HERE from `lite/findings` on 2026-11-23, so the look builds its findings without importing the lite package or the
lens engine; the lite pipeline that also read it was deleted the same day.

The finder answers in the measured schema (`look/tools.SCHEMA`): a file, a span of lines in the NEW version of it, a
category of ten, a severity of three and a message. This is the one place that answer becomes a `Finding`, so the
record, the capture and the comment layer read lite's findings through the fields they already read.

NOTHING HERE CALLS A MODEL.
"""
from __future__ import annotations

from diffox.context.diff import parse_diff
from diffox.finding_ids import finding_id as _finding_id
from diffox.look.diff_blocks import split_diff
from diffox.look.labels import LENS_PREFIX, UNIT_LABEL_PREFIX, is_unit_label  # noqa: F401 - re-exported
from diffox.models import Anchor, Category, Finding, Severity
from diffox.textlines import split_lines

#: THE `Category` A LITE CATEGORY IS FILED UNDER (the plan's table, Task 5). The reader is told lite's own word — the
#: lens below — and `Category` is what the taxonomy tags, the capture's fingerprint and every reader of
#: `Finding.category` group by, so a word with no `Category` of its own is filed under the nearest one: four of them
#: under correctness. Keyed by the schema's own enum; `tests/look/test_a_comment_becomes_a_finding.py` holds the
#: two to each other.
CATEGORY_OF: dict[str, Category] = {
    "correctness": Category.CORRECTNESS,
    "documentation": Category.CORRECTNESS,
    "maintainability": Category.CORRECTNESS,
    "accessibility": Category.CORRECTNESS,
    "reliability": Category.SILENT_FAILURE,
    "security": Category.SECURITY,
    "performance": Category.PERFORMANCE,
    "api": Category.CROSS_FILE,
    "tests": Category.TEST_COVERAGE,
    "dependencies": Category.REGRESSION,
}

#: The schema's three severities, one to one. `critical` is not one of them: a lite answer carrying it broke the schema.
SEVERITY_OF: dict[str, Severity] = {"high": Severity.HIGH, "medium": Severity.MEDIUM, "low": Severity.LOW}

def _quoted(text: "str | None", start: int, end: int) -> "tuple[str, int] | None":
    """`(the lines start..end of text, the last of them)`, a span running past the end cut at the last line — or
    `None` when `start` is not a line of `text`. COUNTED AS GIT COUNTS THEM (`textlines.split_lines`), which is how
    GitHub numbers the line a comment is posted on."""
    lines = split_lines(text) if text else []
    if not 1 <= start <= len(lines):
        return None
    end = min(end, len(lines))
    return "\n".join(lines[start - 1:end]), end


def _said(text: str) -> bool:
    """Whether `text` has a line with something on it: what `learn/outcome.finding_fingerprint` hashes is the first
    such line, and a quote of blank lines identifies nothing."""
    return bool(text.strip())


def _sides(block: str) -> tuple[dict[int, str], dict[int, str]]:
    """`(new side, old side)` of one file's block of the diff: each line the block shows, by its number on that side.
    Parsed by `context/diff.parse_diff`, which knows a removed `-- comment` line from a file header."""
    new: dict[int, str] = {}
    old: dict[int, str] = {}
    for hunk in parse_diff(block):
        n, o = hunk.new_start, hunk.old_start
        for line in hunk.lines:
            tag, text = line[:1], line[1:]
            if tag == " ":
                new[n], old[o] = text, text
                n, o = n + 1, o + 1
            elif tag == "+":
                new[n] = text
                n += 1
            elif tag == "-":
                old[o] = text
                o += 1
    return new, old


def _identity(file: str, start: int, end: int, *, new_version: bool, unit: dict) -> str:
    """The text a comment with no line of the new file to quote is known by — what the capture's fingerprint hashes
    (`learn/capture._fingerprint`), so that it has a marker, a translation, a 👍/👎 to join and a hold to read.

    IN ORDER, the first that says something: for a file with no new version (a deleted one), its lines in the OLD
    version (`base_file_context`); the lines of the span the unit's diff shows, new side and then old side — which
    is what the model was shown of a file `prepare` did not collect; and the first line of the file's block of the
    diff, `diff --git a/… b/…`, for a file whose diff shows no line at all (a binary file, a pure rename). The last
    is the same for every comment on that file, so two of them in one category share an identity — which is what
    they are: nothing in the change tells them apart.

    `""` only when the unit's diff has no block for the file, which `units.parse_comments` makes unreachable from the
    pipeline: a comment is kept only on a file the unit's diff names."""
    if not new_version:
        old = _quoted(unit["base_file_context"].get(file), start, end)
        if old is not None and _said(old[0]):
            return old[0]
    block = dict(split_diff(unit["diff"])).get(file)
    if block is None:
        return ""
    for side in _sides(block):
        span = "\n".join(text for n, text in sorted(side.items()) if start <= n <= end)
        if _said(span):
            return span
    return block.split("\n", 1)[0]


def _anchor(file: str, start: int, end: int, unit: dict) -> Anchor:
    """The lines `start`..`end` of the new file, quoted — or no position at all when `start` is not a line of it.

    A span that starts inside the file and runs past its end is cut at the last line. One that starts past the end,
    or names a file with no new version (deleted, or not collected), is filed with line 0 — the engine's own sentinel
    for "never positioned" (`harness/report._positioned`) — so it is posted at file level and never on a line GitHub
    would refuse. IT STILL QUOTES SOMETHING (`_identity`): an empty quote is no fingerprint, and a finding with no
    fingerprint had no marker, no translation, no 👍/👎 and no hold — 22 of 227 published at Orta on the stored rounds."""
    text = unit["file_context"].get(file)
    quoted = _quoted(text, start, end)
    if quoted is None:
        return Anchor(existing_code=_identity(file, start, end, new_version=bool(text), unit=unit),
                      start_line=0, end_line=0, method="unanchored")
    return Anchor(existing_code=quoted[0], start_line=start, end_line=quoted[1], method="exact")


def to_finding(comment: dict, unit: dict) -> Finding:
    """One comment as `units.parse_comments` returns it — its path one of the unit's files, its lines at least 1 and
    in order — as a `Finding`, quoting its lines from the unit it came from: a unit as `units.units_of` makes one, or
    the payload, whose `file_context`, `base_file_context` and `diff` are all read. ONE VALUE AND NOT THREE, so the
    new version, the old one and the diff a comment is quoted from cannot come from two different units.

    The claim is the message as lite wrote it, with no failure scenario and no fix: the measured schema asks for
    neither, and a sentence made up for either is a field the reader would take as the model's. `line` is the line
    the model gave, kept even when it is past the file; the anchor is where a comment is placed.

    THE ID IS MADE HERE, from the claim as lite wrote it and the quoted lines (`finding_ids.finding_id`, every
    finding's): `fold.fold_across_files` appends a sentence to a kept claim and leaves the id as it came, so an id
    made after the fold would change with the files a round happened to find, and unjoin the reactions recorded
    against it. A category or severity the schema does not have is refused by name — the answer broke its schema."""
    category, severity = comment["category"], comment["severity"]
    if category not in CATEGORY_OF:
        raise ValueError(f"{category!r} is not a category of the lite schema; it is one of {', '.join(CATEGORY_OF)}")
    if severity not in SEVERITY_OF:
        raise ValueError(f"{severity!r} is not a severity of the lite schema; it is one of {', '.join(SEVERITY_OF)}")
    file, message = comment["file"], comment["message"]
    # EVERY KEY READ HERE, by name: a unit missing one is refused at once, not when a comment first needs it.
    unit = {key: unit[key] for key in ("file_context", "base_file_context", "diff")}
    anchor = _anchor(file, comment["start_line"], comment["end_line"], unit)
    return Finding(
        file=file, line=comment["start_line"], claim=message, failure_scenario="",
        severity=SEVERITY_OF[severity], category=CATEGORY_OF[category], fix=None,
        lens=LENS_PREFIX + category, id=_finding_id(file, message, anchor.existing_code), anchor=anchor)
