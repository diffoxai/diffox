# src/diffox/context/graph.py
"""Queryable code graph: an index asked one name at a time, not a bulk dump.

Built once from a path→source map (or a repo walk). At review time the packer
queries it for callers / callees / sibling definitions of changed symbols and
injects thin, budgeted sections. That is the opposite of the failed IMPORTED
CONTEXT experiment: structured hits with one-line snippets, not whole files.

v1 matched bare names across the neighborhood and drowned the prompt in false
callers (`handler`, `create` → every Next.js route). A graph is worth having
only when it is *resolved*. v2 keeps name hits only when the hit file plausibly
imports the definition file (path/stem fragment on an import line), and drops names
that are defined too many times in the index (ambiguous).
"""
from __future__ import annotations

import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from diffox.context.symbols import (
    _WORD,
    _collect_symbols,
    _enclosing_name,
    _lang_for,
)
from diffox.textlines import split_lines

# Skip directories that are never source of truth for review.
_SKIP_DIR_NAMES = frozenset({
    ".git", ".hg", ".svn",
    "node_modules", "vendor", "third_party", "third-party",
    ".venv", "venv", "__pycache__", ".tox", ".mypy_cache", ".pytest_cache",
    "dist", "build", "target", "out", "coverage", ".next", ".nuxt",
    "Pods", "Carthage",
})

# Framework entrypoints and CRUD verbs — almost never unique call-graph nodes.
_COMMON_NAMES = frozenset({
    "handler", "main", "init", "setup", "teardown", "render", "default",
    "get", "set", "create", "update", "delete", "remove", "add", "run",
    "start", "stop", "close", "open", "read", "write", "load", "save",
    "test", "describe", "it", "before", "after", "fetch", "post", "put",
    "patch", "options", "head", "config", "options", "error", "success",
})

# If a name is defined in this many indexed files, treat it as ambiguous:
# require an import edge even if not in _COMMON_NAMES.
_AMBIGUOUS_DEF_THRESHOLD = 3

_IMPORT_SPEC = re.compile(
    r"""(?:from\s+['"]([^'"]+)['"]"""
    r"""|import\s+['"]([^'"]+)['"]"""
    r"""|(?:require|import)\s*\(\s*['"]([^'"]+)['"]\s*\)"""
    r"""|include\s+['"]([^'"]+)['"]"""
    r"""|require(?:_relative)?\s+['"]([^'"]+)['"])"""
)


@dataclass(frozen=True)
class GraphSymbol:
    file: str
    name: str
    kind: str
    start_line: int
    end_line: int

    @property
    def key(self) -> str:
        return f"{self.file}:{self.name}"


@dataclass(frozen=True)
class CallerHit:
    """One use-site of a symbol outside its definition body."""

    file: str
    line: int
    enclosing: str  # symbol name or "<module>"
    snippet: str  # single stripped line, capped

    @property
    def ref(self) -> str:
        return f"{self.file}:{self.enclosing}"


