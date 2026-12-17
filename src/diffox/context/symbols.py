# src/diffox/context/symbols.py
"""Symbol diff + blast radius.

Two deterministic, LLM-free context builders that feed the ContextPack:

* ``symbol_diff`` maps every changed *line* to the *most specific* enclosing
  function/class/method/type node — the smallest AST span containing that line
  — and returns the union over the range. Resolving per line rather than per
  range matters: one hunk routinely spans several sibling symbols, and a
  per-range winner would drop all but one of them from the ContextPack.
* ``blast_radius`` does a cheap word-boundary textual reference scan across
  ``file_context`` and attributes every hit to the innermost AST symbol
  enclosing the referencing line (``file:enclosing`` or ``file:<module>``).

Heuristics (deliberate, documented):

* Language is chosen by file extension only (Python, TypeScript/TSX, JS, Go,
  Ruby, Java). Unknown extensions degrade to empty rather than guessing.
* The reference scan is textual, not semantic: it has no import resolution and
  no type inference, so a same-named symbol in an unrelated file counts as a
  caller. This is intentional for Phase 0 — cheap and recall-biased.
* Forward ``callees`` are deferred to a later phase and are always empty here.
* A changed symbol's own body is excluded from its own caller scan, so the
  definition site and recursive self-references are not reported as callers.

Output is fully deterministic: no wall clock, no randomness, and every returned
list is explicitly sorted.
"""

from __future__ import annotations

import contextvars
import os
import re
from pathlib import Path
from typing import Optional

from diffox.context.elide import mask_markers
from diffox.models import ReviewInput, ChangedRange, ChangedSymbol, BlastRadius
from diffox.textlines import split_lines

_LANG_BY_EXT = {
    ".py": "python",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".js": "javascript",
    ".jsx": "javascript",
    ".go": "go",
    ".rb": "ruby",
    ".java": "java",
}

# tree-sitter node type -> symbol kind, per language.
_SYMBOL_KINDS: dict[str, dict[str, str]] = {
    "python": {"function_definition": "function", "class_definition": "class"},
    "typescript": {
        "function_declaration": "function",
        "method_definition": "method",
        "class_declaration": "class",
        "interface_declaration": "type",
        "type_alias_declaration": "type",
    },
    "tsx": {
        "function_declaration": "function",
        "method_definition": "method",
        "class_declaration": "class",
        "interface_declaration": "type",
        "type_alias_declaration": "type",
    },
    "javascript": {
        "function_declaration": "function",
        "method_definition": "method",
        "class_declaration": "class",
    },
    "go": {
        "function_declaration": "function",
        "method_declaration": "method",
        "type_declaration": "type",
    },
    "ruby": {
        "method": "method",
        "singleton_method": "method",
        "class": "class",
        "module": "class",
    },
    "java": {
        "method_declaration": "method",
        "constructor_declaration": "method",
        "class_declaration": "class",
        "interface_declaration": "type",
    },
}

# Node types that put their descendants "inside a class" — used to promote a
# Python ``function_definition`` from "function" to "method".
_CLASS_TYPES = {"class_definition", "class_declaration", "class", "module"}

# Wrapper nodes whose span starts EARLIER than the declaration nested inside
# them, because the decorators belong to the wrapper rather than to the
# declaration. A decorator is syntactically part of the definition it wraps, so
# the symbol's span has to start at the wrapper — otherwise a decorator-only
# edit (``@lru_cache``, ``@transaction.atomic``, ``@requires_auth``) resolves to
# no symbol at all and reaches no lens.
#
# Only these two exist among the configured languages (verified against the
# grammars): Python's ``decorated_definition``, and the TS/TSX/JS
# ``export_statement`` that a decorator hops into when the declaration is
# exported (``@Injectable()`` above ``export class Svc``). An *unexported*
# TS/TSX/JS declaration owns its ``decorator`` child directly, and Java keeps
# annotations in a ``modifiers`` child of the declaration — both of those spans
# already cover the annotation lines and need no adjustment. Go and Ruby have
# no decorator syntax.
_DEFINITION_WRAPPERS = {"decorated_definition", "export_statement"}

# (name, kind, start_line, end_line) — all lines 1-indexed and inclusive.
_Symbol = tuple[str, str, int, int]


#: Every grammar this package asks for, derived from the table rather than listed beside
#: it: the deploy preflight loads each one, and a second list would be a gate that does
#: not search the set it selects from. `hunt/deterministic.py`'s detectors asked for a
#: subset of these (python, ruby, typescript, tsx) until the lens engine went on 2026-11-24.
SUPPORTED_LANGUAGES: tuple[str, ...] = tuple(sorted(set(_LANG_BY_EXT.values())))


def _lang_for(path: str) -> Optional[str]:
    """Map a path to a tree-sitter language name, or None if unsupported."""
    return _LANG_BY_EXT.get(os.path.splitext(path)[1].lower())


