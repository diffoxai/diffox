# src/diffox/context/diff.py
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from functools import lru_cache
from types import MappingProxyType

from diffox.models import Hunk, ChangedRange
from diffox.textlines import split_lines

_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _strip_prefix(path: str) -> str:
    if path.startswith(("a/", "b/")):
        return path[2:]
    return path


#: git's C-style escapes, from `quote_c_style` in quote.c. Everything else it
#: escapes it writes as a three-digit octal byte.
_C_ESCAPES = {
    '"': 0x22, "\\": 0x5C,
    "a": 0x07, "b": 0x08, "f": 0x0C, "n": 0x0A, "r": 0x0D, "t": 0x09, "v": 0x0B,
}


def _unquote_c_path(path: str) -> str:
    """Undo git's C-style path quoting; return `path` unchanged if it is not that.

    RECALL-POSITIVE, and PRECISION-POSITIVE. `core.quotePath` is on by default, so
    `git diff` on `fö.py` writes `+++ "b/f\\303\\266.py"` and GitHub's diff endpoint
    does the same. Taken verbatim that string becomes the file's identity for the
    whole engine, and every consumer then misses:

    * `symbol_diff` looks up `file_context['"b/f\\303\\266.py"']` and finds nothing,
      so CHANGED SYMBOLS and BLAST RADIUS are empty for the file;
    * `git_context` passes it to `git blame` as a literal pathspec, so blame and
      file history are empty for it (measured: an ASCII control file in the same
      repo gets both);
    * `rules_for` sees the extension `.py"` and serves the generic rule doc;
    * `is_machine_generated` sees the basename `pnpm-lock.yaml"`, so a quoted
      lockfile stops being omitted and eats the diff budget;
    * `render_prefix` shows the model TWO names for one file — `### "b/f\\303\\266.py"`
      in DIFF, `### fö.py` in FILE CONTEXT — and BOTH of the model's possible
      answers lose. Reporting `fö.py` anchors fine and is then killed by
      `k0_mechanical` ("file not in diff") because no `ChangedRange` carries that
      key; reporting the quoted name survives K0 but skips K1 grounding entirely
      (`k1_grounding` returns early when `file_context.get(file)` is empty) and is
      published with a path that exists nowhere.

    THE LAST THREE CONSUMERS AND THE TWO GATES WERE THE LENS ENGINE'S: `rules_for`, the
    corridor's K0 and K1 and the engine went on 2026-11-24, `is_machine_generated` and
    `render_prefix` with the packer's rendering on 2026-11-25. The paragraph below is the
    trade as it was taken for them; the first two consumers are why it still holds.

    One half of this IS a gate loosening and is named as such. Where the review's
    `file_context` holds the real name — the CLI path, an operator running against
    a checkout — the correctly-named finding now clears K0 and is fully grounded by
    K1, which is the whole point. Where it does NOT (the fetch path: the
    quoted name was sent to the GitHub API, 404'd, and `file_at` returned None, so
    the file is simply absent), the same finding clears K0 and then K1 returns
    early and defers to K2, so it publishes on diff-only grounding where before it
    was killed outright. That is the engine's documented degraded mode for an
    absent file (`fetch.py::file_at`) rather than a new hole, but it does move a
    finding from "killed" to "published with weaker evidence", and on a
    precision-weighted score that direction has to be stated, not assumed benign.

    The `"..."` test is narrowed by requiring at least one backslash. git quotes a
    path only when some character NEEDS an escape, so a genuinely git-quoted path
    always contains one; requiring it means a file literally named `"q".py`, or a
    non-git tool that merely wraps a path in quotes, is left exactly as it is today
    instead of being silently renamed. Any escape git does not write (an unknown
    letter, a short octal run, an octal value above `\\377`, a trailing backslash)
    also returns the input untouched — this decodes git's quoting or nothing. The
    function is TOTAL: it raises for no input, because a path it cannot read is a
    degraded review and an exception here is no review at all.
    """
    if len(path) < 2 or path[0] != '"' or path[-1] != '"' or "\\" not in path:
        return path
    body = path[1:-1]
    out = bytearray()
    i = 0
    n = len(body)
    while i < n:
        ch = body[i]
        if ch != "\\":
            # `surrogatepass`, not the default: a lone surrogate is what a diff
            # read with `errors="surrogateescape"` holds, and what `json.loads`
            # hands back for a `\\udcff` escape in an operator's input document.
            # Plain `str.encode` REFUSES one, and the UnicodeEncodeError would
            # come out of `parse_diff` and abort the review. Encoding it through
            # instead lets the single `decode(..., "replace")` below make the one
            # unreadable character a replacement char, which is already this
            # function's stated policy for bytes it cannot read.
            out.extend(ch.encode("utf-8", "surrogatepass"))
            i += 1
            continue
        i += 1
        if i >= n:
            return path  # trailing backslash: not git's quoting
        esc = body[i]
        if esc in _C_ESCAPES:
            out.append(_C_ESCAPES[esc])
            i += 1
        elif esc in "01234567":
            digits = body[i : i + 3]
            if len(digits) < 3 or any(d not in "01234567" for d in digits):
                return path
            value = int(digits, 8)
            # Three octal digits reach 0o777 = 511, NOT 0o377 — a leading 4-7 is
            # not a byte. git writes at most \377, so this is not its quoting;
            # bail out the same way every other unrecognised escape does. Before
            # this guard `bytearray.append` raised ValueError and, since nothing
            # up the stack catches it, one such path in an operator-supplied diff
            # aborted the entire review before HUNT.
            if value > 0xFF:
                return path
            out.append(value)
            i += 3
        else:
            return path
    # errors="replace" rather than raising: a path is metadata, and a review must
    # not abort because one filename is not valid UTF-8.
    return out.decode("utf-8", "replace")


