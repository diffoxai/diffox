"""Whether a suggestion would run: the names it brings into its file that nothing there defines, and the syntax it breaks.

🔴 ROUGHLY ONE BUTTON IN ELEVEN WOULD HAVE BROKEN THE CODE. Measured on 2026-11-05 over every suggestion diffox
published since the look went live. None broke the syntax. About one in eleven of those that could be
checked used a name their file never defines. One, on a customer's pull request, was shaped like
`const ORTAK = ORTAK_BASLIK_YOK;` (the names are invented here), written under a line that already read `${ORTAK}`; three
were Python NameErrors. A click commits a suggestion under the reader's name, so a broken one is the most expensive
thing a review can show. A withheld button costs one click.

WHAT IS CHECKED, by language:
- **Python:** pyflakes, which knows scopes. It reports an undefined name or a local read before assignment that the
  before-file did not have, and a syntax error.
- **JavaScript:** tree-sitter. It reports a name the suggestion's own lines use that the before-file never mentions,
  unless the suggestion declares it, it is a keyword or a standard global, `typeof` guards it, or it is a lowercase
  JSX tag such as `<section>`, which is an HTML element rather than a name. It also reports a
  declaration the suggestion takes away that the file still uses inside the function the declaration was read in, and
  a syntax error. Beyond that one rule, this check is not scope-aware: a name that exists elsewhere in the file
  passes, so it misses a suggestion that reaches into another function's local (measured: one of those checked).
- **Every other language `context.symbols` loads:** only a syntax error the before-file did not have.
- **Anything else:** not checked.

ONLY THE SUGGESTION'S OWN LINES ARE READ FOR NAMES. Two independent JavaScript parsers, espree and tree-sitter, both
stopped 6 lines above that suggestion, in a file V8 parses. The suggestion's lines parsed cleanly.
So a parse error elsewhere in the file does not stop the check. An error on the suggestion's own lines is the
suggestion's when the lines it replaced read cleanly, and could-not-tell (`None`) when the parser was already lost
there. Known names are read from the whole before-file, so a misread region can only make the check more lenient,
never louder. The price is one known limit: in such a file, an error the suggestion causes that the parser reports
somewhere else is not caught. An unclosed brace, for example, is reported at the end of the file, where it cannot be
told from the parser's own confusion. Blaming it on the suggestion would withhold every button in the file, the
measured one among them. `test_an_error_reported_elsewhere_in_a_file_broken_elsewhere_is_not_caught` holds that limit.

`None` MEANS "COULD NOT TELL", NOT "CLEAN". It covers an unknown language, a before-file the checker cannot read, and a
checker that failed. The caller keeps the button then, as it did before this check existed.
"""
from __future__ import annotations

import ast
import os
import pathlib
from typing import Optional

#: `context.symbols` maps the extensions it loads grammars for; `.mjs`/`.cjs` are JavaScript as well, and the javascript
#: grammar is one the deploy preflight loads (`symbols.SUPPORTED_LANGUAGES`).
_JS_EXTS = (".js", ".jsx", ".mjs", ".cjs")

_GLOBALS = frozenset(line.strip() for line in (pathlib.Path(__file__).with_name("js_globals.txt"))
                     .read_text(encoding="utf-8").splitlines() if line.strip() and not line.startswith("#"))
#: Names tree-sitter reads as identifiers that every scope has.
_ALWAYS = frozenset({"undefined", "arguments", "NaN", "Infinity", "eval", "globalThis"})


def introduced(path: str, before: str, start: int, end: int, replacement: str) -> Optional[list]:
    """What replacing lines `start..end` (1-based, inclusive) of `before` with `replacement` would break: the names it
    uses that nothing defines, and `"syntax"` for a syntax error the before-file did not have. Empty is clean.
    `None` is could-not-tell. Raises nothing."""
    try:
        lines = before.split("\n")
        if not (1 <= start <= end <= len(lines)):
            return None
        new = replacement[:-1] if replacement.endswith("\n") else replacement
        added = new.split("\n") if new else []
        after = "\n".join(lines[:start - 1] + added + lines[end:])
        ext = os.path.splitext(path)[1].lower()
        if ext == ".py":
            return _python(before, after)
        if ext in _JS_EXTS:
            return _javascript(before, after, (start, end), (start, start + len(added) - 1))
        from diffox.context.symbols import _lang_for  # noqa: PLC0415
        lang = _lang_for(path)
        return _syntax_only(lang, before, after) if lang else None
    except Exception:  # noqa: BLE001 - a check that fails is a check that could not tell, never a refusal
        return None


