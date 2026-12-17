"""`context.graph.build_graph` as it stood before the word index: the scan, kept as the oracle.

Its code is the old function's line for line; only its name, docstring and comments are not.
The index must build exactly the graph this builds — `_hits` key for key and list for list, in order — on every
input, asked about every name or about some. Do not "improve" this file: its value is that it is the old function.
"""
from __future__ import annotations

import re
from typing import Iterable

from diffox.context.graph import CodeGraph, GraphSymbol, _import_fragments, _snippet
from diffox.context.symbols import _collect_symbols, _enclosing_name, _lang_for
from diffox.textlines import split_lines


def build_graph_by_scan(
    sources: dict[str, str], *, names: Iterable[str] | None = None
) -> CodeGraph:
    g = CodeGraph()
    symbols: list[GraphSymbol] = []
    defs: dict[str, list[GraphSymbol]] = {}
    bodies: dict[tuple[str, str], list[str]] = {}
    lines_by_file: dict[str, list[str]] = {}
    symtab_by_file: dict[str, list] = {}

    import_frags: dict[str, frozenset[str]] = {}
    for path in sorted(sources):
        src = sources[path]
        lang = _lang_for(path)
        if not lang or not src:
            continue
        import_frags[path] = _import_fragments(src)
        raw_syms = _collect_symbols(src, lang)
        file_lines = split_lines(src)
        lines_by_file[path] = file_lines
        symtab_by_file[path] = raw_syms
        for name, kind, start, end in raw_syms:
            gs = GraphSymbol(file=path, name=name, kind=kind,
                             start_line=start, end_line=end)
            symbols.append(gs)
            defs.setdefault(name, []).append(gs)
            # body lines 1-indexed inclusive
            body = file_lines[start - 1:end] if start >= 1 else []
            bodies[(path, name)] = body

    symbols.sort(key=lambda s: (s.file, s.start_line, s.name))
    for name in defs:
        defs[name].sort(key=lambda s: (s.file, s.start_line))

    hits: dict[str, list[tuple[str, int, str, str]]] = {n: [] for n in defs}
    wanted = None if names is None else set(names)
    patterns = {n: re.compile(r"\b" + re.escape(n) + r"\b") for n in defs
                if wanted is None or n in wanted}
    any_ = None
    if wanted is not None and patterns:
        any_ = re.compile(r"\b(?:" + "|".join(re.escape(n) for n in patterns) + r")\b")
    for path in sorted(lines_by_file):
        file_lines = lines_by_file[path]
        symtab = symtab_by_file[path]
        for i, line in enumerate(file_lines, start=1):
            if wanted is not None and (any_ is None or not any_.search(line)):
                continue
            for name, pat in patterns.items():
                if not pat.search(line):
                    continue
                enclosing = _enclosing_name(symtab, i) or "<module>"
                hits[name].append((path, i, enclosing, _snippet(line)))

    for name in hits:
        hits[name].sort(key=lambda t: (t[0], t[1], t[2]))

    g.symbols = symbols
    g._defs = defs
    g._bodies = bodies
    g._hits = hits
    g._import_frags = import_frags
    return g
