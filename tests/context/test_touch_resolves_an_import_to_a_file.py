"""An import points at a changed file by its MODULE PATH, and an arrow rests on what it binds.

WHY THIS FILE EXISTS. For two rounds `context/touch.py` asked the code index whether a
caller's imports "point at" a changed file, and the index answers by the file's STEM — right
for handing a model context it can weigh, wrong for an arrow. Every false arrow below was
drawn on 2026-10-12: `from werkzeug.exceptions import NotFound` as a caller of this
repository's own `exceptions.py`; `from tenacity import retry` as a caller of `utilz/retry.py`;
a relative import in ANOTHER package; `db.execute(...)` on a connection that happens to be
called `db`. And with the rule that came after it (a bare call needs the name imported),
removing the pointing test altogether left every test green — it was asserted by nothing.

So each false arrow here stands beside a control that DRAWS, in the same test: the caller
that really imports the changed file, by a path that resolves to it. The pair is what makes
the empty answer the rule's and not the fixture's.
"""
from __future__ import annotations

import os

import pytest

from diffox.context import touch

PY = "def widen(x):\n    return x\n\n\ndef narrow(x):\n    return x\n"
TS = "export function widen(x) { return x }\nexport function narrow(x) { return x }\n"


def _rows(target: str, target_text: str, caller: str, caller_text: str,
          **others: str) -> list[tuple[str, str]]:
    out = touch.edges({target: target_text, caller: caller_text, **others}, [target])
    assert out["truncated"] is False
    return [(r["symbol"], r["kind"]) for r in out["callers"].get(target, [])
            if r["file"] == caller]


# --- the eight false arrows, each with the true one beside it ---------------------------

_FALSE_AND_TRUE = {
    "a dependency's module of the same name": (
        "src/app/exceptions.py", "class NotFound(Exception):\n    pass\n",
        ("src/app/views.py",
         "from werkzeug.exceptions import NotFound\n\n\ndef view():\n    raise NotFound('x')\n"),
        ("src/app/views.py",
         "from app.exceptions import NotFound\n\n\ndef view():\n    raise NotFound('x')\n"),
        [("NotFound", "call")]),
    "a dependency's function named like the changed module": (
        "src/utilz/retry.py", "def retry(times):\n    return times\n",
        ("src/app/jobs.py", "from tenacity import retry\n\n\n@retry(stop=3)\ndef job():\n    return 1\n"),
        ("src/app/jobs.py", "from utilz.retry import retry\n\n\n@retry(stop=3)\ndef job():\n    return 1\n"),
        [("retry", "call")]),
    "a relative import, in another package": (
        "src/pkg/target.py", PY,
        ("src/other/user.py", "from .target import widen\n\nwiden(1)\n"),
        ("src/pkg/user.py", "from .target import widen\n\nwiden(1)\n"),
        [("widen", "call")]),
    "a star import of another package's module of that name": (
        "src/pkg/target.py", PY,
        ("src/app/user.py", "from other.target import *\n\nwiden(1)\n"),
        ("src/app/user.py", "from pkg.target import *\n\nwiden(1)\n"),
        [("widen", "call")]),
    "a typescript import of the same stem in another directory": (
        "src/pkg/target.ts", TS,
        ("src/app/user.ts", "import { widen } from '../other/target'\n\nwiden(1)\n"),
        ("src/app/user.ts", "import { widen } from '../pkg/target'\n\nwiden(1)\n"),
        [("widen", "call")]),
    "a directory on the way that is named like the changed file": (
        "src/events.ts", "export function publish(x) { return x }\n",
        ("src/app/user.ts", "import { publish } from './events/emitter'\n\npublish(1)\n"),
        ("src/app/user.ts", "import { publish } from '../events'\n\npublish(1)\n"),
        [("publish", "call")]),
    "a variable that happens to be called like the module": (
        "src/app/db.py", "def get_db():\n    return 1\n\n\ndef execute(sql):\n    return sql\n",
        ("src/web/views.py",
         "from app.db import get_db\n\n\ndef view():\n    db = get_db()\n    return db.execute('select 1')\n"),
        ("src/web/views.py",
         "from app import db\n\n\ndef view():\n    return db.execute('select 1')\n"),
        [("execute", "call")]),
    "no import at all, under a docstring that shows one": (
        "src/pkg/target.py", PY,
        ("src/app/user.py",
         '"""Usage:\n\nfrom pkg import target\n"""\n\n\ndef f(target):\n    return target.widen(1)\n'),
        ("src/app/user.py",
         "from pkg import target\n\n\ndef f():\n    return target.widen(1)\n"),
        [("widen", "call")]),
}