def _python(before: str, after: str) -> Optional[list]:
    """pyflakes' new undefined names, over the whole file. A before-file that does not parse cannot be told about.

    It does not parse when it carries syntax newer than this interpreter reads, or a conflict marker. Reading that as
    "the suggestion broke it" would withhold every button in the file."""
    from collections import Counter  # noqa: PLC0415

    try:
        was = Counter(_pyflakes(before))
    except SyntaxError:
        return None
    try:
        now = Counter(_pyflakes(after))
    except SyntaxError:
        return ["syntax"]
    return sorted({args[0] for kind, args in (now - was).elements() if kind in ("UndefinedName", "UndefinedLocal")})


def _pyflakes(source: str) -> list:
    from pyflakes import checker  # noqa: PLC0415

    found = checker.Checker(ast.parse(source), filename="suggestion.py")
    # `UndefinedLocal` keeps a builtin's name as a bare string, not a tuple (pyflakes 4.1); iterated, `print` read `p`.
    return [(type(m).__name__, tuple(str(a) for a in (m.message_args if isinstance(m.message_args, tuple)
                                                    else (m.message_args,)))) for m in found.messages]


def _tree(lang: str, text: str):
    from tree_sitter_language_pack import get_parser  # noqa: PLC0415

    data = text.encode("utf-8")
    return get_parser(lang).parse(data).root_node, data


def _syntax_only(lang: str, before: str, after: str) -> Optional[list]:
    was, _ = _tree(lang, before)
    if was.has_error:
        return None
    now, _ = _tree(lang, after)
    return ["syntax"] if now.has_error else []


def _javascript(before: str, after: str, old: tuple, new: tuple) -> Optional[list]:
    """`old` is the replaced lines' row span in `before`, `new` the suggestion's in `after` (1-based, inclusive)."""
    was, was_bytes = _tree("javascript", before)
    now, now_bytes = _tree("javascript", after)
    if not was.has_error and now.has_error:
        return ["syntax"]

    def text(node, data) -> str:
        return data[node.start_byte:node.end_byte].decode("utf-8", "replace")

    # A SYNTAX ERROR ON THE SUGGESTION'S OWN LINES, judged against the lines it replaces. In a file the parser is lost in
    # somewhere else, an error on lines that read cleanly before is the suggestion's; one on lines the parser was
    # already lost on cannot be told.
    if _errors_on(now, new):
        return None if _errors_on(was, old) else ["syntax"]
    known = {text(n, was_bytes) for n in _walk(was) if n.type in (
        "identifier", "shorthand_property_identifier", "property_identifier", "shorthand_property_identifier_pattern")}
    used, guarded = set(), set()
    for n in _walk(now):
        if not _on(n, new) or not _reference(n, now_bytes):
            continue
        used.add(text(n, now_bytes))
        if n.parent is not None and n.parent.type == "unary_expression" and n.parent.child(0) is not None \
                and n.parent.child(0).type == "typeof":
            guarded.add(text(n, now_bytes))
    declared_now = {name for name, _ in _declared(now, now_bytes)}
    # AND A DECLARATION THE SUGGESTION TAKES AWAY that the rest of the file still uses: renaming `build` to `buildAll`
    # leaves every `build(` elsewhere undefined, where no name on the suggestion's own lines is.
    # A use counts only inside the function the declaration was read in, because nothing outside it ever resolved to
    # it: another function's global `x` was never `f`'s parameter `x`.
    rows_of: dict = {}
    for n in _walk(now):
        if _reference(n, now_bytes):
            rows_of.setdefault(text(n, now_bytes), []).append(n.start_point[0] + 1)
    lost = {name for name, scope in _declared(was, was_bytes, old) if name not in declared_now
            and any(_reaches(scope, row, old, new) for row in rows_of.get(name, ()))}
    return sorted(((used - known - declared_now - guarded) | lost) - _GLOBALS - _ALWAYS)


