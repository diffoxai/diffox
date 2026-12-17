"""THE STANDARD JAVASCRIPT GLOBALS ARE WHAT THE RUNTIMES HOLD, AND THE LIST SAYS HOW IT WAS READ.

`fix/names.py` lets a suggestion use a name its file never defines when that name is a standard global, so every
name on `js_globals.txt` is one the check stops asking about. `fix/js_globals_build.py` writes the list from the
runtimes themselves; these tests hold what it keeps and what the shipped file looks like. Reading the runtimes needs
Node and Chrome, so the build is not run here.
"""
from __future__ import annotations

import pathlib
import re

from diffox.fix import js_globals_build, names

LIST = pathlib.Path(names.__file__).with_name("js_globals.txt")
IDENTIFIER = re.compile(r"[A-Za-z_$][\w$]*")


def _listed() -> list[str]:
    return [line for line in LIST.read_text(encoding="utf-8").splitlines() if line and not line.startswith("#")]


def test_the_build_keeps_identifiers_once_in_code_point_order_and_leaves_constructor_out():
    readings = [["window", "constructor", "Symbol(foo)", "2d"], ["$", "_x", "window", "Window"], ["constructor"]]
    assert js_globals_build.names(readings) == ["$", "Window", "_x", "window"]


def test_the_shipped_list_is_the_builds_shape_and_names_its_build():
    listed = _listed()
    assert listed == sorted(set(listed)), "the list is unique and in code-point order, as the build writes it"
    assert all(IDENTIFIER.fullmatch(name) for name in listed)
    header = "\n".join(line for line in LIST.read_text(encoding="utf-8").splitlines() if line.startswith("#"))
    assert f"python -m {js_globals_build.__name__}" in header


def test_every_runtime_the_build_reads_shows_in_the_list():
    listed = set(_listed())
    # The language, Node, CommonJS's wrapper, a window, a dedicated worker, a service worker: one name only each has.
    for name in ("Promise", "process", "__dirname", "document", "importScripts", "clients"):
        assert name in listed, name
    assert len(listed) > 1000, "a list this short is a reading that failed, not a runtime"


def test_nothing_from_object_prototype_and_no_worklet_scope():
    listed = set(_listed())
    # `Object.prototype`'s names are on every object, and a bare `toString` in a suggestion is a slip, not a global.
    for name in ("constructor", "toString", "hasOwnProperty", "valueOf"):
        assert name not in listed, name
    # An AudioWorklet's scope is not read: its globals are words a file uses as locals, so listing them would pass a
    # suggestion that uses `currentTime` its file never defines.
    for name in ("currentTime", "sampleRate", "currentFrame"):
        assert name not in listed, name