@pytest.mark.parametrize("case", sorted(_FALSE_AND_TRUE))
def test_an_import_that_does_not_resolve_to_the_changed_file_draws_nothing(case):
    """The eighth is the one the bare-call rule cannot hold up on its own: a qualified call
    through a name nobody bound to the module. And in the seventh the first caller DOES
    import from the changed file — `get_db` is drawn — and it is only `db.execute(` that
    is not: the stem of a file is not a receiver."""
    target, text, false_caller, true_caller, drawn = _FALSE_AND_TRUE[case]
    wanted_of_the_false_one = [("get_db", "call")] if "variable" in case else []
    assert _rows(target, text, *false_caller) == wanted_of_the_false_one
    assert _rows(target, text, *true_caller) == drawn


def test_a_receiver_nobody_bound_to_the_module_is_not_a_call_of_it():
    """The discriminating fixture, alone: a parameter named like the changed file. Without
    the rule that a receiver is a name an IMPORT bound to the module, this is a call."""
    assert _rows("src/pkg/target.py", PY, "src/pkg/user.py",
                 "def f(target):\n    return target.widen(1)\n") == []
    assert _rows("src/pkg/target.py", PY, "src/pkg/user.py",
                 "from . import target\n\n\ndef f():\n    return target.widen(1)\n") == [
        ("widen", "call")]


# --- how each import form resolves --------------------------------------------------------


@pytest.mark.parametrize("caller, text, drawn", [
    # relative: the caller's own directory, one level up per further dot
    ("src/pkg/user.py", "from . import target\n\ntarget.widen(1)\n", [("widen", "call")]),
    ("src/other/user.py", "from . import target\n\ntarget.widen(1)\n", []),
    ("src/app/user.py", "from ..pkg import target as t\n\nt.widen(1)\n", [("widen", "call")]),
    ("src/app/deep/user.py", "from ...pkg.target import widen\n\nwiden(1)\n", [("widen", "call")]),
    ("src/app/deep/user.py", "from ..pkg.target import widen\n\nwiden(1)\n", []),
    ("user.py", "from ...pkg.target import widen\n\nwiden(1)\n", []),
    # absolute: two or more segments, a suffix of the changed file's path
    ("lib/far/user.py", "from pkg.target import widen\n\nwiden(1)\n", [("widen", "call")]),
    ("lib/far/user.py", "from src.pkg.target import widen\n\nwiden(1)\n", [("widen", "call")]),
    ("lib/far/user.py", "from kg.target import widen\n\nwiden(1)\n", []),
    ("lib/far/user.py", "from x.src.pkg.target import widen\n\nwiden(1)\n", []),
    ("lib/far/user.py", "from pkg import target\n\ntarget.widen(1)\n", [("widen", "call")]),
    # one segment: only from the file BESIDE the changed one, the script-style import
    ("src/pkg/user.py", "from target import widen\n\nwiden(1)\n", [("widen", "call")]),
    ("src/app/user.py", "from target import widen\n\nwiden(1)\n", []),
    ("src/pkg/user.py", "import target\n\ntarget.widen(1)\n", [("widen", "call")]),
    ("src/app/user.py", "import target\n\ntarget.widen(1)\n", []),
    ("src/pkg/user.py", "import target as t\n\nt.widen(1)\n", [("widen", "call")]),
    # `import a.b` with no `as` binds a dotted name, which no receiver read here matches
    ("src/app/user.py", "import pkg.target\n\npkg.target.widen(1)\n", []),
    ("src/app/user.py", "import pkg.target\n\n\ndef f(target):\n    return target.widen(1)\n", []),
    ("src/app/user.py", "import pkg.target as t, os\n\nt.widen(1)\n", [("widen", "call")]),
    ("src/app/user.py", "import os, pkg.target as t\n\nt.widen(1)\n", [("widen", "call")]),
    # a module binding is not an import of a function, and gives no bare call
    ("src/app/user.py", "from pkg import target\n\nwiden(1)\n", []),
    # several names, parenthesised, with a statement after a semicolon
    ("src/app/user.py", "from pkg.target import (\n    narrow as n,\n    widen,\n)\nwiden(1)\n",
     [("widen", "call"), ("narrow", "import")]),
    ("src/app/user.py", "from pkg.target import widen; widen(1)\n", [("widen", "call")]),
])
def test_how_a_python_import_resolves(caller, text, drawn):
    assert _rows("src/pkg/target.py", PY, caller, text) == drawn