#: Where a JSX tag's name sits. A lowercase one, `<section>`, is an HTML element: a string to React, not a name
#: anything defines. A capitalised one is a component, and reads a name like any other.
_JSX_ELEMENTS = frozenset({"jsx_opening_element", "jsx_closing_element", "jsx_self_closing_element"})


def _reference(node, data) -> bool:
    """Whether `node` reads a name: an identifier, unless it is a lowercase JSX tag."""
    if node.type not in ("identifier", "shorthand_property_identifier"):
        return False
    return not (node.parent is not None and node.parent.type in _JSX_ELEMENTS
                and data[node.start_byte:node.start_byte + 1].islower())


def _reaches(scope, row: int, old: tuple, new: tuple) -> bool:
    """Whether `row` of the after-file lies inside `scope`, a node of the before-file; `None` is the whole file. A row
    the suggestion replaced maps to the suggestion's own first or last row."""
    if scope is None:
        return True

    def moved(r: int, side: int) -> int:
        if r < old[0]:
            return r
        if r > old[1]:
            return r + (new[1] - new[0]) - (old[1] - old[0])
        return new[side]

    return moved(scope.start_point[0] + 1, 0) <= row <= moved(scope.end_point[0] + 1, 1)


def _on(node, rows: tuple) -> bool:
    return rows[0] <= node.start_point[0] + 1 <= rows[1]


def _errors_on(root, rows: tuple) -> bool:
    return any((n.type == "ERROR" or n.is_missing) and _on(n, rows) for n in _walk(root))


def _walk(node):
    stack = [node]
    while stack:
        n = stack.pop()
        yield n
        stack.extend(reversed(n.children))


def _declared(root, data, rows: "tuple | None" = None) -> list:
    """Every name a declaration in the file binds, as `(name, scope)`: variables, functions, classes, parameters, catch
    and loop variables, imports, and everything a destructuring pattern names. `scope` is the nearest function the
    binding is read in, `None` for the whole file. With `rows`, only declarations starting there."""
    out: list = []

    def bind(node, scope) -> None:
        if node is None:
            return
        if node.type in ("identifier", "shorthand_property_identifier_pattern"):
            out.append((data[node.start_byte:node.end_byte].decode("utf-8", "replace"), scope))
            return
        skip = {node.child_by_field_name("key"), node.child_by_field_name("right")} if node.type in (
            "pair_pattern", "assignment_pattern") else set()
        for child in node.children:
            if child not in skip:
                bind(child, scope)

    for n in _walk(root):
        if rows is not None and not _on(n, rows):
            continue
        if n.type == "variable_declarator":
            bind(n.child_by_field_name("name"), _function_of(n))
        elif n.type in ("function_declaration", "generator_function_declaration", "class_declaration",
                        "function_expression", "generator_function", "class"):
            name = n.child_by_field_name("name")
            if name is not None and name.type == "identifier":
                bind(name, _function_of(n))
        elif n.type == "formal_parameters":
            bind(n, _function_of(n))
        elif n.type == "arrow_function":
            bind(n.child_by_field_name("parameter"), n)
        elif n.type == "catch_clause":
            bind(n.child_by_field_name("parameter"), _function_of(n))
        elif n.type in ("import_specifier", "namespace_import", "import_clause"):
            bind(n, None)
        elif n.type == "for_in_statement":
            bind(n.child_by_field_name("left"), _function_of(n))
    return out


#: Where a parameter, a `var` and a function's locals are read: inside the nearest of these that encloses them.
_FUNCTIONS = frozenset({"function_declaration", "generator_function_declaration", "function_expression",
                        "generator_function", "arrow_function", "method_definition"})


def _function_of(node):
    """The nearest function enclosing `node`, not counting `node` itself; `None` at the top of the file. A function's
    own name is bound outside it, and its parameters (`formal_parameters` is its child) inside."""
    n = node.parent
    while n is not None and n.type not in _FUNCTIONS:
        n = n.parent
    return n
