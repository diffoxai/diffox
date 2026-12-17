import re
import sys

import pytest

from diffox.models import ReviewInput, ChangedRange, ChangedSymbol, BlastRadius
from diffox.context.symbols import symbol_diff, blast_radius
from diffox.context.diff import parse_diff, changed_ranges

A_PY = (
    "def helper(x):\n"          # 1
    "    return x + 1\n"        # 2
    "\n"                        # 3
    "\n"                        # 4
    "class Greeter:\n"          # 5
    "    def greet(self, name):\n"   # 6
    "        return helper(name)\n"  # 7
)

B_PY = (
    "from a import helper\n"    # 1
    "\n"                        # 2
    "\n"                        # 3
    "def caller():\n"          # 4
    "    return helper(3)\n"    # 5
)

GO_SRC = (
    "package main\n"           # 1
    "\n"                       # 2
    "func Add(a int, b int) int {\n"  # 3
    "\treturn a + b\n"         # 4
    "}\n"                      # 5
)


def test_symbol_diff_python_function_and_method():
    ri = ReviewInput(diff="", file_context={"a.py": A_PY})
    changed = [
        ChangedRange(file="a.py", start_line=2, end_line=2),
        ChangedRange(file="a.py", start_line=7, end_line=7),
    ]
    syms = symbol_diff(ri, changed)
    assert syms == [
        ChangedSymbol(file="a.py", name="helper", kind="function",
                      start_line=1, end_line=2),
        ChangedSymbol(file="a.py", name="greet", kind="method",
                      start_line=6, end_line=7),
    ]


def test_symbol_diff_go_function():
    ri = ReviewInput(diff="", file_context={"m.go": GO_SRC})
    syms = symbol_diff(ri, [ChangedRange(file="m.go", start_line=4, end_line=4)])
    assert len(syms) == 1
    assert syms[0].name == "Add"
    assert syms[0].kind == "function"
    assert (syms[0].start_line, syms[0].end_line) == (3, 5)


def test_symbol_diff_unknown_language_is_empty():
    ri = ReviewInput(diff="", file_context={"notes.txt": "just text\nmore text\n"})
    syms = symbol_diff(ri, [ChangedRange(file="notes.txt", start_line=1, end_line=1)])
    assert syms == []


def test_blast_radius_textual_reference_scan():
    ri = ReviewInput(diff="", file_context={"a.py": A_PY, "b.py": B_PY})
    symbols = [ChangedSymbol(file="a.py", name="helper", kind="function",
                             start_line=1, end_line=2)]
    blast = blast_radius(ri, symbols)
    assert blast == [
        BlastRadius(
            symbol="a.py:helper",
            callers=["a.py:greet", "b.py:<module>", "b.py:caller"],
            callees=[],
        )
    ]


# ---------------------------------------------------------------------------
# Review regression tests. Everything above this line is the plan's verbatim
# Task 5 suite and must stay byte-identical.
# ---------------------------------------------------------------------------

U_PY = (
    "import os\n"          # 1
    "\n"                   # 2
    "\n"                   # 3
    "def alpha(x):\n"      # 4
    "    return x + 1\n"   # 5
    "\n"                   # 6
    "\n"                   # 7
    "def beta(y):\n"       # 8
    "    return y * 2\n"   # 9
)

U_DIFF = (
    "--- a/u.py\n"
    "+++ b/u.py\n"
    "@@ -1,2 +1,9 @@\n"
    " import os\n"
    "+\n"
    "+\n"
    "+def alpha(x):\n"
    "+    return x + 1\n"
    "+\n"
    "+\n"
    "+def beta(y):\n"
    "+    return y * 2\n"
)


def test_symbol_diff_range_spanning_two_siblings_returns_both():
    """One changed range covering two adjacent functions must resolve BOTH.

    Driven through the real pipeline (parse_diff -> changed_ranges ->
    symbol_diff) because that is where the collapse bites: a single hunk adding
    two functions yields ONE ChangedRange, and only the first symbol used to
    survive -- the second reached no finder lens and got no blast radius.
    """
    ranges = changed_ranges(parse_diff(U_DIFF))
    assert ranges == [ChangedRange(file="u.py", start_line=2, end_line=9)]

    ri = ReviewInput(diff=U_DIFF, file_context={"u.py": U_PY})
    assert symbol_diff(ri, ranges) == [
        ChangedSymbol(file="u.py", name="alpha", kind="function",
                      start_line=4, end_line=5),
        ChangedSymbol(file="u.py", name="beta", kind="function",
                      start_line=8, end_line=9),
    ]


