"""The gate says hello, once: a pending installation's first pull request gets one
comment — installed, not started, sign in to top up — and never a second.

The worker half is driven directly with an injected `request`; the front door half lives
in `test_webhook.py` beside the other refusals, because it needs that file's signed
deliveries. No network: the package's conftest refuses `urlopen`.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from diffox.comment.i18n import TABLES, t
from diffox.service import handler, records
from diffox.service.identity import ReviewTarget
from diffox.service.settings import Settings, _public_url
from diffox.comment import i18n

pytestmark = pytest.mark.usefixtures("_database_gate")

TARGET = ReviewTarget(installation_id=42, repo="acme/api", pr=7, head_sha="feed0001")


def _install(db, status="pending", lang=None):
    db.execute("INSERT INTO installations (installation_id, account_login, status, lang) "
               "VALUES (42, 'acme', %s, %s)", (status, lang))


def _delivery():
    body = json.dumps({"action": "opened", "installation": {"id": 42},
                       "repository": {"full_name": "acme/api"},
                       "pull_request": {"number": 7, "head": {"sha": "feed0001"}}}).encode()
    return SimpleNamespace(delivery_id="greet:42", event="pull_request", body=body, kind="greet")


def _request_that_records(posts):
    def request(method, path, *, token, body=None, **kw):
        posts.append((method, path, token, body))
        return 201, {"id": 9001}
    return request


def _greeted_at(db):
    return db.execute("SELECT greeted_at FROM installations WHERE installation_id = 42").fetchone()[0]


def test_a_pending_installation_is_greeted_once_on_its_pull_request(db, capsys):
    _install(db)
    posts: list = []
    handler._greet(db, _delivery(), TARGET, token="tok", console_url="https://diffox.ai/console",
                   default_lang="en", request=_request_that_records(posts))
    assert len(posts) == 1
    method, path, token, body = posts[0]
    assert (method, path, token) == ("POST", "/repos/acme/api/issues/7/comments", "tok")
    assert "https://diffox.ai/console" in body["body"] and "waiting list" in body["body"]
    assert "diffox is installed here" in body["body"]
    assert _greeted_at(db) is not None
    assert "greeted" in capsys.readouterr().err

    handler._greet(db, _delivery(), TARGET, token="tok", console_url="https://diffox.ai/console",
                   default_lang="en", request=_request_that_records(posts))
    assert len(posts) == 1, "once per installation, whatever queued it again"


def test_the_greeting_speaks_the_installation_s_language(db):
    _install(db, lang="tr")
    posts: list = []
    handler._greet(db, _delivery(), TARGET, token="tok", console_url="https://diffox.ai/console",
                   default_lang="en", request=_request_that_records(posts))
    assert "bekleme listesindesiniz" in posts[0][3]["body"] and "diffox.ai/console" in posts[0][3]["body"]


def test_an_installation_admitted_before_the_worker_got_to_it_is_marked_and_not_greeted(db, capsys):
    _install(db, status="allowed")
    posts: list = []
    handler._greet(db, _delivery(), TARGET, token="tok", console_url="https://diffox.ai/console",
                   default_lang="en", request=_request_that_records(posts))
    assert posts == [] and _greeted_at(db) is not None
    assert "admitted before its greeting" in capsys.readouterr().err


def test_a_post_that_fails_leaves_the_installation_ungreeted_so_the_delivery_retries(db):
    _install(db)

    def request(method, path, *, token, body=None, **kw):
        return 502, {}

    from diffox.service.comment import CommentNotPosted
    with pytest.raises(CommentNotPosted):
        handler._greet(db, _delivery(), TARGET, token="tok", console_url="https://diffox.ai/console",
                       default_lang="en", request=request)
    assert _greeted_at(db) is None


def test_the_greeting_is_in_both_tables_and_the_queue_row_is_written_once(db):
    for code in i18n.TABLES:
        assert "p.hello_key" in TABLES[code]
        text = t("p.hello_key", code, product="diffox", url="https://x/console")
        assert "diffox" in text and "https://x/console" in text
    _install(db)
    first = records.queue_greeting(db, 42, body=b'{"action": "opened"}', action="opened",
                                   kind="greet", state="pending")
    second = records.queue_greeting(db, 42, body=b'{"action": "opened"}', action="synchronize",
                                    kind="greet", state="pending")
    assert (first, second) == (True, False), "the row's id is the installation's"
    row = db.execute("SELECT kind, state, installation_id, action FROM webhook_deliveries "
                     "WHERE delivery_id = 'greet:42'").fetchone()
    assert row == ("greet", "pending", 42, "opened")
    db.execute("DELETE FROM webhook_deliveries WHERE delivery_id = 'greet:42'")
    records.mark_greeted(db, 42)
    assert records.queue_greeting(db, 42, body=b'{}', action="opened", kind="greet",
                                  state="pending") is False, "greeted: never queued again"


def test_the_public_url_has_a_shipped_default_and_no_trailing_slash():
    assert Settings.public_url == "https://diffox.ai"
    assert _public_url(None) == "https://diffox.ai"
    assert _public_url(" https://staging.diffox.ai/ ") == "https://staging.diffox.ai"
    assert _public_url("/") == "https://diffox.ai"
