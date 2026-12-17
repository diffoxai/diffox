"""A console page asked for without a session is the page the sign-in comes back to.

`/login?next=` and `safe_next` already carried an explicit target through GitHub (the install uses them,
`test_continue_with_github`). The console never asked: `_to_login` sent every signed-out reader to a bare
`/login`, which lands on `/console`, so the link in a pull request comment to one review ("ayrıntılar") dropped
a signed-out reader on the overview and the page they came for was theirs to find again.

No network: the sign-in's two outward calls and GitHub's answers are injected, and the package's conftest
refuses `urlopen` anyway.
"""
from __future__ import annotations


import pytest
from starlette.requests import Request

from diffox.service import login as login_mod

pytestmark = pytest.mark.usefixtures("_database_gate")


def _request(method="GET", path="/console", query=b""):
    """A bare request: what routing cannot be made to deliver is read straight off it. WITH A `Host`, as every
    real request has one: without it Starlette reads `//evil.example/x` as a URL whose host is `evil.example`
    and whose path is `/x`, which no request can be."""
    return Request({"type": "http", "method": method, "path": path, "query_string": query, "scheme": "https",
                    "headers": [(b"host", b"testserver")]})


# ---- the console asks -----------------------------------------------------------------


# ---- the rule, read off a bare request ----------------------------------------------------

def test_asked_for_is_the_path_and_its_query_of_a_GET():
    assert login_mod.asked_for(_request(path="/console/i/42")) == "/console/i/42"
    assert login_mod.asked_for(_request(path="/console/i/42", query=b"tab=billing&days=7")) == \
        "/console/i/42?tab=billing&days=7"


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "HEAD"])
def test_asked_for_is_nothing_for_anything_but_a_GET(method):
    assert login_mod.asked_for(_request(path="/console/i/42")) == "/console/i/42", "the floor"
    assert login_mod.asked_for(_request(method, "/console/i/42")) is None


@pytest.mark.parametrize("path", ["/console/i/4:2", "//evil.example/x", "/console\\x"])
def test_asked_for_refuses_a_path_the_sign_in_would_refuse(path):
    assert login_mod.safe_next(path) is None, "the control: these are the gate's own refusals"
    assert login_mod.asked_for(_request(path=path)) is None


def test_asked_for_is_nothing_when_even_the_path_alone_would_be_cut():
    path = "/console/i/42/r/" + "a" * 600
    assert login_mod.safe_next(path) != path, "the control: the gate cuts this one rather than refusing it"
    assert login_mod.asked_for(_request(path=path)) is None
    assert login_mod.asked_for(_request(path=path[:512])) == path[:512], "the floor: 512 exactly fits"


def test_asked_for_drops_a_query_the_sign_in_would_refuse_and_keeps_the_page():
    assert login_mod.safe_next("/console/search?q=a\\b") is None, "the control"
    assert login_mod.asked_for(_request(path="/console/search", query=b"q=a\\b")) == "/console/search"


# ---- the one address the sign-in is written at ----------------------------------------------

def test_login_url_is_the_sign_in_with_its_next_when_there_is_one():
    assert login_mod.login_url("", None) == "/login"
    assert login_mod.login_url("/diffox", None) == "/diffox/login"
    assert login_mod.login_url("/diffox", "/console/i/42?a=b") == "/diffox/login?next=%2Fconsole%2Fi%2F42%3Fa%3Db"
