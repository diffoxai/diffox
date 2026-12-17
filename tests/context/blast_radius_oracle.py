"""`context.symbols.blast_radius` as it stood before the index: the scan, kept as the oracle.

The index must answer exactly what this answers, on every input. Do not "improve" this file: its value is that
it is the old function.
"""
from __future__ import annotations

import re

from diffox.context.elide import mask_markers
from diffox.context.symbols import _Symbol, _collect_symbols, _enclosing_name, _lang_for
from diffox.models import BlastRadius, ChangedSymbol, ReviewInput
from diffox.textlines import split_lines


def blast_radius_by_scan(
    review_input: ReviewInput,
    symbols: list[ChangedSymbol],
    graph=None,
) -> list[BlastRadius]:
    symtab_cache: dict[str, list[_Symbol]] = {}

    def symtab(f: str) -> list[_Symbol]:
        if f not in symtab_cache:
            lang = _lang_for(f)
            src = review_input.file_context.get(f, "")
            symtab_cache[f] = _collect_symbols(src, lang) if (lang and src) else []
        return symtab_cache[f]

    scan_lines: dict[str, list[str]] = (
        {f: [mask_markers(line) for line in split_lines(c)]
         for f, c in review_input.file_context.items()}
        if symbols else {}
    )

    out: list[BlastRadius] = []
    for sym in symbols:
        pattern = re.compile(r"\b" + re.escape(sym.name) + r"\b")
        callers: list[str] = []
        seen: set[str] = set()
        for ref_file in sorted(review_input.file_context):
            for i, line in enumerate(scan_lines[ref_file], start=1):
                if ref_file == sym.file and sym.start_line <= i <= sym.end_line:
                    continue
                if pattern.search(line):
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
