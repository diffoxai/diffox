# src/diffox/context/touch.py
"""What a pull request TOUCHES: which files OUTSIDE it call or import the code it changes.

An arrow in a review comment is read as a fact — "this code calls that code" — so this
module draws only edges that exist, and it draws them from the resolved code index in
`graph.py` (the machinery the packer queries for `## GRAPH CALLERS`): no model, no key, no
network. A name the index cannot attribute produces no edge rather than a plausible one.

It is an earlier tool that ran outside the package, rebuilt inside it, and the rules that
tool paid for are kept; THREE CLASSES OF FALSE ARROW were found by looking at its real
output over this repository, and each is still removed here:

* a name defined more than once (`_req` was defined in three CI tools and the first run
  drew a caller of one as a caller of another) — `edges` keeps a symbol only when the
  whole index defines it exactly once;
* a second copy of the tree (a git worktree under `.claude/` is a full repository: two
  thirds of the first run's hits came from one, every one a duplicate under a path that
  exists for nobody else) — the walk enters no directory whose name starts with a dot;
* a line of prose that merely names the symbol (a docstring using it as an example) —
  `_use_kind` accepts a call or an import and nothing else, and reads them off the line's
  CODE, with comments and string literals taken out (`code_lines`).

A PICTURE OF IMPORTERS, AND AN IMPORT IS RESOLVED TO ONE FILE. A fourth class was found in
this module's own first version, and its rule is the strictest here: an arrow is drawn only
from a file with an import statement that RESOLVES to the changed file, and it rests on
what the statement binds — the name called, or the module it is called through
(`_CallerText` has the rule). Resolved, not matched: a relative import is path arithmetic,
and any other names the END of a path, which belongs to one file only once the caller's
place and the rest of the tree are looked at (`_Tree`). The index's own answer to "does
this file import that one" goes by the file's stem, and "the end of the changed file's
path" was this module's for a round; each drew arrows that were not facts
(`from werkzeug.exceptions import NotFound` as a caller of a repository's own
`exceptions.py`; `from app.models import User` in one service as a caller of another's
`app/models.py`). What the rule costs is said here so that nobody has to find it: a caller
that needs no import is not in the picture, nor one whose import no rule here can follow
to a file. That is every caller in Go and Ruby; every same-package caller in Java; a
one-segment import (`import config`) of a file that is not beside the caller or above it;
any import of a package named like a standard-library module; and every JavaScript import
that is neither relative nor behind a `@/`, `~/` or `#/` alias — TypeScript's `baseUrl`
imports among them. A method called through an object (`self.x(`, `obj.x(`) is not
attributed either. Each of those is an arrow not drawn, which costs nothing; the arrows
that are drawn are facts.

TWO THINGS ARE DIFFERENT FROM THAT TOOL, and they are why it was rebuilt rather than moved.

SPEED. `build_graph` ran a regex per defined name per line, and asked about every name in a
thousand-file repository the retired tool did not finish in 100 seconds. The question here
is only "who reaches what THESE files define", so `edges` hands the graph those names and
nothing else (`build_graph(names=...)`): measured on 2026-10-12, 7.9 seconds for edges that
were the same ones. A pull request that changes large files asks hundreds of names, and
that was still too slow — one such pull request's picture came back `late` in every round —
so the pass now answers from a word index; `build_graph`'s docstring has the figures.

SAFETY AND SHAPE. This module reads a customer's checkout, which is somebody else's data:
it never follows a symbolic link (a repository can commit one to a worker's private file),
never reads a file over `MAX_FILE_BYTES`, never reads a device or a pipe (`lstat` +
`S_ISREG`, the same rule `build_graph_from_repo` applies to what goes into a prompt), and
never takes a test file for a caller. The last one is about the reader, not the machine:
on this repository 16 of the 19 arrows the retired tool drew were tests, and "your tests
call this" is the one sentence nobody opening a pull request needs drawn. And the picture
is capped at `MAX_BOXES`, counting what it left out, because a diagram with forty boxes is
not a diagram and a capped one that does not say so reads as complete.

BOUNDED, AND A PICTURE THAT IS NOT WHOLE IS NOT DRAWN. The walk has a time budget, what it
keeps has three caps (`MAX_FILES`, `MAX_TOTAL_BYTES`, `MAX_NAMES`), and the result says
which changed files the index was asked about (`asked`) and which could not be read
(`unread`). When any of those leaves the answer partial, `truncated` is True and no index
is built at all: a caller list over part of a tree is not a sample of the callers, and
"nobody calls this" must not be what a file nobody could read looks like.
"""
from __future__ import annotations

import os
import re
import stat
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Callable, Iterable, Optional

from diffox.context.graph import _SKIP_DIR_NAMES, build_graph
from diffox.context.symbols import _LANG_BY_EXT, _collect_symbols, _lang_for
from diffox.textlines import split_lines

#: Boxes in the whole picture: a changed file's own box plus each caller's. The figure is a
#: choice about how much one comment should carry, not a measurement; what the choice may
#: not do is hide itself, so the files beyond it are counted in `more`, never dropped
#: silently.
MAX_BOXES = 8

#: Caller FILES kept per changed file, in the graph's order. A reader wants to know WHETHER
#: this change is reachable from elsewhere and roughly from where, not to audit every call
#: site. Files, not rows: a caller that uses six symbols is one caller.
MAX_CALLERS = 6

#: The largest file read. NOT the 200,000 bytes `build_graph_from_repo` stops at, and on
#: purpose: that walk feeds a prompt, where a bundle costs tokens on every review; this one
#: feeds an index that is asked a few names.
#:
#: WHAT IT BOUNDS IS ONE FILE'S PARSE, AND NOTHING ELSE RESTS ON IT. The step as a whole is
#: bounded by the hosted service's kill and what the index is handed by the three caps
#: below. So the figure is only a choice about which files are worth reading — and A
#: CHANGED FILE OVER IT COSTS THE WHOLE PICTURE: it cannot be read, it is `unread`, and a
#: picture with an unread changed file is not whole (`cut: "unread"`).
#:
#: A MILLION, AND IT WAS HALF THAT. The hosted service's own handler is 449,130 bytes
#: (`wc -c` at `d5de715d`, 2026-10-13) — 51 KB under the old figure, in a file that grows
#: with every change to the service. One more feature and every pull request that touched
#: the handler would have had no picture, for a reason nobody would have gone looking for.
MAX_FILE_BYTES = 1_000_000

#: THE THREE CAPS ON WHAT THE INDEX IS HANDED. The walk has a clock and the index has none:
#: `build_graph` cannot be interrupted, and its second pass grows with the lines kept and
#: the names asked. Before these existed a hostile tree returned after 31.8 seconds under a
#: budget of one, with `truncated` False (measured 2026-10-12). Each cap that binds makes
#: the picture not whole — said in `truncated`, and then not drawn — never a smaller picture
#: passed off as the whole one. The figures are a ruling, not a measurement: several times
#: what the most-imported file of this repository needed when they were set, with the worst
#: case left to the process to bound (`harness.cli.touch_main` arms an alarm and lowers its
#: own memory limit).
MAX_FILES = 600                 # files kept: the changed files and their candidate callers
MAX_TOTAL_BYTES = 16_000_000    # UTF-8 bytes of text kept
MAX_NAMES = 800                 # names the changed files define, asked of the index

#: THE TWO CAPS ON WHAT THE WALK REMEMBERS. It keeps the path of every code file it passes,
#: read or not, because an import is resolved among them (`_Tree`).
#:
#: `MAX_SEEN_PATHS`: one string per file. The time budget cuts the walk near 200,000 files
#: on a laptop anyway; a million paths is about 100 MB, and the set is copied once.
#:
#: `MAX_DEPTH`: directories below the top. A directory deeper than this is not entered. It
#: is what bounds the candidate table: every `__init__.py` and `index.*` path is cut into
#: each of its endings, which is cubic in the depth of the tree — 8.5 seconds for a chain
#: of 2,000 packages (measured 2026-10-12).
#:
#: Over either, the walk is CUT and the picture is not whole, like any other cap: a tree
#: that was not all seen cannot say which file an import means.
MAX_SEEN_PATHS = 100_000
MAX_DEPTH = 50

#: The longest LINE a use-site is read from. A minified bundle is one line: it is not a
#: caller a reader wants drawn, and it is where reading a name's use-sites costs the line's
#: length for every name asked — 5.95 seconds for one 480 KB line that named 800 functions
#: (measured 2026-10-12). A longer line draws nothing, an import on it included. It does NOT
#: make the picture not whole: nothing was left unread, a line was judged not worth an arrow.
MAX_LINE_CHARS = 4_000

#: WHICH BOUND CUT A PICTURE THAT IS NOT WHOLE: the one word a not-whole result carries under
#: `cut`. Every bound above ends the same way — `truncated`, nothing drawn — and until this
#: existed they were one row in the record: a repository over the file cap, a changed file
#: that could not be read and a walk that ran out of clock could not be told apart, so
#: nobody could say which bound was costing pictures or whether a figure was set wrong.
#:
#: `files`, `bytes`: `MAX_FILES`, `MAX_TOTAL_BYTES`, on what the walk keeps. `names`:
#: `MAX_NAMES`. `paths`, `depth`: `MAX_SEEN_PATHS`, `MAX_DEPTH`, on the tree. `unread`: a
#: changed code file that is not there, is a link, or is over `MAX_FILE_BYTES`. `refused`: a
#: changed path that is absolute or climbs out with `..`. `unlistable`: a directory the walk
#: could not list (or a root it could not be given). `clock`: the budget.
#:
#: A CLOSED SET, AND THE HOSTED SERVICE COPIES A WORD ONLY IF IT IS IN IT: what goes on a
#: review's row is one of these and never a string a document happened to carry.
CUTS = ("files", "bytes", "names", "paths", "depth", "unread", "refused", "unlistable", "clock")

#: Seconds the walk may take when nobody says otherwise. THE ONE STATEMENT OF THE FIGURE:
#: the service's `engine.TOUCH_BUDGET_S` and the fallback of a bare `diffox touch` are both
#: this object. A picture is the one optional part of a review, so the figure is a choice
#: about how long a comment may wait for one, not a measurement.
DEFAULT_BUDGET_S = 20