JAVA_CLASS = (
    "class Foo {\n"          # 1
    "    Foo(int x) {\n"     # 2
    "        this.x = x;\n"  # 3
    "    }\n"                # 4
    "}\n"                    # 5
)


def test_symbol_diff_whole_class_range_keeps_the_class():
    """Containment, not overlap.

    The constructor is the smallest span *overlapping* a whole-class range but
    does not enclose it; attributing a class-level edit to the constructor alone
    is wrong. Per-line innermost resolution reports both.
    """
    ri = ReviewInput(diff="", file_context={"Foo.java": JAVA_CLASS})
    syms = symbol_diff(ri, [ChangedRange(file="Foo.java", start_line=1, end_line=5)])
    assert [(s.name, s.kind, s.start_line, s.end_line) for s in syms] == [
        ("Foo", "class", 1, 5),
        ("Foo", "method", 2, 4),
    ]


DEC_PY = (
    "from functools import cache\n"  # 1
    "\n"                             # 2
    "@cache\n"                       # 3
    "def compute(x):\n"              # 4
    "    return x * 2\n"             # 5
)


def test_symbol_diff_decorator_only_change_resolves_to_the_definition():
    """Adding/removing a decorator is a change to the definition it wraps."""
    ri = ReviewInput(diff="", file_context={"d.py": DEC_PY})
    assert symbol_diff(ri, [ChangedRange(file="d.py", start_line=3, end_line=3)]) == [
        ChangedSymbol(file="d.py", name="compute", kind="function",
                      start_line=3, end_line=5),
    ]


DEC_METHOD_PY = (
    "class C:\n"                # 1
    "    @property\n"           # 2
    "    @functools.cache\n"    # 3
    "    def value(self):\n"    # 4
    "        return 1\n"        # 5
)


def test_symbol_diff_stacked_decorators_on_a_method():
    """tree-sitter puts every stacked decorator in ONE decorated_definition, so
    the span reaches up to the first decorator and the method label survives."""
    ri = ReviewInput(diff="", file_context={"c.py": DEC_METHOD_PY})
    assert symbol_diff(ri, [ChangedRange(file="c.py", start_line=2, end_line=2)]) == [
        ChangedSymbol(file="c.py", name="value", kind="method",
                      start_line=2, end_line=5),
    ]


TS_DECORATED_EXPORT = (
    "@Injectable()\n"        # 1
    "export class Svc {\n"   # 2
    "  run(): void {}\n"     # 3
    "}\n"                    # 4
)


def test_symbol_diff_typescript_decorator_above_export():
    """TS/TSX/JS attach a decorator INSIDE the declaration node -- except when
    the declaration is exported, where the decorator hops up into an
    export_statement wrapper. Same defect as Python's decorated_definition."""
    ri = ReviewInput(diff="", file_context={"svc.ts": TS_DECORATED_EXPORT})
    syms = symbol_diff(ri, [ChangedRange(file="svc.ts", start_line=1, end_line=1)])
    assert [(s.name, s.kind, s.start_line, s.end_line) for s in syms] == [
        ("Svc", "class", 1, 4),
    ]


NESTED_PY = (
    "class C:\n"                # 1
    "    def m(self):\n"        # 2
    "        def inner():\n"    # 3
    "            return 1\n"    # 4
    "        return inner()\n"  # 5
)


def test_nested_function_inside_a_method_is_a_function_not_a_method():
    """Only DIRECT class members get promoted to "method"."""
    ri = ReviewInput(diff="", file_context={"n.py": NESTED_PY})
    assert symbol_diff(ri, [ChangedRange(file="n.py", start_line=4, end_line=4)]) == [
        ChangedSymbol(file="n.py", name="inner", kind="function",
                      start_line=3, end_line=4),
    ]