@dataclass
class CodeGraph:
    """In-memory index. Build via `build_graph`; query via methods below."""

    symbols: list[GraphSymbol] = field(default_factory=list)
    # name -> definition sites (may be multi-file)
    _defs: dict[str, list[GraphSymbol]] = field(default_factory=dict)
    # (file, name) -> body line texts for callee scan
    _bodies: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    # name -> raw hits (file, line, enclosing, snippet) before filtering self
    _hits: dict[str, list[tuple[str, int, str, str]]] = field(default_factory=dict)
    # file -> import path fragments seen in that file (for edge filtering)
    _import_frags: dict[str, frozenset[str]] = field(default_factory=dict)

    def callers(self, file: str, name: str, *, limit: int = 8) -> list[CallerHit]:
        """Use-sites of `file:name` that pass import / ambiguity filters.

        A bare name hit is not enough (that is how `handler` matched every route).
        Keep a hit only when:
        * it is outside the definition body, and
        * the hit file imports this definition file (path/stem fragment), or
          same directory *and* the name is unique enough in the index.
        """
        defs = {(d.file, d.start_line, d.end_line) for d in self._defs.get(name, ())
                if d.file == file and d.name == name}
        if not defs:
            for s in self.symbols:
                if s.file == file and s.name == name:
                    defs.add((s.file, s.start_line, s.end_line))
        n_defs = len(self._defs.get(name, ()))
        require_import = (
            name.lower() in _COMMON_NAMES
            or n_defs >= _AMBIGUOUS_DEF_THRESHOLD
        )
        out: list[CallerHit] = []
        seen: set[tuple[str, int]] = set()
        for hit_file, line, enclosing, snippet in self._hits.get(name, ()):
            skip = False
            for d_file, start, end in defs:
                if hit_file == d_file and start <= line <= end:
                    skip = True
                    break
            if skip:
                continue
            if hit_file == file:
                # same-file reference outside the def body — always keep
                pass
            elif not self._linked(hit_file, file, require_import=require_import):
                continue
            # Common names: import edge is necessary but not sufficient. The hit
            # line must mention this module's stem (handleNewBooking), otherwise
            # every `function handler` in an importer of the package counts.
            if name.lower() in _COMMON_NAMES:
                stem = Path(file).stem
                if stem not in snippet:
                    continue
            key = (hit_file, line)
            if key in seen:
                continue
            seen.add(key)
            out.append(CallerHit(file=hit_file, line=line, enclosing=enclosing,
                                 snippet=snippet))
        out.sort(key=lambda h: (h.file, h.line, h.enclosing))
        return out[: max(0, limit)]

    def _linked(self, hit_file: str, def_file: str, *, require_import: bool) -> bool:
        """Whether hit_file is a plausible importer of def_file."""
        if hit_file == def_file:
            return True
        frags = self._import_frags.get(hit_file, frozenset())
        if _frags_point_at(frags, def_file):
            return True
        if require_import:
            return False
        # Unique-ish name: allow same-directory peers without an import line
        # (package-private helpers, Go same-package files).
        hit_dir = hit_file.rsplit("/", 1)[0] if "/" in hit_file else ""
        def_dir = def_file.rsplit("/", 1)[0] if "/" in def_file else ""
        return hit_dir == def_dir

    def callees(self, file: str, name: str, *, limit: int = 8) -> list[str]:
        """Defined names referenced inside the body of `file:name`."""
        body = self._bodies.get((file, name))
        if not body:
            return []
        defined = set(self._defs)
        found: list[str] = []
        seen: set[str] = set()
        for line in body:
            for def_name in defined:
                if def_name == name:
                    continue
                if re.search(r"\b" + re.escape(def_name) + r"\b", line):
                    if def_name not in seen:
                        seen.add(def_name)
                        # Prefer a definition key in another file if unique-ish
                        sites = self._defs[def_name]
                        label = (f"{sites[0].file}:{def_name}" if len(sites) == 1
                                 else def_name)
                        found.append(label)
        found.sort()
        return found[: max(0, limit)]

    # `siblings` and `external_callers` (with `_name_stem`) went on 2026-11-25 (step 8 of the one-engine removal): they
    # fed the lens prefix's GRAPH CALLERS section, rendered by `context/packer` until then, and nothing else asked them.


#: The shapes `_IMPORT_SPEC` cannot see on its own, because it only matches a QUOTED spec:
#: the patterns below exist to cover them, and WHICH LANGUAGES RESOLVE IS ASSERTED, not
#: described here — `tests/context/test_graph.py`, the block under "the graph was blind to
#: half the corpus", carries one test per shape (dotted, from-import including the
#: parenthesised form, Java, the Go block) plus resolved-edge tests for Python and Java.
#:
#: THIS PARAGRAPH USED TO SAY `.py` AND `.java` WERE BLIND, four lines above the patterns
#: that see them. It was true when written (2026-08-15: the blind languages held 49% of
#: 316 findings across two arms) and false by the time it mattered — and the cost was not
#: hypothetical: it was read on 2026-08-20 as a reason a caller diagram would come out
#: empty on this Python repository, and the picture was nearly not built. `CLAUDE.md`:
#: status must not be recorded in prose when it is a function of configuration. What
#: remains true and is not a status claim is the ORDER OF MAGNITUDE — non-quoted-spec
#: languages were half the corpus, so a graph that cannot read them is not a half-priced
#: feature but an unmeasurable one.
#:
#: DOTTED SPECS ARE CONVERTED TO SLASH PATHS rather than matched as-is, because
#: `_frags_point_at` compares against the def file's stem and its `/`-joined path
#: suffixes. `org.keycloak.models.GroupModel` -> `org/keycloak/models/GroupModel`
#: makes the EXISTING suffix comparison work against
#: `.../org/keycloak/models/GroupModel.java` with no new matching logic.
_PY_IMPORT = re.compile(r"^[ \t]*import[ \t]+([\w.]+(?:[ \t]*,[ \t]*[\w.]+)*)",
                        re.M)
