"""An installation that carries a build of the new console serves it as THE console (`app.create_app`), and every
address of the console this server drew answers with the screen that took its place (`console_moved`). Since
2026-12-11 the pages this server drew are mounted nowhere: an installation without a build has no console at all,
and the old addresses and the sign-in's landings are the same there.

The addresses asked here are the ones that are out of this server's reach: the links a reviewed pull request's comment
carries (written by `handler`'s own functions, so the test asks for what the comment really says), the address an
install lands on (`login`'s `/welcome`), a bookmark of any tab, and the trial address the new console was first served
at. The application is the real one, with the site's handlers and the sign-in mounted.
"""
from __future__ import annotations

import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from starlette.routing import Mount

import diffox.service.app as app_module
from diffox.service import console_files, console_moved, handler
from diffox.service.login import WELCOME_MARK
from diffox.service.settings import Settings

PUBLIC = "https://diffox.example"
PAGE = "<!doctype html><title>diffox</title><script src=\"/console/theme.js\"></script>"


def _build() -> console_files.Build:
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as out:
        for name, text in {"index.html": PAGE, "theme.js": "1;", "build.json": json.dumps({"source": "c" * 40})}.items():
            out.writestr(name, text)
    return console_files.read(packed.getvalue())


def _client(monkeypatch, build) -> TestClient:
    """The application as a deployment builds it, with the sign-in's three secrets: the sign-in mounts only with them."""
    monkeypatch.setattr(app_module, "derived_identity", lambda s: ("@a-test-slug", 1))
    monkeypatch.setattr(app_module, "packaged_console", lambda: None)
    app = app_module.create_app(
        settings=Settings(database_url="postgresql://x/y", webhook_secret="s", app_id="1", public_url=PUBLIC,
                          github_client_id="id", github_client_secret="secret", session_secret="k" * 32),
        connect=lambda: None, console=build)
    return TestClient(app)


@pytest.fixture
def new(monkeypatch) -> TestClient:
    return _client(monkeypatch, _build())


@pytest.fixture
def bare(monkeypatch) -> TestClient:
    """The application without a build of the console: a checkout, CI's wheel, an archive that could not be read."""
    return _client(monkeypatch, None)


def _modules(client: TestClient) -> set:
    """The module of every endpoint the application routes to, read through any wrapper."""
    found = set()
    for route in client.app.routes:
        endpoint = getattr(route, "endpoint", None)
        while endpoint is not None and hasattr(endpoint, "__wrapped__"):
            endpoint = endpoint.__wrapped__
        found.add(getattr(endpoint, "__module__", None))
    return found


def _where(client: TestClient, address: str):
    """Where an address leads: its status, and its `Location` without the origin a test client writes."""
    answer = client.get(address, headers={"Accept": "text/html"}, follow_redirects=False)
    return answer.status_code, answer.headers.get("location")


def _path(url: str) -> str:
    """An address the server wrote for a comment, as a browser asks this server for it."""
    assert url.startswith(PUBLIC + "/"), url
    return url[len(PUBLIC):]


def test_the_console_is_the_build_and_not_the_pages_this_server_drew(new, bare):
    for address in ("/console", "/console/", "/console/a/21/home", "/console/sign-in"):
        answer = new.get(address, headers={"Accept": "text/html"}, follow_redirects=False)
        assert answer.status_code == 200 and answer.text == PAGE, (address, answer.status_code)
    # WITHOUT A BUILD THERE IS NO CONSOLE, and nothing of the one this server drew stands in for it: an unknown address
    for address in ("/console", "/console/", "/console/a/21/home"):
        answer = bare.get(address, headers={"Accept": "text/html"}, follow_redirects=False)
        assert answer.status_code == 404 and PAGE not in answer.text, (address, answer.status_code)
    # POSITIVE CONTROL: the walk reads modules, it finds the build's and the old addresses' own where they are mounted
    assert {"diffox.service.console_files", "diffox.service.console_moved"} <= _modules(new)
    assert "diffox.service.console_moved" in _modules(bare) and "diffox.service.console_files" not in _modules(bare)
    for client in (new, bare):
        assert "diffox.service.console" not in _modules(client)


