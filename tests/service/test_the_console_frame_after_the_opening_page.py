"""WHAT IS LEFT HERE (2026-12-11): the tests of the decisions this page made that the console's API still reads. The pages
themselves left with the console this server drew, and the paragraphs below describe what they were tested over.

The console's frame since its opening page (the design of 2026-11-14): the sidebar's sections in their new order, the
diary's three pages behind one row and their own tabs, "Son konuşmalar" under the sections, and the door that opens on
the account used last.

THE CONSOLE IS `test_console.py`'s: user 7 (`mert`), installation 42 of `acme` (GitHub lists `acme/web` and `acme/api`)
and, where a test needs a second account, 43 of `beta`. Pages are read in English, so a label asserted here is the
source's own.

🔴 THE COOKIE IS A LANDING PREFERENCE AND THESE TESTS HOLD IT TO THAT: it is written only for an account GitHub listed
on that request, read as an integer or as nothing, honoured only for an account GitHub lists NOW, set aside when the list
itself is asked for — and with it set to somebody else's account, that account is still a 404.
"""
from __future__ import annotations


import pytest

pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from diffox.service import login as login_mod  # noqa: E402

pytestmark = pytest.mark.usefixtures("_database_gate")


# --- the sections -------------------------------------------------------------------------------------------------------


# --- the balance left the chrome ----------------------------------------------------------------------------------------


# --- "Son konuşmalar" ---------------------------------------------------------------------------------------------------


# --- the door opens on the account used last ----------------------------------------------------------------------------


def test_the_cookie_s_reader_takes_plain_digits_of_an_id_and_nothing_else():
    class Asked:
        def __init__(self, value):
            self.cookies = {} if value is None else {login_mod.ACCOUNT_COOKIE: value}

    assert login_mod.remembered_account(Asked("42")) == 42 and login_mod.remembered_account(Asked("9" * 19)) == int("9" * 19)
    for value in (None, "", "0", "00", "-1", "+1", "1.0", "1e3", " 1", "١٢", "４２", "9" * 20, "abc", "42abc"):
        assert login_mod.remembered_account(Asked(value)) is None, value


def test_only_an_installation_id_is_remembered():
    from fastapi.responses import Response

    for refused in (0, -1, "42", 4.2, None, True):
        with pytest.raises(ValueError):
            login_mod.remember_account(Response(), refused)
    response = Response()
    login_mod.remember_account(response, 42)
    hat = Response()
    login_mod.remember_hat(hat, "console")
    ours, theirs = response.headers["set-cookie"], hat.headers["set-cookie"]
    assert ours.split(";", 1)[1] == theirs.split(";", 1)[1], "the same attributes as the hat's, to the letter"
    assert ours.split(";", 1)[0] == f"{login_mod.ACCOUNT_COOKIE}=42"