def test_identical_span_tie_breaks_to_the_parent():
    """Documented, intentional: when a parent and child share an identical span
    the parent wins. Do not "fix" this into the child."""
    ri = ReviewInput(diff="", file_context={"I.java": "interface I { int f(); }\n"})
    syms = symbol_diff(ri, [ChangedRange(file="I.java", start_line=1, end_line=1)])
    assert [(s.name, s.kind) for s in syms] == [("I", "type")]


TS_SRC = (
    "export interface Shape {\n"        # 1
    "  area(): number;\n"               # 2
    "}\n"                               # 3
    "export type Id = string;\n"        # 4
    "export function makeId(): Id {\n"  # 5
    "  return 'x';\n"                   # 6
    "}\n"                               # 7
    "export class Circle {\n"           # 8
    "  area(): number {\n"              # 9
    "    return 1;\n"                   # 10
    "  }\n"                             # 11
    "}\n"                               # 12
)

JS_SRC = (
    "function add(a, b) {\n"  # 1
    "  return a + b;\n"       # 2
    "}\n"                     # 3
    "class Box {\n"           # 4
    "  open() {\n"            # 5
    "    return 1;\n"         # 6
    "  }\n"                   # 7
    "}\n"                     # 8
)

RB_SRC = (
    "module Util\n"         # 1
    "  class Greeter\n"     # 2
    "    def greet(name)\n" # 3
    "      name\n"          # 4
    "    end\n"             # 5
    "    def self.build\n"  # 6
    "      new\n"           # 7
    "    end\n"             # 8
    "  end\n"               # 9
    "end\n"                 # 10
)

JAVA_SRC = (
    "interface Shape {\n"                 # 1
    "    int area();\n"                   # 2
    "}\n"                                 # 3
    "class Circle implements Shape {\n"   # 4
    "    Circle() {}\n"                   # 5
    "    public int area() {\n"           # 6
    "        return 1;\n"                 # 7
    "    }\n"                             # 8
    "}\n"                                 # 9
)


@pytest.mark.parametrize(
    "path,source,expected",
    [
        ("s.ts", TS_SRC, [("Shape", "type"), ("Id", "type"), ("makeId", "function"),
                          ("Circle", "class"), ("area", "method")]),
        ("s.tsx", TS_SRC, [("Shape", "type"), ("Id", "type"), ("makeId", "function"),
                           ("Circle", "class"), ("area", "method")]),
        ("s.js", JS_SRC, [("add", "function"), ("Box", "class"), ("open", "method")]),
        ("s.rb", RB_SRC, [("Util", "class"), ("Greeter", "class"),
                          ("greet", "method"), ("build", "method")]),
        ("S.java", JAVA_SRC, [("Shape", "type"), ("area", "method"), ("Circle", "class"),
                              ("Circle", "method"), ("area", "method")]),
    ],
    ids=["typescript", "tsx", "javascript", "ruby", "java"],
)
def test_symbol_kinds_per_language(path, source, expected):
    """Guard every configured language against a grammar node-type rename, which
    would otherwise silently degrade a whole language to zero symbols."""
    ri = ReviewInput(diff="", file_context={path: source})
    last = len(source.splitlines())
    syms = symbol_diff(ri, [ChangedRange(file=path, start_line=1, end_line=last)])
    assert [(s.name, s.kind) for s in syms] == expected


# --- the "degrade to empty" contract is only a contract if it holds ----------

def _deep_union_ts(members: int | None = None) -> str:
    """A generated TypeScript union of string literals — icon names, country
    codes, a GraphQL enum. Ordinary generated source whose parse tree nests one
    `union_type` per member, because `A | B | C` is left-recursive.

    SIZED FROM THE INTERPRETER'S OWN LIMIT, not pinned at a literal: the walk
    spends one frame per level, so a hard-coded 1200 decides the result by
    `sys.setrecursionlimit` rather than by the code under test — green at the
    default 1000 and red at 10000, with the fix equally correct in both.
    """
    if members is None:
        members = sys.getrecursionlimit() + 200
    return "export type T = " + " | ".join('"m%d"' % i for i in range(members)) + ";\n"


