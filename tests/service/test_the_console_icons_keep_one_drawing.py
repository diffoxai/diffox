"""EVERY CONSOLE ICON IS DRAWN THE SAME WAY, so one added later is drawn, not pasted.

`sprite.SYMBOLS` is the console's whole icon set, drawn for this project on one grid: points inside 3–21 of the
24-unit box (a circle's edge may reach 2.5–21.5), on 0.5 steps, at most four elements, every path in absolute
commands, and geometry only, since `ui.css` strokes every symbol. An icon copied from a published set breaks at least
one of these on sight: those sets write their paths in relative commands and off this grid.
"""
from __future__ import annotations

import re

import pytest

from diffox.service import sprite

ELEMENT = re.compile(r"<(\w+)((?:\s+[\w-]+=\"[^\"]*\")*)\s*/>")
ATTRIBUTE = re.compile(r"([\w-]+)=\"([^\"]*)\"")
NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
ALLOWED = {"path": {"d"}, "circle": {"cx", "cy", "r"}, "rect": {"x", "y", "width", "height", "rx"},
           "line": {"x1", "y1", "x2", "y2"}, "polyline": {"points"}}


def problems(markup: str) -> list[str]:
    """What keeps `markup` (one symbol's inside) from being drawn the house way; empty when it is."""
    found = []
    elements = ELEMENT.findall(markup)
    if ELEMENT.sub("", markup).strip():
        found.append("markup that is not a self-closing element")
    if not elements or len(elements) > 4:
        found.append(f"{len(elements)} elements")
    for tag, attributes in elements:
        pairs = dict(ATTRIBUTE.findall(attributes))
        if tag not in ALLOWED or not set(pairs) <= ALLOWED[tag]:
            found.append(f"<{tag}> with {sorted(pairs)}")
            continue
        if tag == "path" and re.search(r"[a-z]", pairs["d"]):
            found.append("a path in relative commands")
            continue
        for name, value in pairs.items():
            sizes, points = _split(tag, name, value)
            found += [f"{name}: {n} off the 0.5 grid" for n in sizes + points if n * 2 != int(n * 2)]
            found += [f"{name}: {n} outside 3–21" for n in points if not 3 <= n <= 21]
        found += [f"<{tag}> reaching {n}" for n in _edges(tag, pairs) if not _REACH[tag][0] <= n <= _REACH[tag][1]]
    return found


#: How far an element's outline may reach, beyond its points: a circle's edge a half unit past the live area.
_REACH = {"circle": (2.5, 21.5), "rect": (3, 21), "path": (3, 21), "line": (3, 21), "polyline": (3, 21)}


def _edges(tag: str, pairs: "dict[str, str]") -> "list[float]":
    """Where a circle's or a rectangle's outline reaches; a path, a line or a polyline reaches only its points."""
    n = {k: float(v) for k, v in pairs.items() if k != "d" and k != "points"}
    if tag == "circle":
        return [n["cx"] - n["r"], n["cx"] + n["r"], n["cy"] - n["r"], n["cy"] + n["r"]]
    if tag == "rect":
        return [n["x"] + n["width"], n["y"] + n["height"]]
    return []


def _split(tag: str, name: str, value: str) -> "tuple[list[float], list[float]]":
    """`value`'s numbers as (sizes, points): a point is bounded by the box, a size (a radius, a width) only by the grid.
    In a path an arc's radii are sizes and its rotation and two flags are neither; every other number is a point."""
    if tag != "path":
        numbers = [float(n) for n in NUMBER.findall(value)]
        return (numbers, []) if name in ("width", "height", "r", "rx") else ([], numbers)
    sizes, points = [], []
    for command, args in re.findall(r"([A-Z])([^A-Z]*)", value):
        numbers = [float(n) for n in NUMBER.findall(args)]
        if command == "A":
            for k in range(0, len(numbers), 7):
                sizes += numbers[k:k + 2]
                points += numbers[k + 5:k + 7]
        else:
            points += numbers
    return sizes, points


def test_every_icon_is_drawn_the_house_way():
    assert len(sprite.SYMBOLS) >= 40, "positive control: the set is the console's, not an empty table"
    assert {name: problems(markup) for name, markup in sprite.SYMBOLS.items() if problems(markup)} == {}


@pytest.mark.parametrize(("markup", "why"), [
    ('<path d="m9 18 6-6-6-6"/>', "relative commands"),
    ('<path d="M9 18L15.25 12L9 6"/>', "off the grid"),
    ('<path d="M1 12H23"/>', "outside the box"),
    ('<path d="M2.5 12H21.5"/>', "a line past the live area"),
    ('<circle cx="12" cy="12" r="10"/>', "a circle past the half unit"),
    ('<rect x="4" y="4" width="18" height="16"/>', "a rectangle past the live area"),
    ('<path d="M5 5H19" fill="none"/>', "a fill of its own"),
    ('<path d="M5 5H19" transform="rotate(45)"/>', "a transform"),
    ('<g><path d="M5 5H19"/></g>', "a group"),
    ('<circle cx="12" cy="12" r="9"/><path d="M5 5H19"/><path d="M5 9H19"/><path d="M5 13H19"/><path d="M5 17H19"/>',
     "five elements"),
    ('<ellipse cx="12" cy="12" rx="9" ry="4"/>', "an element outside the set"),
])
def test_a_pasted_icon_is_told_apart(markup, why):
    assert problems(markup), why


def test_a_drawn_icon_passes():
    assert problems('<circle cx="12" cy="12" r="9"/><path d="M9.5 9.5A2.5 2.5 0 0 1 14.5 9.5L12 13"/>') == []
    assert problems('<circle cx="12" cy="12" r="9.5"/><rect x="3" y="5" width="18" height="16"/>') == []
