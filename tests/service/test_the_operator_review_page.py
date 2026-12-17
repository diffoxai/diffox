"""İnceleme as the operator reads it (premium panels S4, Task 14; spec §6.2, map-customer-a D8; D1, D26): the console's page
(`console_reviews.detail`) under the operator's route, `operasyon-inceleme`.

WHAT IS HELD HERE IS WHO READS WHAT, AND THAT WHAT A VENDOR OR A WRITER SAID IS ESCAPED. The operator reads the held findings
WITH THEIR TEXT and has no way to post them; the customer's page of the same review has no held section, no held text and no
reason anything was held. The details' tally keeps ONE ROW A REASON in the operator's words (`panel._why`). A refused fix's
reason and an agent's vendor reason ride on tooltips, escaped.

Every page the cast draws untouched is read through `proto.seen`; a page after a write through `proto.pages()`. The reviews
this file plants are its own (`t14-…`, on acme's pull request 9190 as Task 9's planter files them), rolled back with
each test.
"""
from __future__ import annotations

import re

import pytest

from diffox.service import fmt, language, records
from tests.service.proto_seed import ACME
from tests.service.shell_rows import page, said
from tests.service.test_the_review_page import _finding_by_anchor
from tests.service.operator_fixtures import _an_agent_label, _lens_review, _plant_review
from tests.service import proto_fixtures  # noqa: E402

proto, _proto_cast = proto_fixtures.proto, proto_fixtures._proto_cast  # the cast's fixtures, kept out of conftest

pytestmark = pytest.mark.usefixtures("_database_gate")

PV1 = f"/admin/i/{ACME}/r/pv-1"


def _section(raw: str, ident: str) -> str:
    """The section a heading `ident` labels, up to its own end; `""` when the page draws none."""
    marker = f'aria-labelledby="{ident}"'
    return raw.split(marker, 1)[1].split("</section>", 1)[0] if marker in raw else ""


def fmt_tr(f, *args, **kw):
    with language.speaking("tr"):
        return f(*args, **kw)


# --- the page --------------------------------------------------------------------------------------------------------


# --- what each finding's row records -------------------------------------------------------------------------------------

def _facts_review(db) -> tuple:
    """A merged acme review, its held finding whose row carries every fact a held one can — confidence, severity, category,
    the merge check's verdict and, its text kept, its evidence class — and its published finding: the cast's own rows."""
    found = db.execute(
        "SELECT f.review_id, f.seq, f.confidence, f.severity, f.category, f.at_merge, f.evidence_class, p.seq, "
        "       p.fingerprint, p.evidence_class "
        "FROM findings f JOIN reviews r USING (review_id) JOIN findings p ON p.review_id = f.review_id AND p.published "
        "WHERE r.installation_id = %s AND NOT f.published AND f.claim IS NOT NULL AND f.at_merge IS NOT NULL "
        "AND f.confidence IS NOT NULL AND f.severity IS NOT NULL AND f.category IS NOT NULL AND f.evidence_class IS NOT NULL "
        "ORDER BY f.review_id, f.seq LIMIT 1", (ACME,)).fetchone()
    assert found is not None, "fixture: the cast holds a merged review's held finding with every fact"
    return found


def _line(raw: str, seq: int, *, element: str = "") -> str:
    """The muted line under a finding (`kit.finding(sub=…)`) — finding `seq` of the page `raw`, or the `element` already cut
    out — as markup with its entities read; `""` when none is drawn."""
    element = element or _finding_by_anchor(raw, seq)
    return said(element.split('<p class="finding-sub">', 1)[1].split("</p>", 1)[0]) if 'class="finding-sub"' in element else ""


def test_a_published_finding_names_its_fix_button_and_keeps_no_evidence(proto):
    """A PUBLISHED FINDING KEEPS NO PROSE (D2): no evidence on its line or its tooltips, and its merge verdict rides on its own
    pill. What its row does record — whether the fix was offered as a button, why not on the tooltip
    (`records.record_fix_outcomes`, the writer) — is on the line."""
    rid, _seq, confidence, *_held, seq, fingerprint, evidence = _facts_review(proto.db)
    assert evidence is not None, "fixture: the published row carries an evidence class, or its absence says nothing"
    assert records.record_fix_outcomes(proto.db, rid, offered=[fingerprint], refused={}) == 1
    line = _line(page(proto.pages(), "admin", f"/admin/i/{ACME}/r/{rid}"), seq)
    assert line.split(" · ") == [f"güven {fmt_tr(fmt.percent, 100 * float(confidence))}", "düzeltme düğmesi"], line
    assert records.record_fix_outcomes(proto.db, rid, offered=[], refused={fingerprint: "the patch <did not> apply"}) == 1
    raw = _finding_by_anchor(page(proto.pages(), "admin", f"/admin/i/{ACME}/r/{rid}"), seq)
    assert '<span tabindex="0" data-tip="the patch &lt;did not&gt; apply">düzeltme düğmesi yok</span>' in raw, raw
    assert evidence not in raw and "kanıt" not in raw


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
