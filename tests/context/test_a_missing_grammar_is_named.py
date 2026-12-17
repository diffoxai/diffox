"""A grammar that cannot load is a stage that did not run, and the record says which.

🔴 WHAT THIS CLOSES. From 2026-08-31 the hosted worker had no tree-sitter grammar at all.
Its service user's home still named `/opt/vipuna`, which the move to `/opt/diffox` left
behind, so `tree_sitter_language_pack` 1.14.1 could not create its download cache and
every `get_parser` raised `CacheLockError`. `symbols._collect_symbols` and
`deterministic._parse` absorb that by contract — "degrade to empty" — so CHANGED SYMBOLS
and BLAST RADIUS went out empty and no detector could run, and every one of those records
read exactly like a diff that had no symbols in it.

The degradation stays — a review without symbols is still a review. What goes is the
record in which "no grammar" and "no symbols" were one value.
"""
from __future__ import annotations

import pytest
import tree_sitter_language_pack

from diffox.context import symbols
from diffox.context.packer import build_context_pack
from diffox.context.symbols import SUPPORTED_LANGUAGES, exit_unless_every_grammar_loads
from diffox.models import ReviewInput

_SOURCE = "def f():\n    return 1\n"


def _refusing(*langs):
    """`get_parser` as the box answered it: the named languages raise, the rest load."""
    real = tree_sitter_language_pack.get_parser

    def get_parser(lang):
        if lang in langs:
            raise RuntimeError(f"create cache dir for {lang}: Permission denied (os error 13)")
        return real(lang)
    return get_parser


def test_the_probe_and_the_symbol_stage_ask_the_same_door(monkeypatch):
    """One question — can this review parse Python — answered by one call. A probe that
    held its own reference to `get_parser` could say "loaded" while the stage degraded,
    and the record would be the wrong thing again one level down."""
    monkeypatch.setattr(tree_sitter_language_pack, "get_parser", _refusing("python"))
    assert symbols._collect_symbols(_SOURCE, "python") == []
    # (THE DETECTORS' DOOR was the second consumer, `deterministic._parse`, until the detectors went with the lens
    # engine on 2026-11-24.)
    assert list(symbols._grammar_errors(["python"])) == ["python"]
    monkeypatch.undo()
    # The positive control: the same source DOES have a symbol when the grammar loads, so
    # the empty list above is the refusal and not a fixture with nothing in it.
    assert [s[0] for s in symbols._collect_symbols(_SOURCE, "python")] == ["f"]
    assert list(symbols._grammar_errors(["python"])) == []


# One file per language the parser table names, each a whole new file in the diff. (The
# detectors picked their languages from their own tables until they went with the lens engine
# on 2026-11-24; the symbol stage is the consumer left, and it reaches every one of these.)
_ONE_PER_LANGUAGE = {
    "a.py": "class A:\n    def f(self):\n        return 1\n",
    "b.rb": "class B\n  def g\n    1\n  end\nend\n",
    "c.tsx": "export function C() {\n  return <ul>{[1].map(x => <li>{x}</li>)}</ul>;\n}\n",
    "d.ts": "export function d(): number {\n  return 1;\n}\n",
    "e.go": "package e\n\nfunc E() int {\n\treturn 1\n}\n",
    "F.java": "class F {\n  int f() { return 1; }\n}\n",
    "g.js": "function g() {\n  return 1;\n}\n",
}


def _new_file_diff(files: dict[str, str]) -> str:
    out = []
    for path, body in files.items():
        lines = body.splitlines()
        out += [f"diff --git a/{path} b/{path}", "new file mode 100644", "--- /dev/null",
                f"+++ b/{path}", f"@@ -0,0 +1,{len(lines)} @@", *("+" + ln for ln in lines)]
    return "\n".join(out) + "\n"