@pytest.mark.parametrize("caller, text, drawn", [
    # one segment resolves upward from the caller: beside it, or beside a directory above
    ("src/user.py", "from pkg import widen\n\nwiden(1)\n", [("widen", "call")]),
    ("src/app/user.py", "from pkg import widen\n\nwiden(1)\n", [("widen", "call")]),
    ("lib/user.py", "from pkg import widen\n\nwiden(1)\n", []),
    ("lib/user.py", "from src.pkg import widen\n\nwiden(1)\n", [("widen", "call")]),
    ("src/pkg/mod.py", "from . import widen\n\nwiden(1)\n", [("widen", "call")]),
    ("src/pkg/sub/mod.py", "from .. import widen\n\nwiden(1)\n", [("widen", "call")]),
    ("src/user.py", "import pkg\n\npkg.widen(1)\n", [("widen", "call")]),
    ("lib/user.py", "import src.pkg as p\n\np.widen(1)\n", [("widen", "call")]),
])
def test_a_package_s_init_file_answers_to_its_directory(caller, text, drawn):
    """`from pkg import widen` names a directory, and what it imports from is the
    `__init__.py` inside it. One segment resolves only upward from the caller."""
    assert _rows("src/pkg/__init__.py", PY, caller, text) == drawn


@pytest.mark.parametrize("caller, text, drawn", [
    # relative, with and without an extension; `'./target.js'` names `target.ts`
    ("src/pkg/user.ts", "import { widen } from './target'\nwiden(1)\n", [("widen", "call")]),
    ("src/pkg/user.ts", "import { widen } from './target.js'\nwiden(1)\n", [("widen", "call")]),
    ("src/pkg/deep/user.ts", "import { widen } from '../target'\nwiden(1)\n", [("widen", "call")]),
    ("src/pkg/deep/user.ts", "import { widen } from './target'\nwiden(1)\n", []),
    ("user.ts", "import { widen } from '../../pkg/target'\nwiden(1)\n", []),
    # not relative: behind a path alias (one leading `@`, `~` or `#`), or it is a package
    ("src/app/user.ts", "import { widen } from '@/pkg/target'\nwiden(1)\n", [("widen", "call")]),
    ("src/app/user.ts", "import { widen } from '~/pkg/target'\nwiden(1)\n", [("widen", "call")]),
    ("src/app/user.ts", "import { widen } from 'src/pkg/target'\nwiden(1)\n", []),
    ("src/app/user.ts", "import { widen } from 'target'\nwiden(1)\n", []),
    # … also from beside the file: a bare specifier is a package, never a neighbour
    ("src/pkg/user.ts", "import { widen } from 'target'\nwiden(1)\n", []),
    ("src/app/user.ts", "import { widen } from '@/target'\nwiden(1)\n", []),
    ("src/app/user.ts", "import { widen } from '@scope/target'\nwiden(1)\n", []),
    ("src/app/user.ts", "import { widen } from '@acme/pkg/target'\nwiden(1)\n", []),
    # what each form binds
    ("src/pkg/user.ts", "import { narrow as widen } from './target'\nwiden(1)\n",
     [("narrow", "import")]),
    ("src/pkg/user.ts", "import type { widen } from './target'\n", [("widen", "import")]),
    ("src/pkg/user.ts", "import { type widen, narrow } from './target'\nnarrow(1)\n",
     [("widen", "import"), ("narrow", "call")]),
    ("src/pkg/user.ts", "import main, { widen } from './target'\nwiden(1)\n", [("widen", "call")]),
    ("src/pkg/user.ts", "import widen from './target'\nwiden(3)\n", []),
    ("src/pkg/user.ts", "import * as t from './target'\nt.widen(1)\n", [("widen", "call")]),
    ("src/pkg/user.ts", "import * as t from './target'\nwiden(1)\n", []),
    ("src/pkg/user.ts", "import t = require('./target')\nt.widen(1)\n", [("widen", "call")]),
    ("src/pkg/user.ts", "const t = require('./target')\nt.widen(1)\n", [("widen", "call")]),
    ("src/pkg/user.ts", "const t = require('./target').widen\nt.widen(1)\n", []),
    ("src/pkg/user.ts", "const { widen } = require('./target')\nwiden(1)\n", [("widen", "call")]),
    ("src/pkg/user.ts", "const { widen: w, narrow } = require('./target')\nw(1)\nnarrow(1)\n",
     [("widen", "import"), ("narrow", "call")]),
    ("src/pkg/user.ts", "export { widen } from './target'\n", [("widen", "import")]),
    ("src/pkg/user.ts", "export { widen as w } from './target'\n", [("widen", "import")]),
    ("src/pkg/user.ts", "export type { widen } from './target'\n", [("widen", "import")]),
    ("src/pkg/user.ts", "export * from './target'\nwiden(1)\n", []),
    ("src/pkg/user.ts", "export * as t from './target'\nt.widen(1)\n", []),
    ("src/pkg/user.ts", "import './target'\nwiden(1)\n", []),
])
def test_how_a_typescript_import_resolves_and_what_it_binds(caller, text, drawn):
    assert _rows("src/pkg/target.ts", TS, caller, text) == drawn