#: The names are OPTIONAL, and that is the whole point. `from a.b import (` followed by
#: the names on their own lines is the dominant shape in any file with more than a
#: couple of imports, and requiring a name on the same line made it match NOTHING —
#: measured 64 of 1072 from-imports (6%) in the corpus's Python files, and this file's
#: own `from diffox.models import (` among them.
#:
#: The MODULE is what points at a file anyway — `_frags_point_at` compares path suffixes
#: and stems — so a parenthesised import yields exactly what a single-line one does
#: minus the imported names, which are only a secondary candidate stem.
_PY_FROM = re.compile(r"^[ \t]*from[ \t]+([\w.]*)[ \t]+import[ \t]*"
                      r"\(?[ \t]*([\w.*]+(?:[ \t]*,[ \t]*[\w.]+)*)?", re.M)
#: `;` is what separates a Java import from a Python one that happens to look alike.
_JAVA_IMPORT = re.compile(r"^[ \t]*import[ \t]+(static[ \t]+)?([\w.]+)[ \t]*;", re.M)
#: `import ( ... )`. The quoted paths inside carry no keyword of their own, which is
#: why the single-line pattern never saw the form Go actually uses.
#:
#: ONE PASS, AND THE SHAPE IS WHAT BUYS IT. This was `\((.*?)\)` under `re.S`, which walks
#: from each opening line to the next `)` — and to the END OF THE FILE when none comes, once
#: per opening line. A file of nothing but `import (` lines was quadratic: 10.7 seconds for
#: 200 KB, measured on 2026-10-12 from `context/touch.py`, which hands this index a
#: customer's files. The obvious repair, `\(([^)]*)\)`, is NOT one: it fails the same way
#: from every opening line (7.5 s on the same file; 0.5 s with a possessive `*+`, and both
#: still grow with the square). What ends the re-walking is CONSUMING the unclosed tail:
#: the group takes the block's text only when a `)` lies ahead, and is empty otherwise, and
#: the unclosed remainder is then matched to the end of the text so that no later line
#: starts the walk again.
#:
#: SAME CAPTURES ON A BLOCK THAT CLOSES, span for span — "everything up to the first `)`"
#: is what the lazy form meant too, a `)` inside a comment in the block included. On a
#: block that never closes the old pattern found no match and this one finds a last match
#: whose group is `""`: no quoted path in it, so no fragment, as before.
#: `tests/context/test_the_go_import_block_is_read_in_one_pass.py` holds all three.
_GO_IMPORT_BLOCK = re.compile(
    r"^[ \t]*import[ \t]*\(((?=[^)]*\))[^)]*|)(?:\)|[^)]*\Z)", re.M)
_QUOTED = re.compile(r"""['"]([^'"\n]+)['"]""")


def _add_path_frags(frags: set[str], spec: str) -> None:
    """Record `spec` and the tails `_frags_point_at` knows how to compare.

    Shared by the quoted and the dotted readers so the two cannot drift: a fragment
    shape one produces and the other does not is a language that silently matches
    less well, which is the defect this whole block is about.
    """
    spec = spec.strip().strip("/")
    if not spec:
        return
    frags.add(spec)
    tail = spec.rstrip("/").rsplit("/", 1)[-1]
    frags.add(tail)
    if "." in tail:
        frags.add(tail.rsplit(".", 1)[0])
    parts = spec.replace("\\", "/").strip("/").split("/")
    if len(parts) >= 2:
        frags.add(parts[-2])


