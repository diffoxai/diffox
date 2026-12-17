"""An import resolves to ONE file among the files the walk saw, or to none.

WHY THIS FILE EXISTS. "The module path is the END of the changed file's path, two segments
or more" was the rule for one round, and it is true of too many files. Each of these was
drawn on 2026-10-12: `from app.models import User` in `services/b/app/` onto
`services/a/app/models.py`; `from api.client import Client` in a Python file onto a changed
`web/src/api/client.ts`; `import { signOut } from 'firebase/auth'` onto the repository's own
`src/lib/firebase/auth.ts`; `from email import utils` onto `app/email/utils.py`.

An ending does not name a file. What names one is the ending TOGETHER WITH where the
importing file stands and what else is in the tree — so the walk now hands over every path
it saw, and an import is resolved among those: same language, never the standard library,
never rooted inside a package, the candidate under the caller's own root first.

`edges` takes the paths as `seen`, and they default to the files it was given. Most tests
here pass `seen` wider than `texts` on purpose: the file that decides an import is very
often one the walk had no reason to READ.
"""
from __future__ import annotations

import os
import time

import pytest

from diffox.context import touch

PY = "def widen(x):\n    return x\n\n\ndef narrow(x):\n    return x\n"
TS = "export function widen(x) { return x }\nexport function narrow(x) { return x }\n"
USE = "from pkg.target import widen\n\nwiden(1)\n"


def _rows(target: str, texts: dict, caller: str, *, also_seen=()) -> list[tuple[str, str]]:
    """The rows `caller` draws onto `target`, with `also_seen` paths the walk saw and did
    not keep."""
    out = touch.edges(texts, [target], seen={*texts, *also_seen})
    assert out["truncated"] is False
    return [(r["symbol"], r["kind"]) for r in out["callers"].get(target, [])
            if r["file"] == caller]


# --- the same language family --------------------------------------------------------------


def test_an_import_points_only_at_a_file_of_its_own_language():
    """`from api.client import Client` is Python, and the changed file it was drawn onto is
    TypeScript whose path happens to end `api/client`. The control is the Python file of
    that path, changed in its place."""
    caller = {"server/app.py": "from api.client import Client\n\nc = Client()\n"}
    typescript = {"web/src/api/client.ts": "export class Client {}\n"}
    python = {"api/client.py": "class Client:\n    pass\n"}
    # each time the OTHER file is only seen: read as well, it would be a second definition
    # of `Client`, and "defined once" would decide the test instead of the language
    assert _rows("web/src/api/client.ts", {**typescript, **caller}, "server/app.py",
                 also_seen=python) == []
    assert _rows("web/src/api/client.ts", {**typescript, **caller}, "server/app.py") == []
    assert _rows("api/client.py", {**python, **caller}, "server/app.py",
                 also_seen=typescript) == [("Client", "call")]
    # and a file of another language is not a CANDIDATE either: from `tools/`, which shares
    # no root with it, `backend/api/client.py` is the only Python file of that ending,
    # whatever TypeScript there is
    texts = {"backend/api/client.py": python["api/client.py"],
             "tools/run.py": caller["server/app.py"]}
    assert _rows("backend/api/client.py", texts, "tools/run.py",
                 also_seen=typescript) == [("Client", "call")]


def test_a_relative_import_does_not_cross_languages_either():
    """`'./target'` in a TypeScript file is `target.ts`, not the `target.py` beside it; and
    a Java import is not a Python file under a directory of that package's name."""
    assert _rows("src/pkg/target.py", {"src/pkg/target.py": PY,
                                       "src/pkg/user.ts": "import { widen } from './target'\nwiden(1)\n"},
                 "src/pkg/user.ts") == []
    assert _rows("src/pkg/target.ts", {"src/pkg/target.ts": TS,
                                       "src/pkg/user.ts": "import { widen } from './target'\nwiden(1)\n"},
                 "src/pkg/user.ts") == [("widen", "call")]
    java = "package c;\n\nimport a.b.Target;\n\nclass U { Object f() { return new Target(); } }\n"
    assert _rows("gen/a/b/Target.py", {"gen/a/b/Target.py": "class Target:\n    pass\n",
                                       "src/c/U.java": java}, "src/c/U.java") == []


def test_javascript_and_typescript_are_one_family():
    for target, caller in (("src/pkg/target.js", "src/pkg/user.tsx"),
                           ("src/pkg/target.tsx", "src/pkg/user.js"),
                           ("src/pkg/target.ts", "src/pkg/user.jsx")):
        assert _rows(target, {target: "export function widen(x) { return x }\n",
                              caller: "import { widen } from './target'\nwiden(1)\n"},
                     caller) == [("widen", "call")]


# --- python: never the standard library ----------------------------------------------------


@pytest.mark.parametrize("stem, body, use", [
    ("json", "def dumps(x):\n    return str(x)\n", "import json\n\nprint(json.dumps({}))\n"),
    ("json", "def dumps(x):\n    return str(x)\n", "from json import dumps\n\nprint(dumps({}))\n"),
    ("types", "class SimpleNamespace:\n    pass\n", "import types as t\n\nns = t.SimpleNamespace()\n"),
])
def test_an_import_of_a_standard_library_module_points_at_no_file(stem, body, use):
    """`import json` beside a changed `json.py` was drawn as a call into it. Whose `json`
    that import gets is decided by `sys.path`, which no file says; the reading that is
    almost always right is the standard library's. The control is the same file and the
    same import under a name the standard library does not have."""
    target = f"src/pkg/{stem}.py"
    assert _rows(target, {target: body, "src/pkg/user.py": use}, "src/pkg/user.py") == []
    own = target.replace(stem, stem + "x")
    assert _rows(own, {own: body, "src/pkg/user.py": use.replace(stem, stem + "x")},
                 "src/pkg/user.py") != []


def test_a_package_named_like_a_standard_library_one_is_not_imported_through_it():
    """`from email import utils` — the standard library's — onto the repository's own
    `app/email/utils.py`. The control imports the same file by a path the library has not."""
    target = "app/email/utils.py"
    texts = {target: "def formataddr(pair):\n    return pair\n",
             "app/notify.py": "from email import utils\n\nx = utils.formataddr(('a', 'b'))\n"}
    assert _rows(target, texts, "app/notify.py") == []
    texts["app/notify.py"] = "from app.email import utils\n\nx = utils.formataddr(('a', 'b'))\n"
    assert _rows(target, texts, "app/notify.py") == [("formataddr", "call")]