#: A directory with one of these names, at any depth, holds tests.
_TEST_DIRS = frozenset({"tests", "test", "__tests__"})
#: `spec` holds tests only as the FIRST component of the path (RSpec's `spec/` at the top of
#: a Ruby project). At any depth it was one of the names above, and that hid this
#: repository's own `src/diffox/spec/ledger.py`, which is source, from the picture as
#: caller and as target alike.
_TOP_TEST_DIR = "spec"
#: A file NAME that says test: `test_a.py`, `a_test.go`, `a.test.tsx`, `a.spec.ts`,
#: `a_spec.rb`. Every alternative is anchored to the extension. The first rule searched for
#: `_test.` and `.spec.` anywhere, so `my_test.helpers.py` was a test and so was anything
#: with those characters in the middle of its name.
_TEST_NAME = re.compile(
    r"^test_[^/]*\.[A-Za-z0-9]+$"
    r"|_test\.[A-Za-z0-9]+$"
    r"|\.test\.[A-Za-z0-9]+$"
    r"|\.spec\.[A-Za-z0-9]+$"
    r"|_spec\.rb$"
)
#: A file whose WHOLE name says test, in any directory. `tests.py` is what Django's `startapp`
#: writes beside `models.py`, `test.py` is the same habit in the singular, and `conftest.py`
#: is pytest's own file, which imports whatever its fixtures build. None of the three matches
#: a pattern above (`tests.py` does not start with `test_`), and each was drawn as a caller
#: of the application code it tests: `polls/tests.py` and `conftest.py`, of `polls/models.py`.
_TEST_FILES = frozenset({"tests.py", "test.py", "conftest.py"})


def is_test(path: str) -> bool:
    """Whether `path` is a test file.

    It is one when a directory in its path is named `tests`, `test` or `__tests__`; when its
    FIRST directory is named `spec`; when its file name is `test_*.<ext>`, `*_test.<ext>`,
    `*.test.<ext>`, `*.spec.<ext>` or `*_spec.rb`; or when its file name is exactly
    `tests.py`, `test.py` or `conftest.py`. A name is matched whole, against its
    extension: `contest.py`, `attest.py` and `my_test.helpers.py` are not tests, and
    `src/latest/a.py` is not in a test directory.

    WHAT THE RULE GETS WRONG, AND IN WHICH DIRECTION. `ab_test.py` is taken for a test
    though it may be an experiment's module; a Ruby project that nests `spec/` under `app/`
    and keeps helpers there without the `_spec.rb` suffix has them taken for source. The
    first costs an arrow, the second can draw a test as a caller. Both were accepted when
    the rule was written (2026-10-12), because the rule before it — `spec` at any depth, a
    suffix anywhere in the name — hid real source in the repository it was first run on.

    WHY TESTS ARE NEVER DRAWN, as caller or as target. They are the commonest caller of
    anything (16 of 19 arrows on this repository) and tell the reader nothing the diff does
    not, and a changed test is not a thing whose reach anyone asks about.
    """
    parts = PurePosixPath(path.replace("\\", "/")).parts
    if not parts:
        return False
    dirs = parts[:-1]
    if set(dirs) & _TEST_DIRS or (dirs and dirs[0] == _TOP_TEST_DIR):
        return True
    return parts[-1] in _TEST_FILES or bool(_TEST_NAME.search(parts[-1]))


def _read_regular(path: Path) -> Optional[str]:
    """The text of `path` if it is an ordinary file of at most `MAX_FILE_BYTES`, else None.

    `lstat` looks at the directory entry ITSELF, so a symbolic link reports as a link and is
    refused rather than followed to wherever it points — a worker's private file, or a
    device whose reported size is zero. Anything that cannot be read is skipped: one
    unreadable file must not take the picture down.

    `ValueError` AS WELL AS `OSError`. A path with a NUL in it never reaches the file
    system (`ValueError: embedded null byte`), and one with a lone surrogate cannot be
    encoded for it (`UnicodeEncodeError`, which is a `ValueError`). A changed path is a
    string from a payload, and "never raises" has to hold for those two as well.
    """
    try:
        entry = path.lstat()
        if not stat.S_ISREG(entry.st_mode) or entry.st_size > MAX_FILE_BYTES:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        return None


def _read_changed(root: Path, rel: str) -> Optional[str]:
    """`_read_regular` for a path the CALLER named, which the walk has not vetted.

    The walk reaches only real directories (it does not follow links), but a changed path
    is a string: it may climb out with `..`, be absolute, or pass through a linked
    directory inside the checkout, where `lstat` of the last component alone would follow
    the link. So every directory on the way must itself be a real directory.
    """
    posix = PurePosixPath(rel)
    if posix.is_absolute() or not posix.parts or ".." in posix.parts:
        return None
    here = root
    try:
        for part in posix.parts[:-1]:
            here = here / part
            if not stat.S_ISDIR(here.lstat().st_mode):
                return None
    except (OSError, ValueError):       # `_read_regular` says why both
        return None
    return _read_regular(here / posix.parts[-1])


class _Unlistable(Exception):
    """A directory under the root could not be listed: the walk is cut (`sources`)."""


def _askable(changed: list[str]) -> list[str]:
    """The changed files a caller can be asked about: code the index reads, and not a test.
    A changed `.md` is neither read nor missed."""
    return [c for c in changed if not is_test(c) and _lang_for(c) is not None]


def _names_a_stem(stems: Iterable[str]) -> Callable[[str], bool]:
    """Whether a text spells one of `stems` as a WHOLE WORD: not inside a longer identifier
    on either side. ONE compiled alternation for all of them, so a text is read once however
    many files changed, in time linear in its length (no nested repetition, and each
    alternative is a literal). `$` counts as a letter because it is one in a JavaScript
    name; `-` and `.` do not, so `./my-app` and `app.py` both spell `app`. Longest first:
    an alternation takes the first branch that matches, and `app` must not be tried before
    `application` at a place where the longer one is the stem."""
    alternatives = "|".join(re.escape(stem) for stem in sorted(set(stems), key=lambda s: (-len(s), s)))
    if not alternatives:
        return lambda text: False
    named = re.compile(rf"(?<![\w$])(?:{alternatives})(?![\w$])")
    return lambda text: named.search(text) is not None


def sources(
    root: Path,
    changed: list[str],
    *,
    budget_s: float,
    _now: Callable[[], float] = time.monotonic,
    seen: Optional[set[str]] = None,
    cut: Optional[list[str]] = None,
) -> tuple[dict[str, str], bool]:
    """The text of every file that could hold a caller of `changed`, and whether the walk
    was cut short — by the budget, by a cap, or by a directory it could not list. WHICH of
    them is appended to `cut` when a list is given: one of `CUTS`, once, and nothing when
    the walk was whole. (An out-parameter like `seen`, so that the answer stays the pair
    every caller already reads.)

    AND, INTO `seen` WHEN ONE IS GIVEN, EVERY PATH IT PASSED: each file of a language whose
    imports are followed (`_family`), in every directory entered — a test, a file it had
    no reason to read, an `__init__.py`. The walk always listed those names and threw
    them away; an import is resolved among them (`_Tree`). Paths only, never text. The set
    is complete exactly when the walk was not cut, which is the only case in which it is
    used. (A changed file in a directory the walk does not enter — `vendor/` — is not in
    it; `edges` adds every file it was given the text of.) What it may hold is capped:
    one path more than `MAX_SEEN_PATHS`, or a directory below `MAX_DEPTH`, cuts the walk.

    A file qualifies when it is indexable, not a test, a regular file within the size cap,
    outside the skipped directories, and EITHER its text names a changed file's stem OR it
    sits in the same directory as a changed file. The first half is the arrow's own rule
    read backwards: `edges` draws only from a file with an import statement that resolves
    to the changed file, and such a statement spells the last segment of its module path —
    the stem, or the directory's name for a package's `__init__` or `index` — so a file
    that never names it cannot be drawn. Measured on the retired tool: 299 files indexed
    took 51 seconds, and this filter was what brought it to 3, without changing an edge.

    NAMES IT AS A WORD, NOT AS A RUN OF LETTERS (`_names_a_stem`). The test was `stem in
    text`, and a short stem is inside everything: changing a file named `app.py` kept 303
    of this repository's 362 non-test code files, for "append" and "application", where 44
    spell `app` as a word — and what is kept is what the index is then run over with no
    clock, and what fills `MAX_FILES`. An import statement spells the segment as a whole
    token (`from pkg.app import x`, `import app`, `require("./app")`), so a file that
    has it only inside a longer word has no such statement. Settled by replaying both
    tests over every non-test code file of this repository and opening every row that
    differed, not by this argument (2026-10-13).

    The second half no longer finds callers — a neighbour that does not import the changed
    file draws nothing — and is kept for the definitions: "defined once" is counted over
    the files read here, and the directory beside a changed file is where its name's twin
    was when the rule was paid for (`_req`, defined in three tools of one directory).

    The changed files themselves are read FIRST and are not subject to the budget: they are
    the question being asked, and a picture with the budget spent on their neighbours and
    none on them would be empty for the wrong reason. They are subject to the caps.

    THE BUDGET IS REPORTED, NOT ENFORCED SILENTLY. A partial walk yields a partial picture,
    and a partial picture that claims to be the whole graph is worse than none, so the
    second value says the walk stopped. The clock is read on entering every directory and
    before EVERY entry in it, not only before a read: it was once read only for a file
    about to be opened, so a tree of a million files the index does not read cost the
    budget nothing while costing the worker whatever listing them took.

    THE CAPS ARE ON WHAT IS KEPT (`MAX_FILES`, `MAX_TOTAL_BYTES`), because what is kept is
    what the index is then run over with no clock. The first file that does not fit ends
    the walk, cut.

    The walk is sorted, directory and file names both, so the same tree gives the same
    result and the same truncation point. The directories named with a leading dot are not
    entered, nor are the index's own `_SKIP_DIR_NAMES`.
    """
    started = _now()
    out: dict[str, str] = {}
    held = 0                       # UTF-8 bytes of the text kept so far

    def keep(rel: str, text: str) -> Optional[str]:
        """Keep the file, or answer with the cap that has no room for it."""
        nonlocal held
        size = len(text.encode("utf-8", "replace"))
        if len(out) >= MAX_FILES:
            return "files"
        if held + size > MAX_TOTAL_BYTES:
            return "bytes"
        out[rel] = text
        held += size
        return None

    def stopped(by: str) -> tuple[dict[str, str], bool]:
        if cut is not None:
            cut.append(by)
        return out, True

    askable = _askable(changed)
    for rel in askable:
        text = _read_changed(root, rel)
        full = keep(rel, text) if text is not None else None
        if full:
            return stopped(full)
    if not askable:
        return out, False

    # The LAST SEGMENT of every module path a changed file answers to: its stem, and its
    # directory's name when it is a package's `__init__` or `index` (`from pkg import x`
    # spells `pkg`, never `__init__`).
    names_a_stem = _names_a_stem({module[-1] for c in askable for module in _answers_to(c)})
    dirs = {str(PurePosixPath(c).parent) for c in askable}

    def unlistable(error: OSError) -> None:
        raise _Unlistable from error

    try:
        # `followlinks=False` is the default and is written out because it is the rule: a
        # linked directory is listed in `dirnames` but never entered, so a repository
        # cannot point the walk at the worker's own files.
        #
        # `onerror`, BECAUSE `os.walk` SWALLOWS A DIRECTORY IT CANNOT LIST. A directory of
        # mode 0 was skipped without a word, the files in it were never candidates, and the
        # picture was reported whole. It is not: nobody knows what is in there.
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False, onerror=unlistable):
            if _now() - started >= budget_s:
                return stopped("clock")
            # Pruned in place, so the walk itself never enters them, and sorted so it
            # visits them in one order. EVERY DOT DIRECTORY GOES, which is what keeps a
            # second copy of the tree out: a git worktree under `.claude/` is a whole
            # repository, and on this checkout two thirds of the retired tool's first hits
            # came from one, each a duplicate under a path that exists for nobody else.
            here = Path(dirpath)
            dirnames[:] = sorted(
                d for d in dirnames if d not in _SKIP_DIR_NAMES and not d.startswith("."))
            rel_dir = here.relative_to(root).as_posix()
            # A directory `MAX_DEPTH` levels down is the last one entered. One below it is
            # part of the tree that will not be seen, and that is a cut.
            if dirnames and rel_dir != "." and rel_dir.count("/") + 1 >= MAX_DEPTH:
                return stopped("depth")
            for name in sorted(filenames):
                if _now() - started >= budget_s:
                    return stopped("clock")
                rel = name if rel_dir == "." else f"{rel_dir}/{name}"
                if seen is not None and _family(name) is not None:
                    if len(seen) >= MAX_SEEN_PATHS and rel not in seen:
                        return stopped("paths")
                    seen.add(rel)
                if rel in out or is_test(rel) or _lang_for(rel) is None:
                    continue
                # A FILE THAT CANNOT BE READ — over the size cap, a link, gone — IS SKIPPED
                # AND THE WALK IS STILL WHOLE. Ruled, and the other way from a directory
                # that cannot be listed: an arrow rests on what a caller's own imports
                # resolve to, no longer on the index having seen every definition, so an
                # unread file is a caller not drawn; and one vendored bundle over the cap
                # must not cost a repository every picture.
                text = _read_regular(here / name)
                if text is None:
                    continue
                if rel_dir in dirs or names_a_stem(text):
                    full = keep(rel, text)
                    if full:
                        return stopped(full)
    except (ValueError, _Unlistable):
        # A directory that could not be listed; or a root with a NUL or a lone surrogate in
        # it, which `os.walk` does not catch at all. Either way the walk did not finish.
        return stopped("unlistable")
    return out, False


