"""Where GitHub will accept an inline comment, decided before the review is posted.

🔴 ONE BAD LINE LOSES THE WHOLE REVIEW. `POST /pulls/{n}/reviews` carries every inline
comment in one call and answers 422 for the BATCH if any of them names a line the diff
does not contain. So a single unplaceable finding would cost every other finding in the
same review, and placement has to be decided before anything is sent. What cannot be
placed on a line is placed on its FILE when it names no line at all (`file_placement`),
and otherwise falls back to the summary comment rather than being dropped — a finding
nobody can see is worse than a finding in the wrong place, and both are worse than saying
so.

MEASURED (347 published findings over four arms): 346 placeable, 99.7%. The 0.3% is
what the fallback is for.

WIDER THAN `context.diff.changed_ranges`, deliberately. That function narrows to the
lines a hunk actually CHANGED because `k0_mechanical` uses it to decide SCOPE; GitHub
accepts a comment anywhere inside a hunk, context lines included. Two different
questions, and this one is GitHub's.
"""
from __future__ import annotations

#: GitHub's word for the post-image of the diff. Every anchor this project produces is a
#: line in the new file — `positioning` resolves against the head side — so `LEFT` never
#: appears, and writing it out is cheaper than a reader wondering.
_SIDE = "RIGHT"


def spans_from_hunks(hunks: list) -> dict:
    """`{path: [(first_line, last_line)]}` — the lines a reviewer can be shown.

    DERIVED FROM `parse_diff`, not from a second regex over the same text. This lived in
    the placeability audit with its own `@@` pattern; the hosted worker cannot import
    that file (it is not in the wheel) and a second parser for one grammar is the
    duplication this repository calls the defect — the fourth time that boundary has come
    up in one day.
    """
    spans: dict[str, list[tuple[int, int]]] = {}
    for hunk in hunks:
        # 🔴 A DELETION-ONLY HUNK HAS NOTHING ON THE NEW SIDE. `@@ -10,3 +10,0 @@` removes
        # three lines and adds none, so `new_lines` is 0 — and `max(new_lines - 1, 0)`
        # collapsed that to the one-line span `(10, 10)`, naming a line the head file does
        # not have. GitHub answers 422 and takes the whole review batch with it, which is
        # the outcome this module exists to prevent.
        if hunk.new_lines <= 0:
            continue
        spans.setdefault(hunk.file, []).append(
            (hunk.new_start, hunk.new_start + hunk.new_lines - 1))
    return spans


def _hunk_of(path: str, line: int, spans: dict) -> "tuple | None":
    """The span containing `line`, or None.

    THE SPAN AND NOT A BOOLEAN, because a range needs both ends in the SAME hunk and a
    yes/no answer cannot say which one. Compared by VALUE at the call site: hunks within
    one file do not overlap, so two equal spans are one hunk — and identity would tie the
    answer to the caller having reused the same dict.
    """
    if not line or line < 1:
        return None
    for span in spans.get(path) or ():
        if span[0] <= line <= span[1]:
            return span
    return None


def placement(path: str, start_line: int, end_line: int, spans: dict) -> "dict | None":
    """The comment's `path`/`line` fields, or None when GitHub cannot show it.

    A RANGE NEEDS BOTH ENDS IN THE DIFF. A half-placeable range is the same 422 as an
    unplaceable line and costs the whole review, so a range whose start falls outside the
    hunk COLLAPSES to its end line rather than being refused: the finding stays where a
    reader can see it, and refusing would move a placeable finding into the summary for a
    reason the reader cannot see.
    """
    end_hunk = _hunk_of(path, end_line, spans) if path else None
    if end_hunk is None:
        return None
    # 🔴 THE SAME HUNK, NOT MERELY BOTH IN THE DIFF. Asking whether each end is inside
    # ANY hunk answers yes for two ends in two DIFFERENT hunks, and GitHub refuses a
    # range that crosses a hunk boundary with the same batch 422 as an unplaceable line —
    # so the check this module exists to perform would have taken the whole review down
    # one level below itself. Measured: lines 11 and 101 of a two-hunk diff produced
    # `start_line: 11, line: 101`.
    if (start_line and start_line < end_line
            and _hunk_of(path, start_line, spans) == end_hunk):
        return {"path": path, "start_line": start_line, "line": end_line,
                "start_side": _SIDE, "side": _SIDE}
    return {"path": path, "line": end_line, "side": _SIDE}


#: GitHub's word for a comment about a file rather than a line of it, lower-case as the
#: REST listing spells it (`subject_type`). The GraphQL enum is `FILE`; the hosted service
#: owns that spelling, because it is the only place that speaks GraphQL about a comment.
FILE_SUBJECT = "file"


def file_placement(path: str, spans: dict) -> "dict | None":
    """The fields of a comment on the FILE, or None when the diff does not carry the file.

    THE SECOND RUNG, AND ONLY EVER ASKED AFTER `placement` SAID NO. A finding the engine
    published with no line has nowhere to stand in the diff, and until 2026-10-12 it
    stood in the summary comment alone: the review block
    said "2 findings" over one comment, and the other had no thread to answer, resolve or
    react to. Counted over this repository's own reviews from 2026-10-08 to 2026-10-11:
    9 of 49 published findings, in 8 of 27 reviews that published any.

    THE SAME `spans` `placement` READS, so the two rungs cannot disagree about which files
    the diff carries. A file whose hunks only DELETE has no span (`spans_from_hunks` says
    why) and gets no file comment either: the one shape tried against GitHub is a file
    with lines on the new side, and a file GitHub does not carry is refused with a
    `null` thread and no error.

    NO `line` AND NO `side`: `is_file_level` is how a caller tells the two shapes
    apart, and the REST batch refuses this one outright — the hosted service sends
    it by another door.
    """
    if not path or not spans.get(path):
        return None
    return {"path": path, "subject_type": FILE_SUBJECT}


def is_file_level(where: "dict | None") -> bool:
    """Whether `where` is a `file_placement`, read from the field that makes it one."""
    return bool(where) and where.get("subject_type") == FILE_SUBJECT


def covers(where: "dict | None", start_line: int, end_line: int) -> bool:
    """Whether `where` is anchored to exactly `start_line..end_line`.

    🔴 THIS IS THE GATE ON THE BUTTON, AND NOT ON THE COMMENT. A ```suggestion``` block
    replaces THE LINES ITS COMMENT IS ANCHORED TO, and `placement` is allowed to COLLAPSE
    a range to its end line — the right call for a comment, which a reader can still see
    and act on. Attaching a multi-line replacement to a collapsed anchor is a different
    thing entirely: GitHub would delete ONE line, write several, and leave the rest of
    the original slice sitting in the file.

    So a collapsed placement keeps its comment and loses its button, which is the same
    downgrade `fix/gate` applies for every other reason. Found by rendering a comment and
    reading it, after the mutation sweep on both modules came back clean — neither knew
    about the other.
    """
    if not where:
        return False
    return (where.get("start_line", where.get("line")) == start_line
            and where.get("line") == end_line)