# --- python: never rooted inside a package --------------------------------------------------


@pytest.mark.parametrize("caller, use", [
    # the file's real name is `diffox.comment.target`: an import that wrote less is not it
    ("tools/audit.py", "from comment.target import widen\n\nwiden(1)\n"),
    # an implicit relative import, inside the package
    ("src/diffox/comment/user.py", "from target import widen\n\nwiden(1)\n"),
    ("src/diffox/comment/user.py", "import target\n\ntarget.widen(1)\n"),
])
def test_a_candidate_whose_root_is_inside_a_package_is_not_one(caller, use):
    """A root directory that itself holds `__init__.py` is not where an import starts: the
    module's real name is longer than what was written. The `__init__.py` files are only
    SEEN here, never read — they are what the walk hands over beside the texts. The control
    is the same tree without them."""
    target = "src/diffox/comment/target.py"
    texts = {target: PY, caller: use}
    inits = ("src/diffox/__init__.py", "src/diffox/comment/__init__.py")
    assert _rows(target, texts, caller, also_seen=inits) == []
    assert _rows(target, texts, caller) != []
    whole = "from diffox.comment.target import widen\n\nwiden(1)\n"
    assert _rows(target, {target: PY, "tools/audit.py": whole}, "tools/audit.py",
                 also_seen=inits) == [("widen", "call")]


def test_the_package_test_is_python_s_and_a_relative_import_needs_no_candidates():
    """Two things the two rules above must NOT do. An `__init__.py` in a directory says
    nothing about the TypeScript under it; and `from .json import dumps` is path
    arithmetic — the file beside the caller, whatever the standard library calls its own."""
    texts = {"src/web/lib/target.ts": TS,
             "src/web/app/page.ts": "import { widen } from '@/lib/target'\nwiden(1)\n"}
    assert _rows("src/web/lib/target.ts", texts, "src/web/app/page.ts",
                 also_seen=["src/web/__init__.py"]) == [("widen", "call")]
    texts = {"src/pkg/json.py": "def dumps(x):\n    return str(x)\n",
             "src/pkg/user.py": "from .json import dumps\n\nprint(dumps({}))\n"}
    assert _rows("src/pkg/json.py", texts, "src/pkg/user.py",
                 also_seen=["src/pkg/__init__.py"]) == [("dumps", "call")]


def test_the_top_of_the_tree_is_a_root_whatever_it_holds():
    """Nothing above the top directory is in the tree to make a module's name longer, so an
    `__init__.py` there refuses nothing. For one round it did — "the top is a root like any
    other" — and a stray `__init__.py` at the top of a repository turned every absolute
    import in it off. Every OTHER directory keeps the rule: the same file one level down
    still refuses the root it sits in."""
    texts = {"pkg/target.py": PY, "app/user.py": USE}
    assert _rows("pkg/target.py", texts, "app/user.py", also_seen=["__init__.py"]) == [
        ("widen", "call")]
    texts = {"src/pkg/target.py": PY, "src/app/user.py": USE}
    assert _rows("src/pkg/target.py", texts, "src/app/user.py",
                 also_seen=["__init__.py"]) == [("widen", "call")]
    assert _rows("src/pkg/target.py", texts, "src/app/user.py",
                 also_seen=["src/__init__.py"]) == []


# --- two files, one ending -----------------------------------------------------------------

_A = "services/a/app/models.py"
_B = "services/b/app/models.py"
_USER = "class User:\n    def __init__(self, name):\n        self.name = name\n"
_VIEW = "from app.models import User\n\n\ndef view():\n    return User(name='x')\n"

#: What `services/b/app/models.py` is, in each row of the table the rule was ruled on.
_B_IS = {
    "defines User too, and the walk did not keep it": None,
    "re-exports it": "from .entities import User  # models\n",
    "is simply different": "class Account:\n    pass\n",
}


@pytest.mark.parametrize("twin", sorted(_B_IS))
def test_an_ending_two_files_share_belongs_to_the_one_under_the_caller_s_root(twin):
    """`services/a/app/models.py` changed. `from app.models import User` in `services/b/app/`
    means b's `models.py` — whatever that file holds, and whether or not the walk had any
    reason to read it — and in `services/a/app/` it means a's. The round before, the import
    was "the end of the changed file's path" from both, and b's view was drawn onto a."""
    texts = {_A: _USER}
    if _B_IS[twin] is not None:
        texts[_B] = _B_IS[twin]
    in_b = {**texts, "services/b/app/views.py": _VIEW}
    assert _rows(_A, in_b, "services/b/app/views.py", also_seen=[_B]) == []
    in_a = {**texts, "services/a/app/views.py": _VIEW}
    assert _rows(_A, in_a, "services/a/app/views.py", also_seen=[_B]) == [("User", "call")]


def test_when_both_twins_define_the_name_and_both_were_read_neither_caller_draws():
    """The fourth row of that table, and the one "defined once" still decides: with b's
    `models.py` kept by the walk and defining `User` as well, the index holds two
    definitions, and a's own view is not drawn either. That rule is unchanged."""
    texts = {_A: _USER, _B: _USER}
    for caller in ("services/a/app/views.py", "services/b/app/views.py"):
        assert _rows(_A, {**texts, caller: _VIEW}, caller) == []


def test_the_same_pair_in_typescript_under_a_path_alias():
    a, b = "packages/a/src/lib/target.ts", "packages/b/src/lib/target.ts"
    page = "import { widen } from '@/lib/target'\n\nexport const page = () => widen(1)\n"
    for twin in (None, "export function other(x) { return x }\n"):
        texts = {a: TS, **({b: twin} if twin else {})}
        assert _rows(a, {**texts, "packages/b/src/app/page.ts": page},
                     "packages/b/src/app/page.ts", also_seen=[b]) == []
        assert _rows(a, {**texts, "packages/a/src/app/page.ts": page},
                     "packages/a/src/app/page.ts", also_seen=[b]) == [("widen", "call")]


