"""An account the person installs the App on opens in their console at once (found live on 2026-12-17).

GitHub sends the installer from the install to the new account's home (`login._welcome`). The list their console
sign-in keeps was read at the sign-in or its last refresh, before the account existed, so that home answered `404`
until the next refresh, up to an access token's life later. The installation delivery now sends the installer's
sign-ins to read their accounts again (`api_store.ask_accounts_again`), and the console answers the `401` with one
refresh and the same request, so the person lands where GitHub sent them.

THE TWO HALVES ARE TESTED APART. That the delivery marks the sender's sign-ins, and only theirs, is
`test_webhook.py`'s (`test_an_account_gained_sends_the_installers_live_sign_ins_to_read_their_accounts_again`). This
file is what a marked sign-in does through the real API, against the real schema and a fake GitHub. It calls the
store's function rather than posting the delivery, because the webhook commits the test's connection, and with it
every row this file's sign-in wrote, which `test_webhook.py`'s own cleanup is built to remove and this file's is not.
"""
from __future__ import annotations

import pytest

pytest.importorskip("fastapi", reason="the `service` extra is not installed")

from diffox.service import api_roles, api_store  # noqa: E402
from tests.service.api_console import Console, refused, settings_for  # noqa: E402
from tests.service.test_the_api_settings import _row  # noqa: E402

pytestmark = pytest.mark.usefixtures("_database_gate")


def test_the_account_an_install_adds_opens_after_one_refresh_and_not_an_hour_later(db):
    the = Console(db, settings=settings_for())
    the.github.install(21, "acme", role="admin")
    _row(db, 21, "acme")
    tokens = the.tokens()
    access, renew = tokens["access_token"], tokens["refresh_token"]
    user_id = the.github.user[0]
    # THE PERSON INSTALLS THE APP ON A NEW ORGANIZATION: GitHub lists it now, the sign-in's list was read before.
    the.github.install(31, "newco", role="admin")
    refused(the.account(access, 31), 404, "not_found")
    assert api_store.ask_accounts_again(db, user_id) == 1, "what the installation delivery does for its sender"
    refused(the.account(access, 31), 401, "token_expired")
    renewed = the.refresh(renew)
    assert renewed.status_code == 200, renewed.text
    answer = the.account(renewed.json()["access_token"], 31)
    assert answer.status_code == 200, answer.text
    assert answer.json()["account"]["login"] == "newco" and answer.json()["role"] == "owner"


def test_somebody_elses_install_leaves_the_sign_in_as_it_was(db):
    """The control: another person's install marks nothing of this sign-in, so the account stays out of its list until
    its own refresh, and every request it makes goes on answering from the list it has."""
    the = Console(db, settings=settings_for())
    the.github.install(21, "acme", role="admin")
    _row(db, 21, "acme")
    access = the.tokens()["access_token"]
    the.github.install(31, "newco", role="admin")
    assert api_store.ask_accounts_again(db, the.github.user[0] + 1) == 0
    refused(the.account(access, 31), 404, "not_found")
    assert the.account(access, 21).status_code == 200


def test_an_install_that_lands_while_a_refresh_asks_github_is_in_the_list_that_refresh_keeps(db, monkeypatch):
    """THE RACE THE FIRST ROUND'S REVIEW FOUND: a refresh asks GitHub with no row locked, and an install whose delivery
    marks the sign-in while that question is out would see its mark overwritten by the refresh's write, with a list read
    before the account existed. The refresh now looks again before it writes, and asks once more when it was marked."""
    the = Console(db, settings=settings_for())
    the.github.install(21, "acme", role="admin")
    _row(db, 21, "acme")
    tokens = the.tokens()
    user_id = the.github.user[0]
    real = api_roles.standing
    read: list = []

    def _standing(token, login, github_request):
        answer = real(token, login, github_request)
        read.append({account.installation_id for account in answer})
        if len(read) == 1:
            # THE INSTALL LANDS NOW: after this read asked GitHub, before the refresh writes what it read.
            the.github.install(31, "newco", role="admin")
            assert api_store.ask_accounts_again(db, user_id) == 1
        return answer
    monkeypatch.setattr(api_roles, "standing", _standing)
    renewed = the.refresh(tokens["refresh_token"])
    assert renewed.status_code == 200, renewed.text
    assert read == [{21}, {21, 31}], "asked once more, after the mark"
    answer = the.account(renewed.json()["access_token"], 31)
    assert answer.status_code == 200, answer.text


def test_a_refresh_nobody_marked_asks_github_once(db, monkeypatch):
    """The control: with no install landing, the refresh reads the accounts once, as it always did."""
    the = Console(db, settings=settings_for())
    the.github.install(21, "acme", role="admin")
    _row(db, 21, "acme")
    tokens = the.tokens()
    real, read = api_roles.standing, []

    def _standing(token, login, github_request):
        read.append(1)
        return real(token, login, github_request)
    monkeypatch.setattr(api_roles, "standing", _standing)
    assert the.refresh(tokens["refresh_token"]).status_code == 200
    assert read == [1]