def _header_path(raw: str) -> str | None:
    """Path from a `--- `/`+++ ` header line, or None for /dev/null."""
    path = raw[4:].split("\t")[0].strip()
    if path == "/dev/null":
        return None
    # Unquote BEFORE stripping: the `a/`/`b/` prefix is inside the quotes.
    return _strip_prefix(_unquote_c_path(path))


def new_side_span(h: Hunk) -> tuple[int, int]:
    """The new-file lines a hunk PRINTS, context included — `(new_start, last)`. ONE
    arithmetic for the three readers that used to each write `new_start + max(new_lines
    - 1, 0)` by hand: `changed_ranges` (the deletion clamp), `verify/k0_mechanical` (the
    gate that admitted an anchor inside a printed span) and the selector that had to land
    inside what the gate admitted; the last two went with the lens engine on 2026-11-24.
    A `+0,0` hunk spans its one position, which is what K0's enumeration
    measured and admitted."""
    return h.new_start, h.new_start + max(h.new_lines - 1, 0)


def deleted_outright(hunks: list[Hunk]) -> set[str]:
    """The files the diff removes — `+++ /dev/null` — so there is nowhere in them to
    anchor a finding. Read off the header `parse_diff` saw and not off `+0,0`: an
    emptied-but-kept file prints the same `@@ -1,40 +0,0 @@` and still exists at head."""
    return {h.file for h in hunks if h.deleted and h.file}


def changed_files(hunks: list[Hunk], changed_ranges: "list[ChangedRange] | tuple" = ()) -> list[str]:
    """The changed-file set both coverage denominators read — the manifest's
    (`review._changed_files_in_pack`) and the usage record's (`harness/cli.usage_report`).

    UNION of the two sources, not an all-or-nothing fallback: a hunk with no `+`/`-` line
    produces no `ChangedRange`, a per-file gap, so counting hunk files only when the range
    list is empty dropped that one file while every other file was counted. MINUS the
    files deleted outright, because coverage asks where an anchored finding was possible.
    `if h.file` because `parse_diff` builds `Hunk(file="")` for a hunk header that arrives
    before any `+++` line. The two denominators were two hand-written copies of this and
    disagreed on a deletion: the manifest subtracted it, the usage record counted it and
    raised the reader-facing missing-context alert on every PR that deleted a file."""
    named = {h.file for h in hunks if h.file} | {cr.file for cr in changed_ranges if cr.file}
    return sorted(named - deleted_outright(hunks))