def test_no_page_this_server_drew_is_mounted_with_a_build_or_without_one(new, bare):
    def routes(client):
        return {(getattr(route, "path", None), method) for route in client.app.routes
                for method in (getattr(route, "methods", None) or ())}
    # A WRITE OF THE OLD CONSOLE, which every one of its forms posted to; its page is an old address now
    written, drawn = ("/console/i/{installation_id}/settings", "POST"), ("/console/i/{installation_id}", "GET")
    for client in (new, bare):
        assert drawn in routes(client), "positive control: the walk reads the routes this application has"
        assert written not in routes(client), "no form of the old console can be posted"
        assert not {path for path, method in routes(client)
                    if method != "GET" and method != "HEAD" and (path or "").startswith("/console")}
        assert client.post("/console/i/21/settings", data={"lang": "tr"}).status_code == 405

    # AND THE BUILD'S FILES ARE A MOUNT AT THE PREFIX, which has no methods to list: asked of the mounts themselves
    def mounts(client):
        return [route.path for route in client.app.routes if isinstance(route, Mount)]
    assert console_files.PREFIX in mounts(new), "positive control: the build is mounted at the prefix"
    assert console_files.PREFIX not in mounts(bare), "and with no build, nothing is"


@pytest.mark.parametrize("tab, screen", sorted(console_moved.TABS.items()))
def test_every_tab_of_the_old_account_page_leads_to_the_screen_it_became(new, tab, screen):
    assert _where(new, f"/console/i/21?tab={tab}") == (302, f"/console/a/21/{screen}")


def test_the_diary_s_three_pages_are_one_screen_and_the_rest_keep_their_names(new):
    """THE TABLE ITSELF, NOT ONLY ITS WIRING: the test above asks each tab for whatever the table says, so a table that
    sent the timeline to the findings would pass it. The diary's overview, timeline and analysis became the repository
    diary; findings and the analysis' old name, the findings; every other tab, the screen of its own name."""
    for tab in ("overview", "timeline", "insights"):
        assert _where(new, f"/console/i/21?tab={tab}") == (302, "/console/a/21/log"), tab
    for tab, screen in (("home", "home"), ("findings", "findings"), ("analysis", "findings"), ("reviews", "reviews"),
                        ("security", "security"), ("settings", "settings")):
        assert _where(new, f"/console/i/21?tab={tab}") == (302, f"/console/a/21/{screen}"), tab


def test_an_account_s_bare_address_and_a_tab_nobody_knows_lead_to_its_opening_page(new):
    assert console_moved.TABS[console_moved.OPENING] == "home"
    for address in ("/console/i/21", "/console/i/21?tab=billing", "/console/i/21?tab=usage", "/console/i/21?tab=",
                    "/console/i/21/nothing/here", "/console/i/21/"):
        assert _where(new, address) == (302, "/console/a/21/home"), address


def test_the_links_a_pull_request_s_comment_carries_still_lead_somewhere(new):
    """THE ADDRESSES ARE THE WRITERS' OWN: what `handler` puts under "settings" and "Details on diffox" today is what is
    asked, so a writer that moved without this table would fail here and not on somebody's pull request."""
    assert _where(new, _path(handler.console_url_for(PUBLIC, 21))) == (302, "/console/a/21/home")
    assert _where(new, _path(handler.review_url_for(PUBLIC, 21, "ab" * 32))) == (302, f"/console/a/21/reviews/{'ab' * 32}")
    status, to = _where(new, _path(handler.limits_url_for(PUBLIC, 21)))
    assert (status, to) == (302, "/console/a/21/settings")
    # A REFUSED OWN KEY LINKS ITS CARD, and a repository in manual mode the repositories: each lands on that card
    assert _where(new, _path(handler.key_url_for(PUBLIC, 21))) == (302, "/console/a/21/settings#key")
    assert _where(new, _path(handler.repositories_url_for(PUBLIC, 21))) == (302, "/console/a/21/settings#repositories")
    # a review's page is the review's: the period an old link carried is no part of it
    assert _where(new, "/console/i/21/r/abc?days=90&welcome=1") == (302, "/console/a/21/reviews/abc")
    # an id is one segment of the new address, written as an address writes it, whatever it holds
    assert _where(new, "/console/i/21/r/a%20b%3Fc") == (302, "/console/a/21/reviews/a%20b%3Fc")


