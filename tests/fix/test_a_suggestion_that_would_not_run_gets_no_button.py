"""A suggestion that would not run gets no button, and the finding still goes up.

Measured on 2026-11-05 over the suggestions published until then: about one published button in eleven would have
committed code that fails. One suggestion on a customer's pull request set a new constant to a name nothing
defines; three Python suggestions read a name from another function's scope. The check is `fix/names.py`, and its seat
is the button (`fix/publish.suggestions_for`). The JavaScript cases below are synthetic and shaped like the measured
ones; no customer code is in them."""
from __future__ import annotations

import subprocess

from diffox.fix import names, publish
from diffox.service.handler import _file_at_head

_JS = "\n".join([
    "const BASE = 'rules';",
    "const NOTE = `${BASE} notes`;",
    "export function build(items, text) {",
    "  const out = [];",
    "  // the work happens here",
    "  return out;",
    "}",
    "export const OPS = { prepare: { maxTokens: 6000 } };",
])


def _js(replacement: str, line: int = 5, before: str = _JS):
    return names.introduced("worker/rapor.js", before, line, line, replacement)


# --- JavaScript ------------------------------------------------------------------------------------------------------

def test_a_name_nothing_defines_is_caught_as_the_measured_one_was():
    assert _js("  const extra = ORTAK_BASLIK_YOK;") == ["ORTAK_BASLIK_YOK"]


def test_a_name_another_file_offers_behind_typeof_is_not_caught():
    """POSITIVE CONTROL for the false alarm ESLint gave four times in the measurement: a guarded call into a global that
    a sibling script defines."""
    assert _js("  if (typeof helperFromAnotherFile === 'function') helperFromAnotherFile(items);") == []


def test_what_the_suggestion_declares_itself_is_not_caught():
    assert _js("  const ids = items.map((it) => it.id).filter(Boolean);") == []


def test_words_in_strings_regexes_templates_and_numbers_are_not_names():
    assert _js("  const hit = /kayıtların.*dökümü/i.test(text) && `${text} gösterme` !== 'x y' && 60_000 > 1;") == []


def test_properties_object_keys_and_standard_globals_are_not_caught():
    assert _js("  out.push({ total: JSON.stringify(items), when: Date.now() }); console.log(OPS.prepare);") == []


def test_a_syntax_error_the_file_did_not_have_is_caught():
    assert _js("  const = 1;") == ["syntax"]


def test_an_unclosed_brace_is_caught_though_the_parser_reports_it_at_the_end_of_the_file():
    assert _js("  if (items.length) {") == ["syntax"]


def test_a_parse_error_far_from_the_suggestion_does_not_stop_the_check():
    """The measured file did not parse in espree or tree-sitter 6 lines above the suggestion, while V8 read it. Only the
    suggestion's own lines decide."""
    broken_above = "const ODD = ;\n" + _JS
    assert _js("  const extra = ORTAK_BASLIK_YOK;", line=6, before=broken_above) == ["ORTAK_BASLIK_YOK"]


def test_a_syntax_error_on_lines_that_read_cleanly_is_caught_in_a_file_broken_elsewhere():
    """In a file the parser is lost in somewhere else, an error on lines that read cleanly before is the
    suggestion's."""
    assert _js("  const = ORTAK_BASLIK_YOK;", line=6, before="const ODD = ;\n" + _JS) == ["syntax"]


def test_lines_the_parser_was_already_lost_on_cannot_be_told():
    lost_already = _JS.replace("  const out = [];", "  const out = ;")
    assert _js("  const = 1;", line=4, before=lost_already) is None


def test_a_declaration_the_suggestion_takes_away_that_the_file_still_uses_is_caught():
    """Renaming `build` leaves the call below undefined, and no name on the suggestion's own line is."""
    before = "export function build(items) {\n  return items;\n}\nexport const all = build([1]);"
    assert _js("export function buildAll(items) {", line=1, before=before) == ["build"]
    assert _js("export function build(items, extra) {", line=1, before=before) == [], "the name kept, a parameter added"
    assert _js("export function build(list) {", line=1, before=before) == ["items"], "a parameter the body still reads"


def test_deleting_a_declaration_nothing_reads_is_not_caught():
    """POSITIVE CONTROL for the rule above: removing a dead variable is a common suggestion, and `NOTE` is read nowhere."""
    assert _js("", line=2) == []


def test_a_renamed_parameter_is_not_caught_for_a_global_of_its_old_name_another_function_reads():
    """POSITIVE CONTROL: `g`'s `x` was never `f`'s parameter, so renaming the parameter leaves `g` as it was. A use
    counts only inside the function the removed declaration was read in."""
    before = "function f(x) { return x; }\nfunction g() { return x.length; }"
    assert _js("function f(y) { return y; }", line=1, before=before) == []
    assert _js("function f(y) { return x; }", line=1, before=before) == ["x"], "the parameter's own use, left behind"
    two_lines = "const ids = items.map((x) =>\n  row.id);"
    assert names.introduced("a.js", "const ids = items.map((row) => row.id);\nexport default ids;", 1, 1, two_lines) \
        == ["row"], "a function the suggestion grows reaches its last line"


def test_an_error_reported_elsewhere_in_a_file_broken_elsewhere_is_not_caught():
    """THE KNOWN LIMIT, kept on purpose and pinned so the docstring cannot drift from it. In a file the parser is
    already lost in, an unclosed brace's error lands at the end of the file, where it cannot be told from the parser's
    own confusion. Blaming it would withhold every button in such a file."""
    assert _js("  if (items.length) {", line=6, before="const ODD = ;\n" + _JS) == []