def renamed_from(diff: str) -> dict[str, str]:
    """New path → old path for every section git wrote as a rename.

    `git diff` detects renames (and `prepare` pins `--find-renames` so a reader's config
    cannot switch that off), and a moved-and-edited file then arrives as ONE section
    named after the new path whose hunks show only the edit. `harness/prepare` read the
    base side as `merge_base:<new path>`, which names nothing, so the file reached the
    engine with no base side at all: thirty unchanged lines read as newly written.

    From `parse_diff`'s own reading of the `--- `/`+++ ` pair — `Hunk.old_file` — and not
    from a second walk over the diff grammar: two parsers over one diff is the defect
    `changed_files_by_volume` records. A 100%-similarity rename prints no hunk and needs
    no base side; a deletion keeps its old name on both sides and maps nothing."""
    return {h.file: h.old_file for h in parse_diff(diff)
            if h.file and h.old_file and h.old_file != h.file}


#: The four lines git writes, in a section that prints no hunk, to say where a file went.
_MOVED_TO = ("rename to ", "copy to ")
_MOVED_FROM = "rename from "


def _hunkless(diff: str) -> tuple[set[str], set[str]]:
    """`(at head, gone)` for the sections of `diff` that print NO hunk — which `parse_diff`, a list of hunks,
    cannot name at all.

    A FILE MOVED WITHOUT AN EDIT IS STILL A FILE OF THE CHANGE. Git writes it as four header lines and nothing
    else (`similarity index 100%`, `rename from`, `rename to`), and so it does for a mode change, a binary
    file, an empty file added or removed. To `changed_and_gone` below those are files the pull request does
    not contain — and the one reader that asks "is this file outside the change" (`diffox touch`) then drew a
    moved module as an OUTSIDE caller of the code moved with it.

    ONLY WHAT THE HEADER LINES SAY, AND ONLY IN A SECTION WITH NO HUNK, so this is not a second reading of
    anything `parse_diff` reads: a section with a hunk is `parse_diff`'s, whole. `rename to`/`copy to` name the
    new path and `rename from` the one that is gone (a copy's source is still there and was not changed).
    Otherwise the section is about ONE path, and `diff --git a/<p> b/<p>` says it twice: it is taken only when
    the two halves agree, so a header that cannot be cut in two without guessing names nothing. A path git
    quoted is unquoted by `_unquote_c_path`, the function `parse_diff` reads its own with.
    """
    at_head: set[str] = set()
    gone: set[str] = set()
    section: "list[str] | None" = None

    def close(lines: "list[str] | None") -> None:
        if not lines or any(_HUNK_RE.match(line) for line in lines[1:]):
            return
        new = [_unquote_c_path(line[len(lead):].strip()) for line in lines[1:]
               for lead in _MOVED_TO if line.startswith(lead)]
        old = [_unquote_c_path(line[len(_MOVED_FROM):].strip()) for line in lines[1:]
               if line.startswith(_MOVED_FROM)]
        if new or old:
            at_head.update(new)
            gone.update(old)
            return
        both = lines[0][len("diff --git "):].strip()
        if both.startswith('"'):
            halves = both[1:-1].split('" "') if both.endswith('"') else []
            sides = [_strip_prefix(_unquote_c_path(f'"{half}"')) for half in halves]
        else:
            middle = len(both) // 2          # `a/<p> b/<p>`: two halves of one length, a space between
            sides = ([_strip_prefix(both[:middle]), _strip_prefix(both[middle + 1:])]
                     if both[middle:middle + 1] == " " else [])
        if len(sides) != 2 or sides[0] != sides[1] or not sides[0]:
            return
        (gone if any(line.startswith("deleted file mode ") for line in lines[1:]) else at_head).add(sides[0])

    for raw in split_lines(diff):
        if raw.startswith("diff --git "):
            close(section)
            section = [raw]
        elif section is not None:
            section.append(raw)
    close(section)
    return at_head, gone


