# tests/context/test_diff.py
import pytest
import os
import subprocess
from diffox.models import Hunk, ChangedRange
from diffox.context.diff import parse_diff, changed_ranges, _unquote_c_path

MULTI_FILE_DIFF = (
    "diff --git a/foo.py b/foo.py\n"
    "index e69de29..4b825dc 100644\n"
    "--- a/foo.py\n"
    "+++ b/foo.py\n"
    "@@ -1,3 +1,4 @@\n"
    " import os\n"
    "-x = 1\n"
    "+x = 2\n"
    "+y = 3\n"
    " print(x)\n"
    "diff --git a/bar.py b/bar.py\n"
    "--- a/bar.py\n"
    "+++ b/bar.py\n"
    "@@ -10,2 +10,1 @@\n"
    " keep\n"
    "-remove_me\n"
)


def test_parse_diff_multi_file_and_headers():
    hunks = parse_diff(MULTI_FILE_DIFF)
    assert len(hunks) == 2

    h0 = hunks[0]
    assert isinstance(h0, Hunk)
    assert h0.file == "foo.py"
    assert (h0.old_start, h0.old_lines, h0.new_start, h0.new_lines) == (1, 3, 1, 4)
    assert h0.header == "@@ -1,3 +1,4 @@"
    assert h0.lines == [
        " import os",
        "-x = 1",
        "+x = 2",
        "+y = 3",
        " print(x)",
    ]

    h1 = hunks[1]
    assert h1.file == "bar.py"
    assert (h1.old_start, h1.old_lines, h1.new_start, h1.new_lines) == (10, 2, 10, 1)


def test_parse_diff_default_counts():
    diff = "--- a/z.py\n+++ b/z.py\n@@ -5 +5 @@\n-a\n+b\n"
    hunks = parse_diff(diff)
    assert len(hunks) == 1
    assert (hunks[0].old_start, hunks[0].old_lines) == (5, 1)
    assert (hunks[0].new_start, hunks[0].new_lines) == (5, 1)


def test_parse_diff_new_file_uses_dev_null_old_path():
    diff = (
        "diff --git a/new.py b/new.py\n"
        "new file mode 100644\n"
        "--- /dev/null\n"
        "+++ b/new.py\n"
        "@@ -0,0 +1,2 @@\n"
        "+a = 1\n"
        "+b = 2\n"
    )
    hunks = parse_diff(diff)
    assert len(hunks) == 1
    assert hunks[0].file == "new.py"
    assert hunks[0].lines == ["+a = 1", "+b = 2"]


def test_changed_ranges_added_and_deleted():
    ranges = changed_ranges(parse_diff(MULTI_FILE_DIFF))
    assert ranges == [
        ChangedRange(file="foo.py", start_line=2, end_line=3),
        ChangedRange(file="bar.py", start_line=10, end_line=10),
    ]


def test_changed_ranges_pure_deletion_clamped_to_hunk():
    diff = "--- a/d.py\n+++ b/d.py\n@@ -1,3 +1,2 @@\n line1\n line2\n-line3\n"
    ranges = changed_ranges(parse_diff(diff))
    # deletion at end clamps to last new-file line of the hunk (line 2)
    assert ranges == [ChangedRange(file="d.py", start_line=2, end_line=2)]


def test_parse_diff_whole_file_deletion_keeps_file_identity():
    # Whole-file deletion: git emits `+++ /dev/null`, so the only surviving
    # path is on the `--- ` line. Losing it makes the hunk unmappable to a file.
    diff = (
        "diff --git a/deleted.py b/deleted.py\n"
        "deleted file mode 100644\n"
        "--- a/deleted.py\n"
        "+++ /dev/null\n"
        "@@ -1,3 +0,0 @@\n"
        "-line1\n"
        "-line2\n"
        "-line3\n"
    )
    hunks = parse_diff(diff)
    assert len(hunks) == 1
    assert hunks[0].file == "deleted.py"

    ranges = changed_ranges(hunks)
    assert len(ranges) == 1
    assert ranges[0].file == "deleted.py"


def test_parse_diff_plus_path_wins_over_minus_path():
    # The remembered `--- ` path is only a fallback: whenever `+++ ` carries a
    # real path it wins, both for a rename and for the `--- /dev/null` new-file
    # case (which must keep resolving from `+++ b/...`).
    renamed = parse_diff("--- a/old.py\n+++ b/new.py\n@@ -1 +1 @@\n-a\n+b\n")
    assert renamed[0].file == "new.py"

    created = parse_diff("--- /dev/null\n+++ b/created.py\n@@ -0,0 +1 @@\n+a\n")
    assert created[0].file == "created.py"


