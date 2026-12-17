# tests/context/test_graph.py
"""Queryable code graph — callers outside the changed-file set."""
from __future__ import annotations

from diffox.context.graph import (
    build_graph,
    build_graph_from_repo,
    merge_sources,
)


A_PY = (
    "def helper(x):\n"
    "    return x + 1\n"
    "\n"
    "class Greeter:\n"
    "    def greet(self, name):\n"
    "        return helper(name)\n"
)

B_PY = (
    "from a import helper\n"
    "\n"
    "def caller():\n"
    "    return helper(3)\n"
)

C_PY = (
    "from a import helper\n"
    "\n"
    "def other():\n"
    "    helper(9)\n"
)


def test_build_graph_indexes_symbols_deterministically():
    g = build_graph({"a.py": A_PY, "b.py": B_PY})
    keys = [(s.file, s.name, s.kind) for s in g.symbols]
    assert keys == [
        ("a.py", "helper", "function"),
        ("a.py", "Greeter", "class"),
        ("a.py", "greet", "method"),
        ("b.py", "caller", "function"),
    ]
    assert build_graph({"b.py": B_PY, "a.py": A_PY}).symbols == g.symbols


def test_callers_find_use_sites_across_files():
    g = build_graph({"a.py": A_PY, "b.py": B_PY, "c.py": C_PY})
    hits = g.callers("a.py", "helper", limit=10)
    refs = [(h.file, h.enclosing) for h in hits]
    assert ("b.py", "caller") in refs
    assert ("c.py", "other") in refs
    assert ("a.py", "greet") in refs
    # Definition body itself is not a caller
    assert not any(h.file == "a.py" and h.enclosing == "helper" for h in hits)


def test_common_name_without_import_is_not_a_caller():
    """`handler` in every Next route must NOT count as calling our handler."""
    lib = (
        "export async function handler(req) {\n"
        "  return req\n"
        "}\n"
    )
    route_a = (
        "export default async function handler(req, res) {\n"
        "  res.end()\n"
        "}\n"
    )
    route_b = (
        "import { handler as bookingHandler } from '../lib/booking'\n"
        "\n"
        "export default async function route(req, res) {\n"
        "  return bookingHandler(req)\n"
        "}\n"
    )
    g = build_graph({
        "lib/booking.ts": lib,
        "pages/api/a.ts": route_a,
        "pages/api/b.ts": route_b,
    })
    hits = g.callers("lib/booking.ts", "handler", limit=20)
    files = {h.file for h in hits}
    assert "pages/api/a.ts" not in files  # name-only noise
    assert "pages/api/b.ts" in files      # real import of booking


def test_callers_respect_limit_and_sort():
    g = build_graph({"a.py": A_PY, "b.py": B_PY, "c.py": C_PY})
    hits = g.callers("a.py", "helper", limit=2)
    assert len(hits) == 2
    assert hits == sorted(hits, key=lambda h: (h.file, h.line, h.enclosing))


def test_callees_lists_names_used_in_body():
    g = build_graph({"a.py": A_PY, "b.py": B_PY})
    # greet body calls helper
    cals = g.callees("a.py", "greet", limit=10)
    assert any("helper" in c for c in cals)


def test_empty_sources_and_unknown_language():
    assert build_graph({}).symbols == []
    assert build_graph({"x.txt": "hello\n"}).symbols == []
    assert build_graph({"a.py": A_PY}).callers("missing.py", "nope") == []


def test_merge_sources_file_context_wins():
    merged = merge_sources(
        {"a.py": "def a():\n    pass\n"},
        {"a.py": "OLD", "b.py": "def b():\n    pass\n"},
    )
    assert merged["a.py"].startswith("def a")
    assert "b.py" in merged