#: The languages whose grammar failed to load WHILE THE CURRENT REVIEW RAN, collected where
#: the failure happened. Asking `get_parser` again afterwards is a second question with its
#: own answer — a download another worker finished in between says "loaded" about a stage
#: that ran without the grammar — so the record is what the stages met, not a re-probe.
#: `review()` opens one per review (`record_grammar_failures`); outside a review nothing
#: collects and the stages degrade exactly as before.
_GRAMMAR_FAILURES: contextvars.ContextVar[Optional[set[str]]] = contextvars.ContextVar(
    "grammar_failures", default=None)


def record_grammar_failures() -> set[str]:
    """Start collecting, in this context, every language whose grammar fails to load, and
    return the set that fills. Each call replaces the previous collector."""
    seen: set[str] = set()
    _GRAMMAR_FAILURES.set(seen)
    return seen


def stop_recording_grammar_failures() -> None:
    """Close the collector: a failure met after the review is nobody's, and must not land in
    the finished review's set."""
    _GRAMMAR_FAILURES.set(None)


def note_grammar_failure(lang: str) -> None:
    """Called where a `get_parser` failure is absorbed, so the degradation is recorded."""
    seen = _GRAMMAR_FAILURES.get()
    if seen is not None:
        seen.add(lang)


def _grammar_errors(langs) -> dict[str, str]:
    """``{language: "ExceptionType: message"}`` for each language in ``langs`` whose grammar
    will not load. The same call `_collect_symbols` makes, read from the module at call
    time as it is there."""
    errors: dict[str, str] = {}
    for lang in sorted(set(langs)):
        try:
            from tree_sitter_language_pack import get_parser
            get_parser(lang)
        except Exception as exc:  # noqa: BLE001 - the error is the answer here
            errors[lang] = f"{type(exc).__name__}: {exc}"
    return errors


def exit_unless_every_grammar_loads(writable_root: Optional[str] = None) -> None:
    """The deploy's grammar preflight.

    Loads every supported grammar and exits non-zero naming each one that would not, WITH
    ITS OWN ERROR: the box's failure was a cache it could not create, and a message that
    only named the cache would send the next, different failure to the same `usermod`.

    ``writable_root`` closes what a probe made through `sudo` cannot see: it runs outside
    the worker's sandbox, where `ProtectSystem=strict` leaves one tree writable, so a cache
    that lands anywhere else loads here and fails there. The deploy passes the worker
    unit's own `ReadWritePaths`.
    """
    from tree_sitter_language_pack import cache_dir

    errors = _grammar_errors(SUPPORTED_LANGUAGES)
    try:
        where, unlocated = cache_dir(), None
    except Exception as exc:  # noqa: BLE001 - the message names the failure, not the path
        where, unlocated = None, f"{type(exc).__name__}: {exc}"
    if errors:
        lines = "\n".join(f"  {lang}: {why}" for lang, why in errors.items())
        raise SystemExit(f"no grammar for: {' '.join(errors)} "
                         f"(cache: {where or 'unknown, ' + unlocated})\n{lines}")
    if writable_root is None:
        return
    if where is None:
        # Not "outside": nobody knows where the cache is, and saying it is somewhere would
        # send the operator to move it.
        raise SystemExit(f"cannot locate the grammar cache to check it is under "
                         f"{writable_root}: {unlocated}")
    # RESOLVED, because the sandbox binds paths: a cache under the root by name and a
    # symlink away from it writes where `ProtectSystem=strict` forbids. Each path on its
    # own, so a failure is reported against the path that failed.
    resolved = {}
    for name, path in (("grammar cache", where), ("writable root", writable_root)):
        try:
            resolved[name] = Path(path).resolve()
        # What a path the OS refuses raises — a symlink loop (`RuntimeError`, `OSError` on
        # 3.13+), a NUL byte (`ValueError`) — and nothing wider: a `TypeError` from a caller
        # passing a non-path is a programming error and surfaces as one. Pinned by the tests
        # in `tests/context/test_a_missing_grammar_is_named.py`.
        except (OSError, RuntimeError, ValueError) as exc:
            raise SystemExit(f"cannot resolve the {name} {path!r}: "
                             f"{type(exc).__name__}: {exc}") from exc
    if not resolved["grammar cache"].is_relative_to(resolved["writable root"]):
        raise SystemExit(f"the grammar cache {where} is outside {writable_root}, the only "
                         f"tree the worker's sandbox can write: it loads here and fails there")