_JAVA_A = "mod-a/src/main/java/com/x/Target.java"
_JAVA_B = "mod-b/src/main/java/com/x/Target.java"
_JAVA_TARGET = ("package com.x;\n\npublic class Target {\n"
                "  public static int widen(int x) { return x; }\n}\n")
_JAVA_USER = ("package com.y;\n\nimport com.x.Target;\n\n"
              "class User {\n  int f() { return Target.widen(1); }\n}\n")


def test_the_same_pair_in_java_resolution_alone_with_the_index_s_rule_left_out():
    """THE RESOLUTION, AND ONLY IT. b's class is in `also_seen`: a path, never read, so the
    index holds one `Target` and "defined once" has nothing to say. That is not a tree the
    walk can produce — a Java file spells its own class name, so the walk always reads the
    twin — and what a real tree draws is the test below. Here the question is only which
    file `import com.x.Target;` means from each module: b's from b, a's from a."""
    in_b, in_a = "mod-b/src/main/java/com/y/User.java", "mod-a/src/main/java/com/y/User.java"
    assert _rows(_JAVA_A, {_JAVA_A: _JAVA_TARGET, in_b: _JAVA_USER}, in_b,
                 also_seen=[_JAVA_B]) == []
    assert _rows(_JAVA_A, {_JAVA_A: _JAVA_TARGET, in_a: _JAVA_USER}, in_a,
                 also_seen=[_JAVA_B]) == [("Target", "import"), ("widen", "call")]


def test_one_java_package_in_two_modules_on_a_real_tree_draws_for_neither(tmp_path):
    """What the walk produces. Both classes are read, both define `Target` and `widen`, and
    "defined once" refuses each name: b's user draws nothing onto a's class, which is the
    resolution's doing too, and a's own user draws nothing either, which is only the
    index's. That second half is a known loss, written with the scanner's limits."""
    for user in ("mod-b/src/main/java/com/y/User.java", "mod-a/src/main/java/com/y/User.java"):
        root = tmp_path / user.split("/")[0]
        _tree(root, {_JAVA_A: _JAVA_TARGET, _JAVA_B: _JAVA_TARGET, user: _JAVA_USER})
        out = touch.touch(root, [_JAVA_A], budget_s=30)
        assert out["truncated"] is False and out["indexed"] == 3
        assert out["callers"] == {}
    # the control: with no second module in the tree, a's user is drawn
    _tree(tmp_path / "alone", {_JAVA_A: _JAVA_TARGET,
                               "mod-a/src/main/java/com/y/User.java": _JAVA_USER})
    out = touch.touch(tmp_path / "alone", [_JAVA_A], budget_s=30)
    assert [(r["symbol"], r["kind"]) for r in out["callers"][_JAVA_A]] == [
        ("Target", "import"), ("widen", "call")]


def test_of_two_roots_above_the_caller_neither_is_meant():
    """`a/pkg/target.py` and `a/b/pkg/target.py`, and a caller in `a/b/c/`: both roots are
    above it. This test used to say "the nearer one wins", and for Python that is a guess
    about `sys.path` that a TypeScript alias proved wrong the same day (the test after
    next). Two candidates above the caller say nothing; one says itself."""
    near, far = "a/b/pkg/target.py", "a/pkg/target.py"
    for changed in (near, far):
        assert _rows(changed, {changed: PY, "a/b/c/user.py": USE}, "a/b/c/user.py",
                     also_seen=[near, far]) == []
        assert _rows(changed, {changed: PY, "a/b/c/user.py": USE}, "a/b/c/user.py") == [
            ("widen", "call")]
    # from `a/x/`, only `a` is above the caller: one candidate, and it is meant
    assert _rows(far, {far: PY, "a/x/user.py": USE}, "a/x/user.py",
                 also_seen=[near, far]) == [("widen", "call")]


def test_with_no_root_above_the_caller_the_only_file_of_that_ending_is_meant():
    """`tools/audit.py` and `src/pkg/target.py` share no root, and `from pkg.target import`
    is drawn because nothing else in the tree ends that way (a script that put `src` on its
    path). With a second such file anywhere, it is not: nothing says which."""
    texts = {"src/pkg/target.py": PY, "tools/audit.py": USE}
    assert _rows("src/pkg/target.py", texts, "tools/audit.py") == [("widen", "call")]
    assert _rows("src/pkg/target.py", texts, "tools/audit.py",
                 also_seen=["vendor2/pkg/target.py"]) == []


@pytest.mark.parametrize("caller, drawn", [
    ("src/app/deep/user.py", [("widen", "call")]),       # two directories up
    ("src/app/user.py", [("widen", "call")]),            # beside it
    ("src/other/user.py", []),                           # not above this caller
    ("user.py", []),
])
def test_one_segment_resolves_upward_from_the_caller_and_never_by_being_the_only_one(caller, drawn):
    """`import config`, `from models import User`: one segment names the file beside the
    caller or beside one of the directories above it — and never "the only `target.py` in
    the tree", which is what a dependency of that name would also be."""
    texts = {"src/app/target.py": PY, caller: "from target import widen\n\nwiden(1)\n"}
    assert _rows("src/app/target.py", texts, caller) == drawn


def test_one_segment_means_the_file_beside_the_caller_or_the_only_one_above_it():
    """`import target` in `src/app/user.py`. With `src/target.py` alone: that file. With a
    `target.py` beside the caller as well: the one beside it, and not the one above (this
    test used to be "the nearest file above the caller", which is the same answer here and
    not the same rule). And from `src/app/deep/`, where both are above and neither beside:
    nothing."""
    use = "import target\n\ntarget.widen(1)\n"
    above, beside = "src/target.py", "src/app/target.py"
    assert _rows(above, {above: PY, "src/app/user.py": use}, "src/app/user.py") == [
        ("widen", "call")]
    assert _rows(above, {above: PY, "src/app/user.py": use}, "src/app/user.py",
                 also_seen=[beside]) == []
    assert _rows(beside, {beside: PY, "src/app/user.py": use}, "src/app/user.py",
                 also_seen=[above]) == [("widen", "call")]
    for changed in (above, beside):
        assert _rows(changed, {changed: PY, "src/app/deep/user.py": use},
                     "src/app/deep/user.py", also_seen=[above, beside]) == []


