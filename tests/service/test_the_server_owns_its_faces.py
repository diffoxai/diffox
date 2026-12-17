"""The panels' sheet carries the server's own copy of the faces and names its own avatar, held equal to the front door's.

`/ui.css` opened with the `@font-face` rules and the avatar it LIFTED from the front door's template at import, so the
server could not start without the site's page. It now reads `faces.css` and `ui.AVATAR`, which are the server's. While
the site (`diffox_site`) is installed beside the server, the two must stay one set of faces and one avatar: a face
changed on the front door and not on the panels is two fonts for one brand.
"""
from __future__ import annotations

import ast
import re
from importlib import resources
from pathlib import Path

import pytest

from diffox.service import ui

_FACE = re.compile(r"@font-face\s*\{[^}]*\}", re.S)


def _template() -> str:
    """The front door's template, read from the installed site the way the site reads it."""
    try:
        template = resources.files("diffox_site") / "open_home.html"
    except ModuleNotFoundError:
        pytest.skip("no site is installed beside the server")
    return template.read_text(encoding="utf-8")


def test_the_servers_faces_are_the_front_doors_faces_byte_for_byte():
    ours = (resources.files("diffox.service") / "faces.css").read_text(encoding="utf-8")
    theirs = _FACE.findall(_template())
    assert len(theirs) >= 5 and sum("url(data:font/woff2" in rule for rule in theirs) == 4, "the two faces and stand-ins"
    assert ours == "\n".join(theirs) + "\n"


def test_the_sheet_opens_with_those_faces():
    assert ui.STYLESHEET.startswith("\n".join(_FACE.findall(_template())) + "\n:root { --avatar: url(")
    assert set(ui.FACES) == {"geist-latin.woff2", "geist-latin-ext.woff2", "geist-mono-latin.woff2",
                             "geist-mono-latin-ext.woff2"}


def test_the_servers_avatar_is_the_one_the_front_door_draws():
    named = re.findall(r'--avatar:\s*url\("%%IMG:([a-z0-9-]+\.[a-z]+)%%"\);', _template())
    assert named == [ui.AVATAR]
    assert ui.AVATAR in ui.IMAGES and f'--avatar: url("{ui.image_path(ui.AVATAR)}")' in ui.STYLESHEET


def test_the_server_reads_no_site_template():
    """`ui.py` names no site file as a value (its docstring may tell the story). THE CONTROL: the same scan finds the
    name in a synthetic module that reads it."""
    def named(source: str) -> bool:
        tree = ast.parse(source)
        docs = {id(node.body[0].value) for node in ast.walk(tree)
                if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef)) and node.body
                and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)}
        return any(isinstance(node, ast.Constant) and isinstance(node.value, str) and "open_home.html" in node.value
                   and id(node) not in docs for node in ast.walk(tree))

    assert named('"""doc"""\nX = (SOURCE / "open_home.html").read_text()\n')
    assert not named('"""the faces used to come from open_home.html"""\n')
    assert not named(Path(ui.__file__).read_text(encoding="utf-8"))