def test_every_grammar_a_consumer_asks_for_is_one_the_preflight_loads(monkeypatch):
    """The oracle is the CALLS, not the definition recomputed. The preflight loads
    `SUPPORTED_LANGUAGES`; the symbol stage chooses a language from its own table. So it runs
    here over one file per language and every `get_parser` it makes is recorded: a consumer
    that started asking for a grammar the preflight never loads fails the first assertion, and
    the second is the positive control — the fixture really did reach every language, so a
    silent first one is not a fixture that asked for nothing. (The detectors were the second
    consumer until they went with the lens engine on 2026-11-24.)"""
    real = tree_sitter_language_pack.get_parser
    asked: set[str] = set()

    def recording(lang):
        asked.add(lang)
        return real(lang)
    monkeypatch.setattr(tree_sitter_language_pack, "get_parser", recording)

    diff = _new_file_diff(_ONE_PER_LANGUAGE)
    build_context_pack(ReviewInput(diff=diff, file_context=dict(_ONE_PER_LANGUAGE)))

    assert asked <= set(SUPPORTED_LANGUAGES), (
        f"a consumer asked for a grammar the deploy preflight never loads: "
        f"{sorted(asked - set(SUPPORTED_LANGUAGES))}")
    assert asked == set(SUPPORTED_LANGUAGES), sorted(asked)


def test_the_preflight_names_each_failure_with_its_own_error(monkeypatch):
    """The error, not a guess at it: the box's failure was a cache it could not create, and a
    message that only ever named the cache would send the next, different failure — a
    download refused, a corrupt bundle — to the same `usermod`."""
    monkeypatch.setattr(tree_sitter_language_pack, "get_parser", _refusing("python"))
    with pytest.raises(SystemExit) as caught:
        exit_unless_every_grammar_loads()
    message = str(caught.value)
    assert "python: RuntimeError: create cache dir for python: Permission denied" in message
    assert "go:" not in message


def test_the_preflight_refuses_a_cache_the_worker_cannot_write(monkeypatch):
    """`sudo -u diffox` runs outside the worker's sandbox, where `ProtectSystem=strict` leaves
    ONE tree writable. A home anywhere else passes a probe made from here and fails the
    worker — so the probe also asks where the cache landed."""
    def cache_at(path):
        monkeypatch.setattr(tree_sitter_language_pack, "cache_dir", lambda: path)

    cache_at("/var/lib/diffox/.cache/tree-sitter-language-pack/v1.14.1/libs")
    with pytest.raises(SystemExit) as caught:
        exit_unless_every_grammar_loads(writable_root="/opt/diffox")
    assert "/var/lib/diffox/.cache" in str(caught.value) and "/opt/diffox" in str(caught.value)

    # A sibling that merely STARTS with the root's name is outside it.
    cache_at("/opt/diffoxy/.cache/tree-sitter-language-pack/v1.14.1/libs")
    with pytest.raises(SystemExit):
        exit_unless_every_grammar_loads(writable_root="/opt/diffox")

    cache_at("/opt/diffox/.cache/tree-sitter-language-pack/v1.14.1/libs")
    exit_unless_every_grammar_loads(writable_root="/opt/diffox")


def test_a_cache_that_cannot_be_located_is_not_reported_as_outside(monkeypatch):
    """Every grammar loads and `cache_dir()` itself fails: the check cannot be made, and the
    refusal must say THAT — a fake "outside /opt/diffox" sends the operator to move a cache
    whose location nobody knows."""
    def broken():
        raise RuntimeError("no cache dir")
    # "Every grammar loads" is MADE true here, not borrowed from this machine: a box whose
    # grammars did not load would take the other branch and this would test nothing.
    monkeypatch.setattr(tree_sitter_language_pack, "get_parser", lambda lang: object())
    monkeypatch.setattr(tree_sitter_language_pack, "cache_dir", broken)
    with pytest.raises(SystemExit) as caught:
        exit_unless_every_grammar_loads(writable_root="/opt/diffox")
    message = str(caught.value)
    assert "cannot locate" in message and "no cache dir" in message
    assert "outside" not in message