def test_changed_ranges_deletion_at_file_start_is_one_indexed():
    # git uses new_start == 0 to mean "before the first line". The emitted range
    # must still be a valid 1-indexed new-file coordinate, otherwise a consumer
    # slicing with `line - 1` gets -1 and silently wraps to the LAST line.
    diff = "--- a/s.py\n+++ b/s.py\n@@ -1,2 +0,0 @@\n-line1\n-line2\n"
    ranges = changed_ranges(parse_diff(diff))
    assert len(ranges) == 1
    # pinned as an invariant, not just as a value:
    assert ranges[0].start_line >= 1
    assert ranges == [ChangedRange(file="s.py", start_line=1, end_line=1)]


def test_changed_ranges_deletion_with_zero_new_lines_uses_new_start():
    # `+1,0` => the deleted block sat before new-file line 1's successor; the
    # position collapses onto new_start. Previously unpinned.
    diff = "--- a/z.py\n+++ b/z.py\n@@ -2,2 +1,0 @@\n-a\n-b\n"
    ranges = changed_ranges(parse_diff(diff))
    assert ranges == [ChangedRange(file="z.py", start_line=1, end_line=1)]


def test_changed_ranges_non_contiguous_subranges_stay_separate():
    # One hunk, two changed blocks separated by context: _merge must NOT join
    # them into a single range spanning the untouched lines in between.
    diff = (
        "--- a/m.py\n"
        "+++ b/m.py\n"
        "@@ -1,5 +1,7 @@\n"
        " a\n"
        "+b\n"
        " c\n"
        " d\n"
        " e\n"
        " f\n"
        "+g\n"
    )
    ranges = changed_ranges(parse_diff(diff))
    assert ranges == [
        ChangedRange(file="m.py", start_line=2, end_line=2),
        ChangedRange(file="m.py", start_line=7, end_line=7),
    ]


# --- git delimits records with LF alone ---------------------------------------
#
# str.splitlines() also terminates on U+000B, U+000C, U+001C-001E, U+0085, U+2028
# and U+2029. Since git's stdout carries reviewed FILE CONTENT, parsing with it let
# content restart the parser at column 0. Three measured consequences, all against
# real `git diff` output: a hunk truncated at the split, an off-by-one from an empty
# fragment counted as a context line, and a forged hunk header putting a file the PR
# never touched into scope.

_SEPARATORS = ["\u000b", "\u000c", "\u001c", "\u0085", "\u2028", "\u2029"]


_FORGED = "\u2028+++ b/victim.py\u2028@@ -1,1 +900,3 @@"

#: EVERY REAL-GIT CASE IN THIS FILE, as `path: (base, change)`: committed together, once, into one repository, and each
#: test reads `git show` of the change commit narrowed to its own paths — real git's bytes for exactly those files.
_REAL_GIT = {
    **{f"sep{i}/w.js": (f"const a = 1;\nconst s = 'x{sep}y';\nconst b = 2;\n",
                        f"const a = 1;\nconst s = 'x{sep}y';\nconst b = 2;\nconst c = 3;\n")
       for i, sep in enumerate(_SEPARATORS)},
    "a.py": ("x = 1\n", f"x = 1\ny = '{_FORGED}'\n"),
    "m.sql": ("BEGIN;\n-- keep the subtotal column for now\nSELECT 1;\nCOMMIT;\n",
              "BEGIN;\nALTER TABLE orders DROP COLUMN subtotal;\nSELECT 1;\nCOMMIT;\n"),
    "fö.py": ("x = 1\ny = 2\n", "x = 1\ny = 3\n"),
    "ascii.py": ("x = 1\ny = 2\n", "x = 1\ny = 3\n"),
    'we"ird.py': ("x = 1\ny = 2\n", "x = 1\ny = 3\n"),
}


@pytest.fixture(scope="module")
def shown(tmp_path_factory):
    """`shown(*paths)`: `git show` of the change commit, narrowed to `paths`. Read-only, so the repository is built once."""
    repo = tmp_path_factory.mktemp("diff") / "r"
    repo.mkdir()
    env = {
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
        "GIT_LITERAL_PATHSPECS": "1",
        "PATH": os.environ["PATH"],
    }

    def g(*a):
        return subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, text=True,
                              encoding="utf-8", env=env).stdout

    g("init")
    g("config", "user.email", "t@e.c")
    g("config", "user.name", "T")
    for side, message in ((0, "base"), (1, "change")):
        for name, bodies in _REAL_GIT.items():
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_text(bodies[side], encoding="utf-8")
        g("add", "-A")
        g("commit", "-m", message)
    return lambda *paths: g("show", "HEAD", "--", *paths)


@pytest.mark.parametrize("sep", _SEPARATORS)
def test_a_separator_in_file_content_does_not_shift_or_truncate(shown, sep):
    path = f"sep{_SEPARATORS.index(sep)}/w.js"

    ranges = changed_ranges(parse_diff(shown(path)))
    assert [(r.file, r.start_line, r.end_line) for r in ranges] == [(path, 4, 4)]