def _dotted_fragments(source: str) -> set[str]:
    """Python and Java imports, plus Go's block form. See `_PY_IMPORT` above."""
    frags: set[str] = set()

    # Java FIRST, and the order matters: `import a.b.C;` also matches `_PY_IMPORT`,
    # but only Java tells us the last segment is a CLASS (a file stem) rather than a
    # module. Reading it as Python would still work here; the `static` case would not.
    for m in _JAVA_IMPORT.finditer(source):
        parts = m.group(2).split(".")
        # `import static a.b.C.d;` — `d` is a METHOD, not a file. Dropping it leaves
        # the class; keeping it would point every static import at a file that does
        # not exist and, worse, might coincidentally match one.
        if m.group(1) and len(parts) > 1:
            parts = parts[:-1]
        _add_path_frags(frags, "/".join(parts))

    for m in _PY_IMPORT.finditer(source):
        # `;` IS THE DISCRIMINATOR, AND IT HAS TO BE READ OFF THE WHOLE LINE.
        #
        # `import static a.b.C;` matches this pattern too — it captures `static` as the
        # module and stops at the space — so neither a span comparison against the Java
        # matches (that pattern consumes the semicolon, this one does not) nor a test on
        # `m.group(0)` (which is just `import static`) can see it. Both were tried and
        # both leaked a fragment literally named `static`, which would then point every
        # static import at any file called `static` — a plausible name in a web repo.
        line_end = source.find("\n", m.end())
        line = source[m.start():line_end if line_end != -1 else len(source)]
        if ";" in line:
            continue
        for module in m.group(1).split(","):
            _add_path_frags(frags, module.strip().replace(".", "/"))

    for m in _PY_FROM.finditer(source):
        module = m.group(1).strip()
        if module:
            _add_path_frags(frags, module.replace(".", "/"))
        # `from package import module` is the common Python shape, so an imported NAME
        # is a candidate module stem too. Only bare names: a dotted or starred one is
        # not a file. `_frags_point_at` still has to match it against a real stem, and
        # `_WEAK_PATH_SEGMENTS` still filters the generic ones.
        for name in (m.group(2) or "").split(","):
            name = name.strip()
            if name and name != "*" and "." not in name:
                frags.add(name)

    for m in _GO_IMPORT_BLOCK.finditer(source):
        for spec in _QUOTED.findall(m.group(1)):
            _add_path_frags(frags, spec)

    return frags


def _import_fragments(source: str) -> frozenset[str]:
    """Path-like tokens from import/require/include lines in `source`."""
    frags: set[str] = _dotted_fragments(source)
    for m in _IMPORT_SPEC.finditer(source):
        spec = next((g for g in m.groups() if g), None)
        if not spec:
            continue
        _add_path_frags(frags, spec)
    return frozenset(frags)


# Single path segments that appear in almost every monorepo import — matching
# on these alone linked every `@calcom/lib/...` importer to every file under
# any `lib/` directory (the `handler` spam on cal.com PRs).
_WEAK_PATH_SEGMENTS = frozenset({
    "lib", "src", "components", "utils", "hooks", "pages", "api", "app",
    "pkg", "internal", "common", "shared", "core", "index", "types",
    "models", "services", "features", "packages", "server", "client",
    "helpers", "constants", "config", "test", "tests", "dist", "build",
})


def _frags_point_at(frags: frozenset[str], def_file: str) -> bool:
    """True if an import fragment names this file specifically enough.

    Accepts: module stem (`handleNewBooking`), or a multi-segment path suffix
    (`bookings/lib/handleNewBooking`). Rejects weak single segments (`lib`).
    """
    if not frags:
        return False
    stem = Path(def_file).stem
    if not stem or stem in _WEAK_PATH_SEGMENTS:
        return False
    # Strongest signal: importer mentions the defining module's stem.
    if stem in frags:
        return True
    norm = def_file.lstrip("./")
    parts = Path(norm).with_suffix("").parts
    # Multi-segment suffixes of the def path (2–3 tails).
    suffixes: list[str] = []
    for n in range(2, min(4, len(parts) + 1)):
        suffixes.append("/".join(parts[-n:]))
    for frag in frags:
        f = frag.lstrip("./")
        if not f or f in _WEAK_PATH_SEGMENTS:
            continue
        # strip scoped package prefix for suffix compare: @calcom/lib/foo -> lib/foo
        f_path = f[1:] if f.startswith("@") and "/" in f else f
        if "/" in f_path:
            f_path = "/".join(f_path.split("/")[1:]) if f.startswith("@") else f_path
        for suf in suffixes:
            if f_path == suf or f_path.endswith("/" + suf) or f.endswith(suf):
                return True
        # frag is .../stem or .../stem.ts
        if f.endswith("/" + stem) or f.endswith("/" + stem + ".ts") or f.endswith("/" + stem + ".tsx"):
            return True
        if f == stem + ".ts" or f == stem + ".tsx" or f == stem + ".py":
            return True
    return False