@pytest.mark.parametrize("caller, text, drawn", [
    ("src/user.ts", "import { widen } from './lib'\nwiden(1)\n", [("widen", "call")]),
    ("src/user.ts", "import { widen } from './lib/index'\nwiden(1)\n", [("widen", "call")]),
    ("src/user.ts", "import { widen } from './lib/index.js'\nwiden(1)\n", [("widen", "call")]),
    ("src/app/user.ts", "import { widen } from '@/src/lib'\nwiden(1)\n", [("widen", "call")]),
    ("src/user.ts", "import { widen } from './library'\nwiden(1)\n", []),
])
def test_an_index_file_answers_to_its_directory(caller, text, drawn):
    assert _rows("src/lib/index.ts", TS, caller, text) == drawn


def test_an_export_of_a_function_is_not_an_import_statement():
    """`export function range(from, to) {` holds the words `export` and `from`, and the
    rule "an export line with `from` in it" took it for a re-export: the function's BODY
    became the continuation lines of an import statement, and every name in it an import.
    A re-export is `export * from`, `export * as ns from`, `export { … } from` and
    `export type { … } from`, and nothing else that begins with `export`."""
    body = ("import { widen } from 'elsewhere'\n\nexport function range(PARAMETER, to) {\n"
            "  const { narrow } = require('./target')\n  return narrow(widen(PARAMETER))\n}\n")
    for parameter in ("from", "lo"):
        text = body.replace("PARAMETER", parameter)
        assert _rows("src/pkg/target.ts", TS, "src/pkg/user.ts", text) == [("narrow", "call")]
        # and the thing itself: the statements are the import on the first line and the
        # `require` on the fourth, each its own; the function's line begins none
        statements = touch._CallerText.of("src/pkg/user.ts", text).statements
        assert statements == {0: (0, 0), 3: (3, 3)}


