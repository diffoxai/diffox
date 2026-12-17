"""`build_graph` from a word index builds exactly the graph the line scan built (`graph_oracle`).

Each case pins the answer as well as the agreement — two functions that agree on a wrong answer would pass a
parity check alone — and each names the one way of building the index that it catches. The whole graph is
compared, `_hits` key for key and list for list, asked about every name (the packer's GRAPH CALLERS) and
about the case's own names (the touch picture)."""
from __future__ import annotations

import random

import pytest

from diffox.context.graph import build_graph
from tests.context.graph_oracle import build_graph_by_scan


def _whole(g):
    """Everything the graph holds, and the order of its keys, which `==` on a dict does not see."""
    return (g.symbols, g._defs, g._bodies, g._hits, list(g._hits), g._import_frags)


def _sites(g, name):
    return [(file, line, enclosing) for file, line, enclosing, _snippet in g._hits[name]]


CHARGE = "def charge(amount):\n    return amount\n"

CASES = {
    "a name that is a prefix or a suffix of a word is no hit": (
        {"a.py": CHARGE,
         "b.py": "def f():\n    return recharge(1)\n\ndef g():\n    charged = 1\n\ndef h():\n    return charge(1)\n"},
        {"charge": [("a.py", 1, "charge"), ("b.py", 8, "h")]}),
    # `_` is a word character, so `charge_all` is one word: a splitter that cuts at `_` would find `charge` in it.
    "names joined by an underscore are one word": (
        {"a.py": CHARGE,
         "b.py": "def f():\n    return charge_all() + all_charge()\n\ndef g():\n    return charge()\n"},
        {"charge": [("a.py", 1, "charge"), ("b.py", 5, "g")]}),
    "a name beside a digit is part of that word": (
        {"a.py": CHARGE,
         "b.py": "def f():\n    return charge2() + v2charge\n\ndef g():\n    return charge()\n"},
        {"charge": [("a.py", 1, "charge"), ("b.py", 5, "g")]}),
    "a name twice on one line is one hit": (
        {"a.py": CHARGE, "b.py": "def f():\n    return charge(charge(1))\n"},
        {"charge": [("a.py", 1, "charge"), ("b.py", 2, "f")]}),
    # `ve` is ASCII and sits inside `naïve`: `\bve\b` sees no boundary there, an ASCII-only splitter sees two words,
    # `na` and `ve`. `naïve` alone could not tell them apart: a name the ASCII guard refuses keeps the scan.
    "a unicode identifier is one word and an ascii name inside it is not": (
        {"m.py": "def naïve():\n    pass\n\ndef ve():\n    pass\n",
         "n.py": "def f():\n    naïve()\n\ndef g():\n    naïvety()\n"},
        {"naïve": [("m.py", 1, "naïve"), ("n.py", 2, "f")], "ve": [("m.py", 4, "ve")]}),
    # The same word spelled DECOMPOSED: `ï` as `i` + U+0308, a mark that is not `\w`, so `\b` sees a boundary
    # before `ve` and so must the index. A splitter that takes marks into words would hide this hit.
    "a decomposed accent ends a word where the scan says it does": (
        {"m.py": "def ve():\n    pass\n", "n.py": "def f():\n    nai\u0308ve()\n"},
        {"ve": [("m.py", 1, "ve"), ("n.py", 2, "f")]}),
    # A valid identifier with a combining mark: U+093E is category Mc, not `\w`, so `नाम` is not one run, and an
    # `isidentifier()` guard would let it into an index that never sees it.
    "an identifier with a combining mark is not one word": (
        {"m.py": "def नाम():\n    pass\n", "n.py": "def f():\n    नाम()\n"},
        {"नाम": [("m.py", 1, "नाम"), ("n.py", 2, "f")]}),
    # `\b\$foo\b` needs a word character BEFORE the `$`, so the scan finds `a$foo` and not ` $foo` — nor the
    # definition, which follows a space. The two uses sit in two functions so that the answer names which one.
    "a dollar name keeps the scan's word boundaries": (
        {"a.js": "function $foo() {}\n",
         "b.js": "function one() { return $foo(); }\nfunction two() { return a$foo; }\n"},
        {"$foo": [("b.js", 2, "two")]}),
    # Names that START with a word character and are not one run: a `match` guard lets both into the index, where
    # neither is ever a single `\w+` run. `valid?` is found only where a word character follows the `?`, which is
    # what the scan answers, and the index keeps it.
    "a ruby name that starts with a word and is not one keeps the scan": (
        {"a.rb": "class Admin::GroupsController < X\n  def valid?\n    true\n  end\nend\n",
         "b.rb": "def draw\n  Admin::GroupsController.new\nend\n\ndef one(u)\n  u.valid?\nend\n\n"
                 "def two(u)\n  u.valid?x\nend\n"},
        {"Admin::GroupsController": [("a.rb", 1, "Admin::GroupsController"), ("b.rb", 2, "draw")],
         "valid?": [("b.rb", 10, "two")]}),
    # The reference pass reads raw lines: a word in a comment or a string is a hit, and `callers()` filters later.
    "strings and comments are lines like any other": (
        {"a.py": "def ping():\n    pass\n", "b.py": "def h():\n    # ping the server\n    return 'ping'\n"},
        {"ping": [("a.py", 1, "ping"), ("b.py", 2, "h"), ("b.py", 3, "h")]}),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_index_answers_what_the_scan_answered(case):
    sources, pinned = CASES[case]
    old = build_graph_by_scan(sources)
    assert {name: _sites(old, name) for name in pinned} == pinned, "the pinned answer is today's answer"
    assert _whole(build_graph(sources)) == _whole(old)
    asked = set(pinned)
    restricted = build_graph_by_scan(sources, names=asked)
    assert {name: _sites(restricted, name) for name in pinned} == pinned
    assert _whole(build_graph(sources, names=asked)) == _whole(restricted)


def test_a_name_not_asked_about_has_no_hits_and_an_empty_question_has_none():
    sources = {"a.py": CHARGE + "\ndef ping():\n    return charge(1)\n", "b.py": "x = ping() + charge(2)\n"}
    full = build_graph_by_scan(sources)
    assert _sites(full, "ping") and _sites(full, "charge"), "control: both names are referenced"
    for asked in ({"ping"}, set(), {"ping", "nowhere"}):
        old = build_graph_by_scan(sources, names=asked)
        assert _whole(build_graph(sources, names=asked)) == _whole(old)
    assert build_graph(sources, names={"ping"})._hits["charge"] == []
    assert all(rows == [] for rows in build_graph(sources, names=set())._hits.values())


#: What the random files are made of: definitions in three languages and lines built from the shapes the cases
#: name — whole and partial words, `_` and digits, a dollar name, Ruby's names, Unicode in all three forms.
_DEFINITIONS = {
    ".py": ["def charge():\n    pass\n", "def naïve():\n    pass\n", "def ve():\n    pass\n",
            "def नाम():\n    pass\n", "class Charge_all:\n    pass\n", "def x():\n    pass\n",
            "def charge2():\n    pass\n"],
    ".js": ["function $foo() {}\n", "function charge() {}\n", "function a$b() {}\n", "class $Bar { $m() {} }\n"],
    ".rb": ["class Admin::GroupsController\nend\n", "def valid?\nend\n", "def save!\nend\n",
            "def name=(v)\nend\n", "def <=>(o)\nend\n", "def charge\nend\n"],
}
_PIECES = ["charge", "charge(", "recharge(", "charge_all", "Charge_all", "charge2", "2charge", "self.charge",
           "'charge'", "# charge", "$foo", "a$foo", "$foo(", "a$b", "$Bar.$m()", "naïve()", "nai\u0308ve()",
           "naïvety", "ve", "नाम()", "नामों", "Admin::GroupsController.new", "u.valid?", "u.valid?x", "save!(",
           "a<=>b", "<=>", "name=(1)", "x", "x.y", "return", "charge(charge(x))"]


SEEDS = range(20)


def _random_sources(rng: random.Random) -> dict[str, str]:
    sources = {}
    for n in range(rng.randint(1, 4)):
        ext = rng.choice(sorted(_DEFINITIONS))
        defined = rng.sample(_DEFINITIONS[ext], rng.randint(1, 3))
        lines = [" ".join(rng.choice(_PIECES) for _ in range(rng.randint(1, 4))) for _ in range(rng.randint(1, 12))]
        sources[f"f{n}{ext}"] = "".join(defined) + "\n".join(lines) + "\n"
    return sources


@pytest.mark.parametrize("seed", SEEDS)
def test_on_random_files_the_index_and_the_scan_agree(seed):
    rng = random.Random(seed)
    sources = _random_sources(rng)
    old = build_graph_by_scan(sources)
    assert _whole(build_graph(sources)) == _whole(old)
    known = sorted(old._defs)
    asked = set(rng.sample(known, rng.randint(0, len(known)))) | {"nowhere"}
    assert _whole(build_graph(sources, names=asked)) == _whole(build_graph_by_scan(sources, names=asked))


def test_the_random_files_reach_every_kind_of_name():
    """The sweep's positive control. A grammar that does not load gives its files no definition, and the sweep
    would then agree, seed after seed, about nothing in that language — so every kind of name the cases pin must
    be referenced somewhere in it."""
    referenced = set()
    for seed in SEEDS:
        old = build_graph_by_scan(_random_sources(random.Random(seed)))
        referenced |= {name for name, rows in old._hits.items() if rows}
    for name in ("charge", "naïve", "ve", "नाम", "$foo", "a$b", "Admin::GroupsController", "valid?", "<=>"):
        assert name in referenced, name