#: The languages whose comment is `#` to the end of the line. Every other language the index
#: reads (JavaScript, TypeScript, Go, Java) takes `//` and `/* ... */`.
_HASH_COMMENT_LANGS = frozenset({"python", "ruby"})
#: Where a comment or a literal can START, leftmost first: whichever of these comes first on
#: a line decides what the characters after it are, so a `#` inside a string and a quote
#: inside a comment are each read as what they are.
_OPENS_HASH = re.compile(r'"""|\'\'\'|["\'#]')
_OPENS_SLASH = re.compile(r'"""|//|/\*|["\'`]')
#: What ends each opener that is not its own closer.
_CLOSER = {"/*": "*/"}
#: The openers whose text may run over the end of the line. A `'` or `"` left open does NOT:
#: it takes the rest of its own line and the next line starts as code.
_SPANS_LINES = frozenset({'"""', "'''", "/*", "`"})


def _closes_at(line: str, start: int, closer: str) -> int:
    """The index just past the first `closer` at or after `start`, or -1.

    A closing quote behind an odd number of backslashes is escaped and does not close; a
    block comment has no escapes, so `*/` closes wherever it stands.
    """
    at = start
    while True:
        at = line.find(closer, at)
        if at < 0:
            return -1
        if closer == "*/":
            return at + 2
        back = at
        while back > start and line[back - 1] == "\\":
            back -= 1
        if (at - back) % 2 == 0:
            return at + len(closer)
        at += 1


def _reduced(text: str, lang: Optional[str]) -> tuple[list[str], list[str]]:
    """`code_lines`, and beside it the same lines with their ONE-LINE string literals left
    in. The second list is what an import statement is read from: `from './target'` is a
    string, and the module it names is the whole of what the statement says. Comments,
    block literals and template strings are out of both."""
    opens = _OPENS_HASH if lang in _HASH_COMMENT_LANGS else _OPENS_SLASH
    code: list[str] = []
    quoted: list[str] = []
    inside: Optional[str] = None      # the closer of a block an earlier line left open
    # `split_lines`, not `splitlines`: a hit's line number is the index's, and the index
    # splits on LF alone.
    for line in split_lines(text):
        kept: list[str] = []
        with_strings: list[str] = []
        at = 0
        while at < len(line):
            if inside is not None:
                end = _closes_at(line, at, inside)
                if end < 0:
                    break
                inside = None
                kept.append(" ")
                with_strings.append(" ")
                at = end
                continue
            found = opens.search(line, at)
            if found is None:
                kept.append(line[at:])
                with_strings.append(line[at:])
                break
            kept.append(line[at:found.start()])
            with_strings.append(line[at:found.start()])
            opener = found.group()
            if opener in ("#", "//"):
                break
            kept.append(" ")
            closer = _CLOSER.get(opener, opener)
            end = _closes_at(line, found.end(), closer)
            if end < 0:
                with_strings.append(" ")
                if opener in _SPANS_LINES:
                    inside = closer
                break
            with_strings.append(line[found.start():end] if opener in ("'", '"') else " ")
            at = end
        code.append("".join(kept))
        quoted.append("".join(with_strings))
    return code, quoted


def code_lines(text: str, lang: Optional[str]) -> list[str]:
    """For each line of `text`, what is left of it once comments and string literals are
    taken out — one element per line, in the index's own line numbering.

    A HEURISTIC, NOT A PARSER. It knows two comment families (`#`; `//` with `/* */`),
    quotes with backslash escapes, and the three literals that run across lines: a
    triple-quoted block, a block comment and a backtick string. A literal is replaced by
    one space, so the code on either side of it stays apart; a line wholly inside a block
    is the empty string. It does not know a language's grammar: not a regular-expression
    literal, not a heredoc, not `=begin`, not a string continued with a backslash, not the
    code inside an interpolation.

    WHAT IT ERRS TOWARD IS REMOVING. A template string goes whole, `${...}` and the call
    inside it included. An apostrophe in JSX text or a quote in a regular expression opens
    a "string" that takes the rest of its line. A `"` or `'` with no partner takes the rest
    of its line. Each of those can hide a real call, and a hidden call is an arrow not
    drawn, which costs nothing; the opposite error is an arrow drawn from prose.

    WHERE IT ERRS THE OTHER WAY, written down and not fixed. Text that is not code can
    stand outside the literals it knows, and be read as code:

    * a regular-expression literal that holds a quote (`/"/`) opens a "string" that
      swallows real code up to the next quote, and the TEXT of the string after it is then
      read as code; so is the inner literal of a nested template (`` `a ${b ? `c` : d}` ``),
      the second line of a string continued with a backslash, the body of a Ruby heredoc
      or `=begin` block, and JSX text;
    * a LONE BACKTICK inside a regular expression (``/`/``) opens a template that runs to
      the next backtick wherever that is, and flips code and text for the rest of the file.

    None of that can draw an arrow from a file that does not import the changed file: an
    arrow rests on an import statement that resolves to it (`_CallerText`), and what is
    read here only decides, for a name the file really binds, whether a line CALLS it. So
    the cost is a true `import` row drawn as `call` — and the same from code that is not
    a call at all: a parameter that shadows the import (`def apply(widen): widen(3)`), a
    TypeScript interface's method signature of the same name. The exception is the lone
    backtick, after which a template's text that READS like an import statement is one.

    AND WHAT NO READING OF LINES KNOWS, accepted and written down with them. A binding is
    taken to last: `import pkg.target as t`, then `t = numpy`, then `t.widen(1)` is drawn
    as a call into `pkg/target.py`. A `try/except ImportError` pair binds one name from two
    places, and the changed file's is taken. A star import followed by an import of the
    same name from somewhere else is drawn as the star's. And a module and a package of
    one name side by side — `pkg/target.py` and `pkg/target/__init__.py` — are two files
    of one ending under one root, and an import of that name is taken to mean neither
    (`_Tree`).

    AND WHAT THE TREE AND THE INDEX DO NOT SHOW, also accepted:

    * a caller of a file whose twin is READ and defines the same name draws nothing —
      `services/a/app/views.py` onto its own `services/a/app/models.py`, when
      `services/b/app/models.py` defines `User` as well and the walk kept it. The import
      resolves; "defined once" then refuses the name, as it refuses any name the index
      holds twice;
    * an `__init__.py` in a directory the walk never enters — a dot directory, the skip
      list, a linked directory — is not seen, so a root there is not refused;
    * a test's path is a candidate like any other: `tests/pkg/target.py` beside
      `src/pkg/target.py` costs a caller outside both roots its arrow;
    * the index does not count `export const X = () => …` or `X = function …` as a
      definition, so a file of arrow-function components defines nothing a caller can be
      drawn to.

    `lang` is the index's language name (`symbols._lang_for`).
    """
    return _reduced(text, lang)[0]


