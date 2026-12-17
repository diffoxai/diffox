# tests/test_textlines.py
"""The line splitter every line number in this engine is computed with.

`diffox.textlines` was the one module in `src/` whose name appeared in no test
file, while seven modules import it — among them `context/diff.py`,
`context/symbols.py`, `context/graph.py`, `verify/k1_grounding.py`,
`verify/k2_adversarial.py`, `verify/type_refute.py` — plus two tools. Its
behaviour is correct today; what was missing is the net that keeps it correct, and
the cost of a regression here is not a wrong line number, it is the three failures
its own docstring records against real `git diff` output:

* **Truncation** — a diff content line carrying one of the extra Unicode terminators
  splits in two, the tail has no `+`/`-`/space prefix, and the parser treats the hunk
  as finished, discarding every remaining line of it.
* **Off-by-one** — a lone form feed in a context line splits into `" "` and `""`, the
  empty fragment counts as another context line, and every anchor below it misses by
  one.
* **Forgery** — parsing restarts at column 0 on attacker-chosen text, so an added line
  whose *content* contains `<U+2028>+++ b/victim.py<U+2028>@@ -1,1 +900,3 @@` produces
  a `ChangedRange` for a file the PR never touched, and the audit manifest then records
  `K0 True anchor overlaps changed range victim.py:900-900` — a governance record
  asserting an untouched file was in scope.

So each case below is written as a CONTRAST against `str.splitlines()`: the assertion
is the difference between the two, because reverting to `splitlines()` — the obvious,
idiomatic, wrong thing — is the regression this file exists to catch. Git terminates
records on LF alone; these tests pin that rule and nothing else.
"""
import pytest

from diffox.textlines import split_lines

# The eight characters `str.splitlines()` terminates on and git does not. These are
# not exotic: form feeds are ordinary in GNU/Emacs-convention C, Lisp and Python
# sources, U+2028 appears in JS string literals, and U+0085 arrives with anything
# transcoded from a mainframe codepage.
NON_SEPARATORS = [
    ("\x0b", "U+000B LINE TABULATION"),
    ("\x0c", "U+000C FORM FEED"),
    ("\x1c", "U+001C FILE SEPARATOR"),
    ("\x1d", "U+001D GROUP SEPARATOR"),
    ("\x1e", "U+001E RECORD SEPARATOR"),
    ("\x85", "U+0085 NEXT LINE"),
    ("\u2028", "U+2028 LINE SEPARATOR"),
    ("\u2029", "U+2029 PARAGRAPH SEPARATOR"),
]


@pytest.mark.parametrize("char,name", NON_SEPARATORS, ids=[n for _c, n in NON_SEPARATORS])
def test_the_extra_unicode_terminators_do_not_split(char, name):
    """One line in, one line out — even though `splitlines()` returns two."""
    text = f"a{char}b"

    assert text.splitlines() == ["a", "b"], f"{name} is a splitlines() terminator"
    assert split_lines(text) == [f"a{char}b"], f"{name} must not terminate a git record"


@pytest.mark.parametrize("char,name", NON_SEPARATORS, ids=[n for _c, n in NON_SEPARATORS])
def test_the_extra_terminators_do_not_shift_line_numbers(char, name):
    """The off-by-one, in the shape it was measured in.

    A context line that is a single space followed by a form feed: `splitlines()`
    reports two lines, the second empty, and the new-file cursor advances one step too
    far for every line below it.
    """
    text = f"x\n {char}\ny"

    assert len(text.splitlines()) == 4, name
    assert split_lines(text) == ["x", f" {char}", "y"]
    # The line number a consumer would compute for `y`, 1-based.
    assert split_lines(text).index("y") + 1 == 3


def test_a_u2028_payload_cannot_manufacture_a_diff_header():
    """The forgery, verbatim from the docstring: attacker-chosen *content* on one
    added line, which `splitlines()` turns into three records — a file header and a
    hunk header for a file the PR never touched."""
    payload = "+x\u2028+++ b/victim.py\u2028@@ -1,1 +900,3 @@"

    assert payload.splitlines() == ["+x", "+++ b/victim.py", "@@ -1,1 +900,3 @@"]
    assert split_lines(payload) == [payload]


def test_lf_is_the_separator():
    assert split_lines("a\nb\nc") == ["a", "b", "c"]


def test_a_trailing_newline_produces_no_final_empty_element():
    """Callers count lines with this; a phantom final line would make every
    end-of-file range one too long."""
    assert split_lines("a\nb\n") == ["a", "b"]
    assert split_lines("a\n") == ["a"]


@pytest.mark.parametrize("text", ["", "a", "a\n", "a\nb", "a\nb\n", "a\n\nb\n", "\n"])
def test_line_counts_match_splitlines_on_lf_only_text(text):
    """On text containing none of the extra terminators the two must agree exactly.

    That agreement is the reason the trailing-newline rule is written the way it is:
    consumers that migrated from `splitlines()` keep their arithmetic, so the only
    behavioural difference between the two functions is the terminator set.
    """
    assert split_lines(text) == text.splitlines()


def test_exactly_one_trailing_empty_is_dropped():
    """`"a\\n\\n\\n"` is three lines: `a`, then two genuinely empty ones. Only the
    element after the FINAL newline is the artefact of splitting; dropping every
    trailing empty would silently delete real blank lines at end of file and shorten
    the file by however many there were."""
    assert split_lines("a\n\n\n") == ["a", "", ""]
    assert split_lines("\n\n") == ["", ""]
    assert split_lines("\n") == [""]


def test_a_trailing_carriage_return_is_stripped():
    """CRLF files must number the same as LF files, and the `\\r` must not reach a
    quoted snippet: `existing_code` is matched verbatim against the head file, so a
    stray terminator makes the finding unanchored."""
    assert split_lines("a\r\nb\r\n") == ["a", "b"]
    assert split_lines("a\r\nb") == ["a", "b"]
    # A lone `\r` at end of input, with no LF after it, is the same artefact.
    assert split_lines("a\r") == ["a"]
    assert split_lines("\r\n") == [""]


def test_a_bare_carriage_return_inside_a_line_is_not_a_separator():
    """Old-Mac line endings are not git records, and a `\\r` in a string literal is
    ordinary content. `splitlines()` splits here; this must not."""
    assert "a\rb\n".splitlines() == ["a", "b"]
    assert split_lines("a\rb\n") == ["a\rb"]
    assert split_lines("a\rb\r\n") == ["a\rb"]


def test_only_the_final_carriage_return_of_a_record_is_stripped():
    assert split_lines("a\r\r\n") == ["a\r"]


def test_the_empty_string_is_no_lines_at_all():
    """Not `[""]`: an empty file has zero lines, and a one-element result would give
    every consumer a line 1 that does not exist."""
    assert split_lines("") == []
    assert split_lines("") == "".splitlines()