def _snippet(line: str, cap: int = 120) -> str:
    s = line.strip()
    if len(s) <= cap:
        return s
    return s[: cap - 1] + "…"


def build_graph(
    sources: dict[str, str], *, names: Iterable[str] | None = None
) -> CodeGraph:
    """Index every supported file in `sources` (path -> text). Pure and deterministic.

    `names` restricts the REFERENCE pass, and only that pass. Definitions are collected
    for every symbol either way, because ambiguity ("this name is defined in two files")
    is a property of the whole index and a restricted graph that forgot the other
    definition would draw an arrow the full graph refuses. With `names=None` the function
    is what it always was and the packer's hits are unchanged, in the same order.

    WHY IT CAN BE ASKED ABOUT SOME NAMES. The second pass was a regex per name per line,
    which is what kept the touch picture from finishing on a thousand-file repository.
    Measured on 2026-10-12: 716 candidate files, not done in 100 s; restricted to the names
    the changed files define, 7.9 s, with the same edges. A name outside `names` therefore
    has definitions and no hits (`hits` keeps a key for it, so `callers()` answers `[]`
    rather than failing), and `names=set()` is a valid question whose answer is "no
    references".

    WHY THE RESTRICTION WAS NOT ENOUGH, AND WHAT IS. On one pull request the picture asked
    570 names over 299 files, and all three rounds came back `late` under the 20-second
    budget. On its head tree, profiled on an M-series laptop on 2026-10-14, 13.0 of 16.8
    seconds were 19.1 million regex searches in this pass. It now answers every name made
    of word characters from one `findall` per line (`symbols._WORD`) and keeps a pattern
    only for the others: on the same tree and laptop, `diffox touch` took 13.7 to 16.5 s
    before (three runs) and 3.2 to 3.8 s after (six), with the same picture. The hits are
    the scan's, key for key and list for list, asked about every name or about some
    (the scan is kept in `tests/context/graph_oracle.py`).
    """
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

    # Second pass: reference hits for every defined name — or, when the caller named the
    # ones it will ask about, for those names only.
    hits: dict[str, list[tuple[str, int, str, str]]] = {n: [] for n in defs}
    wanted = None if names is None else set(names)
    asked = [n for n in defs if wanted is None or n in wanted]
    # THE WORD INDEX, the one `symbols.blast_radius` answers from (`_WORD`, the same object).
    # For a name made of word characters only, `\bNAME\b` matches a line exactly when one of
    # the line's words IS the name, so one `findall` per line answers every such name at
    # once — asked about all of them or about a few. A name with any other character (`$foo`,
    # Ruby's `valid?`, `Admin::GroupsController`) is not one word and `\b` sits differently
    # around it, so it keeps a pattern of its own, behind one alternation per line: most
    # lines name none of them, and a scan that fails once is cheaper than one per name.
    # `tests/context/graph_oracle.py` is the scan this replaced; the hits are its hits.
    indexed = {n for n in asked if _WORD.fullmatch(n)}
    patterns = {n: re.compile(r"\b" + re.escape(n) + r"\b") for n in asked if n not in indexed}
    any_ = (re.compile(r"\b(?:" + "|".join(re.escape(n) for n in patterns) + r")\b")
            if patterns else None)
    for path in sorted(lines_by_file):
        file_lines = lines_by_file[path]
        symtab = symtab_by_file[path]
        for i, line in enumerate(file_lines, start=1):
            found = [*indexed.intersection(_WORD.findall(line))] if indexed else []
            if any_ is not None and any_.search(line):
                found += [n for n, pat in patterns.items() if pat.search(line)]
            if not found:
                continue
            enclosing = _enclosing_name(symtab, i) or "<module>"
            snippet = _snippet(line)
            for name in found:
                hits[name].append((path, i, enclosing, snippet))

    for name in hits:
        hits[name].sort(key=lambda t: (t[0], t[1], t[2]))

    g.symbols = symbols
    g._defs = defs
    g._bodies = bodies
    g._hits = hits
    g._import_frags = import_frags
    return g