#: The language FAMILIES whose imports this module can follow to one file, by a file's
#: extension: an import can only point at a file of its own family, and JavaScript and
#: TypeScript are one. (`.mjs` and `.cjs` are never callers — the index does not read
#: them — but they are files an import can mean, so they are candidates.) EVERY OTHER
#: LANGUAGE DRAWS NOTHING, and that is a ruling and not a gap: Go's import names a package
#: directory and Ruby's `require` a file to load, a C `#include` likewise; none binds a
#: name, so nothing in such a caller says WHICH file a call reaches — only the index could,
#: by knowing one definition, and that is a statement about what the walk kept and not
#: about the code.
_FAMILY_OF = {".py": "python", ".java": "java", ".js": "js", ".jsx": "js", ".mjs": "js",
              ".cjs": "js", ".ts": "js", ".tsx": "js"}


def _family(path: str) -> Optional[str]:
    """The language family of a file, or None when its imports are not followed."""
    return _FAMILY_OF.get(os.path.splitext(path)[1].lower())


#: EVERY SUFFIX THIS MODULE HAS A USE FOR, lower-case, derived from the two tables it reads a
#: path by and written nowhere else: a file the index parses (`symbols._LANG_BY_EXT`, which
#: `_lang_for` asks) or one whose path an import can mean (`_FAMILY_OF`). A file with any
#: other suffix is neither read nor remembered by the walk — an image, a lock file, a data
#: file — so whoever gives the walk a tree to read needs to give it these and nothing more
#: (the hosted service writes a pull request's head from this set).
CODE_SUFFIXES: frozenset[str] = frozenset(_LANG_BY_EXT) | frozenset(_FAMILY_OF)


#: A line that BEGINS an import statement, read on the line's code, per family.
#:
#: FOR JAVASCRIPT A RE-EXPORT IS FOUR FORMS AND NO OTHERS: `export * from`, `export * as ns
#: from`, `export { … } from`, `export type { … } from`. The pattern was "a line that
#: begins with `export` and has `from` in it", and `export function range(from, to) {` is
#: such a line: the function's body became the continuation lines of an import statement,
#: and every name in it an import. `import(` and `import.meta` are expressions.
_IMPORT_HEAD = {
    "python": re.compile(r"^\s*(?:from|import)\b"),
    "js": re.compile(r"^\s*import\b(?!\s*[.(])|^\s*export\s+(?:type\s+)?[*{]"),
    "java": re.compile(r"^\s*import\b"),
}
#: `require(` anywhere on a line of JavaScript: what it binds is read off that one line.
_REQUIRE = re.compile(r"\brequire\s*\(")
#: How far a parenthesised or braced import may run. One that has not closed by then is not
#: believed past its first line: a stray bracket must not turn the rest of a file into
#: "import statement".
_MAX_IMPORT_LINES = 200
#: How long a statement's text may be, joined and with its whitespace collapsed, before it
#: is given to a pattern. Two hundred lines of 4,000 characters is 800,000 of them, and a
#: pattern that reads a statement is not written to be linear in that. Past this the
#: statement binds nothing: four lines' worth, which is an import of some thousand names.
_MAX_STATEMENT_CHARS = 4 * MAX_LINE_CHARS


def _import_statements(code: list[str], family: Optional[str]) -> dict[int, tuple[int, int]]:
    """For each line that belongs to an import STATEMENT, the statement's first and last
    line (indexes into `code`). A language with no reader here has none.

    WHY NOT THE WORD. The first rule was "the line contains `import`", and
    `# widen is important here` was drawn as an import of `widen` — the word is inside
    "important". A statement is recognised by where the line's CODE begins.

    A statement that opens a bracket runs to the line that closes it: `from a import (`
    with the names on their own lines is the dominant shape in any file with more than a
    few imports (`graph._PY_FROM`'s comment has the measurement), and reading only the first
    line would see none of those names.

    ONE PASS. A bracket that has not closed within `_MAX_IMPORT_LINES` (or by the end of the
    file) leaves its statement believed for its first line only — and the lines it ran over
    are NOT gone back to and read as heads of their own. Going back was 200 lines of work
    per line on a file where every line opens an import and none closes one. What that
    costs is an import that follows a broken one within those lines, which is not read.
    A line whose CODE is longer than `MAX_LINE_CHARS` begins no statement — measured on
    the code, with the line's strings and comments already out, so an import followed by
    a long string on its line is still read, and one followed by 4,000 characters of code
    is not. Nothing on such a line is attributed, an import included.
    """
    found: dict[int, tuple[int, int]] = {}
    head = _IMPORT_HEAD.get(family or "")
    if head is None:
        return found
    i = 0
    while i < len(code):
        line = code[i]
        if len(line) > MAX_LINE_CHARS:
            pass
        elif head.search(line):
            depth = _brackets(line)
            j = i
            while depth > 0 and j + 1 < len(code) and j - i < _MAX_IMPORT_LINES:
                j += 1
                depth += _brackets(code[j])
            last = j if depth <= 0 else i
            for at in range(i, last + 1):
                found[at] = (i, last)
            i = j
        elif family == "js" and _REQUIRE.search(line):
            found[i] = (i, i)
        i += 1
    return found


def _brackets(code: str) -> int:
    """How many more brackets this line of code opens than it closes."""
    return code.count("(") + code.count("{") - code.count(")") - code.count("}")


@dataclass(frozen=True)
class _Ref:
    """What ONE import statement says about ONE module: how the module is named, and what
    the statement binds from it.

    `how` is the way `module` (path segments) is to be compared with a changed file's path:
    `exact` — the statement gave the whole path (a relative import, resolved against the
    caller's directory); `suffix` — it gave the END of one (`a.b.target`). How much of an
    end is enough is not decided here but where a changed file looks itself up
    (`_CallerText.binds_from`).
    """

    how: str
    module: tuple[str, ...]
    names: tuple[tuple[str, str], ...] = ()     # (original name, the name it is bound under)
    star: bool = False                          # `from module import *`
    module_as: tuple[str, ...] = ()             # names bound to the MODULE itself
    reexports: tuple[str, ...] = ()             # `export { a } from`: named, bound to nothing


_IDENTIFIER = re.compile(r"[^\W\d][\w$]*\Z|\$[\w$]*\Z")
#: The words an import line is written WITH. None of them is ever a name it binds: the
#: changed file may well export a function called `from` or `type`, and every import line
#: of every file carries those words.
_IMPORT_KEYWORDS = frozenset({"from", "as", "import", "type", "default"})

#: The module cannot begin with a dot: with `(\.*)\s*([\w.]*)` a run of dots could be
#: shared out between the two groups in as many ways as it is long, and was.
_PY_FROM_IMPORT = re.compile(r"\s*from\s*(\.*)\s*([^\W.][\w.]*)?\s+import\b(.*)", re.S)
_PY_IMPORT = re.compile(r"\s*import\s+(.*)", re.S)
_JS_IMPORT_FROM = re.compile(
    r"""\s*import\s+(?:type\s+(?=[\w${*]))?(.*?)\s*\bfrom\s*(['"])([^'"\n]*)\2""", re.S)
_JS_EXPORT_FROM = re.compile(
    r"""\s*export\s+(?:type\s+)?(\*(?:\s*as\s+[\w$]+)?|\{[^{}]*\})\s*from\s*(['"])([^'"\n]*)\2""",
    re.S)
#: `const t = require('m')`, `const {a, b: c} = require('m')`, `import t = require('m')`.
#: NOT `require('m').x`, `require('m')(…)` or `require('m')[…]`: what those bind is a
#: member of the module, and a call through it is not known to reach a top-level function.
_JS_REQUIRE_BINDS = re.compile(
    r"""\b(?:const|let|var|import)\s+([\w$]+|\{[^{}]*\})\s*=\s*require\s*\(\s*(['"])([^'"\n]*)\2\s*\)"""
    r"""(?!\s*[.(\[])""")
#: `[^{}]`, in all three: a brace pattern that may cross another `{` starts again from each
#: one and runs to the first `}` or the end of the statement — 0.35 seconds for a 480 KB
#: caller made of statements of `const {` (measured 2026-10-12). Braces in an import or a
#: destructuring that binds names do not nest.
_JS_BRACES = re.compile(r"\{([^{}]*)\}")
_JS_NAMESPACE = re.compile(r"\*\s*as\s+([\w$]+)")
_JAVA_IMPORT = re.compile(r"\s*import\s+([\w.]+)\s*;")
#: A specifier's extension that names a compiled sibling: `'./target.js'` is `target.ts`.
_JS_EXTENSIONS = (".js", ".ts", ".jsx", ".tsx", ".mjs", ".cjs")
#: A path alias is ONE leading segment that is exactly one of these (`@/lib/x`, `~/lib/x`).
#: `@scope/pkg` is a package, and so is every specifier with no alias and no leading dot.
_JS_ALIASES = frozenset({"@", "~", "#"})


def _names(items: list[list[str]]) -> list[tuple[str, str]]:
    """`[orig]` and `[orig, 'as', bound]` → `(orig, bound)`; anything else is not a name."""
    out = []
    for words in items:
        if len(words) == 3 and words[1] == "as":
            orig, bound = words[0], words[2]
        elif len(words) == 1:
            orig = bound = words[0]
        else:
            continue
        if _IDENTIFIER.match(orig) and _IDENTIFIER.match(bound):
            out.append((orig, bound))
    return out


def _python_refs(caller_dir: tuple[str, ...], code: str) -> list[_Ref]:
    """`from M import names` and `import M [as name]`, as the rule in `_CallerText` reads
    them. One statement, its lines joined; what follows a `;` is another statement."""
    refs: list[_Ref] = []
    found = _PY_FROM_IMPORT.match(code)
    if found is not None:
        dots, module, rest = found.groups()
        rest = rest.split(";")[0].replace("(", " ").replace(")", " ")
        items = [item.split() for item in rest.split(",")]
        star = ["*"] in items
        names = _names(items)
        path = tuple(module.split(".")) if module else ()
        if "" in path or (not dots and path and path[0] in sys.stdlib_module_names):
            return refs
        if dots:
            # RELATIVE: the caller's own directory, and one level up for every dot after
            # the first. More dots than there are directories is an import of nothing.
            up = len(dots) - 1
            if up > len(caller_dir):
                return refs
            base = caller_dir[:len(caller_dir) - up] + path
            if base:
                refs.append(_Ref("exact", base, tuple(names), star))
            refs.extend(_Ref("exact", base + (orig,), module_as=(bound,))
                        for orig, bound in names)
        elif path:
            # ABSOLUTE: the end of a path.
            refs.append(_Ref("suffix", path, tuple(names), star))
            refs.extend(_Ref("suffix", path + (orig,), module_as=(bound,))
                        for orig, bound in names)
        return refs
    found = _PY_IMPORT.match(code)
    if found is not None:
        for words in (item.split() for item in found.group(1).split(";")[0].split(",")):
            if not words or (len(words) != 1 and not (len(words) == 3 and words[1] == "as")):
                continue
            path = tuple(words[0].split("."))
            if "" in path or path[0] in sys.stdlib_module_names:
                continue
            if len(words) == 3 and _IDENTIFIER.match(words[2]):
                refs.append(_Ref("suffix", path, module_as=(words[2],)))
            elif len(words) == 1 and len(path) == 1:
                # `import a.b` binds the dotted name `a.b`, which no receiver read here
                # matches; `import target` binds `target`.
                refs.append(_Ref("suffix", path, module_as=path))
    return refs