def changed_and_gone(diff: str) -> tuple[list[str], list[str]]:
    """`(changed, gone)`: the files a diff changes that exist at its head, and the paths it names that do not.

    WHAT "IS THIS FILE PART OF THE PULL REQUEST" IS ASKED OF. `diffox touch` draws the callers of the changed
    code that are OUTSIDE the change, and it took the changed files from the payload's `file_context` keys —
    which `harness/prepare` fills only with the files whose body it ADMITTED (not past `--max-files`, not over
    the size gate). A changed file that was not admitted was then a file outside the pull request, and was
    drawn as an outside caller of the files changed beside it: on this repository's own pull request, a file of
    the hosted service, changed by 386 lines, "from 5 files outside this pull request". The diff is what names
    every changed file: `prepare` elides payloads inside a section and never a section.

    `changed` is `changed_files`' own answer — every path a hunk names, less the files deleted outright — plus
    the files a section without a hunk says are there (`_hunkless`). `gone` is the files deleted outright and
    the old name of every rename: they are not in the tree at the head, so nothing can be asked ABOUT them,
    and they are still part of the change, so nothing may treat them as outside it. A path is in one list or
    the other, never both.
    """
    hunks = parse_diff(diff)
    there, moved_away = _hunkless(diff)
    changed = set(changed_files(hunks)) | there
    gone = deleted_outright(hunks) | moved_away | {
        h.old_file for h in hunks if h.file and h.old_file and h.old_file != h.file}
    return sorted(changed), sorted(gone - changed)


#: What `git diff --name-status --no-renames` says about a path that is in the tree at the head: added,
#: modified, or changed in type (a file that became a symbolic link). `D` is the one that is not.
_STATUS_THERE = frozenset("AMT")


def name_status_changed_and_gone(output: str) -> "tuple[list[str], list[str]] | None":
    """`changed_and_gone`'s answer, read from `git diff --name-status -z --no-renames` — or `None` when the
    text is not that command's.

    THE PULL REQUEST'S CHANGED FILES, ASKED OF GIT, because the prepared payload cannot say them on a later
    round: a later round is an incremental review, its payload's diff names the files of the last push only,
    and a picture drawn from that called a file the same pull request changed two pushes ago an outside
    caller. The two functions answer one question about two inputs, and their answers are equal on a first
    round, where both inputs are the whole pull request.

    `-z`: a status, NUL, a path, NUL, and a name is the bytes git holds, never quoted. `--no-renames`: a
    rename is a deletion and an addition, so nothing has to be read out of a header and the old name is `gone`
    exactly as `changed_and_gone` has it. A status this does not know (git prints `U` for an unmerged path and
    `X` for its own bugs), a field out of place or an empty path is not a list to draw from: `None`, and the
    caller records a result it could not read. An empty output is a pull request that changes no file.
    """
    if not isinstance(output, str):
        return None
    fields = output.split("\0")
    if fields and fields[-1] == "":
        fields.pop()
    if len(fields) % 2:
        return None
    changed, gone = set(), set()
    for status, path in zip(fields[::2], fields[1::2]):
        if not path or len(status) != 1:
            return None
        if status in _STATUS_THERE:
            changed.add(path)
        elif status == "D":
            gone.add(path)
        else:
            return None
    return sorted(changed), sorted(gone - changed)


