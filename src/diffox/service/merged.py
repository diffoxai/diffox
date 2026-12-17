"""What became of a finding by the time its pull request merged.

THE MEASUREMENT. For every finding with an anchor — a file and a line range at the head
the review read — were those lines CHANGED between that head and the merge commit? A
finding whose lines were rewritten before the merge was acted on, or at least revisited;
one whose lines went into `main` untouched was not. This is the market's "addressed
rate" (also published as *issues fixed after comment*) measured the
one way this service can measure it: from the code, not from a human typing a command.

WHY THE CODE AND NOT THE QUOTE. `findings.anchor_quote_sha` is a hash and the quoted
lines themselves are never stored — `schema.sql` decides that, and a customer's source
does not land in this database. So the check fetches the file twice from GitHub, at the
review's head and at the merge commit, and diffs the two; the finding's line range on
the head side is what is asked about. Two reads per file per merged pull request, with
the installation's own token, and no model.

EVERY FINDING IS CHECKED, SHOWN OR HELD BACK. The rate a customer sees is over the
findings the gate let through; the held-back ones are checked at the same price and
answer a question nobody else can: whether the gate holds back findings whose lines
change as often as the shown ones — which would say the gate discards real defects.

FOUR ANSWERS AND NULL, and NULL is "nobody has looked" (rule 3): `changed`,
`unchanged`, `file_gone` (the file is not at the merge commit), `unreadable` (the head
we reviewed cannot be read any more, or GitHub refused the file). A refusal is recorded
per finding and said on stderr; it is never turned into `unchanged`.
"""
from __future__ import annotations

import base64
import difflib
import sys
import urllib.parse
from typing import Any, Callable, Optional

from diffox.service import github, records
from diffox.service.github import GitHubError, RateLimited

CHANGED = "changed"
UNCHANGED = "unchanged"
FILE_GONE = "file_gone"
UNREADABLE = "unreadable"
#: The vocabulary `findings.at_merge` admits; `schema.sql`'s CHECK names the same four.
VERDICTS = (CHANGED, UNCHANGED, FILE_GONE, UNREADABLE)

#: Marks a file GitHub refused, so a second finding on the same file does not ask again.
_REFUSED = object()


#: The largest file `file_at` reads through its blob (`git/blobs`, which GitHub serves up to 100 MB) when the contents API
#: will not carry it. Every line of it is held in memory beside the other version, so the bound is ours and not GitHub's.
LARGE_FILE_MAX_BYTES = 10 * 1024 * 1024


def file_at(repo: str, path: str, ref: str, *, token: str,
            request: Callable[..., tuple[int, dict]] = github.request) -> Optional[list[str]]:
    """The file's lines at `ref`; `None` when it does not exist there (404).

    The contents API answers base64 up to a megabyte. 🔴 A LARGER FILE IS READ THROUGH ITS BLOB: between 1 and 100 MB
    the contents API answers the file's `sha` with `encoding: "none"` and an empty `content` (measured 2026-11-11 on
    nodejs/node's `ecp_sm2p256_table.c`, 1,373,839 bytes; `git/blobs/<sha>` answered it in base64), and until then this
    raised — a customer's JavaScript file crossed a megabyte on 2026-11-10, and in five rounds that week one such file
    emptied the redrawn comment's list of earlier findings.
    Past `LARGE_FILE_MAX_BYTES`, a directory, a submodule, or anything else GitHub will not serve as a file still raises
    `GitHubError`, and the caller records `unreadable` — never a guess.
    """
    quoted = urllib.parse.quote(path, safe="/")
    try:
        status, body = request("GET", f"/repos/{repo}/contents/{quoted}?ref={ref}", token=token)
    except GitHubError as exc:
        if getattr(exc, "status", None) == 404:
            return None
        raise
    size = body.get("size")
    if (body.get("type") == "file" and body.get("encoding") == "none" and isinstance(body.get("sha"), str)
            and type(size) is int and 0 < size <= LARGE_FILE_MAX_BYTES):
        blob = urllib.parse.quote(body["sha"], safe="")
        status, body = request("GET", f"/repos/{repo}/git/blobs/{blob}", token=token)
    if body.get("encoding") != "base64" or not isinstance(body.get("content"), str):
        raise GitHubError(f"contents of {path} at {ref[:10]} came back without base64 content",
                          status=status)
    text = base64.b64decode(body["content"]).decode("utf-8", errors="replace")
    return text.splitlines()


#: The largest middle — the lines left once both versions' shared top and bottom are taken off — that `classify` diffs
#: exactly. 0.19 s at 10,000 lines of a file with repeated lines, and the cost is quadratic past it.
EXACT_DIFF_MAX_LINES = 10_000


