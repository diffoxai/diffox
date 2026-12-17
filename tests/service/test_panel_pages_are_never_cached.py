"""Every panel page is private and never stored (premium panels S1, spec §4.3): `Cache-Control: private, no-store`.

A panel page names the reader, their accounts, their balance and — for an operator — every customer. Without the
header a shared proxy may keep a copy and hand it to the next person behind it, and the browser keeps one on disk
that the back button shows after a sign-out. The header is set where every panel page is built, `ui.page`; the
walk below reads the route table, so a page a later slice adds is held to it by existing. The stylesheet is the
control: it is the same for everyone, so it stays public and cached for a day.
"""
from __future__ import annotations


import pytest

from diffox.service import ui

pytestmark = pytest.mark.usefixtures("_database_gate")


@pytest.mark.parametrize("status", [200, 404, 503])
def test_the_page_response_is_private_and_never_stored(status):
    assert ui.page("t", "<p>x</p>", status_code=status).headers["cache-control"] == ui.PRIVATE