def test_an_import_line_s_own_keywords_are_never_names_it_binds():
    """The changed file exports functions called `from` and `of`. The caller imports `from`
    from `rxjs` and `of` from the changed file: `of` is a call, and `from` is nothing —
    not from the `from` that every import line carries."""
    target = "export function from(x) { return x }\nexport function of(x) { return x }\n"
    caller = "import { from } from 'rxjs'\nimport { of } from './target'\n\nfrom(of(1))\n"
    assert _rows("src/pkg/target.ts", target, "src/pkg/user.ts", caller) == [("of", "call")]
    # and `type`, which is a modifier in two places and a function's name in this file
    typed = "export function type(x) { return x }\nexport function widen(x) { return x }\n"
    for line in ("import type { widen } from './target'\n",
                 "import { type widen } from './target'\n"):
        assert _rows("src/pkg/target.ts", typed, "src/pkg/user.ts", line) == [("widen", "import")]
    assert _rows("src/pkg/target.ts", typed, "src/pkg/user.ts",
                 "import { default as widen } from './target'\nwiden(1)\n") == []
    # THE RULING'S COST, pinned: a function really called `type`, really imported, is not
    # drawn. The word is the import line's own in two other places, and is never a name.
    assert _rows("src/pkg/target.ts", typed, "src/pkg/user.ts",
                 "import { type } from './target'\ntype(1)\n") == []
    assert _rows("src/pkg/target.ts", typed, "src/pkg/user.ts",
                 "import { widen } from './target'\nwiden(1)\n") == [("widen", "call")]


@pytest.mark.parametrize("text, drawn", [
    ("package c;\n\nimport a.b.Target;\n\nclass U { Object f() { return new Target(); } }\n",
     [("Target", "call")]),
    ("package c;\n\nimport a.b.Target;\n\nclass U { int f() { return Target.widen(1); } }\n",
     [("Target", "import"), ("widen", "call")]),
    ("package c;\n\nimport x.b.Target;\n\nclass U { int f() { return Target.widen(1); } }\n", []),
    ("package c;\n\nimport a.b.*;\n\nclass U { Object f() { return new Target(); } }\n", []),
    ("package c;\n\nimport Target;\n\nclass U { Object f() { return new Target(); } }\n", []),
    ("package c;\n\nclass U { int f() { return Target.widen(1); } }\n", []),
])
def test_how_a_java_import_resolves(text, drawn):
    target = "package a.b;\n\npublic class Target {\n  public static int widen(int x) { return x; }\n}\n"
    assert _rows("src/a/b/Target.java", target, "src/c/U.java", text) == drawn


def test_a_one_segment_java_import_names_no_file_even_from_beside_the_class():
    """Python's one-segment import is the script beside the caller. Java has no such form:
    a class in the same package needs no import, and `import Target;` is the default
    package. The control is the class's whole name, imported from the same place."""
    target = "package a.b;\n\npublic class Target {\n  public static int widen(int x) { return x; }\n}\n"
    body = "\n\nclass U { int f() { return Target.widen(1); } }\n"
    assert _rows("src/a/b/Target.java", target, "src/a/b/U.java", "import Target;" + body) == []
    assert _rows("src/a/b/Target.java", target, "src/a/b/U.java", "import a.b.Target;" + body) == [
        ("Target", "import"), ("widen", "call")]
    assert _rows("src/a/b/Target.java", target, "src/a/b/U.java",
                 "import static a.b.Target.widen;\n\nclass U { int f() { return widen(1); } }\n") == []


def test_binding_a_module_is_not_importing_the_function_it_is_named_after():
    """`comment/badges.py` defines `badges`; `from diffox.comment import badges` binds the
    MODULE, and was read as an import of the function. It is a receiver and nothing more:
    the row appears when the module is called through, and is the call."""
    module = "def widen(x):\n    return x\n"
    assert _rows("src/pkg/widen.py", module, "src/app/user.py", "from pkg import widen\n") == []
    assert _rows("src/pkg/widen.py", module, "src/app/user.py",
                 "from pkg import widen\n\nwiden(1)\n") == []
    assert _rows("src/pkg/widen.py", module, "src/app/user.py",
                 "from pkg import widen\n\nwiden.widen(1)\n") == [("widen", "call")]
    assert _rows("src/pkg/widen.py", module, "src/app/user.py",
                 "from pkg.widen import widen\n") == [("widen", "import")]