def _symbol_name(node, source: bytes) -> Optional[str]:
    """Best-effort name for a declaration node.

    Tried in order: the ``name`` field, a ``name`` field one level down (Go's
    ``type_declaration`` nests it in a ``type_spec``), then the first
    identifier-ish child.
    """
    name_node = node.child_by_field_name("name")
    if name_node is not None:
        return source[name_node.start_byte:name_node.end_byte].decode("utf-8", "replace")
    # Go type_declaration and friends nest the name one level down.
    for child in node.children:
        n = child.child_by_field_name("name")
        if n is not None:
            return source[n.start_byte:n.end_byte].decode("utf-8", "replace")
    for child in node.children:
        if child.type in ("identifier", "type_identifier", "constant",
                          "property_identifier", "name"):
            return source[child.start_byte:child.end_byte].decode("utf-8", "replace")
    return None


def _collect_symbols(source: str, lang: str) -> list[_Symbol]:
    """Parse ``source`` and return every declaration node as a ``_Symbol``.

    Returns an empty list (never raises) when the grammar is unavailable, the
    language has no declaration table, or the tree nests deeper than the walk can
    descend — the "degrade to empty" contract.
    """
    try:
        from tree_sitter_language_pack import get_parser
        parser = get_parser(lang)
    except Exception:
        note_grammar_failure(lang)
        return []
    kinds = _SYMBOL_KINDS.get(lang)
    if not kinds:
        return []
    source_bytes = source.encode("utf-8")
    try:
        tree = parser.parse(source_bytes)
    except Exception:
        return []

    out: list[_Symbol] = []

    def visit(node, inside_class: bool) -> None:
        for child in node.children:
            ntype = child.type
            child_inside_class = inside_class
            if ntype in kinds:
                kind = kinds[ntype]
                if lang == "python" and ntype == "function_definition" and inside_class:
                    kind = "method"
                if kind in ("function", "method"):
                    # Only DIRECT class members are methods. Without this reset
                    # the flag stays set all the way down a method body and a
                    # nested ``def inner`` gets labelled "method" too.
                    child_inside_class = False
                name = _symbol_name(child, source_bytes)
                if name:
                    start = child.start_point[0] + 1
                    parent = child.parent
                    if parent is not None and parent.type in _DEFINITION_WRAPPERS:
                        start = parent.start_point[0] + 1
                    out.append((name, kind, start, child.end_point[0] + 1))
            if ntype in _CLASS_TYPES:
                child_inside_class = True
            visit(child, child_inside_class)

    try:
        visit(tree.root_node, False)
    except RecursionError:
        # The walk is as deep as the tree, and a GENERATED file goes deeper than
        # the interpreter allows: a union type of >= ~1000 string literals (~11 kB
        # of icon names or country codes) is one `union_type` per member. This
        # `try` is what makes the docstring above true — without it the error left
        # `build_context_pack`, then `review()`, then the CLI as exit 1, and the
        # hosted worker re-handed the same delivery five times.
        return []
    return out


def _innermost(symtab: list[_Symbol], line: int) -> Optional[_Symbol]:
    """Smallest symbol whose span *contains* ``line``, or None at module level.

    Containment, not overlap: a symbol that merely intersects a range but does
    not enclose the line is not a candidate. (Overlap would let a constructor
    win a whole-class range it does not enclose.)

    Two spans that both contain the same line and have the same length are
    necessarily identical, so the sort key ties outright and Python's stable
    ``min`` keeps whichever came first — the parent, because the walk is
    pre-order. Parent-wins-on-tie is intentional: single-line
    ``interface I { int f(); }`` attributes to ``I``, not to ``f``. Do not
    "fix" this into the child.
    """
    containing = [s for s in symtab if s[2] <= line <= s[3]]
    if not containing:
        return None
    return min(containing, key=lambda s: (s[3] - s[2], s[2]))


def _enclosing_name(symtab: list[_Symbol], line: int) -> Optional[str]:
    """Name of the innermost symbol containing ``line``, or None at module level."""
    best = _innermost(symtab, line)
    return best[0] if best is not None else None


def symbol_diff(review_input: ReviewInput, changed: list[ChangedRange]) -> list[ChangedSymbol]:
    """Resolve changed line ranges to the smallest enclosing AST symbols.

    Every line of every range is resolved independently to its innermost
    containing declaration, and the union is returned — a range spanning two
    sibling functions yields both. Ranges whose file has an unsupported
    extension, is absent from ``file_context``, or covers no declaration are
    dropped. The result is deduplicated on (file, name, start_line) and sorted
    by (file, start_line, name).
    """
    by_file: dict[str, list[ChangedRange]] = {}
    for r in changed:
        by_file.setdefault(r.file, []).append(r)

    results: list[ChangedSymbol] = []
    seen: set[tuple[str, str, int]] = set()
    for file, ranges in by_file.items():
        lang = _lang_for(file)
        if lang is None:
            continue
        source = review_input.file_context.get(file)
        if not source:
            continue
        symbols = _collect_symbols(source, lang)
        if not symbols:
            continue
        for r in ranges:
            # Per LINE, not per range: a single hunk regularly covers several
            # sibling symbols, and picking one winner for the whole range would
            # silently drop the rest — they would reach no lens and get no
            # blast radius.
            for line in range(r.start_line, r.end_line + 1):
                best = _innermost(symbols, line)
                if best is None:
                    continue
                key = (file, best[0], best[2])
                if key in seen:
                    continue
                seen.add(key)
                results.append(ChangedSymbol(file=file, name=best[0], kind=best[1],
                                             start_line=best[2], end_line=best[3]))

    results.sort(key=lambda s: (s.file, s.start_line, s.name))
    return results


