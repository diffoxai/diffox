"""`GET /api/v1/meta` names the site's pages a console may link, and none on a server with no site beside it.

The console links help, privacy and terms at its own origin. Those pages belong to a site, which is installed beside the
server and is not part of it, so on a server without one each of the three links would lead to a 404.
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from diffox.service import account_menu, site_plugin
from diffox.service import api as api_mod
from diffox.service.app import create_app
from diffox.service.settings import Settings


def _settings() -> Settings:
    return Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1")


def _pages(app: FastAPI) -> list[str]:
    body = TestClient(app, base_url="https://testserver").get("/api/v1/meta").json()
    assert "site_pages" in body, "the key is there and says none; an absent key reads as an older server"
    return body["site_pages"]


class _Site:
    """A site that serves two of the pages the menu knows."""
    menu_pages = frozenset({"/privacy", "/help"})

    def mount(self, app, context):
        pass


class _Quiet:
    """A site that names no page a menu may link."""

    def mount(self, app, context):
        pass


def _entry(site: type):
    class Entry:
        name, value = "stand-in", f"stand-in:{site.__name__}"

        @staticmethod
        def load():
            return site()

    return Entry


def test_the_server_whole_names_the_pages_of_the_site_installed_beside_it():
    """Through `create_app`, where the site is mounted AFTER the API: a list read when the API is mounted would be empty."""
    assert _pages(create_app(_settings(), find_sites=lambda: (_entry(_Site),))) == ["/help", "/privacy"]


@pytest.mark.parametrize("sites", [(), (_Quiet,)], ids=["no site", "a site that names none"])
def test_a_server_with_no_page_to_link_names_none(sites):
    assert _pages(create_app(_settings(), find_sites=lambda: tuple(_entry(one) for one in sites))) == []


def test_every_page_named_is_an_address_the_menu_knows():
    """The control for the first test's stand-in: its pages are real members of the list a site chooses from."""
    assert _Site.menu_pages < account_menu.SITE_PAGES
    app = FastAPI()
    site_plugin.record(app, type("Whole", (), {"menu_pages": account_menu.SITE_PAGES})())
    api_mod.mount_api(app, _settings(), connect=lambda: pytest.fail("this test opens no database"))
    assert _pages(app) == sorted(account_menu.SITE_PAGES)