def test_file_content_cannot_forge_a_hunk_header_for_an_untouched_file(shown):
    """The forged range passed K0, and the manifest then recorded that an untouched
    file was in the PR's scope — a governance record asserting a false fact."""
    assert _FORGED in shown("a.py"), "POSITIVE CONTROL: the forged header is in git's bytes"
    files = {r.file for r in changed_ranges(parse_diff(shown("a.py")))}
    assert files == {"a.py"}
    assert "victim.py" not in files


def test_a_deleted_sql_comment_is_content_not_a_file_header(shown):
    """A deleted line starting with '-- ' renders as '--- <text>' — the ordinary
    comment prefix in SQL, Lua, Haskell and Ada. Read as a header it clobbered the
    path and ended the hunk, so changed_ranges came back EMPTY and every finding on
    the migration was killed as 'file not touched by the diff'. Note the trigger is
    the COMMON form: a bare '--' renders '---' and '---' renders '----', neither of
    which matches."""
    ranges = changed_ranges(parse_diff(shown("m.sql")))
    assert [(r.file, r.start_line, r.end_line) for r in ranges] == [("m.sql", 2, 2)]


# --- git C-quotes any path it cannot print as plain ASCII ----------------------
#
# `core.quotePath` is ON by default, so `git diff` on `fö.py` writes
# `+++ "b/f\303\266.py"` — quotes and octal escapes included. Read verbatim, that
# string is the file's identity for the rest of the engine: `_strip_prefix` cannot
# even remove the `b/`, `symbol_diff` looks it up in `file_context` and misses, so
# CHANGED SYMBOLS and BLAST RADIUS are empty for the file; `git_context` hands it
# to git as a literal pathspec, so blame and history are empty; `rules_for` sees
# the extension `.py"`; `is_machine_generated` sees the basename `pnpm-lock.yaml"`
# and stops omitting a quoted lockfile. Worst of all the model is shown TWO names
# for one file (`### "b/f\303\266.py"` in DIFF, `### fö.py` in FILE CONTEXT) and
# both answers lose: report `fö.py` and there is no ChangedRange under that key, so
# K0 kills the finding; report the quoted name and it is published with a path that
# exists nowhere, having skipped K1 (no `file_context` entry to ground against).


def test_a_c_quoted_path_is_decoded_back_to_the_real_name():
    diff = (
        'diff --git "a/f\\303\\266.py" "b/f\\303\\266.py"\n'
        '--- "a/f\\303\\266.py"\n'
        '+++ "b/f\\303\\266.py"\n'
        "@@ -2 +2 @@ x = 1\n"
        "-y = 2\n"
        "+y = 3\n"
    )

    hunks = parse_diff(diff)

    assert [h.file for h in hunks] == ["fö.py"]
    assert [(r.file, r.start_line, r.end_line) for r in changed_ranges(hunks)] == [
        ("fö.py", 2, 2)
    ]


def test_a_quoted_path_from_real_git_matches_the_file_on_disk(shown):
    """The end-to-end shape: the name the parser reports must be the key an
    operator's `file_context` is built under, i.e. the real filename."""
    files = {r.file for r in changed_ranges(parse_diff(shown("fö.py", "ascii.py")))}

    assert files == {"fö.py", "ascii.py"}


def test_an_escaped_quote_in_a_path_is_decoded(shown):
    """git quotes for `"` too, not only for non-ASCII."""
    files = {r.file for r in changed_ranges(parse_diff(shown('we"ird.py')))}

    assert files == {'we"ird.py'}


def test_a_plain_path_that_merely_looks_quoted_is_left_alone():
    """The narrowing that keeps this from over-reaching: git only quotes a path
    when some character needs an escape, so a genuinely git-quoted path ALWAYS
    contains a backslash. A file literally named `"q".py`, or a non-git tool that
    wraps a path in quotes for its own reasons, produces no escape — and must come
    through byte-for-byte as it does today rather than being silently renamed."""
    diff = (
        '--- "a/q.py"\n'
        '+++ "b/q.py"\n'
        "@@ -1 +1 @@\n"
        "-a\n"
        "+b\n"
    )

    assert [h.file for h in parse_diff(diff)] == ['"b/q.py"']


def test_every_three_digit_octal_escape_decodes_or_degrades_but_never_raises():
    """The unquoter is TOTAL. Three octal digits reach 0o777 = 511, not 0o377, so
    `\\400`-`\\777` is a byte value that does not exist; git's `quote_c_style` never
    writes one, but `_header_path` runs on whatever diff string the operator hands
    the CLI. Raising there aborts the whole review before HUNT — strictly worse
    than the lost-context defect the unquoting exists to fix, which merely degraded.
    So: decode git's quoting, or return the input, and never a third thing."""
    for value in range(0o1000):
        raw = f'"b/x\\{value:03o}.py"'
        out = _unquote_c_path(raw)  # must not raise for any of the 512
        if value <= 0o377:
            continue
        assert out == raw, f"\\{value:03o} is not git's quoting: leave it alone"


