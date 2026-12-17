"""One page, one address per language — the rule every other part of B reads.

THE ORACLE IS WRITTEN BY HAND. `address` and `split` are each other's inverse, and a test
that checked one against the other would pass any pair of bugs that mirror each other. The
rows below come from the design (2026-09-22, part B), not from the code.
"""
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from diffox.service import language

_ROWS = [
    # (the page's English address, a language, the page's address in that language)
    ("/", "en", "/"),
    ("/", "tr", "/tr/"),
    ("/", "it", "/it/"),
    ("/pricing", "en", "/pricing"),
    ("/pricing", "tr", "/tr/pricing"),
    ("/terms", "de", "/de/terms"),
]


@pytest.mark.parametrize("english, code, expected", _ROWS)
def test_a_page_has_one_address_in_each_language(english, code, expected):
    assert language.address(english, code) == expected


@pytest.mark.parametrize("code, expected", [("en", ""), ("tr", "/tr"), ("it", "/it")])
def test_a_languages_addresses_begin_with_its_prefix_and_english_has_none(code, expected):
    """What `%%HOME%%` becomes, so `%%HOME%%/pricing` reads `/pricing` and `/tr/pricing`."""
    assert language.prefix(code) == expected


@pytest.mark.parametrize("english, code, expected", _ROWS)
def test_an_address_names_its_language_and_its_english_page(english, code, expected):
    assert language.split(expected) == (code, english)


@pytest.mark.parametrize("path", ["/en/", "/en/pricing", "/xx/", "/xx/pricing",
                                  "/console/i/7", "/deliveries", "/lang/tr"])
def test_a_path_that_is_not_a_language_address_comes_back_whole_as_english(path):
    """`/en/` is no address (English keeps the bare one), `/xx/` names no language, and
    `/deliveries` begins with `de` without being German. All three come back whole."""
    assert language.split(path) == ("en", path)


# --- one page, six addresses --------------------------------------------------------------

def _probe(request: Request) -> HTMLResponse:
    return HTMLResponse(f'<html lang="{language.current()}">{request.url.path}</html>')


def _site() -> TestClient:
    app = FastAPI()
    language.mount_language(app)
    language.add_page(app, "/", _probe)
    language.add_page(app, "/pricing", _probe)
    return TestClient(app)


def test_a_page_is_served_at_its_address_in_every_language_and_nowhere_else():
    paths = {r.path for r in _site().app.routes if isinstance(r, APIRoute)}

    assert paths - {"/lang/{code}"} == {
        "/", "/tr/", "/de/", "/fr/", "/es/", "/it/",
        "/pricing", "/tr/pricing", "/de/pricing", "/fr/pricing", "/es/pricing", "/it/pricing"}


def test_a_request_with_no_language_signal_is_answered_in_english_where_it_asked():
    """Googlebot's shape — no `Accept-Language`, no cookie. The rule names the HEADER, not a
    user agent: a request carrying neither gets English, 200, and no redirect."""
    r = _site().get("/pricing", follow_redirects=False)

    assert (r.status_code, r.text) == (200, '<html lang="en">/pricing</html>')


def test_a_readers_browser_does_not_move_the_address():
    """No address moves a reader: the English address is English for a
    Turkish browser too, with the query it was asked with — not a 302 to `/tr/pricing`."""
    c = _site()
    r = c.get("/pricing?ref=news", headers={"Accept-Language": "tr-TR,tr;q=0.9"},
              follow_redirects=False)

    assert (r.status_code, r.text) == (200, '<html lang="en">/pricing</html>')
    assert c.get("/", headers={"Accept-Language": "de"}, follow_redirects=False).status_code == 200


def test_a_remembered_choice_does_not_move_the_address_either():
    """The cookie the door sets is not a redirect either; the menu links each language's
    address, so a choice is made by following a link, not by being sent somewhere."""
    c = _site()
    c.cookies.set(language.COOKIE, "tr")
    r = c.get("/", headers={"Accept-Language": "tr"}, follow_redirects=False)

    assert (r.status_code, r.text) == (200, '<html lang="en">/</html>')


def test_the_address_beats_every_other_signal():
    c = _site()
    c.cookies.set(language.COOKIE, "de")
    r = c.get("/tr/pricing", headers={"Accept-Language": "fr"}, follow_redirects=False)

    assert (r.status_code, r.text) == (200, '<html lang="tr">/tr/pricing</html>')