def test_build_graph_from_repo_indexes_tree(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.py").write_text(A_PY, encoding="utf-8")
    (tmp_path / "pkg" / "b.py").write_text(B_PY, encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "skip.py").write_text(
        "def noise():\n    pass\n", encoding="utf-8"
    )
    g = build_graph_from_repo(tmp_path, max_files=50)
    files = {s.file for s in g.symbols}
    assert "pkg/a.py" in files
    assert "pkg/b.py" in files
    assert not any(f.startswith("node_modules") for f in files)
    # Cross-file caller via repo walk
    assert any(h.file == "pkg/b.py" for h in g.callers("pkg/a.py", "helper"))


# --- the cap must never drop the files under review ---------------------------
#
# `build_graph_from_repo` filled its index from `sorted(paths)[:max_files]` with no
# preference for the changed files, and `packer._resolve_graph` stopped consulting
# `file_context` at all once `repo_root` was set. On any repo with more than
# `max_graph_files` (400) supported source files whose changed paths do not sort
# into the first 400 — cal.com, the benchmark repo, has thousands of .ts files —
# the changed symbols had no entry in `_defs`, so `callers()`/`external_callers()`
# returned [] and the GRAPH CALLERS section was omitted. The walk still burned the
# CPU (measured 17.1s to index this repo's 220 files) and enriched nothing: the
# review came out identical to `use_repo_graph=False` with nothing saying why.


def test_build_graph_from_repo_indexes_the_files_under_review_past_the_cap(tmp_path):
    """The cap is a cost bound; it must spend itself on files that are NOT the
    subject of the review before it spends itself on files that are."""
    (tmp_path / "aaa").mkdir()
    for i in range(60):
        (tmp_path / "aaa" / f"m{i:04d}.py").write_text(
            f"def noise{i}():\n    pass\n", encoding="utf-8"
        )
    (tmp_path / "zzz").mkdir()
    (tmp_path / "zzz" / "target.py").write_text(A_PY, encoding="utf-8")
    (tmp_path / "zzz" / "user.py").write_text(
        "from zzz.target import helper\n\ndef use():\n    return helper(3)\n",
        encoding="utf-8",
    )

    g = build_graph_from_repo(
        tmp_path,
        max_files=50,
        must_include={"zzz/target.py": A_PY},
    )

    files = {s.file for s in g.symbols}
    assert "zzz/target.py" in files
    assert g.callers("zzz/target.py", "helper")


def test_must_include_content_wins_over_the_checkout(tmp_path):
    """`file_context` is the HEAD under review; the checkout at `repo_root` may
    still be at the base commit, or may not carry a file the PR adds at all. The
    graph must reason about the code being reviewed, not the code on disk."""
    (tmp_path / "a.py").write_text("def old_name():\n    pass\n", encoding="utf-8")

    g = build_graph_from_repo(
        tmp_path,
        max_files=50,
        must_include={"a.py": "def new_name():\n    pass\n",
                      "added.py": "def brand_new():\n    pass\n"},
    )

    names = {(s.file, s.name) for s in g.symbols}
    assert ("a.py", "new_name") in names
    assert ("a.py", "old_name") not in names
    assert ("added.py", "brand_new") in names


def test_must_include_still_respects_the_cap(tmp_path):
    """The cap is what bounds the second pass, which reads every line it is handed,
    so a pathological `file_context` must not be able to lift it."""
    (tmp_path / "a.py").write_text(A_PY, encoding="utf-8")

    g = build_graph_from_repo(
        tmp_path,
        max_files=5,
        must_include={f"f{i:03d}.py": f"def s{i}():\n    pass\n" for i in range(50)},
    )

    assert len({s.file for s in g.symbols}) <= 5


def test_must_include_still_respects_the_size_cap(tmp_path):
    """REGRESSION. The seed was admitted on extension alone, so it skipped the byte
    cap the walk applies — and the cap is the only guard in front of the second pass.

    A changed minified bundle or generated file is a single path with an indexable
    extension and an enormous body: it costs `build_graph` exactly what a walked file
    of the same size costs, and exempting it multiplied the O(lines x distinct names)
    pass without bound. The docstring's "consumes it in sorted order like anything
    else" now covers size too.
    """
    (tmp_path / "a.py").write_text(A_PY, encoding="utf-8")
    huge = "def s():\n    pass\n" + ("# " + "x" * 98 + "\n") * 3000  # ~300 KB

    g = build_graph_from_repo(
        tmp_path,
        max_file_bytes=200_000,
        must_include={"bundle.py": huge},
    )

    assert "bundle.py" not in {s.file for s in g.symbols}
    assert "a.py" in {s.file for s in g.symbols}, "the walk must still run"


def test_must_include_keeps_a_changed_file_in_a_pruned_directory(tmp_path):
    """The companion, and the reason the fix is the size cap and not the walk's whole
    admission rule. `_SKIP_DIR_NAMES` answers "is this the PR's code?" — for a path in
    `file_context` that is already settled, so dropping it would reintroduce the exact
    omission `must_include` exists to fix."""
    (tmp_path / "a.py").write_text(A_PY, encoding="utf-8")

    g = build_graph_from_repo(
        tmp_path,
        must_include={"vendor/target.py": A_PY},
    )

    assert "vendor/target.py" in {s.file for s in g.symbols}


def test_a_repo_root_that_is_not_a_directory_still_indexes_the_review(tmp_path):
    """A behaviour change worth naming: this branch used to return `build_graph({})`
    — an empty graph. A bad `repo_root` (a typo, a path deleted between fetch and
    review, a file where a directory was meant) therefore threw away context the
    caller had already handed over in `file_context`, and did it silently.

    Returning a graph over the seed makes the two `_resolve_graph` branches agree:
    with no `repo_root` the packer indexes `file_context` anyway, so an unusable
    `repo_root` should degrade to that, not to nothing."""
    g = build_graph_from_repo(
        tmp_path / "does_not_exist",
        max_files=50,
        must_include={"a.py": A_PY},
    )

    assert {s.file for s in g.symbols} == {"a.py"}


# --- the graph was blind to half the corpus --------------------------------------
#
# `_IMPORT_SPEC` only matches a QUOTED spec, which is the JS/TS/Ruby shape. Python
# (`import a.b`, `from a.b import c`), Java (`import a.b.C;`) and Go's block form (the
# quoted paths sit on their own lines with no adjacent keyword) produced NOTHING.
#
# MEASURED 2026-08-15 over two arms / 316 findings: the blind languages hold 49% of
# them — .py 21%, .java 17%, .go 12%.
#
# `use_repo_graph` ships OFF, so no published number moves. The cost is to
# MEASUREMENT: an arm that turned the graph on would exercise it on half the corpus
# and report the result as if it described the whole — which is how a feature gets
# killed for being useless when it was only ever asked half the question.


def _frags(source):
    from diffox.context.graph import _import_fragments

    return _import_fragments(source)


def test_python_dotted_imports_are_visible():
    """Dotted specs are converted to SLASH paths, because `_frags_point_at` compares
    against the def file's stem and its `/`-joined suffixes. That reuses the existing
    matcher instead of adding a second one."""
    frags = _frags("import diffox.review\n")

    assert "diffox/review" in frags   # suffix match against src/diffox/review.py
    assert "review" in frags             # stem match
    assert "diffox" in frags          # package


def test_python_from_import_sees_both_the_module_and_the_name():
    """`from package import module` is the common Python shape, so an imported bare
    name is a candidate module stem too."""
    frags = _frags("from diffox.context import graph\nfrom .diff import parse_diff\n")

    assert "diffox/context" in frags
    assert "graph" in frags
    assert "diff" in frags               # relative module
    assert "parse_diff" in frags


def test_java_imports_name_the_class_file():
    frags = _frags("import org.keycloak.models.GroupModel;\n")

    # A Java class lives in a file of the same name, so the last segment IS the stem.
    assert "GroupModel" in frags
    assert "org/keycloak/models/GroupModel" in frags


def test_a_static_java_import_drops_the_method_and_keeps_the_class():
    """`import static a.b.C.d;` — `d` is a METHOD. Keeping it would point every static
    import at a file that does not exist, or worse, at one that coincidentally does.

    It also must not leak the keyword: `_PY_IMPORT` matches this line and captures
    `static` as the module, so two earlier attempts (span comparison, then a test on
    the match text) both emitted a fragment literally named `static` — a plausible
    directory name in a web repo, and therefore a false edge on every static import.
    """
    frags = _frags("import static org.junit.Assert.assertTrue;\n")

    assert "Assert" in frags
    assert "org/junit/Assert" in frags
    assert "assertTrue" not in frags
    assert "static" not in frags


def test_the_go_block_form_is_visible():
    """Single-line `import "fmt"` already matched; the block form is what Go actually
    uses, and its quoted paths carry no keyword of their own."""
    frags = _frags('import (\n\t"fmt"\n\t"github.com/x/y"\n)\n')

    assert "fmt" in frags
    assert "github.com/x/y" in frags
    assert "y" in frags


def test_the_quoted_languages_are_untouched():
    """No regression on the shapes that already worked: this is an ADDITION, and the
    fragment sets for JS/TS and Ruby must be exactly what they were."""
    js = _frags("import {a} from './svc/pay';\nconst x = require('lodash');\n")
    rb = _frags("require 'json'\nrequire_relative 'helper'\n")

    assert js == frozenset({"./svc/pay", "svc", "pay", "lodash"})
    assert rb == frozenset({"json", "helper"})


def test_a_python_import_actually_produces_a_resolved_caller_edge():
    """The fragments are a means; this is the end.

    A unit test on `_import_fragments` cannot show that the graph RESOLVES a Python
    edge. `callers()` keeps a name hit unconditionally when the name is unique, and
    demands an import edge only when it is COMMON or defined in several files — so the
    definition here is called `run`, which is in `_COMMON_NAMES`. That is the case the
    fragments feed, and the case Python could never pass before.
    """
    from diffox.context.graph import build_graph

    files = {
        "src/pkg/service.py": "def run(amount):\n    return amount\n",
        "src/pkg/importer.py": (
            "from src.pkg import service\n\n"
            "def go():\n    return service.run(1)\n"
        ),
        "src/pkg/stranger.py": "def go():\n    return run(1)\n",
    }
    graph = build_graph(files)

    hits = [h.file for h in graph.callers("src/pkg/service.py", "run", limit=8)]

    assert "src/pkg/importer.py" in hits, (
        "a Python importer is still invisible to the resolved graph: the name is "
        "common, so the hit survives only if the import edge is seen"
    )
    # The gate still bites — otherwise the test above would pass for a graph that
    # simply kept every name hit, which is the v1 behaviour v2 exists to replace.
    assert "src/pkg/stranger.py" not in hits


def test_the_java_gate_resolves_the_same_way():
    """Java's shape is different enough to be worth its own case: the class name is
    the file stem, and the import carries no quotes at all."""
    from diffox.context.graph import build_graph

    files = {
        "src/main/java/org/app/Runner.java":
            "package org.app;\npublic class Runner { void run() {} }\n",
        "src/main/java/org/app/Caller.java":
            "package org.app;\nimport org.app.Runner;\n"
            "public class Caller { void go() { new Runner().run(); } }\n",
        "src/main/java/org/app/Stranger.java":
            "package org.app;\npublic class Stranger { void go() { run(); } }\n",
    }
    graph = build_graph(files)

    hits = [h.file for h in graph.callers("src/main/java/org/app/Runner.java",
                                          "run", limit=8)]

    assert "src/main/java/org/app/Caller.java" in hits
    assert "src/main/java/org/app/Stranger.java" not in hits


def test_a_multiline_parenthesised_python_import_is_visible():
    """`from a.b import (` with the names on their own lines matched NOTHING, because
    the pattern required an imported name on the same line.

    MEASURED: 64 of 1072 from-imports (6%) in the corpus's Python files take that shape,
    and `context/graph.py` itself uses it.

    The MODULE is what points at a file — `_frags_point_at` compares path suffixes and
    stems — so the parenthesised form yields what the single-line form does minus the
    imported names, which are only a secondary candidate stem.
    """
    frags = _frags("from diffox.models import (\n    Category,\n    Finding,\n)\n")

    assert "diffox/models" in frags
    assert "models" in frags
    assert "diffox" in frags


def test_the_single_line_form_still_yields_the_imported_name():
    """The names group became OPTIONAL, not ignored: `from package import module` is the
    common Python shape and the name is a candidate stem."""
    frags = _frags("from diffox.context import graph\n")

    assert {"diffox/context", "context", "graph"} <= frags