def test_a_lone_surrogate_in_a_quoted_path_does_not_abort_the_review():
    """The other way the unquoter could raise, same ingress and same blast radius
    as the out-of-range octal.

    A lone surrogate is what you hold after reading bytes with
    `errors="surrogateescape"`, and — reachably — after `json.loads` on an
    operator's Martian JSON, which accepts a `\\udcff` escape and hands back the
    unpaired code point without complaint. `str.encode("utf-8")` refuses to encode
    one, so a single such character anywhere inside a quoted header path used to
    raise `UnicodeEncodeError` out of `parse_diff` and take the run down. Only the
    surrogate itself is unreadable; the rest of the path still resolves."""
    for cp in (0xD800, 0xDBFF, 0xDC00, 0xDCFF, 0xDFFF):
        diff = (
            f'--- "a/b{chr(cp)}\\303\\266.py"\n'
            f'+++ "b/b{chr(cp)}\\303\\266.py"\n'
            "@@ -1 +1 @@\n"
            "-a\n"
            "+b\n"
        )

        (hunk,) = parse_diff(diff)  # must not raise

        assert hunk.file.startswith("b")
        assert hunk.file.endswith("ö.py")


def test_a_diff_with_an_impossible_octal_escape_still_parses():
    """End to end: the review completes with the path degraded, exactly as it did
    before the unquoter existed. `\\401` is the shape that used to raise."""
    diff = (
        '--- "a/hi\\401.py"\n'
        '+++ "b/hi\\401.py"\n'
        "@@ -1 +1 @@\n"
        "-a\n"
        "+b\n"
    )

    assert [h.file for h in parse_diff(diff)] == ['"b/hi\\401.py"']


# --- a rename section names its old path only on the `rename from` line -----------

def test_renamed_from_maps_the_new_path_to_the_old_one_and_reads_nothing_inside_a_hunk():
    from diffox.context.diff import renamed_from

    diff = (
        'diff --git a/big.py b/moved.py\n'
        'similarity index 96%\n'
        'rename from big.py\n'
        'rename to moved.py\n'
        'index 1111111..2222222 100644\n'
        '--- a/big.py\n'
        '+++ b/moved.py\n'
        '@@ -1,3 +1,3 @@\n'
        ' a = 1\n'
        '-rename from prose.md\n'
        '+rename to prose.md\n'
        ' c = 3\n'
        'diff --git "a/f\\303\\266.py" "b/g\\303\\266.py"\n'
        'similarity index 90%\n'
        'rename from "f\\303\\266.py"\n'
        'rename to "g\\303\\266.py"\n'
        '--- "a/f\\303\\266.py"\n'
        '+++ "b/g\\303\\266.py"\n'
        '@@ -1 +1 @@\n'
        '-x = 1\n'
        '+x = 2\n'
        'diff --git a/same.py b/same.py\n'
        '--- a/same.py\n'
        '+++ b/same.py\n'
        '@@ -1 +1 @@\n'
        '-y = 1\n'
        '+y = 2\n'
    )

    # The C-quoted path is unquoted the way `+++ ` is; the prose line inside the hunk
    # is content and maps nothing; an ordinary section maps nothing.
    assert renamed_from(diff) == {"moved.py": "big.py", "gö.py": "fö.py"}
    # FROM THE HUNK, which carries the `--- ` side: one walker over the grammar.
    assert [(h.file, h.old_file, h.deleted) for h in parse_diff(diff)] == [
        ("moved.py", "big.py", False), ("gö.py", "fö.py", False), ("same.py", "same.py", False)]


def test_a_deletion_is_read_off_the_dev_null_header_and_an_emptied_file_is_not_one():
    from diffox.context.diff import deleted_outright

    gone = ("diff --git a/old.py b/old.py\ndeleted file mode 100644\n--- a/old.py\n"
            "+++ /dev/null\n@@ -1,2 +0,0 @@\n-a = 1\n-b = 2\n")
    emptied = ("diff --git a/kept.py b/kept.py\n--- a/kept.py\n+++ b/kept.py\n"
               "@@ -1,2 +0,0 @@\n-a = 1\n-b = 2\n")
    hunks = parse_diff(gone + emptied)
    assert [(h.file, h.deleted) for h in hunks] == [("old.py", True), ("kept.py", False)]
    # `+0,0` alone said both were gone; the emptied file still exists at head.
    assert deleted_outright(hunks) == {"old.py"}