def _js_module(caller_dir: tuple[str, ...], spec: str) -> Optional[tuple[str, tuple[str, ...]]]:
    """How a JavaScript module specifier names a file: `('exact', path)` for a relative one,
    resolved against the caller's directory; `('suffix', path)` for one behind a path alias,
    the alias dropped; None for anything else, which is a package."""
    parts = spec.split("/")
    for extension in _JS_EXTENSIONS:
        if parts[-1].endswith(extension) and len(parts[-1]) > len(extension):
            parts[-1] = parts[-1][:-len(extension)]
            break
    if parts[0] in (".", ".."):
        path = list(caller_dir)
        for part in parts:
            if part == "..":
                if not path:
                    return None
                path.pop()
            elif part not in ("", "."):
                path.append(part)
        return ("exact", tuple(path)) if path else None
    if parts[0] in _JS_ALIASES and len(parts) > 1 and all(parts):
        return ("suffix", tuple(parts[1:]))
    return None


def _js_names(braces: str, separator: str) -> list[tuple[str, str]]:
    """The names between an import's or a destructuring's braces: `a`, `a as c` (import),
    `a: c` (destructuring), with a `type` modifier or a default value dropped."""
    items = []
    for item in braces.split(","):
        words = item.split("=")[0].replace(":", " : ").split()
        if len(words) in (2, 4) and words[0] == "type":
            words = words[1:]
        if len(words) == 3 and words[1] == separator:
            words[1] = "as"
        items.append(words)
    return [(orig, bound) for orig, bound in _names(items) if orig not in _IMPORT_KEYWORDS]


def _js_refs(caller_dir: tuple[str, ...], quoted: str) -> list[_Ref]:
    """`import … from`, the four re-export forms, and `require`, as `_CallerText` reads
    them. A default import and `export *` bind nothing that can be named."""
    refs: list[_Ref] = []
    found = _JS_IMPORT_FROM.match(quoted)
    if found is not None:
        clause, _quote, spec = found.groups()
        module = _js_module(caller_dir, spec)
        if module is not None:
            braces = _JS_BRACES.search(clause)
            names = _js_names(braces.group(1), "as") if braces else []
            namespace = _JS_NAMESPACE.search(clause)
            refs.append(_Ref(*module, names=tuple(names),
                             module_as=(namespace.group(1),) if namespace else ()))
        return refs
    found = _JS_EXPORT_FROM.match(quoted)
    if found is not None:
        clause, _quote, spec = found.groups()
        module = _js_module(caller_dir, spec)
        if module is not None and clause.startswith("{"):
            refs.append(_Ref(*module, reexports=tuple(
                orig for orig, _bound in _js_names(clause[1:-1], "as"))))
        return refs
    for pattern, _quote, spec in _JS_REQUIRE_BINDS.findall(quoted):
        module = _js_module(caller_dir, spec)
        if module is None:
            continue
        if pattern.startswith("{"):
            refs.append(_Ref(*module, names=tuple(_js_names(pattern[1:-1], ":"))))
        else:
            refs.append(_Ref(*module, module_as=(pattern,)))
    return refs


def _java_refs(code: str) -> list[_Ref]:
    """`import a.b.Target;` — the last segment is the class, a file of that name: a name
    (`new Target(`) and a receiver (`Target.of(`) both. `import a.b.*;` is a package and
    `import static a.b.Target.m;` a member: neither has this shape, and neither is read."""
    found = _JAVA_IMPORT.match(code)
    if found is None:
        return []
    path = tuple(found.group(1).split("."))
    if len(path) < 2 or "" in path:
        return []
    return [_Ref("suffix", path, names=((path[-1], path[-1]),), module_as=(path[-1],))]


def _statement_bindings(family: Optional[str], caller_dir: tuple[str, ...], code: str,
                        quoted: str) -> list[_Ref]:
    """What one import statement binds, read ONCE: `code` is the statement's lines joined,
    `quoted` the same with its string literals still in (a JavaScript module is a string).
    """
    if family == "python":
        return _python_refs(caller_dir, code)
    if family == "js":
        return _js_refs(caller_dir, quoted)
    return _java_refs(code) if family == "java" else []


#: The file names that answer to their DIRECTORY as well: `from pkg import x` reads
#: `pkg/__init__.py`, and `import … from './lib'` reads `lib/index.ts`.
_PACKAGE_FILES = frozenset({"__init__.py", "index.js", "index.ts", "index.jsx", "index.tsx",
                            "index.mjs", "index.cjs"})


def _answers_to(path: str) -> tuple[tuple[str, ...], ...]:
    """The module paths a changed file is imported by: its own path without the extension,
    as segments, and its directory's when it is a package's `__init__` or `index`."""
    whole = PurePosixPath(path)
    own = whole.with_suffix("").parts
    if whole.name in _PACKAGE_FILES and len(own) > 1:
        return (own, own[:-1])
    return (own,)


@dataclass
class _Binds:
    """Everything a caller's import statements say about the modules filed under one key."""

    imports: set[tuple[int, str]] = field(default_factory=set)   # (statement, original name)
    bare: set[str] = field(default_factory=set)       # names bound under their own name
    star: bool = False
    receivers: set[str] = field(default_factory=set)  # names bound to the module itself


class _Bound:
    """What one caller binds from one changed file: the answers an arrow rests on."""

    def __init__(self, found: list[_Binds], public: frozenset[str] = frozenset()) -> None:
        self._found = found
        self._public = public       # what a star import of the changed file binds

    def __bool__(self) -> bool:
        return bool(self._found)

    def __contains__(self, receiver: object) -> bool:
        """Is this name one an import statement bound to the MODULE?"""
        return any(receiver in binds.receivers for binds in self._found)

    def bare(self, name: str) -> bool:
        """May `name(` with no receiver be a call of the changed file's `name`?

        A STAR IMPORT BINDS LESS THAN EVERY NAME. `from pkg.target import *` followed by
        `run(['ls'])` — subprocess's — was drawn as a call of the changed file's METHOD
        `run`. A star binds a module's own public names: its top-level functions and
        classes that do not begin with `_` (`_Tree.public`). `__all__` is not read.
        """
        return any(name in binds.bare or (binds.star and name in self._public)
                   for binds in self._found)

    def imports(self, statement: int, name: str) -> bool:
        """Does the statement that begins on line `statement` import (or re-export) the
        changed file's `name`?"""
        return any((statement, name) in binds.imports for binds in self._found)


_JAVA_PACKAGE = re.compile(r"\s*package\s+([\w.]+)\s*;")


class _Tree:
    """The paths the walk SAW, as the place an import that names the END of a path is
    resolved in — and what the changed files themselves say that a resolution needs.

    WHY THE PATHS, AND NOT ONLY THE CHANGED FILE'S OWN. For one round an import pointed at
    a changed file when the module it named was the end of that file's path, two segments
    or more. That is true of too many files. Each of these was drawn on 2026-10-12:
    `from app.models import User` in `services/b/app/` onto `services/a/app/models.py`
    (b has a `models.py` of its own); `from api.client import Client` in a Python file onto
    a changed `web/src/api/client.ts`; `import { signOut } from 'firebase/auth'` onto the
    repository's own `src/lib/firebase/auth.ts`; `from email import utils` onto
    `app/email/utils.py`. An ending does not name a file. The ending, where the importing
    file stands, and what else is in the tree, do — so `sources` hands over every path it
    passed, read or not, and an import is a CHOICE AMONG CANDIDATES:

    1. the candidates are the seen files OF THE CALLER'S OWN LANGUAGE FAMILY whose module
       path ends with what the import wrote; each has a ROOT, its path with that ending
       taken off;
    2. Python only: a candidate whose root directory itself holds an `__init__.py` is not
       one — the file's real module name is longer than what the import wrote. NOT THE TOP
       OF THE TREE: nothing above it is in the tree to make a name longer, and a stray
       `__init__.py` there turned every absolute import of a repository off for a round;
    3. Python only: a candidate rooted at the caller's OWN directory is the one meant — a
       script's own directory is first on its path, and a package directory never gets
       here (2). `tools/blog/x.py` saying `import cost_fig` means `tools/blog/cost_fig.py`,
       whatever `tools/cost_fig.py` is;
    4. otherwise the ONE candidate rooted at a directory above the caller (for JavaScript
       and Java, the caller's own directory among them). MORE THAN ONE IS NOTHING. "The
       nearest wins" was this rule for a round, and drew `src/app/dashboard/page.tsx`,
       importing `'@/components/Chart'`, onto the `components/Chart.tsx` beside it instead
       of the one under `src/` the alias names: which root an import starts from is in a
       configuration this module does not read;
    5. with no candidate above the caller, the only candidate in the tree, provided the
       import wrote two segments or more (a script that put `src` on its path);
    6. TWO FILES UNDER ONE ROOT ARE NOTHING, in 3, 4 and 5 alike: `pkg/target.py` beside
       `pkg/target/__init__.py`, `target.ts` beside `target.tsx` — one name, two files,
       and the language's own tie-break is not something a path shows;
    7. the import points at the changed file iff that choice IS the changed file.

    So ONE segment (`import config`, `from models import User`) resolves only upward from
    the caller, its own directory first, and never by being the only such file in the tree.

    STILL DRAWN, AND ACCEPTED: a local directory outside any package that mirrors a
    third-party module's path and names — `infra/redis/client.py` defining `Redis`, with no
    `infra/__init__.py`, and a caller's `from redis.client import Redis` — when it is the
    only candidate. Nothing in the tree says the import means the library.

    WHAT THE TABLE COSTS is bounded where the paths come from: at most `MAX_SEEN_PATHS` of
    them, none deeper than `MAX_DEPTH` (`edges` refuses a tree over either). A package or
    index file is cut into each of its endings here, each as long as it is.
    """

    def __init__(self, seen, asked: list[str], public: dict[str, frozenset[str]],
                 packages: dict[str, Optional[str]]) -> None:
        self._seen = seen
        self._public = public
        self._packages = packages
        # Only the endings a changed file answers to are ever asked about, so only those
        # are filed: one pass over the paths, and a path whose last segment is nobody's
        # costs two string cuts.
        wanted = {(_family(target), module[-n:]) for target in asked
                  for module in _answers_to(target) for n in range(1, len(module) + 1)}
        lasts = {ending[-1] for _family_, ending in wanted}
        self._roots: dict[tuple[Optional[str], tuple[str, ...]],
                          dict[tuple[str, ...], set[str]]] = {}
        for path in seen:
            name = path.rsplit("/", 1)[-1]
            if name.rsplit(".", 1)[0] not in lasts and name not in _PACKAGE_FILES:
                continue
            family = _family(path)
            if family is None:
                continue
            for module in _answers_to(path):
                for n in range(1, len(module) + 1):
                    key = (family, module[-n:])
                    if key not in wanted:
                        continue
                    root = module[:-n]
                    if family == "python" and root and "/".join((*root, "__init__.py")) in seen:
                        continue
                    self._roots.setdefault(key, {}).setdefault(root, set()).add(path)

    def chosen(self, family: str, ending: tuple[str, ...],
               caller_dir: tuple[str, ...]) -> "set[str] | frozenset[str]":
        """The file an import of `ending`, written in a file in `caller_dir`, means: a set
        of one path, or the empty set."""
        roots = self._roots.get((family, ending))
        if not roots:
            return frozenset()
        if family == "python" and caller_dir in roots:
            beside = roots[caller_dir]
            return beside if len(beside) == 1 else frozenset()
        # By SEGMENT: `pkg` is not above `pkg2/user.py`.
        above = [roots[caller_dir[:depth]] for depth in range(len(caller_dir) + 1)
                 if caller_dir[:depth] in roots]
        if above:
            return above[0] if len(above) == 1 and len(above[0]) == 1 else frozenset()
        if len(ending) >= 2 and len(roots) == 1:
            (only,) = roots.values()
            if len(only) == 1:
                return only
        return frozenset()

    def public(self, target: str) -> frozenset[str]:
        """The names a star import of the changed file binds."""
        return self._public.get(target, frozenset())

    def package(self, target: str) -> Optional[str]:
        """The changed Java file's own `package` line, or None when it has none."""
        return self._packages.get(target)