# --- javascript: a bare specifier is a package ----------------------------------------------


@pytest.mark.parametrize("spec, drawn", [
    ("firebase/auth", []),                      # the npm subpath, drawn onto the file below
    ("lib/firebase/auth", []),
    ("src/lib/firebase/auth", []),
    ("@scope/firebase/auth", []),
    ("@/lib/firebase/auth", [("signOut", "call")]),
    ("~/lib/firebase/auth", [("signOut", "call")]),
    ("#/src/lib/firebase/auth", [("signOut", "call")]),
    ("../lib/firebase/auth", [("signOut", "call")]),
])
def test_a_specifier_that_is_neither_relative_nor_aliased_is_a_package(spec, drawn):
    """`import { signOut } from 'firebase/auth'` is the npm package's subpath, and was drawn
    onto the repository's own `src/lib/firebase/auth.ts` because the path ends that way.
    TypeScript's `baseUrl` imports are lost with it; that is the ruling."""
    target = "src/lib/firebase/auth.ts"
    texts = {target: "export function signOut() { return 1 }\n",
             "src/app/menu.ts": f"import {{ signOut }} from '{spec}'\n\nexport const leave = () => signOut()\n"}
    assert _rows(target, texts, "src/app/menu.ts") == drawn


def test_an_aliased_specifier_of_one_segment_resolves_upward_only():
    texts = {"src/pkg/target.ts": TS,
             "src/pkg/deep/user.ts": "import { widen } from '@/target'\nwiden(1)\n"}
    assert _rows("src/pkg/target.ts", texts, "src/pkg/deep/user.ts") == [("widen", "call")]
    texts = {"src/pkg/target.ts": TS,
             "src/app/user.ts": "import { widen } from '@/target'\nwiden(1)\n"}
    assert _rows("src/pkg/target.ts", texts, "src/app/user.ts") == []


# --- java: the import agrees with the file's own package line --------------------------------


@pytest.mark.parametrize("package, drawn", [
    ("package a.b;\n\n", [("Target", "call")]),
    ("", [("Target", "call")]),                          # no package line: the path decides
    ("package z.b;\n\n", []),
    ("package b;\n\n", []),
    ("// package z.b;\npackage a.b;\n\n", [("Target", "call")]),
    # ... and READ FROM CODE: the one inside a block comment decides nothing
    ("/*\n package z.b;\n*/\npackage a.b;\n\n", [("Target", "call")]),
    ("/* was:\npackage a.b;\n*/\npackage z.b;\n\n", []),
])
def test_a_java_import_agrees_with_the_changed_file_s_package_line(package, drawn):
    """`import a.b.Target;` and a file at `…/a/b/Target.java` that says `package z.b;` are
    two classes: the directory is somebody's copy, a generated tree, a test fixture."""
    target = "gen/x/a/b/Target.java"
    texts = {target: package + "public class Target {\n  public int size;\n}\n",
             "src/c/U.java": "package c;\n\nimport a.b.Target;\n\n"
                             "class U { Object f() { return new Target(); } }\n"}
    assert _rows(target, texts, "src/c/U.java") == drawn


# --- a star import binds less ----------------------------------------------------------------


def test_a_star_import_binds_public_top_level_functions_and_classes_only():
    """`from pkg.target import *` then `run(['ls'])` — subprocess's — was a call of the
    changed file's METHOD `run`; `_widen(1)` a call of its private function; and a function
    defined inside another one is not a module's name at all. The control is in the same
    file: the public class and the public function are still calls."""
    target = ("class Job:\n    def run(self):\n        return 1\n\n\n"
              "def _widen(x):\n    return x\n\n\n"
              "def outer():\n    def inner(x):\n        return x\n    return inner\n")
    caller = ("from pkg.target import *\n\nrun(['ls'])\n_widen(1)\ninner(2)\n"
              "Job()\nouter()\n")
    assert _rows("src/pkg/target.py", {"src/pkg/target.py": target, "src/app/u.py": caller},
                 "src/app/u.py") == [("Job", "call"), ("outer", "call")]


# --- the walk hands over what it saw ---------------------------------------------------------


def _tree(root, files):
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def test_the_walk_records_every_code_path_it_passes_and_not_only_what_it_keeps(tmp_path):
    """`sources` reads a file only if it could hold a caller. What decides an import is
    usually a file it had no reason to read — the twin, an `__init__.py` — so the paths are
    kept: every code file in every directory it entered, tests included, and nothing from a
    directory it does not enter."""
    _tree(tmp_path, {
        "src/pkg/target.py": PY, "src/pkg/__init__.py": "", "src/app/user.py": USE,
        "src/app/stranger.py": "print('unrelated')\n", "src/web/page.tsx": "export const x = 1\n",
        "tests/test_stranger.py": "x = 1\n", "docs/notes.md": "widen\n",
        ".claude/worktrees/x/src/pkg/target.py": PY, "node_modules/pkg/target.py": PY,
    })
    seen: set = set()
    kept, cut = touch.sources(tmp_path, ["src/pkg/target.py"], budget_s=30, seen=seen)
    assert cut is False
    assert set(kept) == {"src/pkg/target.py", "src/pkg/__init__.py", "src/app/user.py"}
    assert seen == {"src/pkg/target.py", "src/pkg/__init__.py", "src/app/user.py",
                    "src/app/stranger.py", "src/web/page.tsx", "tests/test_stranger.py"}
    # and the two-value answer is what it always was for a caller that passes no set
    assert touch.sources(tmp_path, ["src/pkg/target.py"], budget_s=30) == (kept, False)


def test_a_changed_file_in_a_directory_the_walk_does_not_enter_is_still_a_candidate(tmp_path):
    """A changed `vendor/` file is read because the pull request touched it, and the walk
    never passes it. It has to be among the paths all the same, or nothing could resolve
    to it."""
    _tree(tmp_path, {"vendor/pkg/target.py": PY, "src/app/user.py": USE})
    out = touch.touch(tmp_path, ["vendor/pkg/target.py"], budget_s=30)
    assert [(r["file"], r["symbol"], r["kind"]) for r in out["callers"]["vendor/pkg/target.py"]] == [
        ("src/app/user.py", "widen", "call")]