@pytest.mark.parametrize("path", ["/xx/", "/en/", "/en/pricing", "/xx/pricing"])
def test_an_address_in_a_language_the_site_does_not_speak_is_not_served(path):
    assert _site().get(path, follow_redirects=False).status_code == 404


def test_the_language_root_without_its_slash_is_not_a_second_address():
    r = _site().get("/tr", follow_redirects=False)

    assert r.status_code in (301, 307, 308), r.status_code
    assert r.headers["location"].endswith("/tr/"), r.headers["location"]


# --- the language door ------------------------------------------------------------------

def test_the_door_lands_on_the_page_in_the_language_chosen():
    """The switch's links carry the page the reader is ON (`/tr/pricing`); the door keeps
    the page and changes its language. Before part B it went back to `next` as written —
    with addresses per language that would be the Turkish page under a German cookie."""
    c = _site()
    for next_, code, expected in (("/tr/pricing", "de", "/de/pricing"), ("/tr/", "en", "/"),
                                  ("/", "tr", "/tr/"), ("/pricing?ref=news", "fr", "/fr/pricing?ref=news")):
        r = c.get(f"/lang/{code}", params={"next": next_}, follow_redirects=False)
        assert (r.status_code, r.headers["location"]) == (303, expected), (next_, code)
        assert f"{language.COOKIE}={code}" in r.headers["set-cookie"], "the choice is still remembered"


def test_the_door_leaves_a_page_that_has_no_language_addresses_where_it_was():
    r = _site().get("/lang/tr", params={"next": "/console/i/7?tab=billing"}, follow_redirects=False)

    assert r.headers["location"] == "/console/i/7?tab=billing"


# --- a page written in some of the languages (SEO design, 2026-09-22, part C) --------------

def _written() -> TestClient:
    """A post in English and Turkish, and one in Turkish only."""
    app = FastAPI()
    language.mount_language(app)
    language.add_page(app, "/blog/a-post", _probe, languages=("en", "tr"))
    language.add_page(app, "/blog/yalniz-turkce", _probe, languages=("tr",))
    return TestClient(app)


def test_a_page_written_in_some_languages_is_served_at_their_addresses_and_nowhere_else():
    paths = {r.path for r in _written().app.routes if isinstance(r, APIRoute)}

    assert paths - {"/lang/{code}"} == {"/blog/a-post", "/tr/blog/a-post", "/tr/blog/yalniz-turkce"}


def test_a_reader_of_a_language_the_page_is_written_in_reads_the_address_they_asked_for():
    r = _written().get("/blog/a-post", headers={"Accept-Language": "tr"}, follow_redirects=False)

    assert (r.status_code, r.text) == (200, '<html lang="en">/blog/a-post</html>')


def test_a_reader_of_a_language_the_page_is_not_written_in_reads_it_in_english_where_it_is():
    """🔴 THE TWO WAYS THIS GOES WRONG, ONE ASSERTION EACH. Sent on, a German reader lands on
    `/de/blog/a-post`, which nothing serves. Kept here but left in German, the page puts
    English words inside a German header, under a canonical naming the German address."""
    r = _written().get("/blog/a-post", headers={"Accept-Language": "de"}, follow_redirects=False)

    assert r.status_code == 200, (r.status_code, r.headers.get("location"))
    assert r.text == '<html lang="en">/blog/a-post</html>', r.text


def test_a_page_with_no_english_has_no_english_address():
    c = _written()

    assert c.get("/blog/yalniz-turkce", follow_redirects=False).status_code == 404
    assert c.get("/tr/blog/yalniz-turkce", follow_redirects=False).status_code == 200


def test_the_door_keeps_a_reader_on_a_page_their_language_does_not_have():
    r = _written().get("/lang/de", params={"next": "/blog/a-post"}, follow_redirects=False)

    assert r.headers["location"] == "/blog/a-post", r.headers["location"]


@pytest.mark.parametrize("languages", [(), ("xx",), ("en", "xx")])
def test_a_page_in_no_language_or_in_one_the_site_does_not_speak_is_refused(languages):
    with pytest.raises(ValueError):
        language.add_page(FastAPI(), "/x", _probe, languages=languages)