def _public_names(symbols: list) -> frozenset[str]:
    """The top-level functions and classes of a file whose names do not begin with `_`:
    what `from module import *` binds. A symbol that begins inside another's span is not
    at the top level — a method, a function defined inside a function."""
    names: set[str] = set()
    covered_to = 0
    for name, kind, start, end in sorted(symbols, key=lambda s: (s[2], -s[3])):
        if start > covered_to:
            if kind in ("function", "class") and not name.startswith("_"):
                names.add(name)
            covered_to = end
    return frozenset(names)


@dataclass
class _CallerText:
    """One candidate caller, read once: its lines, the code left of each, its import
    statements, and WHAT THOSE STATEMENTS BIND — which is what every arrow rests on.

    AN IMPORT POINTS AT A CHANGED FILE BY ITS MODULE PATH. For two rounds the question was
    put to the index (`graph._frags_point_at`), which answers by the file's STEM: right for
    handing a model context it can weigh, wrong for an arrow. Drawn on 2026-10-12, each as
    a whole arrow and each false: `from werkzeug.exceptions import NotFound` as a caller of
    a repository's own `exceptions.py`; `from tenacity import retry` as a caller of
    `utilz/retry.py`; `from .target import widen` in ANOTHER package; `import { publish }
    from './events/emitter'` as a caller of `src/events.ts`; and `db.execute(…)` on a
    connection, as a call into `app/db.py`, because the variable is called `db`.

    THE RULE. A statement names a module in one of two ways, and an import can only point
    at a file of the caller's own language family (Python; JavaScript and TypeScript
    together; Java). A package's `__init__.py` or `index.ts` answers to its directory too
    (`_answers_to`).

    * A WHOLE PATH — a relative import. Python `from .m import a`: the caller's directory,
      one level up per dot after the first, then `m`. JavaScript `'./m'`, `'../m'`: the
      same arithmetic, a JS/TS extension dropped first. That path IS the changed file's,
      or the statement says nothing of it. More dots than there are directories, or a
      `..` above the top of the tree, is an import of nothing.
    * THE END OF A PATH — everything else that is read: Python `from a.b import c` and
      `import a.b as t`; a JavaScript specifier behind ONE path alias (`@/`, `~/`, `#/`);
      Java `import a.b.Target;`. Which file such an ending means is a choice among the
      files the walk saw, and `_Tree` has the rule.
    * NOTHING: a Python import whose first segment is a standard-library module
      (`import json` beside a changed `json.py`; `from email import utils`) — whose module
      that is, `sys.path` decides, and the reading that is almost always right is the
      library's; ANY OTHER JAVASCRIPT SPECIFIER, which is a package (`'firebase/auth'`
      was drawn onto `src/lib/firebase/auth.ts`; TypeScript's `baseUrl` imports are lost
      with it, and that is the ruling); a Java import that disagrees with the changed
      file's own `package` line, a wildcard, a static import; and every other language
      (`_FAMILY_OF` says why).

    WHAT A STATEMENT BINDS. Python `from M import N` binds names from `M`, and also the
    MODULE `M/N` under `N` (or its `as` name) when that is the changed file;
    `import a.b.target as t` binds the module under `t`, and `import a.b` with no `as`
    binds a dotted name, which no receiver read here matches. JavaScript `import {a, b as
    c}` and `const {a, b: c} = require(…)` bind names; `import * as t` and
    `const t = require(…)` bind the module; `export {a} from` names `a` and binds nothing;
    a default import and `export *` bind nothing that can be named. A Java import binds
    the class, as a name and as a receiver.

    WHAT AN ARROW IS, THEN (`_use_kind` applies it line by line):

    * a call with NO receiver — the caller binds that name, UNDER THAT NAME, from the
      changed file, or star-imports it. `from m import widen as w` binds `w`: a bare
      `widen(` further down is somebody else's `widen` (the hosted service imports
      `react as post_reaction` beside a parameter called `react`), and
      `from m import narrow as widen` makes `widen(` a call of `narrow`;
    * a call through a RECEIVER — the receiver is a name a statement bound to the changed
      file's module. The stem alone is not one;
    * an import — the changed file's symbol is the ORIGINAL name in such a statement, or
      is re-exported by it. Binding the module is not importing a function that happens
      to share the module's name.

    What a reading of statements cannot know is listed with the scanner's other limits, in
    `code_lines`.

    READ ONCE. The statements are parsed when the caller is first looked at and filed by
    the module each names, whole; a changed file looks itself up by its own path and its
    own endings. They were re-read per changed file: forty changed files against one
    caller of 50,000 import lines took 12.7 seconds. A statement's whitespace is collapsed
    to single spaces before any pattern sees it — `from` followed by 3,990 spaces took
    13.8 seconds, a continuation line of 64,000 spaces inside `import { … }` 10.8 — and a
    statement of more than `_MAX_STATEMENT_CHARS` after that binds nothing.
    """

    path: str
    family: Optional[str]
    raw: list[str]
    code: list[str]
    statements: dict[int, tuple[int, int]]
    _filed: dict[tuple[str, tuple[str, ...]], _Binds]
    _for: dict[str, _Bound] = field(default_factory=dict)
    _sites: dict[int, dict[str, list[int]]] = field(default_factory=dict)

    def call_sites(self, at: int) -> dict[str, list[int]]:
        """`_call_sites` of line `at`, found once however many names are asked of it."""
        if at not in self._sites:
            self._sites[at] = _call_sites(self.code[at])
        return self._sites[at]

    @classmethod
    def of(cls, path: str, text: str) -> "_CallerText":
        family = _family(path)
        code, quoted = _reduced(text, _lang_for(path))
        statements = _import_statements(code, family)
        caller_dir = PurePosixPath(path).parent.parts
        filed: dict[tuple[str, tuple[str, ...]], _Binds] = {}
        for first, last in sorted(set(statements.values())):
            said = " ".join(" ".join(code[first:last + 1]).split())
            said_with_strings = " ".join(" ".join(quoted[first:last + 1]).split())
            if max(len(said), len(said_with_strings)) > _MAX_STATEMENT_CHARS:
                continue
            for ref in _statement_bindings(family, caller_dir, said, said_with_strings):
                if not (ref.names or ref.star or ref.module_as or ref.reexports):
                    continue        # a statement that names a module and binds nothing
                binds = filed.setdefault((ref.how, ref.module), _Binds())
                binds.imports.update((first, orig) for orig, _bound in ref.names)
                binds.imports.update((first, orig) for orig in ref.reexports)
                binds.bare.update(orig for orig, bound in ref.names if orig == bound)
                binds.star = binds.star or ref.star
                binds.receivers.update(ref.module_as)
        return cls(path=path, family=family, raw=split_lines(text), code=code,
                   statements=statements, _filed=filed)

    def binds_from(self, target: str, tree: _Tree) -> _Bound:
        """What this file's import statements bind from the changed file `target`."""
        if target not in self._for:
            found: list[_Binds] = []
            caller_dir = PurePosixPath(self.path).parent.parts
            # R-LANG, before anything else: a Python import is not a TypeScript file whose
            # path ends the same way, and `'./target'` in a `.ts` is not `target.py`.
            if self.family is not None and self.family == _family(target):
                package = tree.package(target) if self.family == "java" else None
                for module in _answers_to(target):
                    if ("exact", module) in self._filed:
                        found.append(self._filed[("exact", module)])
                    for n in range(1, len(module) + 1):
                        ending = module[-n:]
                        binds = self._filed.get(("suffix", ending))
                        if binds is None:
                            continue
                        # A directory `a/b/` under somebody's copy or a generated tree is
                        # not the package `a.b` if the file in it says otherwise.
                        if package is not None and ".".join(ending[:-1]) != package:
                            continue
                        if target in tree.chosen(self.family, ending, caller_dir):
                            found.append(binds)
            self._for[target] = _Bound(found, tree.public(target))
        return self._for[target]