def test_touch_resolves_among_the_paths_the_walk_saw(tmp_path):
    """Through the walk, on disk: b's `models.py` defines `User` and never spells the word
    `models`, so it is not read — and b's view is not a caller of a's file all the same,
    because the path was seen. The control is a's own view, in the same tree."""
    _tree(tmp_path, {_A: _USER, _B: _USER,
                     "services/b/app/views.py": _VIEW, "services/a/app/views.py": _VIEW})
    out = touch.touch(tmp_path, [_A], budget_s=30)
    assert out["truncated"] is False and out["indexed"] == 3
    assert [(r["file"], r["symbol"], r["kind"]) for r in out["callers"][_A]] == [
        ("services/a/app/views.py", "User", "call")]


def test_edges_given_only_the_texts_resolves_among_them():
    """The second argument's default: a caller of `edges` that has only texts (the
    service's test fixture builds its document that way) gets the files it passed as the
    tree."""
    out = touch.edges({"src/pkg/target.py": PY, "src/app/user.py": USE}, ["src/pkg/target.py"])
    assert [(r["file"], r["symbol"]) for r in out["callers"]["src/pkg/target.py"]] == [
        ("src/app/user.py", "widen")]


# --- four rules that nothing held ------------------------------------------------------------


def test_a_relative_import_is_a_whole_path_and_not_the_end_of_one():
    """`pkg/user.py` at the top of the tree says `from .target import widen`: that is
    `pkg/target.py`, which is the END of `src/pkg/target.py` and not that file."""
    assert _rows("src/pkg/target.py", {"src/pkg/target.py": PY,
                                       "pkg/user.py": "from .target import widen\n\nwiden(1)\n"},
                 "pkg/user.py") == []
    assert _rows("src/pkg/target.ts", {"src/pkg/target.ts": TS,
                                       "pkg/user.ts": "import { widen } from './target'\nwiden(1)\n"},
                 "pkg/user.ts") == []
    assert _rows("src/pkg/target.py", {"src/pkg/target.py": PY,
                                       "src/pkg/user.py": "from .target import widen\n\nwiden(1)\n"},
                 "src/pkg/user.py") == [("widen", "call")]


def test_a_line_of_code_over_the_cap_begins_no_import_statement():
    """4,230 characters of CODE on the import's own line — the cap is measured on the code
    of a line, with its strings and comments already out — and the call on a short line
    after it. The control is the same import on a line of its own."""
    long_line = "from pkg.target import widen; " + "x = 1; " * 600
    assert len(long_line) > touch.MAX_LINE_CHARS
    assert _rows("src/pkg/target.py", {"src/pkg/target.py": PY,
                                       "src/app/u.py": long_line + "\nwiden(1)\n"}, "src/app/u.py") == []
    assert _rows("src/pkg/target.py",
                 {"src/pkg/target.py": PY,
                  "src/app/u.py": "from pkg.target import widen\n" + "x = 1; " * 600 + "\nwiden(1)\n"},
                 "src/app/u.py") == [("widen", "call")]


def test_more_dots_than_directories_is_an_import_of_nothing():
    """`src/a/u.py` is two directories deep and `from ....pkg.target` climbs three: there is
    no such package. (Cut from the end of the caller's path without the check, the climb
    wraps round and lands on `src/pkg/target.py`.)"""
    assert _rows("src/pkg/target.py", {"src/pkg/target.py": PY,
                                       "src/a/u.py": "from ....pkg.target import widen\n\nwiden(1)\n"},
                 "src/a/u.py") == []
    assert _rows("src/pkg/target.py", {"src/pkg/target.py": PY,
                                       "src/a/u.py": "from ..pkg.target import widen\n\nwiden(1)\n"},
                 "src/a/u.py") == [("widen", "call")]


def test_a_specifier_that_climbs_above_the_root_is_an_import_of_nothing():
    """`'../../../src/pkg/target'` from `src/app/` leaves the checkout and comes back in:
    whatever it names is not a path inside this tree."""
    for spec, drawn in (("../../../src/pkg/target", []), ("../../src/pkg/target", [("widen", "call")]),
                        ("../pkg/target", [("widen", "call")])):
        assert _rows("src/pkg/target.ts", {"src/pkg/target.ts": TS,
                                           "src/app/user.ts": f"import {{ widen }} from '{spec}'\nwiden(1)\n"},
                     "src/app/user.ts") == drawn


# --- whitespace, and how long a statement may be ----------------------------------------------


def test_a_statement_s_whitespace_costs_nothing_to_read():
    """Two statement patterns backtracked over whitespace: `from` followed by 3,990 spaces
    took 13.8 seconds, and a continuation line of 64,000 spaces inside `import { … }` took
    10.8 (measured 2026-10-12). A statement's whitespace is collapsed before any pattern
    sees it. The third shape is the same fault in dots: a relative import's dots could be
    shared out between two groups of one pattern, 0.07 seconds a line and 8.6 for a file
    of them.

    A CLOCK IS ACCEPTABLE HERE for the reason it is in the Go import test: each of these
    is seconds against milliseconds, and the bound is one second for all three together."""
    started = time.perf_counter()
    touch._CallerText.of("src/app/u.py", "from" + " " * 3990 + "x\n")
    touch._CallerText.of("src/app/u.py", ("from" + "." * 3990 + " x\n") * 120)
    touch._CallerText.of("src/app/u.ts", "import {\n" + " " * 64_000 + "\n}\n")
    took = time.perf_counter() - started
    assert took < 1.0, f"{took:.2f}s"