def parse_diff(diff: str) -> list[Hunk]:
    hunks: list[Hunk] = []
    current_file: str | None = None
    old_file: str | None = None
    new_absent = False
    current_hunk: Hunk | None = None

    for raw in split_lines(diff):
        # File headers are only headers OUTSIDE a hunk body. Inside one, these bytes
        # are content: a deleted line whose text starts with "-- " renders as
        # "--- <text>", which is the ordinary comment prefix in SQL, Lua, Haskell and
        # Ada. Measured on a real `git diff` of a SQL migration, the header branch
        # clobbered the path and ended the hunk, so `changed_ranges` came back EMPTY
        # and a CRITICAL data_integrity finding on an ALTER TABLE was killed with
        # "file ... is not touched by the diff" — the CLI exiting 0 with "No issues
        # found", indistinguishable from a clean migration. Note the trigger is the
        # COMMON form: a bare "--" renders "---" and "---" renders "----", neither of
        # which matches, so only the idiomatic "-- comment" is affected.
        if current_hunk is None and raw.startswith("+++ "):
            # The `+++ ` path wins whenever it is a real path. For a whole-file
            # deletion it is /dev/null, and the old path from `--- ` is the only
            # surviving identity for the hunk -- keep it rather than dropping the
            # file on the floor.
            current_file = _header_path(raw)
            new_absent = current_file is None
            if current_file is None:
                current_file = old_file
            current_hunk = None
            continue
        if current_hunk is None and raw.startswith("--- "):
            old_file = _header_path(raw)
            current_hunk = None
            continue
        if raw.startswith("diff --git"):
            current_file = None
            old_file = None
            new_absent = False
            current_hunk = None
            continue

        m = _HUNK_RE.match(raw)
        if m:
            old_start = int(m.group(1))
            old_lines = int(m.group(2)) if m.group(2) is not None else 1
            new_start = int(m.group(3))
            new_lines = int(m.group(4)) if m.group(4) is not None else 1
            current_hunk = Hunk(
                file=current_file if current_file is not None else "",
                old_start=old_start,
                old_lines=old_lines,
                new_start=new_start,
                new_lines=new_lines,
                header=raw,
                lines=[],
                old_file=old_file,
                deleted=new_absent,
            )
            hunks.append(current_hunk)
            continue

        if current_hunk is not None:
            # Two-way unified diffs ONLY: a single-character +/-/' ' prefix.
            # Combined (merge) diffs use `@@@` headers and two-character
            # prefixes, whose second column would not match here -- the hunk
            # would be silently truncated. Out of scope for now.
            if raw == "":
                current_hunk.lines.append(" ")
            elif raw[0] in "+- \\":
                current_hunk.lines.append(raw)
            else:
                current_hunk = None

    return hunks


def _merge(nums: list[int]) -> list[tuple[int, int]]:
    if not nums:
        return []
    out: list[tuple[int, int]] = []
    start = prev = nums[0]
    for n in nums[1:]:
        if n == prev + 1:
            prev = n
        else:
            out.append((start, prev))
            start = prev = n
    out.append((start, prev))
    return out


def changed_ranges(hunks: list[Hunk]) -> list[ChangedRange]:
    ranges: list[ChangedRange] = []
    for h in hunks:
        new_line = h.new_start
        changed: set[int] = set()
        _, last_new = new_side_span(h)
        for line in h.lines:
            tag = line[0] if line else " "
            if tag == "+":
                changed.add(new_line)
                new_line += 1
            elif tag == " ":
                new_line += 1
            elif tag == "-":
                # A deletion consumes no new-file line, so associate it with the
                # current position, clamped into the hunk's new-file span. The
                # extra floor of 1 matters when git reports `+0,0` ("before the
                # first line") for a deletion at the top of a file: without it
                # this emits start_line=0, which breaks the 1-indexed contract in
                # models.py and, worse, does not crash -- a consumer slicing with
                # `line - 1` gets -1 and silently wraps to the LAST line of the
                # file. Flooring at 1 points at the new-file line that now sits
                # immediately after the deleted block.
                #
                # The two failure directions are asymmetric because K0 is only a
                # scope guard: a range one line too wide merely lets a stray
                # finding through to K1/K2, which will kill it, whereas an invalid
                # or too-narrow range kills a real finding permanently and costs
                # recall that nothing downstream can recover.
                pos = min(max(new_line, h.new_start, 1), max(last_new, 1))
                changed.add(pos)
            elif tag == "\\":
                continue
        for start, end in _merge(sorted(changed)):
            ranges.append(ChangedRange(file=h.file, start_line=start, end_line=end))
    return ranges


