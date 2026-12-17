"""The frame every panel screen is drawn in (premium panels S1, spec §4.1 and §8): what it no longer draws.

The approved design has no breadcrumb trail — the sidebar and the page's own title say where the reader is — and
the panels ask no other site for anything: the signed-in reader's GitHub avatar (`github.com/<login>.png`) was
the one request a panel page sent to a third party on every load, and it told GitHub who opened which console when.
No script comes from elsewhere either: Paddle's, on the checkout page, was the one, and it left with the checkout
(cleanup 8c of the own-key program).
"""
from __future__ import annotations

import inspect
import re

import pytest

from diffox.service import panel as panel_mod
from diffox.service import ui
from tests.service import shell_rows
from tests.service.screens import SCREENS
from tests.service import proto_fixtures  # noqa: E402

proto, _proto_cast = proto_fixtures.proto, proto_fixtures._proto_cast  # the cast's fixtures, kept out of conftest

pytestmark = pytest.mark.usefixtures("_database_gate")

PANEL = sorted(SCREENS)
EXTERNAL = re.compile(r'\ssrc="(?:https?:)?//[^"]+"')


def test_the_page_takes_no_crumb_and_no_avatar():
    assert not {"crumbs", "actions", "who_avatar"} & set(inspect.signature(ui.page).parameters)
    assert not hasattr(panel_mod, "avatar_url")


def test_no_screen_fetches_from_another_site(proto):
    """Every panel screen, read through one set of doors: building the doors again for each screen bought nothing."""
    pages = proto.pages()
    fetched, untitled = {}, []
    for name in PANEL:
        html = shell_rows.screen(pages, name)
        if EXTERNAL.findall(html):
            fetched[name] = EXTERNAL.findall(html)
        if "<h1" not in html:
            untitled.append(name)
    assert fetched == {}, fetched
    assert untitled == [], f"FLOOR: these pages drew no title of their own: {untitled}"


def test_the_fetch_detector_sees_a_planted_avatar():
    assert EXTERNAL.findall('<img class="avatar" src="https://github.com/x.png?size=64">') == [
        ' src="https://github.com/x.png?size=64"']
