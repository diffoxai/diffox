"""Model maliyetleri (premium panels S5, Task 9; spec §4.5 `operasyon-modeller`, §5.2, §7.2 S5, D13): `/admin/models`, from the
leaf `admin_models`.

Two claims are held here. The page prints cost, model and stage, so a customer's console session never reaches it. And the
page reads the CALL LEDGER (`llm_calls`): a ledger nobody could read is said, once, and never drawn as a zero.
"""
from __future__ import annotations

import datetime as dt
import re
from contextlib import contextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from diffox.service import language, panel, records
from diffox.service import login as login_mod
from diffox.service.settings import Settings
from tests.service.operator_html import metrics_of, words
from tests.service.preview_seed import anthropic_call
from tests.service import proto_fixtures  # noqa: E402

proto, _proto_cast = proto_fixtures.proto, proto_fixtures._proto_cast  # the cast's fixtures, kept out of conftest

pytestmark = pytest.mark.usefixtures("_database_gate")

MODELS = "/admin/models"
_NOW = dt.datetime(2026, 9, 24, 12, 0, tzinfo=dt.timezone.utc)
_TOKEN = "models-page-token"


def _text(html: str) -> str:
    """The page as a reader reads it: the element, its inline script removed."""
    start = html.index('<section class="page"')
    element = html[start:html.rindex("</section>") + len("</section>")]
    return words(re.sub(r"<script>.*?</script>", "", element, flags=re.S))


#: `_plant_review` and `_call` are `test_the_calls_page.py`'s, which plants its calls through them.
def _plant_review(proto, name: str, calls: list, *, installation: str = "acme") -> str:
    """A review of one of the cast's accounts with `calls` in the real Anthropic row's shape."""
    rid = f"t9-{name}"
    proto.db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
                     "VALUES (%s, %s, 'acme/api', %s, %s, '{}'::jsonb)",
                     (rid, proto.cast.ids[installation], 9_000 + len(proto.db.execute(
                         "SELECT 1 FROM reviews WHERE review_id LIKE 't9-%%'").fetchall()), "sha-" + rid))
    assert records.record_calls(proto.db, rid, calls) == len(calls)
    return rid


def _call(proto, *, cost, stage="look", model="claude-haiku-5-5", hours_old: float = 1.0, attempt: int = 0, **more) -> dict:
    return anthropic_call(stage=stage, model=model, cost=cost, started_at=proto.cast.now.timestamp() - hours_old * 3600, **more)


def _connect(conn):
    @contextmanager
    def _opener():
        yield conn
    return _opener


def _session_client(conn, *, who_id: int, operator: bool, raw: str) -> TestClient:
    """A console session opened directly in the database, mounted beside `/admin/models` on ONE app (`operator_ids` is never
    empty: with no operator named, `_by_session` refuses before it reads the session, which would pass this for another reason)."""
    records.open_session(conn, token_id_hash=login_mod._hash(raw), github_user_id=who_id,
                         login="mina", token="ghu_tok", expires_at=_NOW + dt.timedelta(hours=8))
    settings = Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1",
                        admin_token=_TOKEN, github_client_id="Iv1.client", github_client_secret="cs",
                        session_secret="s" * 32, operator_ids=(who_id if operator else 990099,))
    app = FastAPI()
    panel.mount_panel(app, settings, connect=_connect(conn), now=lambda: _NOW)
    client = TestClient(app, base_url="https://testserver", raise_server_exceptions=False)
    client.cookies.set(login_mod.SESSION_COOKIE, raw)
    return client


def _in_turkish(client: TestClient) -> TestClient:
    """`client`'s app with the language layer the panels' own doors carry, the reader's choice Turkish."""
    language.mount_language(client.app)
    client.cookies.set(language.COOKIE, "tr")
    return client


def test_a_customer_session_never_reaches_the_models_page(db):
    """The page prints cost, model and stage. A customer's console session is refused (to the console, no body), an
    operator's is served: the pair proves the refusal is the door's and not an app that never mounted the route."""
    customer = _session_client(db, who_id=880101, operator=False, raw="models-customer-session")
    refused = customer.get(MODELS, follow_redirects=False)
    assert (refused.status_code, refused.headers.get("location"), refused.text) == (302, "/console", "")
    operator = _session_client(db, who_id=880102, operator=True, raw="models-operator-session")
    served = operator.get(MODELS)
    assert served.status_code == 200 and 'data-route="operasyon-modeller"' in served.text


@pytest.mark.parametrize("statement, error", [("DROP TABLE llm_calls", "UndefinedTable"),
                                              ("ALTER TABLE llm_calls DROP COLUMN cost_source", "UndefinedColumn")])
def test_a_missing_ledger_is_said_and_never_drawn_as_zero(db, capsys, statement, error):
    """`models_usage` raises `UndefinedTable` where `model_spend` also raises `UndefinedColumn`: one guard set
    (`metrics.LEDGER_ERRORS`) answers both, so the page is 200 with one `bad` notice, every ledger figure a dash."""
    operator = _in_turkish(_session_client(db, who_id=880103, operator=True, raw="models-ledger-session"))
    db.execute(statement)
    response = operator.get(MODELS)
    assert response.status_code == 200
    html = response.text
    assert html.count('class="notice notice-bad"') + html.count('class="notice bad"') == 1, "one notice"
    assert error in words(html.split('class="notice', 1)[1].split("</div></div>", 1)[0])
    cards = metrics_of(html)
    assert list(cards)[:4] and all(fig == "—" for fig, _sub_line in cards.values()), cards
    assert "$0,00" not in _text(html) and 'id="mod-h-model"' not in html
    assert 'data-route="operasyon-modeller"' in html and "Ana sayfa" in words(html), "the frame still draws"
    assert error in capsys.readouterr().err, "and the journal says which error it was"