@lru_cache(maxsize=8)
def added_lines_by_file(diff: str) -> "Mapping[str, tuple[tuple[int, str], ...]]":
    """Every line the diff ADDS, as `(new-file line number, text)`, per new path.

    From `parse_diff`'s hunks and the same new-side walk `changed_ranges` does — a `+`
    line is one new line, a context line advances past one, a `-` line and a `\\` marker
    consume none — rather than from a second reading of the diff grammar, which is the
    duplication `changed_files_by_volume` records. So a `+++ ` or `--- ` at the start of
    a line INSIDE a hunk stays content here too.

    CACHED because the detector registry asks once per file of the review and the answer
    is the same diff every time; `str` caches its own hash, so a hit costs a lookup.

    READ-ONLY BY CONSTRUCTION, because a cached answer is SHARED: every caller with the
    same diff — concurrent reviews included — gets the same object, so a caller that
    wrote into a plain dict would have changed what the next one reads. The mapping is a
    `MappingProxyType` and its values are tuples, so a write raises instead.
    """
    rows: dict[str, list[tuple[int, str]]] = {}
    for h in parse_diff(diff):
        if not h.file or h.deleted:
            continue
        new_line = h.new_start
        for line in h.lines:
            tag = line[0] if line else " "
            if tag == "+":
                rows.setdefault(h.file, []).append((new_line, line[1:]))
                new_line += 1
            elif tag == " ":
                new_line += 1
    return MappingProxyType({path: tuple(found) for path, found in rows.items()})