def test_whitespace_inside_a_statement_changes_nothing_it_binds():
    spaced = "from   pkg.target\timport  (\n\n      widen   as\tw ,\n\tnarrow\n)\nnarrow(1)\n"
    assert _rows("src/pkg/target.py", {"src/pkg/target.py": PY, "src/app/u.py": spaced},
                 "src/app/u.py") == [("widen", "import"), ("narrow", "call")]
    spaced = "import   {\n\n\twiden   as   w ,\n   narrow\n}   from   './target'\nnarrow(1)\n"
    assert _rows("src/pkg/target.ts", {"src/pkg/target.ts": TS, "src/pkg/u.ts": spaced},
                 "src/pkg/u.ts") == [("widen", "import"), ("narrow", "call")]


def test_a_statement_longer_than_its_cap_binds_nothing():
    """A statement runs over as many as two hundred lines, and each may be as long as the
    line cap. What the patterns are given is capped as a whole: past
    `_MAX_STATEMENT_CHARS` of collapsed text the statement binds nothing. The control is
    the same import with fewer names."""
    def importing(lines: int) -> str:
        fillers = "".join(
            "    " + ", ".join(f"name_{i:03d}_{j}" for j in range(10)) + ",\n" for i in range(lines))
        return "from pkg.target import (\n" + fillers + "    widen,\n)\nwiden(1)\n"

    def collapsed(text: str) -> int:
        return len(" ".join(text.split()))

    short, long = importing(100), importing(180)
    assert long.count("\n") < 200, "both are within the lines a statement may run"
    assert collapsed(short) < touch._MAX_STATEMENT_CHARS < collapsed(long)
    assert _rows("src/pkg/target.py", {"src/pkg/target.py": PY, "src/app/u.py": short},
                 "src/app/u.py") == [("widen", "call")]
    assert _rows("src/pkg/target.py", {"src/pkg/target.py": PY, "src/app/u.py": long},
                 "src/app/u.py") == []


def test_a_line_is_searched_for_its_calls_once_however_many_names_are_asked_of_it(monkeypatch):
    """Forty functions of the changed file, all called on each of three lines of one
    caller. Every name hits every line, and the line was searched again for each: for a
    file of 4,000-character lines naming 800 functions that was 1.4 seconds over the
    index's own. Counted, not timed: one search per line, and the rows are all there."""
    searched = []
    real = touch._call_sites
    monkeypatch.setattr(touch, "_call_sites", lambda code: (searched.append(code), real(code))[1])
    names = [f"fn{i}x" for i in range(40)]
    target = "".join(f"def {name}(a):\n    return a\n" for name in names)
    calls = "; ".join(f"{name}(1)" for name in names) + "\n"
    caller = "from pkg.target import " + ", ".join(names) + "\n" + calls * 3
    out = touch.edges({"src/pkg/target.py": target, "src/app/user.py": caller},
                      ["src/pkg/target.py"])
    rows = out["callers"]["src/pkg/target.py"]
    assert len(rows) == 40 and {r["kind"] for r in rows} == {"call"}
    assert len(searched) == 4, f"{len(searched)} searches of 4 lines"


# --- round 5: the choice among candidates, and what the walk remembers ------------------------


def test_the_commonest_layout_there_is(tmp_path):
    """`config.py` at the top of the tree, imported from `app/main.py`. The top directory is
    a root above every caller; nothing held this."""
    texts = {"config.py": "def load():\n    return 1\n",
             "app/main.py": "from config import load\n\nload()\n"}
    assert _rows("config.py", texts, "app/main.py") == [("load", "call")]
    _tree(tmp_path, texts)
    out = touch.touch(tmp_path, ["config.py"], budget_s=30)
    assert [(r["file"], r["symbol"], r["kind"]) for r in out["callers"]["config.py"]] == [
        ("app/main.py", "load", "call")]


def test_a_directory_above_the_caller_is_one_by_its_segments_not_by_its_spelling():
    """`pkg` is not above `pkg2/user.py`, though one name begins with the other. The control
    is the same caller in `pkg/sub/`."""
    use = "from target import widen\n\nwiden(1)\n"
    assert _rows("pkg/target.py", {"pkg/target.py": PY, "pkg2/user.py": use}, "pkg2/user.py") == []
    assert _rows("pkg/target.py", {"pkg/target.py": PY, "pkg/sub/user.py": use},
                 "pkg/sub/user.py") == [("widen", "call")]


def test_a_python_file_beside_the_caller_wins_over_one_above_it():
    """A script's own directory is first on its path. `tools/blog/x.py` says `import
    cost_fig`: that is `tools/blog/cost_fig.py`, whatever `tools/cost_fig.py` is — and a
    package directory never gets here, since a root that holds `__init__.py` is refused.
    Changed in turn, the file beside the caller is drawn and the one above it is not."""
    beside, above = "tools/blog/cost_fig.py", "tools/cost_fig.py"
    body = "class Chart:\n    pass\n"
    use = {"tools/blog/x.py": "import cost_fig\n\nC = cost_fig.Chart()\n"}
    assert _rows(beside, {beside: body, **use}, "tools/blog/x.py", also_seen=[above]) == [
        ("Chart", "call")]
    assert _rows(above, {above: body, **use}, "tools/blog/x.py", also_seen=[beside]) == []
    # the control for the second line: with nothing beside the caller, the one above is meant
    assert _rows(above, {above: body, **use}, "tools/blog/x.py") == [("Chart", "call")]


def test_javascript_has_no_such_preference_for_the_file_beside_the_caller():
    """An alias is a root the configuration names, and the caller's own directory is not
    nearer to it than any other: `'@/target'` with a `target.ts` beside the caller AND one
    above it is one of two, which is nothing."""
    beside, above = "src/pkg/target.ts", "src/target.ts"
    use = {"src/pkg/user.ts": "import { widen } from '@/target'\nwiden(1)\n"}
    for changed, other in ((beside, above), (above, beside)):
        assert _rows(changed, {changed: TS, **use}, "src/pkg/user.ts", also_seen=[other]) == []
        assert _rows(changed, {changed: TS, **use}, "src/pkg/user.ts") == [("widen", "call")]


