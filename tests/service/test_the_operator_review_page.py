"""İnceleme as the operator reads it (`admin_reviews.review_page`, `operasyon-inceleme`): how a review ran, and no finding.

That the page shows none is `test_the_panel_shows_no_customers_findings.py`'s; what is held here is that an agent which did not
run is named with its vendor's reason, escaped, on a tooltip.

Every page the cast draws untouched is read through `proto.seen`; a page after a write through `proto.pages()`. The reviews
this file plants are its own (`t14-…`, on acme's pull request 9190 as Task 9's planter files them), rolled back with
each test.
"""
from __future__ import annotations

import re

import pytest

from tests.service.proto_seed import ACME
from tests.service.shell_rows import page, said
from tests.service.operator_fixtures import _an_agent_label, _lens_review, _plant_review
from tests.service import proto_fixtures  # noqa: E402

proto, _proto_cast = proto_fixtures.proto, proto_fixtures._proto_cast  # the cast's fixtures, kept out of conftest

pytestmark = pytest.mark.usefixtures("_database_gate")

PV1 = f"/admin/i/{ACME}/r/pv-1"


def _section(raw: str, ident: str) -> str:
    """The section a heading `ident` labels, up to its own end; `""` when the page draws none."""
    marker = f'aria-labelledby="{ident}"'
    return raw.split(marker, 1)[1].split("</section>", 1)[0] if marker in raw else ""


# --- what did not run ------------------------------------------------------------------------------------------------

def test_an_agent_that_did_not_run_is_named_with_its_vendor_reason(proto):
    assert "Çalışmayan ajanlar" not in said(proto.seen("admin", PV1))                     # control: pv-1 lost nothing
    label, name = _an_agent_label()
    _plant_review(proto, "t14-lens", _lens_review([[label, '529 {"error": "<overloaded>"}']]))
    raw = page(proto.pages(), "admin", f"/admin/i/{ACME}/r/t14-lens")
    dead = _section(raw, "opi-h-dead")
    assert '<h2 id="opi-h-dead">Çalışmayan ajanlar</h2>' in raw and name in said(dead)
    assert "&lt;overloaded&gt;" in dead and "<overloaded>" not in raw
    assert label not in re.sub(r'data-tip="[^"]*"', "", dead), "the lens's label is never the row's text"
