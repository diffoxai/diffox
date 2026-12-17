"""`graph._GO_IMPORT_BLOCK` reads what it always read, and no longer reads it once per line.

WHY THIS FILE EXISTS. The pattern was `^[ \\t]*import[ \\t]*\\((.*?)\\)` under `re.S`: at every
line that opens a block it walked to the next `)`, and on a file where no `)` ever comes it
walked to the END OF THE FILE, once per opening line. A file of nothing but `import (` lines
is therefore quadratic — measured on 2026-10-12, 10.7 seconds for one 200 KB file — and the
index runs this pattern over every file of every language it is given, a customer's
repository among them (`context/touch.py` reads one inside the hosted service).

The replacement is the one edit this round was allowed to make to a module the measured
review engine uses, so the two halves below are the two things that have to be true of it:
on a block that closes it captures exactly what the old pattern captured, and on one that
never closes it stops after one pass.
"""
from __future__ import annotations

import re
import time

import pytest

from diffox.context import graph

#: The pattern as it stood before 2026-10-12, kept here as the thing the new one is compared
#: with. It is a copy on purpose: a test that imported "the old pattern" from the module
#: would compare the module with itself.
_RETIRED = re.compile(r"^[ \t]*import[ \t]*\((.*?)\)", re.M | re.S)

_GO_SOURCES = {
    "single line, not a block": 'package main\n\nimport "fmt"\n\nfunc main() { fmt.Println() }\n',
    "grouped": 'package main\n\nimport (\n\t"fmt"\n\t"os"\n\t"github.com/x/y"\n)\n\nfunc main() {}\n',
    "aliased": 'package a\n\nimport (\n\tlog "github.com/sirupsen/logrus"\n\tyy "github.com/x/y/v2"\n)\n',
    "dot and blank": 'package a\n\nimport (\n\t. "math"\n\t_ "embed"\n\t_ "github.com/lib/pq"\n)\n',
    "comments inside": ('package a\n\nimport (\n\t// the standard library first\n\t"fmt"\n'
                        '\t"os" // for Exit\n\n\t/* third party */\n\t"github.com/x/y"\n)\n'),
    "a parenthesis in a comment inside": ('package a\n\nimport (\n\t"fmt" // see Println()\n'
                                          '\t"os"\n)\n'),
    "several blocks": ('package a\n\nimport (\n\t"fmt"\n)\n\nimport (\n\t"os"\n\t"io"\n)\n\n'
                       'var x = 1\n\nimport (\n\t"net/http"\n)\n'),
    "one line block": 'package a\n\nimport ("fmt"; "os")\n',
    "empty block": "package a\n\nimport ()\n\nfunc f() {}\n",
    "indented and spaced": 'package a\n\n  import  (\n\t"fmt"\n  )\n',
    "no space before the parenthesis": 'package a\n\nimport(\n\t"fmt"\n)\n',
    "code after the block": ('package a\n\nimport (\n\t"fmt"\n)\n\nfunc f() (int, error) {\n'
                             '\treturn fmt.Println("import (not a block)")\n}\n'),
    "no import at all": "package a\n\nfunc f() (int, error) { return 0, nil }\n",
}

#: The same pattern runs over every language's files, so these are valid input too: a
#: dynamic import at the head of a JavaScript line is the one other shape that matches.
_OTHER_SOURCES = {
    "js dynamic import": "import('./svc/pay').then((m) => m.run())\nconst x = f(1)\n",
    "python": "import os\nfrom a.b import (\n    c,\n    d,\n)\n\nprint(os.getcwd())\n",
}


def _captures(pattern: re.Pattern, text: str) -> list[tuple[tuple[int, int], str]]:
    return [(m.span(), m.group(1)) for m in pattern.finditer(text)]


@pytest.mark.parametrize("name", sorted({**_GO_SOURCES, **_OTHER_SOURCES}))
def test_a_block_that_closes_is_captured_exactly_as_before(name):
    """Same spans and same group, block by block. The spans are compared as well as the
    text because `finditer` resumes where the last match ended: a pattern that captured the
    same first block and ended somewhere else would find a different second one."""
    text = {**_GO_SOURCES, **_OTHER_SOURCES}[name]
    assert _captures(graph._GO_IMPORT_BLOCK, text) == _captures(_RETIRED, text)


def test_the_comparison_above_is_over_blocks_that_exist():
    """The floor under the parametrised test: an equality of two empty lists proves nothing,
    so most of the sources must really hold a block, and one of them several."""
    counts = {name: len(_captures(_RETIRED, text)) for name, text in _GO_SOURCES.items()}
    assert sum(1 for n in counts.values() if n) >= 10
    assert counts["several blocks"] == 3
    assert counts["single line, not a block"] == 0 == counts["no import at all"]


@pytest.mark.parametrize("text", [
    'package a\n\nimport (\n\t"fmt"\n\t"os"\n',                      # the file ends inside the block
    'package a\n\nimport (\n\t"fmt"\n)\n\nimport (\n\t"os"\n',       # a closed one, then an open one
    "import (\n" * 50,
])
def test_a_block_that_never_closes_yields_what_it_always_yielded(text):
    """Invalid input, where the two patterns are allowed to differ and the FRAGMENTS do not.
    The old pattern found no match in a block with no `)`; the new one consumes the tail so
    that it is not walked again, and captures the empty string there — so nothing quoted
    inside an unclosed block becomes an import fragment, as nothing did before."""
    old = [spec for m in _RETIRED.finditer(text) for spec in graph._QUOTED.findall(m.group(1))]
    new = [spec for m in graph._GO_IMPORT_BLOCK.finditer(text)
           for spec in graph._QUOTED.findall(m.group(1))]
    assert new == old
    assert "os" not in graph._import_fragments(text), "the open block's path must stay unseen"


def test_a_file_of_unclosed_import_lines_is_read_in_one_pass():
    """200 KB of `import (` with no `)` anywhere: 10.7 seconds under the old pattern.

    A CLOCK IS ACCEPTABLE HERE, which it is almost nowhere else in this suite, because the
    thing being asserted is a complexity class and the two classes are three orders of
    magnitude apart on this input: the linear pattern takes about a millisecond and the
    quadratic one about ten seconds, so a bound of two seconds is two thousand times the
    one and a fifth of the other. No machine this suite runs on is slow enough to put the
    passing case over it or fast enough to put the failing case under it. The obvious
    replacement, `\\(([^)]*)\\)`, was measured too and is NOT linear (7.5 s here): it still
    walks to the end of the file from every opening line.
    """
    hostile = "import (\n" * (200_000 // len("import (\n"))
    assert len(hostile) >= 199_000
    started = time.perf_counter()
    frags = graph._import_fragments(hostile)
    took = time.perf_counter() - started
    assert frags == frozenset()
    assert took < 2.0, f"{took:.2f}s: the pattern walked the file once per opening line"