def test_the_rest_of_the_old_addresses_each_lead_to_what_holds_them_now(new):
    for address, to in (
        ("/console/i/21/ask", "/console/a/21/ask"),
        ("/console/i/21/ask/7", "/console/a/21/ask/7"),
        ("/console/i/21/ask/seven", "/console/a/21/ask"),
        ("/console/i/21/scan/900", "/console/a/21/security"),
        ("/console/i/21/c/" + "a" * 40, "/console/a/21/log"),
        ("/console/i/21/reviews.csv", "/console/a/21/reviews"),
        ("/console/i/21/reviews.csv?days=90", "/console/a/21/reviews?days=90"),
        ("/console/search?q=login", "/console/"),
        ("/console/preferences", "/console/"),
    ):
        assert _where(new, address) == (302, to), address


def test_an_old_settings_view_leads_to_the_card_it_became_and_only_on_the_settings_screen(new):
    for view, card in (("key", "key"), ("repos", "repositories"), ("review", "review")):
        assert _where(new, f"/console/i/21?tab=settings&view={view}&days=7") == (302, f"/console/a/21/settings?days=7#{card}")
    # the old personal view has no card any more, and a view nobody knows is no card
    for view in ("prefs", "limits", "", "constructor"):
        assert _where(new, f"/console/i/21?tab=settings&view={view}") == (302, "/console/a/21/settings"), view
    # a view is the settings screen's alone
    assert _where(new, "/console/i/21?tab=reviews&view=key") == (302, "/console/a/21/reviews")


def test_only_the_period_and_the_mark_of_an_install_s_landing_are_carried_over(new):
    assert _where(new, "/console/i/21?tab=reviews&days=90") == (302, "/console/a/21/reviews?days=90")
    assert _where(new, f"/console/i/21?{WELCOME_MARK}=1") == (302, f"/console/a/21/home?{WELCOME_MARK}=1")
    assert _where(new, f"/console/i/21?tab=findings&days=7&{WELCOME_MARK}=1&cls=blocking&repo=acme/api&q=x") == (
        302, f"/console/a/21/findings?days=7&{WELCOME_MARK}=1")
    # what is no period is no period, and a mark that is not the mark is none
    assert _where(new, f"/console/i/21?days=x&{WELCOME_MARK}=yes") == (302, "/console/a/21/home")
    assert _where(new, "/console/i/21?days=%C2%B2") == (302, "/console/a/21/home"), "a superscript two is no number"
    # AN ARABIC-INDIC THREE IS A DECIMAL DIGIT TO PYTHON (`isdecimal`) AND NO PERIOD TO THE CONSOLE, which reads ASCII
    assert _where(new, "/console/i/21?days=%D9%A3") == (302, "/console/a/21/home")


def test_an_address_that_names_no_account_leads_to_the_list_of_them(new):
    for address in ("/console/i/acme", "/console/i/%C2%B2", "/console/i/-1", "/console/i/acme/r/abc"):
        assert _where(new, address) == (302, "/console/"), address
    # AS MANY DIGITS AS A GITHUB ID HAS, and no more: four thousand of them were a 500 (`int` refuses the text)
    longest = "9" * 19
    assert _where(new, f"/console/i/{longest}") == (302, f"/console/a/{longest}/home")
    for address in ("/console/i/" + "9" * 20, "/console/i/" + "9" * 5000, "/console/i/" + "9" * 5000 + "/ask/7"):
        assert _where(new, address) == (302, "/console/"), address[:40]
    assert _where(new, "/console/i/21/ask/" + "7" * 5000) == (302, "/console/a/21/ask")
    assert _where(new, "/console/i/0021") == (302, "/console/a/21/home"), "a number is read as one"
    # `int` reads an Arabic-Indic three as 3: the account would be one the address never named in ASCII
    assert _where(new, "/console/i/%D9%A3") == (302, "/console/"), "only ASCII digits name an account"