def test_a_language_whose_imports_no_rule_here_resolves_draws_nothing():
    """THE RULING, as a test. Go names a package directory and Ruby a file to load; neither
    binds a name this module can follow to one file, so neither draws — whatever the caller
    goes on to call. The control is the same shape in a language that does resolve."""
    go = _rows("pkg/target/target.go", "package target\n\nfunc Widen(x int) int {\n\treturn x\n}\n",
               "cmd/main.go",
               'package main\n\nimport "example.com/pkg/target"\n\nfunc main() {\n\ttarget.Widen(1)\n}\n')
    ruby = _rows("lib2/target.rb", "def widen(x)\n  x\nend\n", "app/user.rb",
                 "require_relative '../lib2/target'\n\nwiden(1)\n")
    assert go == [] and ruby == []
    # no reader means no statements at all, whatever the text looks like
    assert _rows("lib2/target.rb", "def widen(x)\n  x\nend\n", "lib2/user.rb",
                 "from target import widen\n\nwiden(1)\n") == []
    assert _rows("pkg/target/target.py", "def widen(x):\n    return x\n", "cmd/main.py",
                 "from pkg.target import target\n\ntarget.widen(1)\n") == [("widen", "call")]


# --- `as` binds the alias, and only the alias ---------------------------------------------


@pytest.mark.parametrize("text, drawn", [
    # the shape drawn on a module of the hosted service: the import is aliased,
    # and the bare name further down is a parameter
    ("from pkg.target import widen as _widen\n\n\ndef run(x, widen=None):\n    return widen(x)\n",
     [("widen", "import")]),
    ("from pkg.target import widen as tw\nfrom shapely.ops import widen\n\nwiden(1)\n",
     [("widen", "import")]),
    # the alias called: still only an import (a call through an alias of the function is missed)
    ("from pkg.target import widen as tw\n\ntw(1)\n", [("widen", "import")]),
    # ANOTHER function imported under this one's name: `widen(3)` is a call of `narrow`
    ("from pkg.target import narrow as widen\n\nwiden(3)\n", [("narrow", "import")]),
    # the control: no alias, so the bare name is the import
    ("from pkg.target import widen\n\n\ndef run(x):\n    return widen(x)\n", [("widen", "call")]),
])
def test_an_aliased_import_does_not_bind_the_original_name(text, drawn):
    assert _rows("src/pkg/target.py", PY, "src/app/user.py", text) == drawn


# --- time ----------------------------------------------------------------------------------


def test_a_caller_s_imports_are_read_once_however_many_files_changed(monkeypatch):
    """Forty changed files and one caller that imports from each: the caller's import
    statements were re-read for every changed file (12.7 seconds with 50,000 further import
    lines in it, measured 2026-10-12). They are read into bindings once, and a changed file
    looks its own up. Counted, not timed: one reading per statement."""
    read = []
    real = touch._statement_bindings

    def counting(*args, **kwargs):
        read.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(touch, "_statement_bindings", counting)
    changed = [f"src/pkg/mod{i}x.py" for i in range(40)]
    texts = {path: f"def fn{i}x(a):\n    return a\n" for i, path in enumerate(changed)}
    padding = 500
    texts["src/app/caller.py"] = (
        "".join(f"from pkg.mod{i}x import fn{i}x\n" for i in range(40))
        + "import os\n" * padding + "".join(f"fn{i}x(1)\n" for i in range(40)))
    out = touch.edges(texts, changed)
    # eight boxes: the one caller and seven of the changed files it reaches
    assert sum(len(rows) for rows in out["callers"].values()) == touch.MAX_BOXES - 1
    assert out["more"] == 0
    assert len(read) == 40 + padding, f"{len(read)} readings of {40 + padding} import statements"


