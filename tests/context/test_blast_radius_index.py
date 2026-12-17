"""`blast_radius` from an index answers exactly what the line scan answered (`blast_radius_oracle`).

Each case pins the answer as well as the agreement: two functions that agree on a wrong answer would pass a
parity check alone. The cases are the plan's Review Focus, one each."""
from __future__ import annotations

import random

import pytest

from diffox.context.symbols import blast_radius
from diffox.models import ChangedSymbol, ReviewInput
from tests.context.blast_radius_oracle import blast_radius_by_scan


def _sym(file: str, name: str, start: int, end: int) -> ChangedSymbol:
    return ChangedSymbol(file=file, name=name, kind="function", start_line=start, end_line=end)


CASES = {
    "a whole word and not a part of one": (
        {"app/pay.py": "def charge(amount):\n    return amount\n",
         "app/use.py": "def a():\n    return charge(1)\n\ndef b():\n    return recharge(1) + charge_all()\n\nx = self.charge\n"},
        [_sym("app/pay.py", "charge", 1, 2)],
        [["app/use.py:<module>", "app/use.py:a"]]),
    # `ve` is ASCII and sits inside `naïve`: `\bve\b` sees no boundary there, an ASCII-only word splitter sees two
    # words, `na` and `ve`. `naïve` alone could not tell them apart: a name the splitter refuses keeps the scan.
    "a unicode identifier is one word": (
        {"m.py": "def naïve():\n    pass\n", "n.py": "def f():\n    naïve()\n\ndef g():\n    naïvety()\n"},
        [_sym("m.py", "naïve", 1, 2), _sym("m.py", "ve", 1, 2)],
        [["n.py:f"], []]),
    # The two uses sit in two functions, so a pattern that matched both would name two callers: with both at
    # module level the answer is one caller either way, and the case could not tell `\bfoo\b` from `\b\$foo\b`.
    "a dollar name keeps the scan's word boundaries": (
        {"a.js": "function $foo() {}\n",
         "b.js": "function one() { return $foo(); }\nfunction two() { return a$foo; }\n"},
        [_sym("a.js", "$foo", 1, 1)],
        [["b.js:two"]]),
    # A name that STARTS with a word character and is not one run: `match` and `isidentifier()` both let it into
    # the index, where `Admin::GroupsController` is never a single `\w+` run, so it would lose its caller.
    "a name that starts with a word and is not one keeps the scan": (
        {"app/controllers/admin/groups_controller.rb":
             "class Admin::GroupsController < Admin::AdminController\n  def index\n  end\nend\n",
         "config/routes.rb": "def draw_admin\n  Admin::GroupsController.new\nend\n"},
        [_sym("app/controllers/admin/groups_controller.rb", "Admin::GroupsController", 1, 4)],
        [["config/routes.rb:draw_admin"]]),
    # A valid identifier with a combining mark: U+093E is category Mc, not `\w`, so `नाम` is not one run either.
    "an identifier with a combining mark is not one word": (
        {"m.py": "def नाम():\n    pass\n", "n.py": "def f():\n    नाम()\n"},
        [_sym("m.py", "नाम", 1, 2)],
        [["n.py:f"]]),
    "a marker's words are no caller and a call beside a marker is": (
        {"a.py": "def payload():\n    pass\n",
         "b.py": ("def real():\n    payload()\n\n"
                  "def fake():\n    s = '[payload elided: 512 chars, sha1 0123abcd]'\n\n"
                  "def both():\n    t = '[payload elided: 9 chars, sha1 89abcdef]'; payload()\n")},
        [_sym("a.py", "payload", 1, 2)],
        [["b.py:both", "b.py:real"]]),
    "strings and comments are lines like any other": (
        {"a.py": "def ping():\n    pass\n", "b.py": "def h():\n    # ping the server\n    return 'ping'\n"},
        [_sym("a.py", "ping", 1, 2)],
        [["b.py:h"]]),
    "the own body is skipped and a sibling is not": (
        {"a.py": "def f():\n    return f()\n\ndef g():\n    return f()\n", "notes.txt": "call f here\n"},
        [_sym("a.py", "f", 1, 2)],
        [["a.py:g", "notes.txt:<module>"]]),
    "no changed symbol, no scan": (
        {"a.py": "x = 1\n"}, [], []),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_index_answers_what_the_scan_answered(case):
    files, symbols, callers = CASES[case]
    ri = ReviewInput(diff="", file_context=files)
    old = blast_radius_by_scan(ri, symbols)
    assert [b.callers for b in old] == callers, "the pinned answer is today's answer"
    assert blast_radius(ri, symbols) == old


#: Words and shapes the five cases are made of, mixed at random: whole and partial names, a dollar name, a Unicode
#: name, a marker, a string, a comment, a definition, an attribute.
_PIECES = ["charge", "charge(", "recharge(", "charge_all", "self.charge", "'charge'", "# charge", "$foo", "a$foo",
           "naïve()", "naïvety", "[payload elided: 12 chars, sha1 0123abcd]", "payload()", "x = 1", "return",
           "def charge():", "def payload():", "def naïve():", "Admin::GroupsController.new", "invalid_host?(h)",
           "नाम()", "नामों"]
_NAMES = ["charge", "payload", "naïve", "$foo", "x", "return", "Admin::GroupsController", "invalid_host?", "नाम"]


@pytest.mark.parametrize("seed", range(30))
def test_on_random_files_the_index_and_the_scan_agree(seed):
    rng = random.Random(seed)
    files = {}
    for n in range(rng.randint(1, 4)):
        lines = [" ".join(rng.choice(_PIECES) for _ in range(rng.randint(1, 4))) for _ in range(rng.randint(1, 12))]
        files[f"f{n}.py"] = "\n".join(lines) + "\n"
    symbols = []
    for _ in range(rng.randint(1, 4)):
        file = rng.choice(sorted(files))
        start = rng.randint(1, files[file].count("\n"))
        symbols.append(_sym(file, rng.choice(_NAMES), start, rng.randint(start, files[file].count("\n"))))
    ri = ReviewInput(diff="", file_context=files)
    assert blast_radius(ri, symbols) == blast_radius_by_scan(ri, symbols)
