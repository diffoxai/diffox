"""İncelemeler's review row, and the list components it sits in (the panels' design of 2026-11-14, slice 4; COMPONENTS §7
Table, Tabs, Filter chips, Pagination, Finding row).

THE ROW (`console_reviews.list_row`) draws the pull request's own title as text, never the cost, and a row without a title
stands on its number. A review's product is named by the book its price tag names, the one reader of that format
(`pricing.book_from_tag`). (The operator's row is `admin_reviews.review_line`.)

EVERY LIST CONTROL WORKS WITHOUT A SCRIPT: tabs, chips, the period and the pager are links, the repository select and
the search are GET forms (the select's Göster is a real button a script removes), so nothing but a link and a form is
needed to move through a list.
"""
from __future__ import annotations

import re

import pytest

from diffox import pricing
from diffox.comment import badges
from diffox.service import kit, language, products
from tests.service import palette
from tests.service.test_the_account_menu import service_imports

pytestmark = pytest.mark.usefixtures("_database_gate")


def test_a_reviews_product_is_named_by_its_book():
    ultra = pricing.book_for_arm(products.ARM_OF[products.ULTRA])
    lite = pricing.book_for_arm(products.DIFFOX_ARM)
    assert ultra.mode != lite.mode, "fixture: the two products are two modes"
    assert products.review_product(f"x/{ultra.mode}/y") == products.NAMES[products.ULTRA]
    assert products.review_product(f"x/{lite.mode}/y") == products.NAMES[""]
    assert products.review_product(ultra.tag) == products.NAMES[products.ULTRA]
    assert products.review_product(None) == products.NAMES[""] == products.review_product("x/no-such-mode")


def test_the_page_modules_import_no_shell():
    assert {"ui", "console", "panel"} & service_imports("console_reviews") == set()
    assert "kit" in service_imports("console_reviews"), "positive control"


# ---- the list components ------------------------------------------------------------------------------------------

def test_tabs_and_chips_are_links_that_mark_the_current_one():
    with language.speaking("tr"):
        tabs = kit.tabs([("Bekleyen", "/a", True, 12), ("Sınıflar", "/b", False, None)], label="Bulgular")
        chips = kit.chips([("Tümü", "/c", True, 42), ("Kısmi", "/d", False, 1)], label="Sonuç")
    assert '<a href="/a" aria-current="page">Bekleyen <span class="n">12</span></a>' in tabs
    assert '<a href="/b">Sınıflar</a>' in tabs and 'aria-label="Bulgular"' in tabs
    assert '<a class="fchip" href="/c" aria-current="true">Tümü <span class="n">42</span></a>' in chips
    assert '<a class="fchip" href="/d">Kısmi <span class="n">1</span></a>' in chips


def test_the_period_offers_the_windows_and_lights_one():
    from diffox.service import metrics
    with language.speaking("tr"):
        seg = kit.period(lambda d: f"/p?days={d}", 30)
    links = re.findall(r'<a href="/p\?days=(\d+)"( aria-current="true")?>(\d+) gün</a>', seg)
    assert [int(d) for d, _on, _n in links] == list(metrics.WINDOWS)
    assert [int(d) for d, on, _n in links if on] == [30]


def test_the_select_and_the_search_are_forms_that_work_without_a_script():
    with language.speaking("tr"):
        select = kit.select_get("repo", [("", "Tüm depolar"), ("acme/api", "acme/api")], "acme/api", label="Depo",
                                keep={"tab": "reviews", "days": "30"})
        search = kit.search_get("q", 'a"b', placeholder="PR ara", label="PR ara", keep={"tab": "reviews"})
    assert select.startswith('<form method="get"') and '<option value="acme/api" selected>' in select
    assert '<input type="hidden" name="tab" value="reviews">' in select and '>Göster</button>' in select
    assert f"<script>{kit.SUBMIT_ON_CHANGE}</script>" in select
    assert search.startswith('<form method="get"') and 'name="q" value="a&quot;b"' in search
    assert 'type="search"' in search and '<input type="hidden" name="tab" value="reviews">' in search


def test_the_pager_counts_in_the_readers_digits_and_disables_a_missing_side():
    with language.speaking("tr"):
        first = kit.pager(1, 25, 1284, prev=None, next="/n")
        last = kit.pager(1276, 1284, 1284, prev="/p", next=None)
    assert "1–25 / 1.284" in first and "1.276–1.284 / 1.284" in last
    assert re.search(r'<a class="ib" aria-disabled="true" aria-label="Önceki sayfa"[^>]*>', first)
    assert '<a class="ib" href="/n" aria-label="Sonraki sayfa"' in first
    assert '<a class="ib" href="/p" aria-label="Önceki sayfa"' in last


def test_more_is_a_link_or_nothing():
    assert kit.more(None, label="Daha fazla göster") == ""
    assert '<a class="btn btn-ghost" href="/m">Daha fazla göster</a>' in kit.more("/m", label="Daha fazla göster")


def test_an_empty_table_keeps_its_one_row():
    empty = kit.empty("Bu seçime uyan inceleme yok.", icon="inbox")
    out = kit.table([("PR", ""), ("Ücret", "num")], [], caption="İncelemeler", cols=["", "96px"], empty=empty)
    assert '<tr class="tbl-empty"><td colspan="2">' in out and empty in out
    assert '<col><col class="w-96">' in out and 'style=' not in out
    with pytest.raises(KeyError):
        kit.table([("PR", "")], [], caption="x", cols=["123px"])


def test_a_finding_row_carries_its_class_its_place_and_its_reason():
    with language.speaking("tr"):
        sugg = next(s for s in ("suggestion", "low", "nit") if badges.severity_word(s) == badges.SUGGESTION)
        out = kit.finding(severity=sugg, category="Güvenlik", path="src/a.py:12", text="The <b> claim",
                          sr="öneriler PR'a yazılmaz", act="<form></form>", anchor="f-7")
    assert out.startswith('<div class="finding" id="f-7">')
    assert 'class="pill pill-info"' in out and "Öneri" in out and '<span class="sr">: öneriler PR&#x27;a yazılmaz</span>' in out
    assert '<p class="finding-text" lang="en">The &lt;b&gt; claim</p>' in out and "<form></form>" in out
    assert "finding-text" not in kit.finding(severity=sugg, category="x", path="a:1", text=None)


def test_a_narrow_rows_pair_in_words_is_read_from_the_left():
    """ON A NARROW CARD THE PAIR IS A LINE OF WORDS ("2 yazıldı · 3 bekletildi"), read from the left as the prototype
    draws it. Its cell is also a wide row's figure (`num`, right-aligned by `.page .tbl .num`, three classes deep), so
    the narrow rule must weigh as much and come later: `.page .td-sh` (two) lost, and every phone row's words stood
    against the right edge (the review of S2 Tasks 4–6)."""
    css = palette.raw("ui.css")
    narrow = [body for selector, body in palette.blocks(css)
              if selector == "@container tbl (max-width: 760px) .page .tbl .td-sh"]
    assert narrow and re.search(r"text-align:\s*left", narrow[-1]), "the narrow rule reads the words from the left"
    assert css.index(".page .tbl .num {") < css.index(".page .tbl .td-sh {"), "and comes after the rule it must beat"