def test_a_lowercase_jsx_tag_is_an_html_element_and_not_caught():
    """`<section>` is a string to React, not a name anything defines. A capitalised component is a reference and stays
    checked."""
    before = "export const A = () => <div>hi</div>;"
    assert names.introduced("a.jsx", before, 1, 1, "export const A = () => <section><div>hi</div></section>;") == []
    assert names.introduced("a.jsx", before, 1, 1, "export const A = () => <Missing><div>hi</div></Missing>;") \
        == ["Missing"]
    with_section = "const section = 1;\nexport const A = () => <section>hi</section>;"
    assert names.introduced("a.jsx", with_section, 1, 1, "") == [], "a tag is no use of the declaration removed"


def test_a_language_nobody_checks_cannot_be_told():
    assert names.introduced("Program.cs", "class A {}\n", 1, 1, "class A { void B() { Missing(); } }") is None
    assert names.introduced("notes.txt", "a\n", 1, 1, "b") is None


# --- Python ----------------------------------------------------------------------------------------------------------

_PY = "\n".join([
    "LIMIT = 3",
    "",
    "def border():",
    "    alt = make()",
    "    return alt",
    "",
    "def paragraph(p):",
    "    return p",
])


def test_a_name_from_another_functions_scope_is_caught_where_a_name_search_would_pass():
    """The three measured Python cases read a name that exists in the file, in another function. pyflakes knows
    scopes; the JavaScript check would have passed them."""
    assert names.introduced("letter.py", _PY, 8, 8, "    return alt") == ["alt"]


def test_a_module_level_name_and_a_new_local_are_not_caught():
    assert names.introduced("letter.py", _PY, 8, 8, "    width = LIMIT * 2\n    return p, width") == []


def test_a_builtin_read_before_its_local_assignment_is_named_whole():
    """pyflakes keeps a builtin's name as a bare string in `UndefinedLocal`. Read as a tuple, `print` was reported as `p`
    in the reason and the record."""
    assert names.introduced("letter.py", _PY, 8, 8, "    print(p)\n    print = p") == ["print"]


def test_a_python_syntax_error_is_caught():
    assert names.introduced("letter.py", _PY, 8, 8, "    return (") == ["syntax"]


def test_a_python_file_that_does_not_parse_elsewhere_cannot_be_told():
    """Syntax newer than this interpreter, or a conflict marker: read as the suggestion's fault it would withhold every
    button in the file, so it is could-not-tell."""
    conflicted = _PY + "\n<<<<<<< HEAD\n"
    assert names.introduced("letter.py", conflicted, 8, 8, "    return alt") is None


def test_lines_outside_the_file_cannot_be_told():
    assert names.introduced("letter.py", _PY, 40, 41, "    return p") is None


# --- the button ------------------------------------------------------------------------------------------------------

_HEAD = "\n".join(["import time", ""] + [f"# line {n}" for n in range(3, 8)] + [
    "def call():", "    pass", "    for i in range(3):", "        call()", "", "def retry(f):", "    return f()", ""])


def _cap(fid="abc123def456"):
    return {"fingerprint": fid, "published": True,
            "finding": {"file": "src/a.py", "claim": "c", "fix": "retry between attempts",
                        "anchor": {"existing_code": "    for i in range(3):\n        call()",
                                   "start_line": 10, "end_line": 11, "method": "exact"}}}


class _Client:
    def __init__(self, replacement):
        self.answer, self.calls = {"replacement": replacement}, []

    def complete_structured(self, *, system, user, schema, model=None, effort=None):
        self.calls.append(user)
        return self.answer

    def dollars(self):
        return 0.004


def test_a_suggestion_that_would_not_run_is_withheld_and_the_record_says_why():
    out = publish.suggestions_for([_cap()], client=_Client("    for i in range(3):\n        retry_with_backoff(call)"),
                                  head_text=lambda path: _HEAD if path == "src/a.py" else None)
    assert out.by_id == {} and out.broken == 1 and out.refused == 0
    assert "retry_with_backoff" in out.reasons["abc123"] and "would not run" in out.reasons["abc123"]


def test_a_suggestion_that_runs_keeps_its_button():
    """POSITIVE CONTROL: the same file, a fix whose names the file defines."""
    out = publish.suggestions_for([_cap()], client=_Client("    for i in range(3):\n        retry(call)"),
                                  head_text=lambda path: _HEAD)
    assert out.by_id == {"abc123": "    for i in range(3):\n        retry(call)"} and out.broken == 0


def test_without_a_reader_or_a_readable_file_the_button_stays_as_before():
    broken = "    for i in range(3):\n        retry_with_backoff(call)"
    for reader in (None, lambda path: None, lambda path: 1 / 0):
        out = publish.suggestions_for([_cap()], client=_Client(broken), head_text=reader)
        assert out.by_id == {"abc123": broken} and out.broken == 0


def test_the_handlers_reader_gives_the_file_at_the_reviewed_commit(tmp_path):
    repo = tmp_path / "repo"
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.hooksPath=/dev/null", "-C", str(repo)]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "a.py").write_text("x = 1\n")
    subprocess.run([*git, "add", "a.py"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "one"], check=True)
    sha = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    (repo / "a.py").write_text("x = 2\n")
    read = _file_at_head(repo, sha)
    assert read("a.py") == "x = 1\n", "the committed text, not the working tree's"
    assert read("missing.py") is None and _file_at_head(tmp_path / "nowhere", sha)("a.py") is None