def test_where_an_install_lands_is_the_new_home_with_its_mark_and_no_sign_in_of_this_server_s_first(new, bare):
    """`/welcome` is GitHub's Setup URL. It leads straight to the account's home in the console, with the install's
    mark: the console signs its reader in itself, so a trip through this server's `/login` first was one more round to
    GitHub for a cookie nothing then read. THE SAME WITHOUT A BUILD: the console this
    server drew, which took a stranger through its own sign-in, is gone, so there is no other landing to fall back to."""
    for client in (new, bare):
        assert _where(client, "/welcome?installation_id=21&setup_action=install") == (302, f"/console/a/21/home?{WELCOME_MARK}=1")
        client.cookies.set("diffox_session", "a-session")
        assert _where(client, "/welcome?installation_id=21&setup_action=install") == (302, f"/console/a/21/home?{WELCOME_MARK}=1")
        client.cookies.clear()
        # an id that names no account lands on the console, as before
        assert _where(client, "/welcome?installation_id=acme") == (302, "/console")
        # AND THE INSTALL'S OTHER END, where GitHub asks for the person's authorisation during the install and comes
        # back to `/callback` with the installation: the same landing, the same way
        assert _where(client, "/callback?code=k&installation_id=21&setup_action=install") == (
            302, f"/console/a/21/home?{WELCOME_MARK}=1")


def test_a_sign_in_return_this_server_cannot_answer_is_the_new_console_s_door(new, bare):
    """A return to this server's `/callback` whose sign-in this browser did not start (its cookie ran out while the
    person was at GitHub) was a line of plain text, which a dark-themed browser drew as a black screen. It is the
    console's door, saying the link is no longer good; nothing of the request rides. The API's return the same way."""
    for client in (new, bare):
        assert _where(client, "/callback?code=k&state=s") == (302, "/console/sign-in?reason=not_started")
        assert _where(client, "/api/v1/auth/callback?code=k&state=s") == (302, console_files.SIGN_IN_NOT_STARTED)


def test_the_trial_address_leads_to_the_same_screen_one_name_over(new, bare):
    for address, to in (
        ("/console-next", "/console"),
        ("/console-next/", "/console/"),
        ("/console-next/a/21/team/mona?days=90", "/console/a/21/team/mona?days=90"),
        ("/console-next/signed-in?code=x&state=y", "/console/signed-in?code=x&state=y"),
        ("/console-next/assets/index-abc.js", "/console/assets/index-abc.js"),
    ):
        assert _where(new, address) == (302, to), address
    # THE OLD ADDRESSES ARE ANSWERED WITHOUT A BUILD TOO, and where they lead is then an unknown address
    assert _where(bare, "/console-next/a/21/home") == (302, "/console/a/21/home")
    assert _where(bare, "/console/a/21/home")[0] == 404
    # THE BARE ADDRESS TAKES NO PATH FROM ITS QUERY
    assert _where(new, "/console-next?rest=x") == (302, "/console?rest=x")
    assert _where(new, "/console-next/a?rest=x") == (302, "/console/a?rest=x")


def test_every_answer_is_a_redirect_a_browser_does_not_keep(new):
    """A `301` is kept for good, and the way back from a release is the tag before it: a browser that kept one would go
    on leaving the old pages after they were served again."""
    for address in ("/console/i/21", "/console/i/21/r/abc", "/console/preferences", "/console-next/a/21/home", "/console/i/x"):
        assert _where(new, address)[0] == 302, address


def test_the_proxy_s_prefix_is_kept(monkeypatch):
    client = _client(monkeypatch, _build())
    client.app.root_path = "/under"
    answer = TestClient(client.app, root_path="/under").get("/console/i/21?tab=reviews", follow_redirects=False)
    assert (answer.status_code, answer.headers["location"]) == (302, "/under/console/a/21/reviews")