def _receiver(code: str, dot: int) -> Optional[str]:
    """The name a call is made THROUGH, read backwards from the dot at `code[dot]`: the
    identifier before it, unless that identifier is itself reached through another dot.
    `self.target.widen(` has the identifier `target` before its last dot and no receiver
    here all the same, because what `self.target` is, nobody knows.

    BACKWARDS, A CHARACTER AT A TIME, and not a search over the text before the dot. A
    minified bundle is one line, and searching each call's whole prefix for its receiver
    made that line quadratic: 222 seconds for 480 KB of `a.widen(` (measured 2026-10-12).
    """
    end = dot
    while end > 0 and code[end - 1].isspace():
        end -= 1
    start = end
    while start > 0 and (code[start - 1].isalnum() or code[start - 1] in "_$"):
        start -= 1
    if start == end or (start > 0 and code[start - 1] == "."):
        return None
    return code[start:end]


#: Every `identifier(` of a line of code: the whole identifier, not preceded by another
#: identifier character, directly followed by the parenthesis.
_CALL_SITE = re.compile(r"(?<![\w$])([\w$]+)\(")


def _call_sites(code: str) -> dict[str, list[int]]:
    """Where each name is CALLED on this line of code: name -> the index each such
    `name(` starts at.

    ONE PASS OVER THE LINE, FOR EVERY NAME AT ONCE. The line was searched again for each
    name asked about it, and a line may be 4,000 characters and a changed file define 800
    names: a 480 KB file of such lines, each naming every function it could, cost 1.4
    seconds over the index's own (measured 2026-10-12).
    """
    sites: dict[str, list[int]] = {}
    for found in _CALL_SITE.finditer(code):
        sites.setdefault(found.group(1), []).append(found.start())
    return sites


def _use_kind(code: str, name: str, receivers, imported: bool, bare: bool,
              sites: Optional[dict[str, list[int]]] = None) -> Optional[str]:
    """Does this line's CODE use the name — and HOW? `receivers`, `imported` and `bare` are
    what the caller's import statements bind from the changed file (`_CallerText`):
    the names bound to its module, whether the statement on this line imports `name`, and
    whether `name` is bound under its own name. `sites` is `_call_sites(code)` when the
    caller already has it for the line.

    THE THIRD CLASS OF FALSE EDGE, and the one that would not die: a line of the retired
    tool's OWN DOCSTRING, naming a symbol as an example of an edge, was drawn as one.
    `graph.callers` scans lines, and for feeding a model a comment hit is arguable context;
    for drawing an arrow it is a lie, because an arrow is read as "this code calls that
    code".

    THE TEST IS POSITIVE AND NARROW — the name is called, or it is imported — and that
    much is the retired tool's. What that tool tested it ON was the whole line, and its
    two tests were `name(` anywhere and the word `import` anywhere. Measured on
    2026-10-12, each of these alone drew an arrow:

        # widen() is the interesting one        a comment that writes the parentheses
        \"\"\"Call ``widen(x)`` first.\"\"\"            a docstring that does
        log("widen(%s) failed", 1)              a format string
        numpy.widen(3)                          another object's method of the same name
        # widen is important here               "import" inside "important"

    So the line is first reduced to its code (`code_lines`), and then:

    * a CALL is the name directly followed by `(`, either through a receiver that an
      import statement of this file bound to the changed file's MODULE, or with NO
      receiver in a file that binds the name itself from the changed file (`bare`).
      `self.widen(`, `obj.widen(` and `numpy.widen(` are somebody's method and are not
      attributed, and neither is `target.widen(` where `target` is a parameter;
    * an IMPORT is `imported`: the statement this line belongs to imports the name from
      the changed file. What the line itself says is not consulted for it.

    WHY A BARE CALL NEEDS THE NAME BOUND HERE. It was a call as soon as the caller had any
    import that pointed at the changed file, and a name reaches a file from anywhere:

        from django.shortcuts import render      # not in the checkout at all
        from diffox.comment import summary       # the changed file, as a module
        return render(request, "page.html")      # was drawn as a call of summary.render

    The index knew one `render` because the walk never saw the other, and "the index knows
    one definition" is a statement about the walk, not about the code. So the caller has
    to say it itself, in an import. A language whose import names a FILE and binds no name
    — Ruby's `require`, as a C `#include` would — therefore draws nothing at all, and
    that is the ruling and not an oversight: nothing in such a caller says whose `render`
    it calls. A call through an alias of the function (`import widen as w` ... `w(`) stays
    missed for the same reason it always was.

    Both miss things: a callback passed by reference, a class named in an `except` or an
    annotation, a call inside a template string or an f-string, a call through an alias of
    the function or through a default import. Missing an edge is the safe direction — a
    picture with fewer, surer arrows beats one a reader has to audit.

    The two branches are also the reader's two questions — "this code calls you" and "this
    code merely names you in an import" — so the branch is returned rather than a bool,
    and the picture can draw the difference.
    """
    for start in (_call_sites(code) if sites is None else sites).get(name, ()):
        before = start - 1
        while before >= 0 and code[before].isspace():
            before -= 1
        if before < 0 or code[before] != ".":
            if bare:
                return "call"
        elif _receiver(code, before) in receivers:
            return "call"
    return "import" if imported else None


def _not_whole(changed: list[str], unread: list[str], cut: str) -> dict:
    """The result when the picture is known not to be whole BEFORE the index is built, and
    under `cut` the bound that made it so — one of `CUTS`. Only this result has the key: a
    whole picture was cut by nothing.

    Nothing is indexed for it. A picture that is not whole is not drawn (`truncated` is
    what the renderer reads), so the index over the part that was read would be the most
    expensive thing this module does, done for nobody — and the hostile tree that fills
    every cap is exactly the one it would be done on. `asked` is empty because nothing was
    asked; `indexed` is zero because that is how many files were; and `more` is `None`, not
    zero, because the callers were not counted (`CLAUDE.md`: a missing measurement is
    `None`). `reached` is `None` for the same reason: nobody looked.
    """
    return {"changed": changed, "asked": [], "unread": unread, "callers": {},
            "indexed": 0, "reached": None, "more": None, "truncated": True, "cut": cut}