def test_a_use_on_a_line_longer_than_the_cap_is_not_attributed():
    """A minified bundle is one line, it is not a caller a reader wants drawn, and it is
    where reading each name's use-sites costs the line's length per name. A line over
    `MAX_LINE_CHARS` draws nothing — and does NOT make the picture not whole. The control is
    the same line one character inside the cap."""
    def caller(length: int) -> str:
        line = "import { widen } from './target'; widen(1); "
        return line + "x" * (length - len(line)) + "\n"

    inside = _rows("src/pkg/target.ts", TS, "src/pkg/bundle.ts", caller(touch.MAX_LINE_CHARS))
    assert inside == [("widen", "call")]
    over = touch.edges({"src/pkg/target.ts": TS,
                        "src/pkg/bundle.ts": caller(touch.MAX_LINE_CHARS + 1)}, ["src/pkg/target.ts"])
    assert over["callers"] == {} and over["truncated"] is False and over["more"] == 0
    assert touch.MAX_LINE_CHARS == 4_000


# --- a directory that cannot be listed -----------------------------------------------------


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0,
                    reason="a directory of mode 0 is listable by root, and unknown here")
def test_a_directory_that_cannot_be_listed_cuts_the_walk(tmp_path):
    """`os.walk` swallows the error of a directory it cannot list, so the files in it were
    silently not candidates and the picture was reported whole. It is not: whatever is in
    there was not read. The control is the same tree before the directory is closed."""
    for rel, text in {"src/pkg/target.py": PY,
                      "src/app/user.py": "from pkg.target import widen\n\nwiden(1)\n",
                      "src/locked/other.py": "from pkg.target import widen\n\nwiden(2)\n"}.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    whole = touch.touch(tmp_path, ["src/pkg/target.py"], budget_s=30)
    assert whole["truncated"] is False
    assert sorted(r["file"] for r in whole["callers"]["src/pkg/target.py"]) == [
        "src/app/user.py", "src/locked/other.py"]
    locked = tmp_path / "src" / "locked"
    locked.chmod(0)
    try:
        out = touch.touch(tmp_path, ["src/pkg/target.py"], budget_s=30)
    finally:
        locked.chmod(0o755)
    assert out["truncated"] is True and out["callers"] == {}
    assert out["more"] is None and out["indexed"] == 0 and out["unread"] == []


def test_the_walk_keeps_a_file_that_names_a_package_by_its_directory(tmp_path):
    """The walk keeps a file only if its text names what an import of the changed file
    would spell. For `pkg/__init__.py` that is `pkg`: no import says `__init__`. Looked for
    by the file's stem, this caller was never read."""
    for rel, text in {"src/pkg/__init__.py": PY,
                      "lib/far/user.py": "from src.pkg import widen\n\nwiden(1)\n"}.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    out = touch.touch(tmp_path, ["src/pkg/__init__.py"], budget_s=30)
    assert out["truncated"] is False
    assert [(r["file"], r["symbol"], r["kind"]) for r in out["callers"]["src/pkg/__init__.py"]] == [
        ("lib/far/user.py", "widen", "call")]


def test_a_walked_file_over_the_size_cap_does_not_cut_the_walk(tmp_path):
    """RULED, and the other way from the directory above: one vendored bundle must not cost
    a repository every picture. An arrow no longer rests on the index having seen every
    definition, so a file too large to read is a caller not drawn, and the picture of the
    rest is whole."""
    for rel, text in {"src/pkg/target.py": PY,
                      "src/app/user.py": "from pkg.target import widen\n\nwiden(1)\n",
                      "src/app/bundle.py": ("from pkg.target import widen\n\nwiden(2)\n# "
                                            + "x" * touch.MAX_FILE_BYTES + "\n")}.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    out = touch.touch(tmp_path, ["src/pkg/target.py"], budget_s=30)
    assert out["truncated"] is False
    assert [r["file"] for r in out["callers"]["src/pkg/target.py"]] == ["src/app/user.py"]


# --- the boundary --------------------------------------------------------------------------


def test_many_changed_paths_are_normalised_in_one_pass():
    """Each path was looked for in a LIST of the ones already kept: 3.4 seconds for 40,000
    of them. Same answer, a set beside the list: order kept, duplicates dropped."""
    paths = [f"src/pkg/m{i}.py" for i in range(2000)]
    kept, refused = touch._at_the_boundary(
        [*paths, *(f"./{p}" for p in paths), "../x.py", "/abs.py", "../x.py"])
    assert kept == paths and refused == ["../x.py", "/abs.py"]