def test_an_alias_that_fits_a_nearer_file_and_the_one_it_means_points_at_neither():
    """DRAWN FALSELY for one round: `src/app/dashboard/components/Chart.tsx` changed,
    `src/components/Chart.tsx` beside it in the tree, and `src/app/dashboard/page.tsx`
    importing `'@/components/Chart'` — the alias means the one under `src/`, and "the
    nearest root above the caller" chose the local one. Which root an alias names is in a
    configuration file this module does not read; with two candidates above the caller it
    says nothing. The control is each file with the other one gone."""
    local, shared = "src/app/dashboard/components/Chart.tsx", "src/components/Chart.tsx"
    chart = "export function Chart() { return null }\n"
    page = {"src/app/dashboard/page.tsx":
            "import { Chart } from '@/components/Chart'\n\nexport const p = () => Chart()\n"}
    for changed, other in ((local, shared), (shared, local)):
        assert _rows(changed, {changed: chart, **page}, "src/app/dashboard/page.tsx",
                     also_seen=[other]) == []
        assert _rows(changed, {changed: chart, **page}, "src/app/dashboard/page.tsx") == [
            ("Chart", "call")]


def test_two_files_under_one_root_are_nothing_above_the_caller_and_anywhere_else():
    """`pkg/target.py` beside `pkg/target/__init__.py`, `target.ts` beside `target.tsx`:
    one root, one ending, two files. An import of that name was taken to mean BOTH when the
    root was above the caller and NEITHER when it was not. It is neither, everywhere. The
    control is the same import with the second file gone."""
    module, package = "src/pkg/target.py", "src/pkg/target/__init__.py"
    for caller in ("src/app/user.py",          # the root `src` is above the caller
                   "src/user.py",              # ... is the caller's own directory
                   "tools/user.py"):           # ... is nowhere near it
        texts = {module: PY, caller: USE}
        assert _rows(module, texts, caller, also_seen=[package]) == []
        assert _rows(module, texts, caller) == [("widen", "call")]
    ts, tsx = "src/lib/target.ts", "src/lib/target.tsx"
    page = {"src/app/page.ts": "import { widen } from '@/lib/target'\nwiden(1)\n"}
    assert _rows(ts, {ts: TS, **page}, "src/app/page.ts", also_seen=[tsx]) == []
    assert _rows(ts, {ts: TS, **page}, "src/app/page.ts") == [("widen", "call")]


def test_a_candidate_of_another_spelling_of_the_family_counts():
    """`.mjs` and `.cjs` are never callers — the index does not read them — but they are
    files an import can mean; and an extension is the same extension in capitals."""
    target = "src/lib/target.ts"
    page = {"tools/page.ts": "import { widen } from '@/lib/target'\nwiden(1)\n"}
    assert _rows(target, {target: TS, **page}, "tools/page.ts") == [("widen", "call")]
    for twin in ("other/lib/target.mjs", "other/lib/target.cjs", "other/lib/target.TS"):
        assert _rows(target, {target: TS, **page}, "tools/page.ts", also_seen=[twin]) == [], twin
    assert _rows("src/pkg/target.py", {"src/pkg/target.py": PY, "tools/audit.py": USE},
                 "tools/audit.py", also_seen=["vendor2/pkg/target.PY"]) == []


@pytest.mark.parametrize("unreadable", ["over the size cap", "a link", "no permission"])
def test_a_twin_the_walk_passes_and_cannot_read_is_still_a_candidate(tmp_path, unreadable):
    """Through the walk, on a real tree. b's `models.py` cannot be READ — too large, a
    symbolic link, mode 0 — and it is there all the same: the walk lists its name before it
    tries the file. So b's view is not a caller of a's `models.py`, and a's view is."""
    _tree(tmp_path, {_A: _USER, "services/b/app/views.py": _VIEW,
                     "services/a/app/views.py": _VIEW})
    twin = tmp_path / _B
    if unreadable == "over the size cap":
        twin.write_text(_USER + "# " + "x" * touch.MAX_FILE_BYTES + "\n")
    elif unreadable == "a link":
        (tmp_path / "elsewhere.txt").write_text(_USER)
        try:
            twin.symlink_to(tmp_path / "elsewhere.txt")
        except (OSError, NotImplementedError):
            pytest.skip("this platform cannot create a symbolic link")
    else:
        if not hasattr(os, "geteuid") or os.geteuid() == 0:
            pytest.skip("a file of mode 0 is readable by root")
        twin.write_text(_USER)
        twin.chmod(0)
    try:
        out = touch.touch(tmp_path, [_A], budget_s=30)
    finally:
        if unreadable == "no permission":
            twin.chmod(0o644)
    assert out["truncated"] is False and out["indexed"] == 3
    assert [(r["file"], r["symbol"], r["kind"]) for r in out["callers"][_A]] == [
        ("services/a/app/views.py", "User", "call")]


# --- what the walk remembers is bounded -----------------------------------------------------


def test_more_paths_than_the_walk_may_remember_cuts_it(tmp_path, monkeypatch):
    """`MAX_SEEN_PATHS` is on the paths SEEN, read or not: one string each, for every code
    file in the tree. Four code files under a cap of three: the walk is cut, the picture is
    not whole, nothing is indexed. Under a cap of four the same tree draws."""
    _tree(tmp_path, {"src/pkg/target.py": PY, "src/app/user.py": USE,
                     "src/app/a.py": "x = 1\n", "src/app/b.py": "x = 2\n",
                     "docs/notes.md": "not a code file, not counted\n"})
    monkeypatch.setattr(touch, "MAX_SEEN_PATHS", 3)
    seen: set = set()
    _kept, cut = touch.sources(tmp_path, ["src/pkg/target.py"], budget_s=30, seen=seen)
    assert cut is True and len(seen) == 3
    out = touch.touch(tmp_path, ["src/pkg/target.py"], budget_s=30)
    assert out["truncated"] is True and out["callers"] == {}
    assert out["indexed"] == 0 and out["more"] is None
    monkeypatch.setattr(touch, "MAX_SEEN_PATHS", 4)
    out = touch.touch(tmp_path, ["src/pkg/target.py"], budget_s=30)
    assert out["truncated"] is False
    assert [r["file"] for r in out["callers"]["src/pkg/target.py"]] == ["src/app/user.py"]
    assert touch.MAX_SEEN_PATHS == 4 and touch.MAX_DEPTH == 50      # the patch; the real depth


def test_the_real_cap_on_paths_is_the_figure_it_was_ruled_at():
    assert touch.MAX_SEEN_PATHS == 100_000