def order_by_change_volume(paths: Iterable[str], diff: str) -> list[str]:
    """`paths` reordered most-changed-first, so a cap on them cuts the least evidence.

    THE SET IS UNCHANGED — this only sorts. Both callers bound the result with the same
    `max_files` they always did, so the only thing that moves is WHICH files survive that
    bound, never how many.

    Both entry points used to take the alphabetically first `max_files` paths, and
    alphabetical order is uncorrelated with how much a file changed. Replayed over the
    cached real pull-request diffs (50 of them, the cap binds on 7): the alphabetical cut
    SELECTED 64.4% of the changed lines where the same number of slots spent on the
    most-changed files selects 91.0%. Raising the cap instead was priced in the same
    replay and buys less — 87.9% at 40 slots — for context the engine would have to pay
    for. The worst case was a 106-file diff at 15.5% coverage, which sent a 2-line
    constants file and dropped a 194-line test.

    🔴 THOSE ARE SELECTION FIGURES, AND SELECTION WAS AN UPPER BOUND ON WHAT A LENS READ.
    This function orders what `harness/prepare` FETCHES. Between that and a lens sat (until
    the lens engine went on 2026-11-24) `hunt.ensemble._truncate`, cutting the whole
    rendered prefix at `Config.max_context_chars`, and `context/packer.render_prefix`
    emitted `## FILE CONTEXT` at the END of the block that carried the code under review —
    deliberately, with only the description, the spec and the commit list after it and none
    of the three able to displace it. That comment records that on a real 22-file pull
    request the section is 82% of the prefix and is trimmed on every one. Until 2026-09-07
    the paragraph above said the cut "carried" those lines, with no such qualifier, which
    reads as what the model sees; it does not. Measured on the 6 of those same 7 whose file
    BODIES are also cached, by the same replay's second table: over those 6, selection
    reaches 90.5% of the changed lines and the cut DELIVERS 18.8% — 0.0% on four of the
    six, where not one selected file's head content survives whole, and 64.3% at best. The
    two denominators are different populations and are named here for that reason. The
    64.4-against-91.0 comparison stands: it is the right comparison for the thing it
    compares, which is which files are fetched, and it says nothing about delivery.

    Ties break on the path so the answer is a function of the diff alone; a repository
    where every file changed by the same amount must not reorder its own review between
    two runs. A path with no countable lines — a binary file, a mode-only change, a pure
    rename, anything `parse_diff` yields no hunk body for — counts 0 and sorts last among
    equals rather than being dropped, because this function's job is the order and the
    callers' bound is the only thing allowed to drop a file.

    THE FIRST CHARACTER IS THE WHOLE TEST, and a `+++`/`---` exclusion here would be a
    bug rather than a safeguard. A real header never reaches `hunk.lines`: `parse_diff`
    treats those bytes as a header only while `current_hunk is None`. INSIDE a hunk they
    are content — a deleted `-- comment` renders as `--- comment`, the ordinary comment
    prefix in SQL, Lua, Haskell and Ada, which is the measured case `parse_diff`'s own
    header branch exists for. Excluding them undercounted exactly those files and sank a
    heavily rewritten migration below a trivial one. The published figures above survive
    the correction: replayed over the same 50 diffs the two counting rules disagree on 0
    counts, 0 orders and 0 selected sets, so the corpus simply never exercised it — which
    is why the guard against it is a test over a real `git diff` and not this paragraph.
    """
    counts: dict[str, int] = {}
    for hunk in parse_diff(diff):
        if not hunk.file:
            continue
        counts[hunk.file] = counts.get(hunk.file, 0) + sum(
            1 for line in (hunk.lines or []) if line[:1] in ("+", "-")
        )

    def volume(path: str) -> int:
        """This path's changed lines, however the caller spelled the path.

        CALLERS HAVE SPELLED IT TWO WAYS. `parse_diff` undoes git's C-style path
        quoting, the eval door's `changed_paths` does not, so a non-ASCII filename
        arrives here as `"b/f\\303\\266.py"` while its count is filed under `fö.py`.
        Both doors now select through `changed_files_by_volume` and pass decoded names;
        the reconciliation stays for the callers that still pass `changed_paths` names.
        Left unreconciled that file scored 0 and sorted LAST — the cap then cut the very
        file the ordering exists to keep, and only for repositories that do not name
        their files in ASCII.

        Raw key FIRST, so a path that already matches is never rewritten: a file that
        genuinely lives in a directory named `b` has had one prefix stripped by the
        caller already, and stripping a second would invent a miss where there was none.
        """
        if path in counts:
            return counts[path]
        return counts.get(_strip_prefix(_unquote_c_path(path)), 0)

    return sorted(paths, key=lambda p: (-volume(p), p))


def changed_files_by_volume(diff: str) -> list[str]:
    """The changed files BOTH doors choose `file_context` from, most-changed first.

    🔴 ONE DERIVATION, BECAUSE TWO PARSERS WERE TWO PATH SETS. `harness/prepare` took its
    candidates from `parse_diff`'s hunk files and the eval door from `changed_paths`, which
    reads `+++ ` lines and does not undo git's C-style quoting. `elide_diff_sections`
    names each section with `parse_diff` too, so for a non-ASCII over-cap path the eval
    door fetched it under its quoted spelling `"b/f\\303\\266.css"`, which names no file in
    the repository, so it never gated it and never elided it, while
    the CLI door elided both its body and its diff section — the arm every published
    number describes diverging from the arm that ships, for every repository that does
    not name its files in ASCII. `CLAUDE.md`: a derivation written by hand in several
    places is the defect itself.

    A deleted file is a candidate here, as it always was in `prepare`: it has a base side
    there, and at the eval door it takes its `max_files` slot and fetches nothing — the
    same pinned divergence as the eval door having no base side at all.
    """
    return order_by_change_volume({hunk.file for hunk in parse_diff(diff) if hunk.file}, diff)