def edges(texts: dict[str, str], changed: list[str], *,
          seen: Optional[Iterable[str]] = None, gone: Iterable[str] = ()) -> dict:
    """The picture's data: `{"changed", "asked", "unread", "callers", "indexed", "reached",
    "more", "truncated"}`, from the text of the files read (`texts`, path -> text) and the changed
    paths, already normalised.

    `seen` is every path the walk passed, read or not: the tree an import is resolved in
    (`_Tree`). The file that decides what an import means is very often one the walk had
    no reason to read — a second `app/models.py`, an `__init__.py`. Left out, it is the
    files in `texts`, which is all a caller that has only texts can know of the tree. More
    paths than `MAX_SEEN_PATHS`, or one deeper than `MAX_DEPTH`, and the answer is the
    not-whole one: the walk would have been cut on that tree.

    `changed` is the changed files that are not tests. `asked` is those of them the index
    was built over and asked about; `unread` is the changed code files that are not in
    `texts`. THE TWO SEPARATE TWO NOTHINGS. A changed file over the size cap, a link, or a
    file that is not there used to give `callers == {}`, which is also what a file nobody
    calls gives. If any changed code file is unread, or the changed files define more than
    `MAX_NAMES` names, the picture is not whole and this returns `_not_whole`'s result
    without building an index.

    `callers` maps a changed file to rows `{"file", "line", "symbol", "kind"}`, one per
    (caller file, symbol), from at most `MAX_CALLERS` distinct caller files per changed
    file in the graph's order — every symbol of a caller that is kept — and all of them
    together draw at most `MAX_BOXES` distinct files.

    EXTERNAL callers only: a changed file calling another changed file is inside the pull
    request and the diff already shows it. What a reader cannot see from the diff is who
    ELSE reaches this code, which is the whole question "where does this land". Changed
    test files are dropped from `changed` and test files are never callers.

    `gone` is the paths the change names that are not at its head — a file deleted outright,
    the old name of a rename. Nothing is asked ABOUT them (they are not in `changed`: a
    file that is not there would be `unread`, and every pull request that deletes a file
    would lose its picture to it), and they are still INSIDE the change, so a tree that
    holds one — a checkout that is not at the head — cannot have it drawn as an outside
    caller.

    THE CAP IS ARITHMETIC, NOT A SLICE. Boxes are assigned in order — a changed file's own
    box, then its kept callers — and a box that would be the ninth is not drawn. A changed
    file whose own box would not fit is left out with its callers, and so is one that
    could not draw a single caller (a box with no arrow is a claim of isolation the data
    does not make). A caller already drawn for an earlier file costs no new box. `more` is
    the number of DISTINCT caller files that were found and are not drawn, by either
    limit, so a reader is told how much of the answer the picture is. `reached` is the number
    of changed files a caller was found for, drawn or not — `len(callers)` is only the ones
    that got a box — and `None` where the picture is not whole and nobody counted.
    """
    known = {*changed, *gone}
    changed = [c for c in changed if not is_test(c)]
    askable = _askable(changed)
    asked = [c for c in askable if c in texts]
    unread = [c for c in askable if c not in texts]

    # One parse per changed file. The names are what the graph is asked about; the same
    # list drives the loop below so the two cannot disagree about what a symbol is.
    names_by_file: dict[str, list[str]] = {}
    public: dict[str, frozenset[str]] = {}
    packages: dict[str, Optional[str]] = {}
    for file in asked:
        # An empty file was read and defines nothing: asked about, with nothing to ask.
        symbols = _collect_symbols(texts[file], _lang_for(file)) if texts[file] else []
        names_by_file[file] = [name for name, kind, _s, _e in symbols
                               if kind in ("function", "class", "method")]
        public[file] = _public_names(symbols)
        if _family(file) == "java":
            said = (_JAVA_PACKAGE.match(line) for line in code_lines(texts[file], "java"))
            packages[file] = next((found.group(1) for found in said if found), None)
    wanted = {n for names in names_by_file.values() for n in names}
    if unread or len(wanted) > MAX_NAMES:
        return _not_whole(changed, unread, "unread" if unread else "names")
    # THE TREE'S OWN TWO BOUNDS, asked here as well as where the walk keeps them: this
    # function is handed its paths, and a caller other than the walk can hand it anything.
    # (The files whose text it was given do not count against the first: that cap is on
    # what a walk SAW, and a changed file the walk never passes is one more than that.)
    paths = {*texts, *(seen or ())}
    if len(paths) > MAX_SEEN_PATHS + len(texts):
        return _not_whole(changed, unread, "paths")
    if any(path.count("/") > MAX_DEPTH for path in paths):
        return _not_whole(changed, unread, "depth")
    graph = build_graph(texts, names=wanted)
    tree = _Tree(paths, asked, public, packages)

    # A caller is read once — its code, its import statements and what they bind
    # (`_CallerText`) — the first time a hit lands in it, and asked again for every changed
    # file and every name after that.
    read: dict[str, _CallerText] = {}

    def caller_text(path: str) -> _CallerText:
        if path not in read:
            read[path] = _CallerText.of(path, texts[path])
        return read[path]

    found: dict[str, list[dict]] = {}
    for file, names in names_by_file.items():
        # ONE ROW PER (caller, symbol), NOT per line. A file that imports a name and then
        # calls it produces two hits, and the picture draws one arrow for them — so
        # counting lines would print "2 references" under a diagram showing one. The first
        # site is kept because it is the one a reader jumps to.
        first: dict[tuple[str, str], dict] = {}    # (caller, symbol) -> the row drawn for the pair
        rows: list[dict] = []
        for name in names:
            # DEFINED ONCE, OR NO EDGE. `graph.callers` drops a name only when it is
            # defined MORE times than its ambiguity threshold, which is right for feeding
            # a model prose it can weigh and wrong for drawing an arrow. An arrow is read
            # as a fact, so a picture needs the stricter rule. The definitions are counted
            # over the WHOLE index even though the references are not. WHAT IT IS FOR NOW
            # that an import resolves by path: `from pkg.target import widen` names the END
            # of a path, and two files of one tree can end that way. Which of them a caller
            # means the import does not say, and a name both define is drawn for neither.
            if len(graph._defs.get(name, ())) != 1:
                continue
            # THE INDEX'S HITS, NOT ITS CALLERS. `graph.callers` answers "who calls this" by
            # its own rules (`external_callers` kept the other files' of them, until it went
            # on 2026-11-25) — an import whose STEM matches, or a file in the same
            # directory; a common name only on a line that spells the stem; and never a
            # file whose stem is `index`, `models` or another of its weak segments. Those
            # are a second test of the one thing `_CallerText` decides, with different
            # answers: under it a package's `index.ts` or `__init__.py` could never have a
            # caller, whatever the import said. So every line that names the symbol is a
            # candidate, in the index's order (file, then line), and the binding test below
            # is the only one. Nothing is cut either: the retired tool asked the graph for
            # six hits and could not see past one file that named the symbol six times.
            for hit_file, line, _enclosing, _snippet in graph._hits.get(name, ()):
                if hit_file in known:
                    continue
                if is_test(hit_file):
                    continue
                # The hit's line number indexes the code directly: `code_lines` and the
                # index split a file's text with the same function.
                text = caller_text(hit_file)
                at = line - 1
                # A LINE OVER THE CAP IS NOT ATTRIBUTED, whatever it holds (`MAX_LINE_CHARS`).
                if len(text.raw[at]) > MAX_LINE_CHARS:
                    continue
                # AN ARROW RESTS ON WHAT THIS CALLER'S IMPORTS BIND FROM THIS FILE, and on
                # nothing else: a caller that binds nothing from it draws nothing, however
                # the line reads. (This is the one test of "does it import the changed
                # file". There were two — the index's stem match as a gate, then the
                # statements again for the name — and with the second in, removing the
                # first changed no test's answer.)
                bound = text.binds_from(file, tree)
                if not bound:       # an early way out, not a second rule: with nothing
                    continue        # bound, `_use_kind` answers None for every line
                statement = text.statements.get(at)
                # `use`, not `kind`: `kind` above is the SYMBOL's kind (function, class).
                use = _use_kind(text.code[at], name, bound,
                                statement is not None and bound.imports(statement[0], name),
                                bound.bare(name), text.call_sites(at))
                if use is None:
                    continue
                key = (hit_file, name)
                if key in first:
                    # A CALL OVERWRITES AN IMPORT, never the other way. The import line
                    # sorts before the call that uses it, so the first hit is the weaker
                    # fact about this pair and the reader is owed the stronger one.
                    if use == "call":
                        first[key]["kind"] = "call"
                    continue
                row = {"file": hit_file, "line": line, "symbol": name, "kind": use}
                first[key] = row
                rows.append(row)
        if rows:
            found[file] = rows

    boxes: set[str] = set()
    drawn_callers: set[str] = set()
    callers: dict[str, list[dict]] = {}
    found_callers = {r["file"] for rows in found.values() for r in rows}
    for file, rows in found.items():
        if len(boxes) >= MAX_BOXES:
            continue
        # THE PER-FILE CAP IS OVER CALLERS, in the order the graph first shows each. There
        # is a row per (caller, symbol), and the cap was once `rows[:MAX_CALLERS]`: a file
        # using six symbols of this one took all six places, and a second caller using a
        # seventh was counted as left out with five boxes free.
        in_order = list(dict.fromkeys(row["file"] for row in rows))[:MAX_CALLERS]
        own = file not in boxes
        room = MAX_BOXES - len(boxes) - (1 if own else 0)
        taken: set[str] = set()      # the boxes this file adds, added only if it is drawn
        kept_callers: set[str] = set()
        for caller in in_order:
            if caller in boxes:
                kept_callers.add(caller)
            elif room > 0:
                taken.add(caller)
                room -= 1
                kept_callers.add(caller)
        # A kept caller keeps every symbol it uses: the renderer shortens a long label to
        # two names and a count, and a symbol dropped here would not be in that count.
        kept = [row for row in rows if row["file"] in kept_callers]
        if kept:
            callers[file] = kept
            boxes.add(file)
            boxes |= taken
            drawn_callers |= kept_callers
    # HOW MANY CHANGED FILES ARE REACHED, which is not how many are DRAWN. `callers` holds the changed files
    # that got a box; `found` holds every one a caller was found for, before the caps on boxes. The sentence
    # under the picture counted the first and said "reach": on this repository's own pull request it read
    # "reach 2 of its 10 changed source files" where 7 are reached (2026-10-13). The number was always here.
    return {"changed": changed, "asked": asked, "unread": [], "callers": callers,
            "indexed": len(texts), "reached": len(found),
            "more": len(found_callers - drawn_callers), "truncated": False}


def _at_the_boundary(changed: list[str]) -> tuple[list[str], list[str]]:
    """The changed paths as this module will know them, and the ones it refuses to know.

    ONCE, HERE, so that the walk, the index and the result spell a file one way: POSIX
    separators, no `./`, no doubled slash, each path once. A path spelled `./src/a.py` was
    read under that name while the walk read the same file as `src/a.py`, the index held
    its definitions twice, and "defined once" then refused every name in it.

    An absolute path, or one with a `..` in it, is not a path inside the checkout. It is
    refused — nothing is read for it, not even to learn whether it exists — and it is
    returned so that the result can name it.
    """
    kept: list[str] = []
    refused: list[str] = []
    seen: set[str] = set()      # beside the lists: looking a path up in a list was quadratic
    for raw in changed:
        path = PurePosixPath(raw.replace("\\", "/"))
        if not path.parts or path.as_posix() in seen:
            continue
        seen.add(path.as_posix())
        (refused if path.is_absolute() or ".." in path.parts else kept).append(path.as_posix())
    return kept, refused


def touch(
    root: Path,
    changed: list[str],
    *,
    budget_s: float,
    gone: Iterable[str] = (),
    _now: Callable[[], float] = time.monotonic,
) -> dict:
    """Who reaches `changed` from outside it: `edges` over what `sources` reads, plus
    `seconds`, with `truncated` covering the walk as well.

    NEVER RAISES FOR A FILE OR A PATH: an unreadable file is skipped, an unreadable CHANGED
    file is named in `unread`, and a path that is absolute, climbs out with `..`, or cannot
    be given to the file system at all (a NUL, a lone surrogate) is named there too. What
    the index itself might raise on source nobody foresaw is not caught here; the command
    records it by class name (`harness.cli.touch_main`). A change that holds no non-test
    code file the index can read has nothing to ask, so `sources` does not walk the tree
    for it. `gone` is `edges`': the paths the change names that are not at its head, spelled
    as `changed` is (`_at_the_boundary`), and never read.

    WHAT `budget_s` BOUNDS, AND WHAT IT CANNOT. It bounds the walk, entry by entry, and the
    time the walk took is taken off it: when none is left the index is not started, and the
    result is `truncated` with `cut: "clock"`. THAT IS WHAT A RUN BY HAND SEES, AND NOT
    WHAT THE HOSTED SERVICE RECORDS: the service passes its own kill as `--budget`, so
    there a walk that reaches the end of its clock is killed at that same moment, before it
    can write, and the review's row says `late`. The two are kept equal on purpose — a
    shorter budget would put this command's own alarm ahead of the kill and turn `late`
    into a death by signal. What it cannot do is stop an index that has started —
    `build_graph` has no clock, and the caps on what it is handed (`MAX_FILES`,
    `MAX_TOTAL_BYTES`, `MAX_NAMES`) limit its work without timing it. The bound on that is
    the PROCESS: `diffox touch` arms an alarm a few seconds past its budget and is killed
    by it (`harness.cli.touch_main`), and the service runs that command under a timeout of
    its own. A caller of this function inside a long-lived process has neither.

    `seconds` is the whole call's wall time — walk and index — recorded so that a slow
    checkout is visible in the artifact rather than guessed at.
    """
    started = _now()
    asked_about, refused = _at_the_boundary(changed)
    seen: set[str] = set()
    why: list[str] = []
    read, cut = sources(root, asked_about, budget_s=budget_s, _now=_now, seen=seen, cut=why)
    if cut or refused or _now() - started >= budget_s:
        # THE FIRST BOUND THAT WAS MET: the walk's own when it was cut, then a path that was
        # refused before anything was read, then a walk that finished with no clock left for
        # the index.
        out = _not_whole([c for c in asked_about if not is_test(c)],
                         [c for c in _askable(asked_about) if c not in read] + refused,
                         why[0] if why else "refused" if refused else "clock")
    else:
        out = edges(read, asked_about, seen=seen, gone=_at_the_boundary(list(gone))[0])
    out["seconds"] = round(_now() - started, 3)
    return out
