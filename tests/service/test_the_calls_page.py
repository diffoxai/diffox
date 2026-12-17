"""Çağrılar (premium panels S5, Task 10; a page the prototype never drew): `/admin/models?view=calls`, from the leaf `admin_models`.

WHAT IS HELD HERE: the door — a customer's console session never reaches the page, an operator's does — and a model id the
call ledger stores is markup-proof wherever the page draws it. Each test plants the one row it reads on the rolled-back `db`
connection, so the module seeds no cast.
"""
from __future__ import annotations

import pytest

from diffox.service import records
from tests.service.operator_html import section, table_rows
from tests.service.preview_seed import anthropic_call
from tests.service.test_the_models_page import _session_client

pytestmark = pytest.mark.usefixtures("_database_gate")

CALLS = "/admin/models?view=calls"
_MARKER = 'data-route="operasyon-cagrilar"'


def test_a_customer_session_never_reaches_the_calls_page(db):
    customer = _session_client(db, who_id=880201, operator=False, raw="calls-customer-session")
    refused = customer.get(CALLS, follow_redirects=False)
    assert (refused.status_code, refused.headers.get("location"), refused.text) == (302, "/console", "")
    operator = _session_client(db, who_id=880202, operator=True, raw="calls-operator-session")
    served = operator.get(CALLS)
    assert served.status_code == 200 and _MARKER in served.text


def test_the_model_id_is_markup_proof(db):
    iid = 9_610_001
    records.remember_installation(db, iid, account_login="calls-markup", account_id=iid)
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
               "VALUES ('t10-markup', %s, 'acme/api', 9001, 'sha-t10-markup', '{}'::jsonb)", (iid,))
    started = db.execute("SELECT now()").fetchone()[0].timestamp() - 2 * 3600
    call = anthropic_call(stage="look", model="<img src=x>", cost=0.07, started_at=started)
    assert records.record_calls(db, "t10-markup", [call]) == 1
    served = _session_client(db, who_id=880203, operator=True, raw="calls-markup-session").get(CALLS)
    assert served.status_code == 200 and _MARKER in served.text, "floor: the page drew"
    html = served.text
    assert "<img src=x>" not in html
    models = section(html, "cag-h-model")
    assert models.count("&lt;img src=x&gt;") >= 2, "escaped on the title and on the tooltip"
    rows = [r for r in table_rows(models) if r[0] == "<img src=x>"]
    assert len(rows) == 1