def build_graph_from_repo(
    root: str | Path,
    *,
    max_files: int = 400,
    max_file_bytes: int = 200_000,
    must_include: dict[str, str] | None = None,
) -> CodeGraph:
    """Walk `root` for source files and index up to `max_files` (path-sorted).

    `must_include` (repo-relative path -> source) is indexed FIRST, before the cap
    is spent on the walk. RECALL-POSITIVE wherever `use_repo_graph` is on with a
    `repo_root`: without it the index was `sorted(paths)[:max_files]` with no
    preference for the files under review, so on any repo holding more than
    `max_files` supported source files whose changed paths sort after the cap
    (cal.com, the benchmark repo, has thousands of .ts files), the changed symbols
    had no entry in `_defs`. `callers()` (and `external_callers()`, until 2026-11-25) then
    returned [] for every one of them, the packer omitted GRAPH CALLERS entirely, and the
    ~20s repo walk contributed exactly nothing — a review byte-identical to
    `use_repo_graph=False` with no message saying why. Measured on a 500-file
    synthetic repo with the changed file at `zzz/target.py` and `max_files=400`:
    indexed 400, `zzz/target.py indexed? False`, `callers(critical_helper): []`.

    The caller passes CONTENT, not just paths, because `file_context` is the head
    of the PR while the checkout at `root` may still be at the base commit — or
    may not contain the file at all, for a path the PR adds. Reasoning about the
    code on disk instead of the code under review is the same class of error.

    The cap still binds: `must_include` consumes it in sorted order like anything
    else, because it is what bounds `build_graph`'s second pass, which reads every
    line of every file it is handed.

    Second behaviour change, smaller and worth naming: an unusable `root` (a typo,
    a path deleted between fetch and review, a file where a directory was meant)
    now returns a graph over the seed instead of the empty graph it used to return.
    That makes the two `_resolve_graph` branches agree — with no `repo_root` the
    packer indexes `file_context` regardless — so a bad path degrades to the
    no-checkout behaviour rather than silently discarding context the caller had
    already supplied.
    """
    root_path = Path(root)
    pinned = must_include or {}
    seeded: dict[str, str] = {}
    for rel in sorted(pinned):
        if len(seeded) >= max_files:
            break
        # Same admission rule as the walk below. `file_context` carries whatever
        # the PR touched — .md, .json, .lock — and `build_graph` cannot extract a
        # symbol from those, so seeding one would spend a cap slot on nothing.
        if _lang_for(rel) is None:
            continue
        # ...and the walk's SIZE cap, which the docstring's "like anything else"
        # already promises. A seeded file costs `build_graph`'s second pass exactly
        # what a walked one costs — every one of its lines is read either way — so
        # exempting the seed let one changed minified or generated file (a bundle, a
        # .pb.go, a lockfile with a code extension) grow that pass without bound.
        # The cap was the only thing standing in front of it.
        #
        # The `_SKIP_DIR_NAMES` prune is deliberately NOT applied here, and the two
        # guards are not the same kind of rule. The prune answers "is this the PR's
        # code?", and for a path in `file_context` that is already settled: the PR
        # touched it. Dropping a changed `vendor/x.go` for its directory would
        # reintroduce the very omission `must_include` exists to fix. The size cap
        # answers "can we afford it?", which the seed does not get to opt out of.
        if len(pinned[rel].encode("utf-8", "replace")) > max_file_bytes:
            continue
        seeded[rel] = pinned[rel]
    if not root_path.is_dir():
        return build_graph(seeded)
    paths: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root_path):
        # prune in-place
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in _SKIP_DIR_NAMES and not d.startswith(".")
        )
        for name in sorted(filenames):
            p = Path(dirpath) / name
            if _lang_for(str(p.relative_to(root_path))) is None:
                continue
            paths.append(p)
    paths.sort()
    sources: dict[str, str] = dict(seeded)
    for p in paths:
        if len(sources) >= max_files:
            break
        rel = str(p.relative_to(root_path)).replace(os.sep, "/")
        if rel in sources:
            continue  # already seeded from the review's own head content
        try:
            # A repository can commit a symlink to a worker's private file or to a
            # device whose reported size is zero. Only ordinary checkout files belong
            # in a prompt; lstat checks the entry itself without following its target.
            entry = p.lstat()
            if not stat.S_ISREG(entry.st_mode) or entry.st_size > max_file_bytes:
                continue
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        sources[rel] = text
    return build_graph(sources)


def merge_sources(
    file_context: dict[str, str],
    dependency_context: dict[str, str] | None = None,
) -> dict[str, str]:
    """Union for indexing; file_context wins on key clash."""
    out = dict(dependency_context or {})
    out.update(file_context)
    return out