def test_a_cache_linked_out_of_the_root_is_outside_it(monkeypatch, tmp_path):
    """The sandbox binds PATHS: a cache under the root by name but a symlink away from it
    writes where `ProtectSystem=strict` forbids. So the check compares resolved paths."""
    monkeypatch.setattr(tree_sitter_language_pack, "get_parser", lambda lang: object())
    root, elsewhere = tmp_path / "root", tmp_path / "elsewhere"
    root.mkdir()
    elsewhere.mkdir()
    (root / "cache").symlink_to(elsewhere)
    monkeypatch.setattr(tree_sitter_language_pack, "cache_dir",
                        lambda: str(root / "cache" / "v1.14.1" / "libs"))
    with pytest.raises(SystemExit) as caught:
        exit_unless_every_grammar_loads(writable_root=str(root))
    assert "outside" in str(caught.value)
    # The positive control: the same layout with a real directory is inside.
    (root / "cache").unlink()
    (root / "cache").mkdir()
    exit_unless_every_grammar_loads(writable_root=str(root))


def test_a_cache_path_that_cannot_be_resolved_is_refused_as_such(monkeypatch, tmp_path):
    """A symlink loop under the root: `resolve()` raises, and the preflight's contract is a
    `SystemExit` that names the problem, not a traceback the deploy prints instead."""
    monkeypatch.setattr(tree_sitter_language_pack, "get_parser", lambda lang: object())
    (tmp_path / "a").symlink_to(tmp_path / "b")
    (tmp_path / "b").symlink_to(tmp_path / "a")
    monkeypatch.setattr(tree_sitter_language_pack, "cache_dir", lambda: str(tmp_path / "a" / "libs"))
    with pytest.raises(SystemExit) as caught:
        exit_unless_every_grammar_loads(writable_root=str(tmp_path))
    assert "cannot resolve" in str(caught.value)


def test_a_root_that_cannot_be_resolved_is_named_as_the_root(monkeypatch, tmp_path):
    """Two paths are resolved, and a failure is reported against the one that failed: a loop
    in the ROOT blamed on a healthy cache sends the operator to the wrong directory."""
    monkeypatch.setattr(tree_sitter_language_pack, "get_parser", lambda lang: object())
    healthy = tmp_path / "cache"
    healthy.mkdir()
    monkeypatch.setattr(tree_sitter_language_pack, "cache_dir", lambda: str(healthy))
    (tmp_path / "a").symlink_to(tmp_path / "b")
    (tmp_path / "b").symlink_to(tmp_path / "a")
    with pytest.raises(SystemExit) as caught:
        exit_unless_every_grammar_loads(writable_root=str(tmp_path / "a"))
    message = str(caught.value)
    assert "cannot resolve the writable root" in message
    assert "cannot resolve the grammar cache" not in message


def test_a_cache_path_the_os_rejects_is_refused_as_such(monkeypatch):
    """A path the OS refuses is the operator's to fix, whatever form the refusal takes — a
    NUL byte is `ValueError`, not `OSError` — so it is a `SystemExit` naming the problem, not
    a traceback. (A caller's `TypeError` is not a refusal; the test below keeps it out.)"""
    monkeypatch.setattr(tree_sitter_language_pack, "get_parser", lambda lang: object())
    monkeypatch.setattr(tree_sitter_language_pack, "cache_dir", lambda: "/tmp/\x00/libs")
    with pytest.raises(SystemExit) as caught:
        exit_unless_every_grammar_loads(writable_root="/opt/diffox")
    assert "cannot resolve the grammar cache" in str(caught.value)


def test_a_callers_bug_is_not_reported_as_an_unresolvable_path(monkeypatch):
    """The other half of the table the two tests above pin. What `resolve()` raises for a
    path the OS refuses — a loop (`RuntimeError`/`OSError`), a NUL byte (`ValueError`) — is
    the operator's to fix and is named; a `TypeError` from a caller passing a non-path is a
    programming error and must surface as one, not as "cannot resolve the writable root 123",
    which would send the operator after symlinks. Two review rounds asked for the guard to be
    widened and then narrowed; this table is what keeps it where it is."""
    monkeypatch.setattr(tree_sitter_language_pack, "get_parser", lambda lang: object())
    monkeypatch.setattr(tree_sitter_language_pack, "cache_dir", lambda: "/opt/diffox/.cache/x")
    with pytest.raises(TypeError):
        exit_unless_every_grammar_loads(writable_root=123)