def test_a_directory_deeper_than_the_walk_goes_cuts_it(tmp_path, monkeypatch):
    """`MAX_DEPTH` directories down and no further: a directory below that is not entered,
    and a tree with one is a tree that was not all walked. Three levels under a cap of two
    is cut; under a cap of three it is whole, and the caller at the bottom is drawn."""
    _tree(tmp_path, {"src/pkg/target.py": PY, "a/b/c/user.py": USE})
    monkeypatch.setattr(touch, "MAX_DEPTH", 2)
    seen: set = set()
    _kept, cut = touch.sources(tmp_path, ["src/pkg/target.py"], budget_s=30, seen=seen)
    assert cut is True and "a/b/c/user.py" not in seen
    assert touch.touch(tmp_path, ["src/pkg/target.py"], budget_s=30)["truncated"] is True
    monkeypatch.setattr(touch, "MAX_DEPTH", 3)
    out = touch.touch(tmp_path, ["src/pkg/target.py"], budget_s=30)
    assert out["truncated"] is False
    assert [r["file"] for r in out["callers"]["src/pkg/target.py"]] == ["a/b/c/user.py"]


def test_edges_refuses_a_tree_it_was_handed_that_is_over_either_bound(monkeypatch):
    """`edges` builds a table over the paths it is given, and a caller other than the walk
    can give it anything. Over the count, or with one path deeper than the walk goes, the
    answer is the not-whole one and the table is not built."""
    texts = {"src/pkg/target.py": PY, "src/app/user.py": USE}
    built = []
    real = touch._Tree
    monkeypatch.setattr(touch, "_Tree", lambda *a, **k: (built.append(1), real(*a, **k))[1])
    monkeypatch.setattr(touch, "MAX_SEEN_PATHS", 5)
    many = {f"lib/f{i}.py" for i in range(6)}
    out = touch.edges(texts, ["src/pkg/target.py"], seen=many)
    assert out["truncated"] is True and out["callers"] == {} and out["more"] is None
    deep = "/".join(["d"] * (touch.MAX_DEPTH + 1)) + "/x.py"
    out = touch.edges(texts, ["src/pkg/target.py"], seen={deep})
    assert out["truncated"] is True and out["callers"] == {}
    assert built == []
    # the control: five paths, and one exactly as deep as the walk goes
    fits = {*list(many)[:4], "/".join(["d"] * touch.MAX_DEPTH) + "/x.py"}
    out = touch.edges(texts, ["src/pkg/target.py"], seen=fits)
    assert out["truncated"] is False and built == [1]
    assert [r["file"] for r in out["callers"]["src/pkg/target.py"]] == ["src/app/user.py"]


def test_a_chain_of_two_thousand_packages_is_refused_and_not_tabulated():
    """Every `__init__.py` path is cut into each of its endings, each ending a tuple as
    long as it is: cubic in the depth of the tree, and 8.5 seconds at 2,000 levels
    (measured 2026-10-12) for a tree no walk of fifty levels would have handed over.

    A CLOCK IS ACCEPTABLE HERE for the reason it is in the Go import test: seconds against
    microseconds, with the bound at one second."""
    chain = ["a"] * 2000
    seen = {"/".join(chain[:i] + ["__init__.py"]) for i in range(1, 2001)}
    target, caller = "/".join(chain + ["target.py"]), "/".join(chain + ["user.py"])
    texts = {target: PY, caller: "from .target import widen\n\nwiden(1)\n"}
    started = time.perf_counter()
    out = touch.edges(texts, [target], seen=seen)
    took = time.perf_counter() - started
    assert out["truncated"] is True and out["callers"] == {}
    assert took < 1.0, f"{took:.2f}s"


# --- one more pattern that walked a statement once per brace ----------------------------------


def test_a_statement_of_open_braces_is_read_once():
    """`\\{[^}]*\\}` starts again from every `{` and runs to the first `}` or the end: a
    statement of 1,900 `const {` cost 0.35 seconds for a 480 KB caller made of them. A
    brace pattern does not cross another opening brace.

    A CLOCK IS ACCEPTABLE HERE as above; and the second half is the behaviour that must
    not move: a destructuring `require` still binds its names."""
    statement = "import {\n" + "const {" * 1900 + "\n" + ")" * 1900 + "\n}\n"
    assert len(" ".join(statement.split())) < touch._MAX_STATEMENT_CHARS
    started = time.perf_counter()
    touch._CallerText.of("src/pkg/u.ts", statement * 30)
    took = time.perf_counter() - started
    assert took < 0.15, f"{took:.2f}s"
    assert _rows("src/pkg/target.ts", {
        "src/pkg/target.ts": TS,
        "src/pkg/u.ts": "const { widen, narrow: n } = require('./target')\nwiden(1)\n"},
        "src/pkg/u.ts") == [("widen", "call"), ("narrow", "import")]


def test_the_braces_of_an_import_are_found_without_crossing_another_brace():
    """WHAT IT GUARDS: `_JS_BRACES`, `[^{}]`. Written `[^}]` it starts again from every `{` of the clause and
    runs to the first `}` or the end — and the test above does not reach it, because its statement has no
    `from '…'` and `_js_refs` never gets as far as the braces. This statement does: `import {`, five thousand
    `{ `, as many `)` and one more, `from './x'`, repeated to the size of the largest caller the walk reads.

    A CLOCK IS ACCEPTABLE HERE as above, and the bound is not a measurement: 0.013 seconds today and 5.2 with
    the brace pattern crossing braces (one run each, a laptop, 2026-10-13), so two seconds is two orders of
    magnitude above the first and well under the second."""
    statement = "import {" + "{ " * 5000 + ")" * 5001 + " from './x'"
    assert len(statement) < touch._MAX_STATEMENT_CHARS, "positive control: a statement the scanner does read"
    assert touch._JS_IMPORT_FROM.match(statement), "positive control: and reads as an import from a module"
    started = time.perf_counter()
    for _ in range(480_000 // len(statement)):
        touch._js_refs(("src", "pkg"), statement)
    took = time.perf_counter() - started
    assert took < 2.0, f"{took:.2f}s"