#: A word as `\b…\b` sees one: a maximal run of word characters. For a name made of word characters only,
#: `\bNAME\b` matches a line exactly when one of the line's runs IS the name — so one pass that splits every
#: line answers every such name at once. `\w` and `\b` are both Unicode for a str pattern, so they agree on what
#: a word character is.
_WORD = re.compile(r"\w+")


def blast_radius(
    review_input: ReviewInput,
    symbols: list[ChangedSymbol],
    graph=None,
) -> list[BlastRadius]:
    """Textual, word-boundary reference scan for each changed symbol.

    One ``BlastRadius`` is emitted per input symbol, in input order, with
    ``callers`` sorted and deduplicated. Scans ``file_context`` always. When a
    ``CodeGraph`` is supplied, also merges callers/callees discovered outside
    that set (the graph's query path) without dumping whole files.
    Answered from a word index built once (``_WORD``); a name that is not a run
    of word characters keeps the line scan.
    """
    symtab_cache: dict[str, list[_Symbol]] = {}

    def symtab(f: str) -> list[_Symbol]:
        if f not in symtab_cache:
            lang = _lang_for(f)
            src = review_input.file_context.get(f, "")
            symtab_cache[f] = _collect_symbols(src, lang) if (lang and src) else []
        return symtab_cache[f]

    # A MARKER IS NOT SOURCE, AND NEITHER IS IT A HOLE IN THE LINE. Its words — `payload`,
    # `elided`, `chars`, `sha1` — are ordinary identifiers, so a changed symbol with one of
    # those names would gain a caller that is really a hole in a file. This used to skip
    # every line carrying a marker, which dropped a REAL call sharing that line: minified
    # HTML/CSS puts code and a data URI on one line. Only the marker's own span is blanked
    # now, by the elider rather than a pattern spelled here, so the wording stays one
    # authority. Masked ONCE per line, before the symbol loop: the regex work does not
    # depend on the symbol, and inside the loop it ran symbols × lines times.
    scan_lines: dict[str, list[str]] = (
        {f: [mask_markers(line) for line in split_lines(c)]
         for f, c in review_input.file_context.items()}
        if symbols else {}
    )

    # THE INDEX, BUILT ONCE (the scan this replaces searched every changed name in every line — 207,848,793 searches
    # on one pull request, most of the 73 s its whole pack took). Only the names being asked about are kept, so the
    # index holds what the answers need and no more. A name with any other character (`$foo`) is not a run of word
    # characters, where `\b` behaves differently around it; it keeps the scan.
    indexed = {sym.name for sym in symbols if _WORD.fullmatch(sym.name)}
    where: dict[str, list[tuple[str, int]]] = {name: [] for name in indexed}
    if indexed:
        for ref_file in sorted(review_input.file_context):
            for i, line in enumerate(scan_lines[ref_file], start=1):
                for word in indexed.intersection(_WORD.findall(line)):
                    where[word].append((ref_file, i))

    out: list[BlastRadius] = []
    for sym in symbols:
        if sym.name in indexed:
            hits = where[sym.name]
        else:
            pattern = re.compile(r"\b" + re.escape(sym.name) + r"\b")
            hits = [(ref_file, i) for ref_file in sorted(review_input.file_context)
                    for i, line in enumerate(scan_lines[ref_file], start=1) if pattern.search(line)]
        callers: list[str] = []
        seen: set[str] = set()
        for ref_file, i in hits:
            # skip the symbol's own definition body (self / recursive refs)
            if ref_file == sym.file and sym.start_line <= i <= sym.end_line:
                continue
            enclosing = _enclosing_name(symtab(ref_file), i)
            caller = f"{ref_file}:{enclosing}" if enclosing else f"{ref_file}:<module>"
            if caller not in seen:
                seen.add(caller)
                callers.append(caller)
        callees: list[str] = []
        if graph is not None:
            for hit in graph.callers(sym.file, sym.name, limit=32):
                ref = hit.ref
                if ref not in seen:
                    seen.add(ref)
                    callers.append(ref)
            callees = list(graph.callees(sym.file, sym.name, limit=16))
        callers.sort()
        out.append(BlastRadius(
            symbol=f"{sym.file}:{sym.name}", callers=callers, callees=callees,
        ))
    return out
