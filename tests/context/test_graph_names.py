# tests/context/test_graph_names.py
"""`build_graph(sources, names=...)` — the index asked about SOME names only.

WHY THE PARAMETER EXISTS. The reference pass was O(lines x distinct defined names) when the
parameter came, which was right for the packer's question (every neighbour of a changed
symbol) and wrong for the touch picture's (who calls what THESE FILES define): on a
thousand-file repository it was the whole cost. It answers from a word index now
(`test_graph_word_index.py`), and the restriction still spares it every hit nobody will ask
about. So the caller may name the symbols it will ask about, and the pass runs for
those alone while the DEFINITIONS are still collected for every symbol — ambiguity is a
property of the whole index, and a name defined in two files must stay ambiguous whether or
not anyone asked about the other file.

What these tests pin is the contract's two halves: restricted answers equal unrestricted
answers for the names asked about, and a name not asked about has definitions and no hits.
"""
from __future__ import annotations

import pathlib

from diffox.context.graph import build_graph

HELPER = "def helper(x):\n    return x + 1\n"
USER_1 = "from helper import helper\n\ndef first():\n    return helper(1)\n"
USER_2 = "from helper import helper\n\ndef second():\n    return helper(2)\n"
DUP_1 = "def dup(x):\n    return x\n"
DUP_2 = "def dup(x):\n    return -x\n"

FIVE = {
    "helper.py": HELPER,
    "user1.py": USER_1,
    "user2.py": USER_2,
    "dup1.py": DUP_1,
    "dup2.py": DUP_2,
}


def _callers(g, file, name):
    """The callers of `name` outside `file`, as `external_callers` answered them until it went on 2026-11-25 (step 8 of
    the one-engine removal): `callers` at four times the limit, the file's own lines left out, cut to the limit."""
    return [(h.file, h.line, h.enclosing, h.snippet)
            for h in g.callers(file, name, limit=200) if h.file != file][:50]


def test_asking_about_one_name_answers_it_as_the_whole_index_does():
    full = build_graph(FIVE)
    only = build_graph(FIVE, names={"helper"})
    want = _callers(full, "helper.py", "helper")
    # the control: the fixture is not one where both sides are empty
    # (an import line and a call line per user: the rows are use-sites, not files)
    assert sorted({row[0] for row in want}) == ["user1.py", "user2.py"]
    assert _callers(only, "helper.py", "helper") == want


def test_the_definitions_are_collected_for_every_name_whatever_was_asked():
    full = build_graph(FIVE)
    only = build_graph(FIVE, names={"helper"})
    assert {n: len(v) for n, v in only._defs.items()} == {
        n: len(v) for n, v in full._defs.items()}
    # the name defined twice is still twice, though nobody asked about it: ambiguity is
    # counted over the whole index
    assert len(only._defs["dup"]) == 2
    assert only.symbols == full.symbols


def test_a_name_not_asked_about_has_definitions_and_no_hits():
    only = build_graph(FIVE, names={"first"})
    assert only._defs["helper"], "the definition must still be there"
    assert only.callers("helper.py", "helper", limit=50) == []
    # the control: without the restriction the same name has callers, so the empty list
    # above is the restriction's doing and not the fixture's
    assert build_graph(FIVE).callers("helper.py", "helper", limit=50)


def test_an_empty_name_set_builds_definitions_and_no_hits_without_raising():
    g = build_graph(FIVE, names=set())
    assert len(g._defs["helper"]) == 1 and len(g._defs["dup"]) == 2
    assert all(rows == [] for rows in g._hits.values())
    assert set(g._hits) == set(g._defs)
    assert g.callers("helper.py", "helper", limit=50) == []


def test_a_name_with_regex_metacharacters_is_matched_literally():
    """`$` is the one metacharacter a symbol name can actually carry (a JavaScript
    identifier), so the fixture defines `a$b`. Unescaped, `a$b` is an end-of-line anchor in
    the middle of a pattern and matches nothing — so `rows` being non-empty is the proof
    that the name was escaped, in the one-scan alternation as well as in its own pattern.

    WHAT THE OTHER TWO NAMES DO NOT PROVE. `a.b` and `x$` are defined nowhere, and a
    pattern is compiled only for a name that is defined AND asked about. This docstring
    used to say that `a.b` "must not make `axb` a hit", which no version of the code could
    fail: `a.b` never becomes a pattern, escaped or not. What they show is that asking
    about an undefined name is harmless — `_hits` has the defined names as its keys and no
    others. `axb` has no hits because nobody asked about it, and the control shows it is
    referenced."""
    js = {
        "lib.js": "function a$b() { return 1 }\nfunction axb() { return 2 }\n",
        "use.js": "import { a$b, axb } from './lib'\nconsole.log(a$b(), axb())\n",
    }
    g = build_graph(js, names={"a$b", "a.b", "x$"})
    rows = [(h.file, h.line) for h in g.callers("lib.js", "a$b", limit=50)]
    assert rows, "a name containing $ must be found literally"
    assert set(g._hits) == {"a$b", "axb"}
    assert g._hits["axb"] == []
    assert build_graph(js)._hits["axb"], "control: unrestricted, axb is referenced"


def test_the_restriction_changes_nothing_on_this_repositorys_own_files():
    """The equivalence on a real artifact: every module of the comment package, asked
    about the names `i18n.py` defines. The fixture above proves the idea on five invented
    files; this one proves it where the imports are real and the names collide."""
    root = pathlib.Path(__file__).resolve().parents[2]
    src = {}
    for p in sorted((root / "src" / "diffox" / "comment").glob("*.py")):
        src[f"src/diffox/comment/{p.name}"] = p.read_text(encoding="utf-8")
    target = "src/diffox/comment/i18n.py"
    assert target in src and len(src) > 5, "the package must be present to compare over"
    full = build_graph(src)
    names = {s.name for s in full.symbols if s.file == target}
    assert names
    only = build_graph(src, names=names)
    compared = 0
    for name in sorted(names):
        want = _callers(full, target, name)
        compared += bool(want)
        assert _callers(only, target, name) == want, name
    assert compared >= 3, "floor: most names here have callers; an all-empty compare proves nothing"
    assert {n: len(v) for n, v in only._defs.items()} == {
        n: len(v) for n, v in full._defs.items()}