def classify(before: Optional[list[str]], after: Optional[list[str]], line: int,
             end: Optional[int]) -> str:
    """Whether lines `line..end` (1-based, inclusive) of `before` reached `after` untouched.

    A replacement or a deletion overlapping the range is `changed`; so is an insertion
    BETWEEN two lines of the range — code added inside the flagged span is the span
    being worked on. An insertion just above or just below it is not: the lines the
    finding named are still there, and the diff around them is somebody else's.
    """
    if before is None:
        return UNREADABLE
    if after is None:
        return FILE_GONE
    lo = max(0, int(line) - 1)
    hi = max(lo, (int(end) if end else int(line)) - 1)
    top, middle_before, middle_after, junk = 0, before, after, False
    if max(len(before), len(after)) > EXACT_DIFF_MAX_LINES:
        # 🔴 A LARGE FILE'S SHARED TOP AND BOTTOM ARE TAKEN OFF FIRST. `SequenceMatcher` without its
        # junk heuristic is quadratic in a file of repeated lines (`}`, blank lines): measured 3.5 s for one comparison
        # of a 40,000-line file, minutes at the 10 MB `file_at` now reads, and every finding in that file is compared
        # again. A range wholly inside the shared top or bottom is unchanged without a diff at all — nothing can have
        # been inserted between identical lines — and anything else is diffed over the middle only, offsets put back.
        # ONLY PAST `EXACT_DIFF_MAX_LINES`: where a line repeats, the trimmed diff can pair a different copy of it than
        # the whole one (1.25% of 30,000 random small, highly repetitive cases), so a file the exact diff can afford is
        # classified exactly as it always was.
        while top < len(before) and top < len(after) and before[top] == after[top]:
            top += 1
        tail = 0
        while (tail < len(before) - top and tail < len(after) - top
               and before[len(before) - 1 - tail] == after[len(after) - 1 - tail]):
            tail += 1
        if hi < top or lo >= len(before) - tail:
            return UNCHANGED
        middle_before, middle_after = before[top:len(before) - tail], after[top:len(after) - tail]
        # AND A MIDDLE STILL TOO LARGE TO DIFF EXACTLY (a file reformatted whole, edits all over it) gets the heuristic
        # back: 0.12 s for 280,000 reformatted lines instead of minutes. Past that size nearly every line changed anyway.
        junk = max(len(middle_before), len(middle_after)) > EXACT_DIFF_MAX_LINES
    for tag, i1, i2, _j1, _j2 in difflib.SequenceMatcher(None, middle_before, middle_after,
                                                         autojunk=junk).get_opcodes():
        i1, i2 = i1 + top, i2 + top
        if tag == "equal":
            continue
        if tag == "insert":
            if lo < i1 <= hi:
                return CHANGED
            continue
        if i1 <= hi and i2 > lo:
            return CHANGED
    return UNCHANGED


def check_pull_request(conn: Any, *, installation_id: int, repo: str, pr: int,
                       merge_sha: str, token: str,
                       request: Callable[..., tuple[int, dict]] = github.request) -> dict:
    """Judge every unjudged finding of the pull request and write each answer down.
    Answers the counts by verdict, so the caller can print one line.

    A `RateLimited` propagates: the worker returns the delivery to the queue and asks
    again after the wait, which is what that exception exists to say. Any other refusal
    of a file is recorded as `unreadable` on every finding in it and said on stderr.
    DOES NOT COMMIT: the worker's claim owns the transaction.
    """
    rows = records.findings_awaiting_merge_check(conn, installation_id, repo, pr)
    counts = {verdict: 0 for verdict in VERDICTS}
    cache: dict[tuple[str, str], Any] = {}

    def lines(path: str, ref: str) -> Any:
        key = (path, ref)
        if key not in cache:
            try:
                cache[key] = file_at(repo, path, ref, token=token, request=request)
            except RateLimited:
                raise
            except GitHubError as exc:
                print(f"diffox: {repo}#{pr}: {path} at {ref[:10]} could not be read for the "
                      f"merge check ({exc})", file=sys.stderr)
                cache[key] = _REFUSED
        return cache[key]

    for seq, path, line, end, head_sha in rows:
        before = lines(path, head_sha)
        after = lines(path, merge_sha) if before is not _REFUSED else _REFUSED
        if before is _REFUSED or after is _REFUSED:
            verdict = UNREADABLE
        else:
            verdict = classify(before, after, int(line), end)
        records.record_at_merge(conn, int(seq), verdict)
        counts[verdict] += 1
    return counts