def test_a_deeply_nested_parse_tree_degrades_to_empty_instead_of_raising():
    """`_collect_symbols` promises "an empty list (never raises)" in its own
    docstring, and the recursive `visit` used to sit OUTSIDE both `try` blocks.

    A generated union of >= ~1000 members nests deeper than the interpreter's
    recursion limit, so the RecursionError escaped `build_context_pack`, then
    `review()`, then the CLI as exit 1 — and the hosted worker re-handed the
    delivery five times, each attempt dying identically before a single model
    call was made.
    """
    from diffox.context.symbols import _collect_symbols

    assert _collect_symbols(_deep_union_ts(), "typescript") == []


def test_the_context_pack_survives_a_deeply_nested_file():
    """The same source through the contract boundary the review depends on:
    `build_context_pack` must return a pack, not raise.

    The empty `changed_symbols` alone would also be satisfied by an EMPTY pack, so
    the hunk and the changed range are asserted beside it: what this pins is that
    only the symbol walk degraded, not that the whole builder returned nothing.
    """
    from diffox.context.packer import build_context_pack

    src = _deep_union_ts()
    ri = ReviewInput(
        diff=(
            "diff --git a/t.ts b/t.ts\n--- a/t.ts\n+++ b/t.ts\n"
            '@@ -1 +1 @@\n-export type T = "m0";\n+' + src.rstrip("\n") + "\n"
        ),
        file_context={"t.ts": src},
    )
    pack = build_context_pack(ri)
    assert pack.changed_symbols == []
    assert [h.file for h in pack.hunks] == ["t.ts"]
    assert [(r.file, r.start_line) for r in pack.changed_ranges] == [("t.ts", 1)]


def test_a_shallow_file_still_reports_its_symbols():
    """Positive control for the two above: the degrade path must not become the
    only path — an ordinary TS union of the same SHAPE still yields its type."""
    from diffox.context.symbols import _collect_symbols

    assert [(n, k) for n, k, _s, _e in _collect_symbols(_deep_union_ts(3), "typescript")] == [
        ("T", "type"),
    ]


# ---------------------------------------------------------------------------
# A marker line is not a hole in the scan: only the marker itself is.
# ---------------------------------------------------------------------------

def _minified_page() -> str:
    """One minified line carrying a REAL call and a REAL marker, the shape minified
    HTML/CSS puts on one line. The marker is `elide`'s own output, never typed, so a
    change to its wording moves this fixture with it."""
    from diffox.context.elide import carries_marker, elide

    line = elide('<script>helper(1)</script><img src="data:image/png;base64,'
                 + "A" * 500 + '">')
    assert carries_marker(line), "fixture must carry a marker, or it tests nothing"
    return "<!doctype html>\n" + line + "\n"


def test_a_call_SHARING_A_LINE_with_a_marker_is_still_a_caller():
    """🔴 SKIPPING THE WHOLE LINE LOST THE CALL. `blast_radius` used to `continue` past
    any line `carries_marker` accepted, so `helper(1)` in front of an elided image on
    a minified line never counted — a real caller dropped because a payload shared
    its line. Only the marker's own span is masked now."""
    ri = ReviewInput(diff="", file_context={"a.py": A_PY, "page.html": _minified_page()})
    symbols = [ChangedSymbol(file="a.py", name="helper", kind="function",
                             start_line=1, end_line=2)]

    (blast,) = blast_radius(ri, symbols)

    assert "page.html:<module>" in blast.callers


@pytest.mark.parametrize("word", ["payload", "elided", "chars", "sha1"])
def test_the_MARKERS_OWN_WORDS_never_produce_a_caller(word):
    """The other half, which is why a mask exists at all: the marker's words are
    ordinary identifiers, so a changed symbol with one of those names would gain a
    caller that is really a hole in a file."""
    page = _minified_page()
    # POSITIVE CONTROL: the word really is on the line, so an absent caller below is
    # the mask working and not a word the fixture never carried.
    assert re.search(r"\b" + word + r"\b", page)
    ri = ReviewInput(diff="", file_context={"a.py": A_PY, "page.html": page})
    symbols = [ChangedSymbol(file="a.py", name=word, kind="function",
                             start_line=1, end_line=2)]

    (blast,) = blast_radius(ri, symbols)

    assert not [c for c in blast.callers if c.startswith("page.html")]
